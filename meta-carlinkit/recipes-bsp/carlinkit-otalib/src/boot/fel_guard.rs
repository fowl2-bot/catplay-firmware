//! Narrow userspace clear of the volatile RTC GP2 FEL guard.
//!
//! U-Boot proper sets RTC GP2 (`0x07090108 = 0x5aa5a55a`) and keeps the 16 s
//! sun20i watchdog armed across the Linux handoff. A silent hang in U-Boot,
//! kernel or early init therefore resets into the installed gp2only Boot0,
//! which consumes GP2 and enters untimed USB FEL. This module clears only
//! the exact magic value after a sustained healthy boot and verifies the
//! readback. It never writes any other address or value and stores nothing
//! in NAND.

use core::sync::atomic::{Ordering, compiler_fence, fence};

use crate::nostd::SmallFd;

/// RTC register page containing GP2 (physically 0x07090108).
pub const SUNXI_FEL_RTC_PAGE: usize = 0x0709_0000;
/// Offset of the V851S explicit FEL request register in that page.
pub const SUNXI_FEL_RTC_OFFSET: usize = 0x108;
/// Explicit GP2 FEL magic consumed by installed gp2only Boot0 (`daab83f9...`).
pub const SUNXI_FEL_RTC_MAGIC: u32 = 0x5aa5_a55a;
/// Consecutive 1 s healthy supervisor samples required before clearing GP2.
pub const FEL_CLEAR_STABLE_TICKS: u32 = 5;
const PAGE_LEN: usize = 0x1000;

/// Outcome of the narrow compare/clear/readback operation.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FelClearOutcome {
    /// Register held the magic value, was cleared to 0 and read back 0.
    Cleared,
    /// Register did not hold the magic value; no write was performed.
    AlreadyDisarmed(u32),
}

/// True only when the register value is the explicit GP2 FEL magic.
pub fn marker_is_armed(value: u32) -> bool {
    value == SUNXI_FEL_RTC_MAGIC
}

/// Gate for clearing GP2 only after a sustained healthy streak.
pub fn fel_clear_gate(healthy_streak: u32, already_cleared: bool) -> bool {
    !already_cleared && healthy_streak >= FEL_CLEAR_STABLE_TICKS
}

/// Clear GP2 only if it holds the exact FEL magic, then verify readback 0.
///
/// Uses the product kernel's existing `/dev/mem` access (`CONFIG_DEVMEM=y`,
/// `CONFIG_STRICT_DEVMEM` unset) restricted to the fixed RTC page/offset.
pub fn clear_if_armed() -> Result<FelClearOutcome, &'static str> {
    let fd = SmallFd::open_with_flags("/dev/mem", libc::O_RDWR | libc::O_CLOEXEC)?;
    let mut map = fd.mmap(SUNXI_FEL_RTC_PAGE, PAGE_LEN)?;
    let ptr = unsafe {
        map.mem()
            .as_mut_ptr()
            .add(SUNXI_FEL_RTC_OFFSET) as *mut u32
    };
    let current = unsafe { core::ptr::read_volatile(ptr) };
    if !marker_is_armed(current) {
        return Ok(FelClearOutcome::AlreadyDisarmed(current));
    }
    unsafe { core::ptr::write_volatile(ptr, 0u32) };
    compiler_fence(Ordering::SeqCst);
    fence(Ordering::SeqCst);
    let readback = unsafe { core::ptr::read_volatile(ptr) };
    if readback != 0 {
        return Err("RTC GP2 clear readback mismatch");
    }
    Ok(FelClearOutcome::Cleared)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn magic_and_rtc_address_match_bootloader_contract() {
        assert_eq!(SUNXI_FEL_RTC_PAGE + SUNXI_FEL_RTC_OFFSET, 0x0709_0108);
        assert_eq!(SUNXI_FEL_RTC_MAGIC, 0x5aa5_a55a);
        assert!(marker_is_armed(0x5aa5_a55a));
        assert!(!marker_is_armed(0));
        assert!(!marker_is_armed(1));
    }

    #[test]
    fn clear_gate_requires_sustained_health_and_only_clears_once() {
        for streak in 0..FEL_CLEAR_STABLE_TICKS {
            assert!(!fel_clear_gate(streak, false));
        }
        assert!(fel_clear_gate(FEL_CLEAR_STABLE_TICKS, false));
        assert!(fel_clear_gate(FEL_CLEAR_STABLE_TICKS + 10, false));
        assert!(!fel_clear_gate(FEL_CLEAR_STABLE_TICKS + 10, true));
    }
}
