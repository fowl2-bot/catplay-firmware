//! Offline, default-off A/B FIT firmware update engine for V851SE.
//!
//! The target layout has two 16 MiB FIT slots (`fit_a` and `fit_b`).  An
//! upload is validated completely in RAM before the backend is asked to write,
//! and the engine always selects the slot that is *not* currently running.
//! Live MTD writes are only reachable through the explicit `ota_write_enabled`
//! capability flag wired by the WebUI; tests inject an in-memory
//! [`FlashBackend`].  Nothing in this module reboots the device.

extern crate alloc;

use alloc::{string::String, vec::Vec};
use core::cmp::Ordering;
use core::ffi::c_void;
use core::fmt::Write as _;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::nostd::SmallFd;

/// Both `fit_a` and `fit_b` are exactly 16 MiB in the V851SE NAND layout.
pub const SLOT_SIZE: usize = 16 * 1024 * 1024;
/// Flattened device tree / FIT header magic.
pub const FIT_MAGIC: u32 = 0xD00D_FEED;
pub const FIT_HEADER_SIZE: usize = 40;
pub const SCHEMA_VERSION: u16 = 1;
/// Exact DT compatible string for the only board this engine targets.
pub const YUNLIAN_BOARD: &str = "catplay,v851se-yunlian";
pub const MAX_MANIFEST_BYTES: usize = 512;
/// A pending update is rolled back after this many failed boot attempts.
pub const MAX_BOOT_ATTEMPTS: u8 = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Slot {
    A,
    B,
}

impl Slot {
    pub const fn other(self) -> Self {
        match self {
            Self::A => Self::B,
            Self::B => Self::A,
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::A => "fit_a",
            Self::B => "fit_b",
        }
    }

    pub fn from_label(label: &str) -> Option<Self> {
        match label {
            "fit_a" => Some(Self::A),
            "fit_b" => Some(Self::B),
            _ => None,
        }
    }
}

/// Fixed on-disk boot control block size. The record is deliberately tiny so
/// it can be written atomically to one NAND page with a single CRC32.
pub const BOOT_SLOT_STATE_SIZE: usize = 16;
pub const BOOT_SLOT_STATE_VERSION: u8 = 1;
/// ASCII magic at offset 0 (`C2AB`).
pub const BOOT_SLOT_STATE_MAGIC: [u8; 4] = *b"C2AB";
/// CRC32 (IEEE 802.3 / zlib, initial 0, no final xor difference) covers the
/// first 12 bytes (magic through generation).
pub const BOOT_SLOT_STATE_CRC_OFFSET: usize = 12;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BootSlotError {
    BadLength,
    BadMagic,
    BadVersion,
    BadCrc,
    InvalidField,
    SlotMismatch,
    ActiveSlotTarget,
}

/// Persistent A/B boot-slot control block shared by the WebUI OTA engine and
/// the U-Boot `catplay_ab_boot` selector (see `docs/WEBUI-OTA-DESIGN.md`).
///
/// Wire layout (16 bytes, little-endian):
/// - `0..4`: magic `C2AB`
/// - `4`: version (`1`)
/// - `5`: flags: bit0 `confirmed`, bits1..2 active slot (`0=A`, `1=B`),
///   bits3..4 pending slot (`0=none`, `1=A`, `2=B`), bits5..7 zero
/// - `6`: `boot_attempts_remaining`
/// - `7`: reserved zero
/// - `8..12`: `generation`
/// - `12..16`: CRC32 of bytes `0..12`
#[derive(Clone, Copy, Debug)]
pub struct BootSlotState {
    pub active_slot: Slot,
    pub pending_slot: Option<Slot>,
    pub boot_attempts_remaining: u8,
    pub confirmed: bool,
    pub generation: u32,
    pub crc32: u32,
}

impl PartialEq for BootSlotState {
    fn eq(&self, other: &Self) -> bool {
        self.active_slot == other.active_slot
            && self.pending_slot == other.pending_slot
            && self.boot_attempts_remaining == other.boot_attempts_remaining
            && self.confirmed == other.confirmed
            && self.generation == other.generation
    }
}

impl Eq for BootSlotState {}

impl BootSlotState {
    /// Initial confirmed state for a known running slot.
    pub fn new(active_slot: Slot) -> Self {
        let mut state = Self {
            active_slot,
            pending_slot: None,
            boot_attempts_remaining: 0,
            confirmed: true,
            generation: 0,
            crc32: 0,
        };
        state.refresh_crc();
        state
    }

    /// Fail-safe state used when the persistent control block is absent,
    /// truncated, corrupt or inconsistent: always boot `fit_a`.
    pub fn fail_safe() -> Self {
        let mut state = Self {
            active_slot: Slot::A,
            pending_slot: None,
            boot_attempts_remaining: 0,
            confirmed: false,
            generation: 0,
            crc32: 0,
        };
        state.refresh_crc();
        state
    }

    pub fn default_fit_a() -> Self {
        let mut state = Self {
            active_slot: Slot::A,
            pending_slot: None,
            boot_attempts_remaining: 0,
            confirmed: true,
            generation: 0,
            crc32: 0,
        };
        state.refresh_crc();
        state
    }

    fn encode_body(&self) -> [u8; 12] {
        let mut body = [0u8; 12];
        body[0..4].copy_from_slice(&BOOT_SLOT_STATE_MAGIC);
        body[4] = BOOT_SLOT_STATE_VERSION;
        let active_code = match self.active_slot {
            Slot::A => 0u8,
            Slot::B => 1u8,
        };
        let pending_code = match self.pending_slot {
            None => 0u8,
            Some(Slot::A) => 1u8,
            Some(Slot::B) => 2u8,
        };
        body[5] = (self.confirmed as u8) | (active_code << 1) | (pending_code << 3);
        body[6] = self.boot_attempts_remaining;
        body[7] = 0;
        body[8..12].copy_from_slice(&self.generation.to_le_bytes());
        body
    }

    fn compute_crc(&self) -> u32 {
        crc32fast::hash(&self.encode_body())
    }

    pub fn refresh_crc(&mut self) {
        self.crc32 = self.compute_crc();
    }

    /// Serialize into the fixed 16-byte control block. The CRC is always
    /// recomputed from the current fields.
    pub fn serialize(&self) -> [u8; BOOT_SLOT_STATE_SIZE] {
        let mut bytes = [0u8; BOOT_SLOT_STATE_SIZE];
        let body = self.encode_body();
        bytes[..12].copy_from_slice(&body);
        let crc = crc32fast::hash(&body);
        bytes[12..16].copy_from_slice(&crc.to_le_bytes());
        bytes
    }

    pub fn to_bytes(&self) -> [u8; BOOT_SLOT_STATE_SIZE] {
        self.serialize()
    }

    /// Strict parse: validates length, magic, version, reserved/flags,
    /// slot/pending consistency and CRC32.
    pub fn parse_checked(bytes: &[u8]) -> Result<Self, BootSlotError> {
        if bytes.len() != BOOT_SLOT_STATE_SIZE {
            return Err(BootSlotError::BadLength);
        }
        if bytes[0..4] != BOOT_SLOT_STATE_MAGIC {
            return Err(BootSlotError::BadMagic);
        }
        if bytes[4] != BOOT_SLOT_STATE_VERSION {
            return Err(BootSlotError::BadVersion);
        }
        if bytes[7] != 0 || (bytes[5] & 0xE0) != 0 {
            return Err(BootSlotError::InvalidField);
        }
        let flags = bytes[5];
        let active_slot = match (flags >> 1) & 0x3 {
            0 => Slot::A,
            1 => Slot::B,
            _ => return Err(BootSlotError::InvalidField),
        };
        let pending_slot = match (flags >> 3) & 0x3 {
            0 => None,
            1 => Some(Slot::A),
            2 => Some(Slot::B),
            _ => return Err(BootSlotError::InvalidField),
        };
        let boot_attempts_remaining = bytes[6];
        if boot_attempts_remaining > MAX_BOOT_ATTEMPTS {
            return Err(BootSlotError::InvalidField);
        }
        if pending_slot.is_none() && boot_attempts_remaining != 0 {
            return Err(BootSlotError::InvalidField);
        }
        if pending_slot == Some(active_slot) {
            return Err(BootSlotError::ActiveSlotTarget);
        }
        let stored_crc = u32::from_le_bytes([bytes[12], bytes[13], bytes[14], bytes[15]]);
        let computed_crc = crc32fast::hash(&bytes[..BOOT_SLOT_STATE_CRC_OFFSET]);
        if stored_crc != computed_crc {
            return Err(BootSlotError::BadCrc);
        }
        Ok(Self {
            active_slot,
            pending_slot,
            boot_attempts_remaining,
            confirmed: flags & 1 != 0,
            generation: u32::from_le_bytes([bytes[8], bytes[9], bytes[10], bytes[11]]),
            crc32: stored_crc,
        })
    }

    /// Fail-safe parse used by boot paths: any invalid/corrupt block yields
    /// the deterministic `fit_a` fallback state instead of an error.
    pub fn parse(bytes: &[u8]) -> Self {
        match Self::parse_checked(bytes) {
            Ok(state) => state,
            Err(_) => Self::fail_safe(),
        }
    }

    pub fn decode(bytes: &[u8]) -> Self {
        Self::parse(bytes)
    }

    /// Schedule `slot` as the next boot candidate. The currently active slot
    /// can never be marked pending (active-slot overwrite protection).
    pub fn mark_pending(&mut self, slot: Slot) -> Result<(), BootSlotError> {
        if slot == self.active_slot {
            return Err(BootSlotError::ActiveSlotTarget);
        }
        self.pending_slot = Some(slot);
        self.boot_attempts_remaining = MAX_BOOT_ATTEMPTS;
        self.confirmed = false;
        self.generation = self.generation.wrapping_add(1);
        self.refresh_crc();
        Ok(())
    }

    /// Select the slot for the next boot and consume one attempt. While a
    /// pending slot has attempts remaining it is selected. Once attempts
    /// reach zero, the following selection clears the pending slot and falls
    /// back to the confirmed `active_slot`.
    pub fn consume_attempt(&mut self) -> Slot {
        let Some(pending) = self.pending_slot else {
            return self.active_slot;
        };
        if self.boot_attempts_remaining == 0 {
            self.pending_slot = None;
            self.boot_attempts_remaining = 0;
            self.confirmed = true;
            self.generation = self.generation.wrapping_add(1);
            self.refresh_crc();
            return self.active_slot;
        }
        self.boot_attempts_remaining -= 1;
        self.generation = self.generation.wrapping_add(1);
        self.refresh_crc();
        pending
    }

    /// Confirm that the pending slot booted healthily: promote it to active,
    /// clear the pending marker and zero remaining attempts.
    pub fn confirm_boot(&mut self, running_slot: Slot) -> Result<(), BootSlotError> {
        match self.pending_slot {
            Some(pending) if pending == running_slot => {
                self.active_slot = running_slot;
                self.pending_slot = None;
                self.boot_attempts_remaining = 0;
                self.confirmed = true;
                self.generation = self.generation.wrapping_add(1);
                self.refresh_crc();
                Ok(())
            }
            Some(_) => Err(BootSlotError::SlotMismatch),
            None if running_slot == self.active_slot => {
                if !self.confirmed {
                    self.confirmed = true;
                    self.generation = self.generation.wrapping_add(1);
                    self.refresh_crc();
                }
                Ok(())
            }
            None => Err(BootSlotError::SlotMismatch),
        }
    }
}

impl Default for BootSlotState {
    fn default() -> Self {
        Self::default_fit_a()
    }
}

/// Parse the U-Boot-provided active slot token from `/proc/cmdline`.
/// Missing, duplicate or malformed evidence fails closed.
pub fn parse_active_slot_cmdline(raw: &[u8]) -> Result<Slot, OtaError> {
    let text = core::str::from_utf8(raw).map_err(|_| OtaError::ActiveSlotUnknown)?;
    let mut found = None;
    for token in text.split_ascii_whitespace() {
        if let Some(value) = token.strip_prefix("c2a.boot_slot=") {
            if found.is_some() {
                return Err(OtaError::ActiveSlotUnknown);
            }
            found = Some(Slot::from_label(value).ok_or(OtaError::ActiveSlotUnknown)?);
        }
    }
    found.ok_or(OtaError::ActiveSlotUnknown)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OtaError {
    InvalidManifest,
    UnsupportedSchema,
    WrongBoard,
    Oversized,
    Truncated,
    InvalidFitMagic,
    InvalidFitHeader,
    HashMismatch,
    DowngradeRequiresOverride,
    ActiveSlotUnknown,
    RefuseActiveSlot,
    FlashWriteFailed,
    BackendUnavailable,
    Busy,
    InvalidState,
}

impl OtaError {
    pub const fn code(self) -> &'static str {
        match self {
            Self::InvalidManifest => "invalid_manifest",
            Self::UnsupportedSchema => "unsupported_schema",
            Self::WrongBoard => "wrong_board",
            Self::Oversized => "upload_too_large",
            Self::Truncated => "truncated_upload",
            Self::InvalidFitMagic => "invalid_fit_magic",
            Self::InvalidFitHeader => "invalid_fit_header",
            Self::HashMismatch => "hash_mismatch",
            Self::DowngradeRequiresOverride => "downgrade_requires_override",
            Self::ActiveSlotUnknown => "active_slot_unknown",
            Self::RefuseActiveSlot => "refuse_active_slot",
            Self::FlashWriteFailed => "flash_write_failed",
            Self::BackendUnavailable => "ota_unavailable",
            Self::Busy => "ota_busy",
            Self::InvalidState => "invalid_state",
        }
    }
}

/// Upload manifest carried in the bounded `X-CatPlay-Firmware-Manifest`
/// JSON header (at most [`MAX_MANIFEST_BYTES`]).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OtaManifest {
    pub schema_version: u16,
    pub board: String,
    pub version: String,
    pub sha256: String,
    #[serde(default)]
    pub allow_downgrade: bool,
}

impl OtaManifest {
    pub fn parse(raw: &str) -> Result<Self, OtaError> {
        if raw.is_empty() || raw.len() > MAX_MANIFEST_BYTES {
            return Err(OtaError::InvalidManifest);
        }
        let manifest: Self =
            serde_json::from_str(raw).map_err(|_| OtaError::InvalidManifest)?;
        manifest.validate_static()?;
        Ok(manifest)
    }

    fn validate_static(&self) -> Result<(), OtaError> {
        if self.schema_version != SCHEMA_VERSION {
            return Err(OtaError::UnsupportedSchema);
        }
        if self.board.is_empty() || self.board.len() > 64 {
            return Err(OtaError::InvalidManifest);
        }
        if !valid_version_label(&self.version) {
            return Err(OtaError::InvalidManifest);
        }
        decode_sha256(&self.sha256)?;
        Ok(())
    }
}

pub fn valid_version_label(value: &str) -> bool {
    let bytes = value.as_bytes();
    (1..=64).contains(&bytes.len())
        && bytes[0].is_ascii_alphanumeric()
        && bytes
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || b" ._+-".contains(b))
        && !bytes.windows(2).any(|w| w == b"..")
}

fn decode_hex_nibble(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

fn decode_sha256(value: &str) -> Result<[u8; 32], OtaError> {
    let bytes = value.as_bytes();
    if bytes.len() != 64 {
        return Err(OtaError::InvalidManifest);
    }
    let mut out = [0u8; 32];
    for (i, chunk) in bytes.chunks_exact(2).enumerate() {
        let hi = decode_hex_nibble(chunk[0]).ok_or(OtaError::InvalidManifest)?;
        let lo = decode_hex_nibble(chunk[1]).ok_or(OtaError::InvalidManifest)?;
        out[i] = (hi << 4) | lo;
    }
    Ok(out)
}

pub fn sha256_hex(data: &[u8]) -> String {
    let digest = Sha256::digest(data);
    let mut out = String::with_capacity(64);
    for byte in digest {
        let _ = write!(&mut out, "{byte:02x}");
    }
    out
}

fn digest_matches(data: &[u8], expected: &[u8; 32]) -> bool {
    let digest = Sha256::digest(data);
    let mut diff = 0u8;
    for (actual, expected) in digest.iter().zip(expected.iter()) {
        diff |= actual ^ expected;
    }
    diff == 0
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct OtaPolicy<'a> {
    pub board: &'a str,
    pub current_version: Option<&'a str>,
}

fn parse_version_parts(value: &str) -> Option<([u64; 4], usize)> {
    let mut parts = [0u64; 4];
    let mut count = 0usize;
    for part in value.split('.') {
        if count >= parts.len() || part.is_empty() || !part.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        // /etc/version is a 14-digit build timestamp on current images.
        parts[count] = part.parse::<u64>().ok()?;
        count += 1;
    }
    (count > 0).then_some((parts, count))
}

fn compare_versions(current: &str, candidate: &str) -> Option<Ordering> {
    let (a, a_len) = parse_version_parts(current)?;
    let (b, b_len) = parse_version_parts(candidate)?;
    let len = a_len.max(b_len);
    for i in 0..len {
        let ord = a[i].cmp(&b[i]);
        if ord != Ordering::Equal {
            return Some(ord);
        }
    }
    Some(Ordering::Equal)
}

fn validate_fit_and_manifest(
    manifest: &OtaManifest,
    image: &[u8],
    policy: &OtaPolicy<'_>,
) -> Result<(), OtaError> {
    manifest.validate_static()?;
    if manifest.board != policy.board {
        return Err(OtaError::WrongBoard);
    }
    if !manifest.allow_downgrade {
        match policy.current_version {
            Some(current) => match compare_versions(current, &manifest.version) {
                Some(Ordering::Greater) | None => {
                    if manifest.version != current {
                        return Err(OtaError::DowngradeRequiresOverride);
                    }
                }
                Some(Ordering::Equal | Ordering::Less) => {}
            },
            // Unknown running version fails closed: an operator must
            // explicitly opt into allow_downgrade.
            None => return Err(OtaError::DowngradeRequiresOverride),
        }
    }
    if image.len() > SLOT_SIZE {
        return Err(OtaError::Oversized);
    }
    if image.len() < FIT_HEADER_SIZE {
        return Err(OtaError::Truncated);
    }
    let magic = u32::from_be_bytes([image[0], image[1], image[2], image[3]]);
    if magic != FIT_MAGIC {
        return Err(OtaError::InvalidFitMagic);
    }
    let total = u32::from_be_bytes([image[4], image[5], image[6], image[7]]) as usize;
    if total < FIT_HEADER_SIZE || total > SLOT_SIZE {
        return Err(OtaError::InvalidFitHeader);
    }
    if image.len() < total {
        return Err(OtaError::Truncated);
    }
    let expected = decode_sha256(&manifest.sha256)?;
    if !digest_matches(image, &expected) {
        return Err(OtaError::HashMismatch);
    }
    Ok(())
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum OtaState {
    Idle,
    Uploading,
    Verifying,
    WritingInactive { slot: Slot },
    PendingReboot { slot: Slot, boot_attempts: u8 },
    Confirmed { slot: Slot },
    Failed,
    RolledBack,
}

impl OtaState {
    /// Stable lower-case status label exposed by the read-only WebUI route.
    pub const fn label(&self) -> &'static str {
        match self {
            Self::Idle => "idle",
            Self::Uploading => "uploading",
            Self::Verifying => "verifying",
            Self::WritingInactive { .. } => "writing_inactive",
            Self::PendingReboot { .. } => "pending_reboot",
            Self::Confirmed { .. } => "confirmed",
            Self::Failed => "failed",
            Self::RolledBack => "rolled_back",
        }
    }
}

pub struct OtaEngine {
    state: OtaState,
    last_error: Option<OtaError>,
    manifest: Option<OtaManifest>,
    upload_len: usize,
}

impl Default for OtaEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl OtaEngine {
    pub const fn new() -> Self {
        Self {
            state: OtaState::Idle,
            last_error: None,
            manifest: None,
            upload_len: 0,
        }
    }

    pub fn state(&self) -> &OtaState {
        &self.state
    }

    pub fn last_error(&self) -> Option<OtaError> {
        self.last_error
    }

    pub fn manifest(&self) -> Option<&OtaManifest> {
        self.manifest.as_ref()
    }

    fn fail(&mut self, error: OtaError) -> OtaError {
        self.state = OtaState::Failed;
        self.last_error = Some(error);
        self.manifest = None;
        error
    }

    pub fn begin_upload(&mut self, declared_len: usize) -> Result<(), OtaError> {
        match self.state {
            OtaState::Idle | OtaState::Confirmed { .. } | OtaState::Failed | OtaState::RolledBack => {}
            _ => return Err(OtaError::Busy),
        }
        self.last_error = None;
        self.manifest = None;
        self.upload_len = declared_len;
        if declared_len > SLOT_SIZE {
            return Err(self.fail(OtaError::Oversized));
        }
        self.state = OtaState::Uploading;
        Ok(())
    }

    pub fn verify(
        &mut self,
        manifest: &OtaManifest,
        image: &[u8],
        policy: &OtaPolicy<'_>,
    ) -> Result<(), OtaError> {
        if self.state != OtaState::Uploading {
            return Err(OtaError::InvalidState);
        }
        self.state = OtaState::Verifying;
        if image.len() != self.upload_len {
            let error = if image.len() > self.upload_len {
                OtaError::Oversized
            } else {
                OtaError::Truncated
            };
            return Err(self.fail(error));
        }
        match validate_fit_and_manifest(manifest, image, policy) {
            Ok(()) => {
                self.manifest = Some(manifest.clone());
                Ok(())
            }
            Err(error) => Err(self.fail(error)),
        }
    }

    pub fn write_inactive<B: FlashBackend + ?Sized>(
        &mut self,
        backend: &mut B,
        image: &[u8],
    ) -> Result<Slot, OtaError> {
        if self.state != OtaState::Verifying {
            return Err(OtaError::InvalidState);
        }
        let active = match backend.active_slot() {
            Ok(slot) => slot,
            Err(error) => return Err(self.fail(error)),
        };
        let target = active.other();
        // Defensive re-check: never overwrite the running slot.
        if target == active {
            return Err(self.fail(OtaError::RefuseActiveSlot));
        }
        self.state = OtaState::WritingInactive { slot: target };
        match backend.write_slot(target, image) {
            Ok(()) => {
                self.state = OtaState::PendingReboot {
                    slot: target,
                    boot_attempts: 0,
                };
                Ok(target)
            }
            Err(error) => {
                let error = match error {
                    OtaError::RefuseActiveSlot | OtaError::BackendUnavailable => error,
                    _ => OtaError::FlashWriteFailed,
                };
                Err(self.fail(error))
            }
        }
    }

    /// Full synchronous state machine:
    /// `Idle -> Uploading -> Verifying -> WritingInactive -> PendingReboot`.
    /// Any validation failure transitions to `Failed` before touching flash.
    pub fn apply<B: FlashBackend + ?Sized>(
        &mut self,
        backend: &mut B,
        manifest: &OtaManifest,
        image: &[u8],
        policy: &OtaPolicy<'_>,
    ) -> Result<Slot, OtaError> {
        self.begin_upload(image.len())?;
        self.verify(manifest, image, policy)?;
        self.write_inactive(backend, image)
    }

    pub fn record_boot_attempt(&mut self) -> Result<OtaState, OtaError> {
        match self.state.clone() {
            OtaState::PendingReboot { slot, boot_attempts } => {
                let next = boot_attempts.saturating_add(1);
                if next >= MAX_BOOT_ATTEMPTS {
                    self.state = OtaState::RolledBack;
                } else {
                    self.state = OtaState::PendingReboot {
                        slot,
                        boot_attempts: next,
                    };
                }
                Ok(self.state.clone())
            }
            _ => Err(OtaError::InvalidState),
        }
    }

    pub fn confirm_boot(&mut self, running_slot: Slot) -> Result<(), OtaError> {
        match self.state.clone() {
            OtaState::PendingReboot { slot, .. } if slot == running_slot => {
                self.state = OtaState::Confirmed { slot };
                Ok(())
            }
            _ => Err(OtaError::InvalidState),
        }
    }

    pub fn rollback_on_failed_boot(&mut self) -> Result<(), OtaError> {
        match self.state {
            OtaState::PendingReboot { .. } => {
                self.state = OtaState::RolledBack;
                Ok(())
            }
            _ => Err(OtaError::InvalidState),
        }
    }

    pub fn on_boot_result(
        &mut self,
        running_slot: Slot,
        healthy: bool,
    ) -> Result<(), OtaError> {
        if healthy {
            self.confirm_boot(running_slot)
        } else {
            self.rollback_on_failed_boot()
        }
    }
}

/// Hardware boundary. Production uses [`MtdFlashBackend`] only behind the
/// opt-in `ota_write_enabled` flag; all tests inject an in-memory fake.
pub trait FlashBackend {
    fn active_slot(&mut self) -> Result<Slot, OtaError>;
    fn write_slot(&mut self, slot: Slot, data: &[u8]) -> Result<(), OtaError>;
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct MtdInfo {
    kind: u8,
    flags: u32,
    size: u32,
    erasesize: u32,
    writesize: u32,
    oobsize: u32,
    padding: u64,
}

#[repr(C)]
struct EraseInfo {
    start: u32,
    length: u32,
}

const MTD_NANDFLASH: u8 = 4;
const MTD_MLCNANDFLASH: u8 = 8;

// Linux asm-generic ioctl encoding (ARM/ARM64/x86): direction in bits 30-31
// and size in bits 16-29. MIPS O32 uses a different `_IOC` layout (different
// direction/size shifts and field widths), so a MIPS32 build would encode
// these requests differently and fail closed at MEMGETINFO/ioctl before any
// erase or write. Do not enable the MTD backend on an ABI whose ioctl
// encoding differs without re-deriving these constants for that target.
const fn mtd_ioc(dir: u32, nr: u32, size: u32) -> libc::Ioctl {
    ((dir << 30) | (size << 16) | (b'M' as u32) << 8 | nr) as libc::Ioctl
}

const MEMGETINFO: libc::Ioctl = mtd_ioc(2, 1, core::mem::size_of::<MtdInfo>() as u32);
const MEMERASE: libc::Ioctl = mtd_ioc(1, 2, core::mem::size_of::<EraseInfo>() as u32);
const MEMGETBADBLOCK: libc::Ioctl = mtd_ioc(1, 11, core::mem::size_of::<i64>() as u32);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct SlotPartition {
    number: u32,
    size: u32,
    erasesize: u32,
}

/// Strictly parse a `/proc/mtd` table fixture and return the unique partition
/// matching `slot.label()` with the expected 16 MiB size and nonzero erase
/// size. Any malformed line or duplicate slot fails closed.
fn parse_mtd_slot(text: &str, slot: Slot) -> Result<SlotPartition, OtaError> {
    let mut found = None;
    for line in text.lines().skip(1) {
        let Some((dev, rest)) = line.split_once(':') else {
            return Err(OtaError::ActiveSlotUnknown);
        };
        let Some(number) = dev
            .strip_prefix("mtd")
            .and_then(|n| n.parse::<u32>().ok())
        else {
            return Err(OtaError::ActiveSlotUnknown);
        };
        let mut fields = rest.split_ascii_whitespace();
        let (Some(size), Some(erasesize), Some(name)) =
            (fields.next(), fields.next(), fields.next())
        else {
            return Err(OtaError::ActiveSlotUnknown);
        };
        if fields.next().is_some() {
            return Err(OtaError::ActiveSlotUnknown);
        }
        let size = u32::from_str_radix(size, 16).map_err(|_| OtaError::ActiveSlotUnknown)?;
        let erasesize =
            u32::from_str_radix(erasesize, 16).map_err(|_| OtaError::ActiveSlotUnknown)?;
        let name = name
            .strip_prefix('"')
            .and_then(|n| n.strip_suffix('"'))
            .ok_or(OtaError::ActiveSlotUnknown)?;
        if name == slot.label() {
            if found
                .replace(SlotPartition {
                    number,
                    size,
                    erasesize,
                })
                .is_some()
            {
                return Err(OtaError::ActiveSlotUnknown);
            }
        }
    }
    let Some(partition) = found else {
        return Err(OtaError::ActiveSlotUnknown);
    };
    if partition.size as usize != SLOT_SIZE || partition.erasesize == 0 {
        return Err(OtaError::ActiveSlotUnknown);
    }
    Ok(partition)
}

/// Select the first `data_len` bytes worth of good erase blocks, skipping bad
/// blocks. Returns absolute byte offsets in ascending order.
fn select_good_blocks(
    total_blocks: u32,
    erasesize: u32,
    data_len: usize,
    mut is_bad_block: impl FnMut(u32) -> Result<bool, OtaError>,
) -> Result<Vec<u32>, OtaError> {
    if erasesize == 0 {
        return Err(OtaError::FlashWriteFailed);
    }
    let needed = data_len.div_ceil(erasesize as usize);
    let mut blocks = Vec::new();
    for block in 0..total_blocks {
        let offset = block
            .checked_mul(erasesize)
            .ok_or(OtaError::FlashWriteFailed)?;
        if !is_bad_block(offset)? {
            blocks.push(offset);
            if blocks.len() == needed {
                break;
            }
        }
    }
    if blocks.len() < needed {
        return Err(OtaError::FlashWriteFailed);
    }
    Ok(blocks)
}

/// Production MTD backend. Construction has no side effects; every method is
/// only reached after the WebUI capability flag and all upload validation pass.
pub struct MtdFlashBackend;

impl MtdFlashBackend {
    pub const fn new() -> Self {
        Self
    }

    fn find_slot_partition(slot: Slot) -> Result<(u32, u32), OtaError> {
        let fd = SmallFd::open_readonly("/proc/mtd").map_err(|_| OtaError::ActiveSlotUnknown)?;
        let mut buf = [0u8; 8192];
        let len = fd.read(&mut buf).map_err(|_| OtaError::ActiveSlotUnknown)?;
        if len == 0 || len == buf.len() {
            return Err(OtaError::ActiveSlotUnknown);
        }
        let text = core::str::from_utf8(&buf[..len]).map_err(|_| OtaError::ActiveSlotUnknown)?;
        let partition = parse_mtd_slot(text, slot)?;
        Ok((partition.number, partition.erasesize))
    }

    fn slot_device(slot: Slot) -> Result<(SmallFd, MtdInfo), OtaError> {
        let (number, table_erasesize) = Self::find_slot_partition(slot)?;
        let mut path = String::from("/dev/mtd");
        write!(&mut path, "{number}").map_err(|_| OtaError::BackendUnavailable)?;
        let fd = SmallFd::open(&path).map_err(|_| OtaError::BackendUnavailable)?;
        let mut info = MtdInfo::default();
        if unsafe { libc::ioctl(fd.raw_fd(), MEMGETINFO, &mut info) } < 0 {
            return Err(OtaError::BackendUnavailable);
        }
        if !matches!(info.kind, MTD_NANDFLASH | MTD_MLCNANDFLASH)
            || info.size as usize != SLOT_SIZE
            || info.erasesize != table_erasesize
            || info.erasesize == 0
            || info.writesize == 0
            || info.size % info.erasesize != 0
            || info.erasesize % info.writesize != 0
        {
            return Err(OtaError::BackendUnavailable);
        }
        Ok((fd, info))
    }

    fn is_bad_block(fd: &SmallFd, offset: u32) -> Result<bool, OtaError> {
        let mut off = i64::from(offset);
        let result = unsafe { libc::ioctl(fd.raw_fd(), MEMGETBADBLOCK, &mut off) };
        if result < 0 {
            return Err(OtaError::FlashWriteFailed);
        }
        Ok(result != 0)
    }

    fn erase_block(fd: &SmallFd, start: u32, length: u32) -> Result<(), OtaError> {
        let mut request = EraseInfo { start, length };
        if unsafe { libc::ioctl(fd.raw_fd(), MEMERASE, &mut request) } < 0 {
            return Err(OtaError::FlashWriteFailed);
        }
        Ok(())
    }

    fn write_and_verify(
        fd: &SmallFd,
        start: u32,
        data: &[u8],
        page_size: usize,
    ) -> Result<(), OtaError> {
        let mut page = alloc::vec![0xffu8; page_size];
        let mut verify = alloc::vec![0u8; page_size];
        for (index, chunk) in data.chunks(page_size).enumerate() {
            page.fill(0xff);
            page[..chunk.len()].copy_from_slice(chunk);
            let offset = i64::from(start) + (index * page_size) as i64;
            let written = unsafe {
                libc::pwrite(
                    fd.raw_fd(),
                    page.as_ptr().cast::<c_void>(),
                    page_size,
                    offset,
                )
            };
            if written != page_size as isize {
                return Err(OtaError::FlashWriteFailed);
            }
            let read = unsafe {
                libc::pread(
                    fd.raw_fd(),
                    verify.as_mut_ptr().cast::<c_void>(),
                    page_size,
                    offset,
                )
            };
            if read != page_size as isize || verify != page {
                return Err(OtaError::FlashWriteFailed);
            }
        }
        Ok(())
    }

    fn write_slot_for_active(
        &mut self,
        active: Slot,
        slot: Slot,
        data: &[u8],
    ) -> Result<(), OtaError> {
        if slot == active {
            return Err(OtaError::RefuseActiveSlot);
        }
        let (fd, info) = Self::slot_device(slot)?;
        let erasesize = info.erasesize;
        let blocks = select_good_blocks(
            info.size / erasesize,
            erasesize,
            data.len(),
            |offset| Self::is_bad_block(&fd, offset),
        )?;
        for (index, offset) in blocks.iter().enumerate() {
            Self::erase_block(&fd, *offset, erasesize)?;
            let slice_start = index * erasesize as usize;
            if slice_start >= data.len() {
                break;
            }
            let slice_end = (slice_start + erasesize as usize).min(data.len());
            Self::write_and_verify(
                &fd,
                *offset,
                &data[slice_start..slice_end],
                info.writesize as usize,
            )?;
        }
        Ok(())
    }
}

impl Default for MtdFlashBackend {
    fn default() -> Self {
        Self::new()
    }
}

impl FlashBackend for MtdFlashBackend {
    fn active_slot(&mut self) -> Result<Slot, OtaError> {
        let fd = SmallFd::open_readonly("/proc/cmdline").map_err(|_| OtaError::ActiveSlotUnknown)?;
        let mut buf = [0u8; 1024];
        let len = fd.read(&mut buf).map_err(|_| OtaError::ActiveSlotUnknown)?;
        if len == 0 || len == buf.len() {
            return Err(OtaError::ActiveSlotUnknown);
        }
        parse_active_slot_cmdline(&buf[..len])
    }

    fn write_slot(&mut self, slot: Slot, data: &[u8]) -> Result<(), OtaError> {
        if data.is_empty() {
            return Err(OtaError::Truncated);
        }
        if data.len() > SLOT_SIZE {
            return Err(OtaError::Oversized);
        }
        let active = self.active_slot()?;
        self.write_slot_for_active(active, slot, data)
    }
}

#[cfg(test)]
pub(crate) mod test_support {
    use super::*;
    use alloc::rc::Rc;
    use core::cell::RefCell;

    #[derive(Debug, Default)]
    pub(crate) struct FakeFlashState {
        pub active: Slot,
        pub a: Vec<u8>,
        pub b: Vec<u8>,
        pub writes: Vec<(Slot, usize)>,
        pub fail_writes: bool,
    }

    impl Default for Slot {
        fn default() -> Self {
            Self::A
        }
    }

    impl FakeFlashState {
        pub(crate) fn slot(&self, slot: Slot) -> &Vec<u8> {
            match slot {
                Slot::A => &self.a,
                Slot::B => &self.b,
            }
        }

        pub(crate) fn slot_mut(&mut self, slot: Slot) -> &mut Vec<u8> {
            match slot {
                Slot::A => &mut self.a,
                Slot::B => &mut self.b,
            }
        }
    }

    pub(crate) struct FakeFlashBackend {
        state: Rc<RefCell<FakeFlashState>>,
    }

    impl FakeFlashBackend {
        pub(crate) fn new(active: Slot) -> Self {
            Self {
                state: Rc::new(RefCell::new(FakeFlashState {
                    active,
                    ..FakeFlashState::default()
                })),
            }
        }

        pub(crate) fn from_state(state: Rc<RefCell<FakeFlashState>>) -> Self {
            Self { state }
        }

        pub(crate) fn handle(&self) -> Rc<RefCell<FakeFlashState>> {
            self.state.clone()
        }
    }

    impl FlashBackend for FakeFlashBackend {
        fn active_slot(&mut self) -> Result<Slot, OtaError> {
            Ok(self.state.borrow().active)
        }

        fn write_slot(&mut self, slot: Slot, data: &[u8]) -> Result<(), OtaError> {
            let mut state = self.state.borrow_mut();
            if state.fail_writes {
                return Err(OtaError::FlashWriteFailed);
            }
            if slot == state.active {
                return Err(OtaError::RefuseActiveSlot);
            }
            if data.len() > SLOT_SIZE {
                return Err(OtaError::Oversized);
            }
            let target = match slot {
                Slot::A => &mut state.a,
                Slot::B => &mut state.b,
            };
            *target = data.to_vec();
            state.writes.push((slot, data.len()));
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::test_support::{FakeFlashBackend, FakeFlashState};
    use super::*;
    use alloc::rc::Rc;
    use core::cell::RefCell;
    use std::vec;

    fn fit_image(payload: &[u8]) -> Vec<u8> {
        let mut image = vec![0u8; FIT_HEADER_SIZE.max(payload.len() + FIT_HEADER_SIZE)];
        let total = image.len();
        image[0..4].copy_from_slice(&FIT_MAGIC.to_be_bytes());
        image[4..8].copy_from_slice(&(total as u32).to_be_bytes());
        image[FIT_HEADER_SIZE..].copy_from_slice(payload);
        image
    }

    fn valid_manifest(image: &[u8]) -> OtaManifest {
        OtaManifest {
            schema_version: SCHEMA_VERSION,
            board: String::from(YUNLIAN_BOARD),
            version: String::from("2.0.0"),
            sha256: sha256_hex(image),
            allow_downgrade: false,
        }
    }

    fn policy() -> OtaPolicy<'static> {
        OtaPolicy {
            board: YUNLIAN_BOARD,
            current_version: Some("1.0.0"),
        }
    }

    #[test]
    fn ota_ab_valid_fit_writes_inactive_slot_both_directions() {
        for active in [Slot::A, Slot::B] {
            let mut backend = FakeFlashBackend::new(active);
            let handle = backend.handle();
            {
                let mut state = handle.borrow_mut();
                state.a = vec![0xAA; 32];
                state.b = vec![0xBB; 32];
            }
            let image = fit_image(b"firmware-image");
            let manifest = valid_manifest(&image);
            let mut engine = OtaEngine::new();
            assert_eq!(*engine.state(), OtaState::Idle);

            assert_eq!(engine.begin_upload(image.len()), Ok(()));
            assert_eq!(*engine.state(), OtaState::Uploading);
            assert_eq!(engine.verify(&manifest, &image, &policy()), Ok(()));
            assert_eq!(*engine.state(), OtaState::Verifying);
            let written = engine.write_inactive(&mut backend, &image).unwrap();
            assert_eq!(written, active.other());
            assert_eq!(
                *engine.state(),
                OtaState::PendingReboot {
                    slot: active.other(),
                    boot_attempts: 0
                }
            );

            let state = handle.borrow();
            assert_eq!(*state.writes, vec![(active.other(), image.len())]);
            assert_eq!(*state.slot(active.other()), image);
            if active == Slot::A {
                assert_eq!(state.a, vec![0xAA; 32]);
            } else {
                assert_eq!(state.b, vec![0xBB; 32]);
            }
        }
    }

    #[test]
    fn ota_ab_never_overwrites_active_slot() {
        for active in [Slot::A, Slot::B] {
            let mut backend = FakeFlashBackend::new(active);
            let handle = backend.handle();
            let sentinel = vec![0x5A; 64];
            handle.borrow_mut().slot_mut(active).clone_from(&sentinel);
            let image = fit_image(b"never-active");
            let manifest = valid_manifest(&image);
            let mut engine = OtaEngine::new();
            let target = engine
                .apply(&mut backend, &manifest, &image, &policy())
                .unwrap();
            assert_eq!(target, active.other());
            let state = handle.borrow();
            assert_eq!(*state.slot(active), sentinel);
            assert!(state.writes.iter().all(|(slot, _)| *slot != active));
            assert_eq!(state.writes.len(), 1);
        }
        // The fake backend also rejects a direct attempt on the active slot.
        let mut backend = FakeFlashBackend::new(Slot::A);
        assert_eq!(
            backend.write_slot(Slot::A, b"bad"),
            Err(OtaError::RefuseActiveSlot)
        );
    }

    #[test]
    fn ota_ab_mtd_backend_rejects_active_slot_before_device_access() {
        // Production MtdFlashBackend path: once the active slot is known, a
        // direct write attempt to that slot fails closed before opening
        // /proc/mtd or /dev/mtd*.
        let mut backend = MtdFlashBackend::new();
        for active in [Slot::A, Slot::B] {
            assert_eq!(
                backend.write_slot_for_active(active, active, b"bad"),
                Err(OtaError::RefuseActiveSlot)
            );
        }
    }

    #[test]
    fn ota_ab_rejects_invalid_uploads_before_touching_flash() {
        let good = fit_image(b"valid");
        let base = valid_manifest(&good);

        let bad_magic_image = {
            let mut bad = good.clone();
            bad[0] = 0x12;
            bad
        };
        let bad_header_image = {
            let mut bad = good.clone();
            bad[4..8].copy_from_slice(&8u32.to_be_bytes());
            bad
        };
        let truncated_image = good[..good.len() / 2].to_vec();

        let cases: Vec<(&str, OtaManifest, Vec<u8>, OtaPolicy<'static>, OtaError)> = vec![
            (
                "hash",
                OtaManifest {
                    sha256: "00".repeat(32),
                    ..base.clone()
                },
                good.clone(),
                policy(),
                OtaError::HashMismatch,
            ),
            (
                "magic",
                valid_manifest(&bad_magic_image),
                bad_magic_image,
                policy(),
                OtaError::InvalidFitMagic,
            ),
            (
                "header",
                valid_manifest(&bad_header_image),
                bad_header_image,
                policy(),
                OtaError::InvalidFitHeader,
            ),
            (
                "truncated",
                valid_manifest(&truncated_image),
                truncated_image,
                policy(),
                OtaError::Truncated,
            ),
            (
                "wrong-board",
                OtaManifest {
                    board: String::from("catplay,other-board"),
                    ..base.clone()
                },
                good.clone(),
                policy(),
                OtaError::WrongBoard,
            ),
            (
                "schema",
                OtaManifest {
                    schema_version: 2,
                    ..base.clone()
                },
                good.clone(),
                policy(),
                OtaError::UnsupportedSchema,
            ),
        ];

        for (name, manifest, image, policy, expected) in cases {
            let mut backend = FakeFlashBackend::new(Slot::A);
            let handle = backend.handle();
            let mut engine = OtaEngine::new();
            let result = engine.apply(&mut backend, &manifest, &image, &policy);
            assert_eq!(result, Err(expected), "{name}");
            assert_eq!(*engine.state(), OtaState::Failed, "{name}");
            assert_eq!(engine.last_error(), Some(expected), "{name}");
            assert!(handle.borrow().writes.is_empty(), "{name}");
        }

        // Oversized uploads are rejected at begin_upload before verification.
        let oversized = vec![0u8; SLOT_SIZE + 1];
        let mut engine = OtaEngine::new();
        let mut backend = FakeFlashBackend::new(Slot::A);
        let handle = backend.handle();
        assert_eq!(
            engine.apply(&mut backend, &base, &oversized, &policy()),
            Err(OtaError::Oversized)
        );
        assert_eq!(*engine.state(), OtaState::Failed);
        assert!(handle.borrow().writes.is_empty());

        // Tiny header-only upload (< FIT header) is truncated, not a crash.
        let tiny = vec![0u8; 8];
        let mut engine = OtaEngine::new();
        let mut backend = FakeFlashBackend::new(Slot::B);
        let handle = backend.handle();
        assert_eq!(
            engine.apply(&mut backend, &base, &tiny, &policy()),
            Err(OtaError::Truncated)
        );
        assert!(handle.borrow().writes.is_empty());
    }

    #[test]
    fn ota_ab_anti_downgrade_requires_override() {
        let image = fit_image(b"older");
        let manifest = OtaManifest {
            version: String::from("0.9.0"),
            ..valid_manifest(&image)
        };
        let mut engine = OtaEngine::new();
        let mut backend = FakeFlashBackend::new(Slot::A);
        let handle = backend.handle();
        assert_eq!(
            engine.apply(&mut backend, &manifest, &image, &policy()),
            Err(OtaError::DowngradeRequiresOverride)
        );
        assert_eq!(*engine.state(), OtaState::Failed);
        assert!(handle.borrow().writes.is_empty());

        let override_manifest = OtaManifest {
            allow_downgrade: true,
            ..manifest
        };
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &override_manifest, &image, &policy()),
            Ok(Slot::B)
        );
    }

    #[test]
    fn ota_ab_pending_reboot_confirms_and_rolls_back_failed_boot() {
        let image = fit_image(b"boot-test");
        let manifest = valid_manifest(&image);
        let mut backend = FakeFlashBackend::new(Slot::A);
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &manifest, &image, &policy()),
            Ok(Slot::B)
        );
        // Mismatched running slot cannot confirm.
        assert_eq!(engine.confirm_boot(Slot::A), Err(OtaError::InvalidState));
        assert_eq!(engine.confirm_boot(Slot::B), Ok(()));
        assert_eq!(*engine.state(), OtaState::Confirmed { slot: Slot::B });

        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &manifest, &image, &policy()),
            Ok(Slot::B)
        );
        assert_eq!(engine.on_boot_result(Slot::B, false), Ok(()));
        assert_eq!(*engine.state(), OtaState::RolledBack);

        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &manifest, &image, &policy()),
            Ok(Slot::B)
        );
        assert_eq!(
            engine.record_boot_attempt(),
            Ok(OtaState::PendingReboot {
                slot: Slot::B,
                boot_attempts: 1
            })
        );
        assert_eq!(
            engine.record_boot_attempt(),
            Ok(OtaState::PendingReboot {
                slot: Slot::B,
                boot_attempts: 2
            })
        );
        assert_eq!(engine.record_boot_attempt(), Ok(OtaState::RolledBack));
    }

    #[test]
    fn ota_ab_parses_active_slot_evidence_strictly() {
        assert_eq!(
            parse_active_slot_cmdline(b"console=ttyS0 c2a.boot_slot=fit_a quiet"),
            Ok(Slot::A)
        );
        assert_eq!(
            parse_active_slot_cmdline(b"c2a.boot_slot=fit_b c2a.boot_fallback=1"),
            Ok(Slot::B)
        );
        for bad in [
            b"".as_slice(),
            b"c2a.boot_slot=fit_c",
            b"c2a.boot_slot=fit_a c2a.boot_slot=fit_b",
            b"console=ttyS0",
        ] {
            assert_eq!(
                parse_active_slot_cmdline(bad),
                Err(OtaError::ActiveSlotUnknown)
            );
        }
    }

    #[test]
    fn ota_ab_manifest_parsing_is_bounded_and_strict() {
        let image = fit_image(b"manifest");
        let manifest = valid_manifest(&image);
        let json = serde_json::to_string(&manifest).unwrap();
        assert_eq!(OtaManifest::parse(&json), Ok(manifest.clone()));
        for bad in [
            "",
            "{}",
            r#"{"schema_version":1,"board":"catplay,v851se-yunlian","version":"2.0.0","sha256":"zz","allow_downgrade":false}"#,
            r#"{"schema_version":1,"board":"catplay,v851se-yunlian","version":"2.0.0","sha256":"0000000000000000000000000000000000000000000000000000000000000000","extra":1}"#,
        ] {
            assert!(OtaManifest::parse(bad).is_err());
        }
        let long = "a".repeat(MAX_MANIFEST_BYTES + 1);
        assert_eq!(OtaManifest::parse(&long), Err(OtaError::InvalidManifest));
    }

    #[test]
    fn ota_ab_backend_failure_transitions_to_failed() {
        let image = fit_image(b"fail-write");
        let manifest = valid_manifest(&image);
        let state = Rc::new(RefCell::new(FakeFlashState {
            active: Slot::A,
            fail_writes: true,
            ..FakeFlashState::default()
        }));
        let mut backend = FakeFlashBackend::from_state(state);
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &manifest, &image, &policy()),
            Err(OtaError::FlashWriteFailed)
        );
        assert_eq!(*engine.state(), OtaState::Failed);
    }

    #[test]
    fn ota_ab_anti_downgrade_fails_closed_when_current_version_unknown() {
        let image = fit_image(b"unknown-current");
        let manifest = valid_manifest(&image);
        let unknown = OtaPolicy {
            board: YUNLIAN_BOARD,
            current_version: None,
        };
        let mut engine = OtaEngine::new();
        let mut backend = FakeFlashBackend::new(Slot::A);
        let handle = backend.handle();
        assert_eq!(
            engine.apply(&mut backend, &manifest, &image, &unknown),
            Err(OtaError::DowngradeRequiresOverride)
        );
        assert_eq!(*engine.state(), OtaState::Failed);
        assert!(handle.borrow().writes.is_empty());

        let override_manifest = OtaManifest {
            allow_downgrade: true,
            ..manifest
        };
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &override_manifest, &image, &unknown),
            Ok(Slot::B)
        );
    }

    #[test]
    fn ota_ab_anti_downgrade_handles_14_digit_version_timestamps() {
        let image = fit_image(b"timestamp-version");
        let current = OtaPolicy {
            board: YUNLIAN_BOARD,
            current_version: Some("20261231120000"),
        };
        let manifest_for = |version: &str, allow_downgrade: bool| OtaManifest {
            version: String::from(version),
            allow_downgrade,
            ..valid_manifest(&image)
        };
        let mut backend = FakeFlashBackend::new(Slot::A);
        let handle = backend.handle();

        // Newer timestamp is allowed without override.
        let newer = manifest_for("20261231120001", false);
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &newer, &image, &current),
            Ok(Slot::B)
        );
        // Same timestamp is allowed.
        let same = manifest_for("20261231120000", false);
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &same, &image, &current),
            Ok(Slot::B)
        );
        // Older timestamp is rejected without overflow/flip to allowed.
        let older = manifest_for("20261230235959", false);
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &older, &image, &current),
            Err(OtaError::DowngradeRequiresOverride)
        );
        // Explicit override permits the older timestamp.
        let older_override = manifest_for("20261230235959", true);
        let mut engine = OtaEngine::new();
        assert_eq!(
            engine.apply(&mut backend, &older_override, &image, &current),
            Ok(Slot::B)
        );
        assert_eq!(handle.borrow().writes.len(), 3);
    }

    #[test]
    fn ota_ab_mtd_table_parser_looks_up_unique_slots() {
        let table = "dev:    size   erasesize  name\n\
            mtd0: 00800000 00020000 \"boot0\"\n\
            mtd4: 01000000 00020000 \"fit_a\"\n\
            mtd5: 01000000 00020000 \"fit_b\"\n";
        assert_eq!(
            parse_mtd_slot(table, Slot::A),
            Ok(SlotPartition {
                number: 4,
                size: SLOT_SIZE as u32,
                erasesize: 0x20000,
            })
        );
        assert_eq!(
            parse_mtd_slot(table, Slot::B),
            Ok(SlotPartition {
                number: 5,
                size: SLOT_SIZE as u32,
                erasesize: 0x20000,
            })
        );
        let bad_tables = [
            "dev: size erasesize name\n",
            "dev: size erasesize name\nmtd4: 01000000 00020000 \"fit_b\"\n",
            "dev: size erasesize name\nmtd4: 01000000 00020000 \"fit_a\"\nmtd5: 01000000 00020000 \"fit_a\"\n",
            "dev: size erasesize name\nmtd4: 00800000 00020000 \"fit_a\"\n",
            "dev: size erasesize name\nmtd4: 01000000 00000000 \"fit_a\"\n",
            "dev: size erasesize name\nmtd4: 01000000 00020000 fit_a\n",
            "dev: size erasesize name\nmtd4: 01000000 00020000 \"fit_a\" extra\n",
            "dev: size erasesize name\nbad: 01000000 00020000 \"fit_a\"\n",
            "dev: size erasesize name\nmtdx: 01000000 00020000 \"fit_a\"\n",
            "dev: size erasesize name\nmtd4: zzzzzzzz 00020000 \"fit_a\"\n",
        ];
        for bad in bad_tables {
            assert_eq!(
                parse_mtd_slot(bad, Slot::A),
                Err(OtaError::ActiveSlotUnknown),
                "{bad:?}"
            );
        }
    }

    #[test]
    fn ota_ab_mtd_block_selection_skips_bad_blocks() {
        let erasesize = 0x20000u32;
        // First two erase blocks are bad; three blocks are needed for 2*erasesize+1 bytes.
        let bad = [0x0u32, erasesize];
        let selected = select_good_blocks(8, erasesize, (erasesize as usize) * 2 + 1, |offset| {
            Ok(bad.contains(&offset))
        })
        .unwrap();
        assert_eq!(
            selected,
            vec![erasesize * 2, erasesize * 3, erasesize * 4]
        );
        // Not enough good blocks fails closed.
        assert_eq!(
            select_good_blocks(2, erasesize, (erasesize as usize) * 3, |offset| {
                Ok(bad.contains(&offset))
            }),
            Err(OtaError::FlashWriteFailed)
        );
        // Probe/ioctl errors propagate.
        assert_eq!(
            select_good_blocks(4, erasesize, 1, |offset| {
                if offset == 0 {
                    Err(OtaError::FlashWriteFailed)
                } else {
                    Ok(false)
                }
            }),
            Err(OtaError::FlashWriteFailed)
        );
        assert_eq!(
            select_good_blocks(4, 0, 1, |_| Ok(false)),
            Err(OtaError::FlashWriteFailed)
        );
    }
    #[test]
    fn boot_slot_state_roundtrip_and_crc_corruption_fails_safe_to_fit_a() {
        let mut state = BootSlotState::new(Slot::A);
        assert_eq!(BootSlotState::parse_checked(&state.serialize()), Ok(state));
        assert_eq!(BootSlotState::parse(&state.serialize()), state);
        assert_eq!(state.serialize().len(), BOOT_SLOT_STATE_SIZE);

        // Flip one bit in the serialized block (including the CRC) and ensure
        // strict parse rejects it while the boot-path parser fails safe to A.
        let good = state.serialize();
        for index in [0usize, 4, 5, 6, 8, 12, 15] {
            let mut bad = good;
            bad[index] ^= 0x01;
            assert!(BootSlotState::parse_checked(&bad).is_err(), "byte {index}");
            let fallback = BootSlotState::parse(&bad);
            assert_eq!(fallback.active_slot, Slot::A, "byte {index}");
            assert_eq!(fallback.pending_slot, None, "byte {index}");
            assert_eq!(fallback.boot_attempts_remaining, 0, "byte {index}");
            assert_eq!(fallback, BootSlotState::fail_safe(), "byte {index}");
        }
        assert_eq!(
            BootSlotState::parse_checked(&good[..BOOT_SLOT_STATE_SIZE - 1]),
            Err(BootSlotError::BadLength)
        );
        // Stored CRC field is maintained by transitions and parse.
        state.mark_pending(Slot::B).unwrap();
        assert_eq!(state.crc32, state.compute_crc());
        let parsed = BootSlotState::parse(&state.serialize());
        assert_eq!(parsed, state);
    }

    #[test]
    fn boot_slot_state_normal_a_to_b_attempt_and_confirm() {
        let mut state = BootSlotState::new(Slot::A);
        assert_eq!(state.active_slot, Slot::A);
        assert_eq!(state.pending_slot, None);
        assert!(state.confirmed);

        state.mark_pending(Slot::B).unwrap();
        assert_eq!(state.active_slot, Slot::A);
        assert_eq!(state.pending_slot, Some(Slot::B));
        assert_eq!(state.boot_attempts_remaining, MAX_BOOT_ATTEMPTS);
        assert!(!state.confirmed);
        let gen_after_mark = state.generation;

        // Attempt 1 selects pending B and consumes one attempt.
        assert_eq!(state.consume_attempt(), Slot::B);
        assert_eq!(state.boot_attempts_remaining, MAX_BOOT_ATTEMPTS - 1);
        assert_eq!(state.pending_slot, Some(Slot::B));
        assert_eq!(state.generation, gen_after_mark.wrapping_add(1));

        // Healthy boot confirms B as the new active slot.
        state.confirm_boot(Slot::B).unwrap();
        assert_eq!(state.active_slot, Slot::B);
        assert_eq!(state.pending_slot, None);
        assert_eq!(state.boot_attempts_remaining, 0);
        assert!(state.confirmed);
        assert_eq!(
            BootSlotState::parse(&state.serialize()),
            state
        );
        // Next selection boots the confirmed active slot.
        assert_eq!(state.consume_attempt(), Slot::B);
        assert_eq!(state.confirm_boot(Slot::A), Err(BootSlotError::SlotMismatch));
    }

    #[test]
    fn boot_slot_state_failed_b_boot_three_times_falls_back_to_a() {
        let mut state = BootSlotState::new(Slot::A);
        state.mark_pending(Slot::B).unwrap();
        for _ in 0..MAX_BOOT_ATTEMPTS {
            assert_eq!(state.consume_attempt(), Slot::B);
            assert_eq!(state.active_slot, Slot::A);
        }
        assert_eq!(state.boot_attempts_remaining, 0);
        // Attempts exhausted: next selection clears pending and falls back to A.
        assert_eq!(state.consume_attempt(), Slot::A);
        assert_eq!(state.active_slot, Slot::A);
        assert_eq!(state.pending_slot, None);
        assert!(state.confirmed);
        // The fallback state survives serialization/parse and keeps booting A.
        let mut parsed = BootSlotState::parse(&state.serialize());
        assert_eq!(parsed.consume_attempt(), Slot::A);
        assert_eq!(BootSlotState::parse(&state.serialize()), state);
    }

    #[test]
    fn boot_slot_state_active_slot_overwrite_protection() {
        for active in [Slot::A, Slot::B] {
            let mut state = BootSlotState::new(active);
            let before = state;
            assert_eq!(
                state.mark_pending(active),
                Err(BootSlotError::ActiveSlotTarget)
            );
            assert_eq!(state, before);
            assert_eq!(state.active_slot, active);
            assert_eq!(state.pending_slot, None);
        }
        // A corrupted block whose pending slot equals active is rejected and
        // fails safe to fit_a rather than overwriting the active slot.
        let mut raw = BootSlotState::new(Slot::A).serialize();
        // flags: confirmed=1, active=0, pending=A(1) -> 0x09
        raw[5] = 0x09;
        let crc = crc32fast::hash(&raw[..12]);
        raw[12..16].copy_from_slice(&crc.to_le_bytes());
        assert_eq!(
            BootSlotState::parse_checked(&raw),
            Err(BootSlotError::ActiveSlotTarget)
        );
        assert_eq!(BootSlotState::parse(&raw), BootSlotState::fail_safe());
    }
}
