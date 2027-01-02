//! Default-off WebUI A/B firmware update route contract.
//!
//! `POST /api/v1/firmware/update` carries the raw FIT image in the body and
//! the bounded JSON manifest in `X-CatPlay-Firmware-Manifest`.  It uses the
//! exact existing local-management write gates (local Host, same-origin
//! Origin, `X-CatPlay-Action: 1`) and returns `503 {"error":"ota_disabled"}`
//! unless the explicit `ota_write_enabled` capability is true.
//! `GET /api/v1/firmware/update/status` is the bounded read-only status view
//! behind the LocalDiagnostics gate, and `POST /api/v1/firmware/reboot` is a
//! strictly gated, default-disabled `RebootBackend` request. The read-only
//! `GET /api/v1/firmware` route is untouched.

extern crate alloc;

use alloc::{boxed::Box, format, string::String};

use crate::ota_ab::{
    FlashBackend, MtdFlashBackend, OtaEngine, OtaError, OtaManifest, OtaPolicy, OtaState, Slot,
    YUNLIAN_BOARD, valid_version_label,
};
use crate::nostd::SmallFd;

use super::tools::{DeviceToolsContext, is_local_management_host};
use super::{HttpRequest, RouteResponse};

pub(super) const UPDATE_PATH: &str = "/api/v1/firmware/update";
pub(super) const STATUS_PATH: &str = "/api/v1/firmware/update/status";
pub(super) const REBOOT_PATH: &str = "/api/v1/firmware/reboot";
pub(super) const MAX_UPLOAD_BYTES: usize = crate::ota_ab::SLOT_SIZE;
pub(super) const MANIFEST_HEADER: &str = "X-CatPlay-Firmware-Manifest";

/// Temporary, testable hinge for the reboot action. The shipped default
/// backend always fails closed and never reboots; live reboot requires
/// explicit local provisioning plus healthy-boot confirmation before wiring a
/// platform backend (see `docs/WEBUI-OTA-DESIGN.md`).
pub trait RebootBackend {
    fn request_reboot(&mut self) -> Result<(), ()>;
}

/// Default runtime backend: no syscall, no reboot. Keeps `POST
/// /api/v1/firmware/reboot` unavailable until explicitly provisioned.
struct DisabledRebootBackend;

impl RebootBackend for DisabledRebootBackend {
    fn request_reboot(&mut self) -> Result<(), ()> {
        Err(())
    }
}

pub struct OtaService {
    engine: OtaEngine,
    backend: Box<dyn FlashBackend>,
    reboot_backend: Box<dyn RebootBackend>,
    board: &'static str,
    current_version: Option<String>,
}

impl OtaService {
    pub fn new(
        backend: Box<dyn FlashBackend>,
        board: &'static str,
        current_version: Option<String>,
    ) -> Self {
        Self::new_with_reboot(
            backend,
            Box::new(DisabledRebootBackend),
            board,
            current_version,
        )
    }

    pub fn new_with_reboot(
        backend: Box<dyn FlashBackend>,
        reboot_backend: Box<dyn RebootBackend>,
        board: &'static str,
        current_version: Option<String>,
    ) -> Self {
        Self {
            engine: OtaEngine::new(),
            backend,
            reboot_backend,
            board,
            current_version,
        }
    }

    pub fn production() -> Self {
        Self::new(
            Box::new(MtdFlashBackend::new()),
            YUNLIAN_BOARD,
            read_current_version(),
        )
    }

    #[cfg(test)]
    pub fn engine(&self) -> &OtaEngine {
        &self.engine
    }

    #[cfg(test)]
    pub fn engine_mut(&mut self) -> &mut OtaEngine {
        &mut self.engine
    }

    pub fn last_error_code(&self) -> Option<&'static str> {
        self.engine.last_error().map(|error| error.code())
    }

    pub fn active_slot_for_status(&mut self) -> Option<Slot> {
        self.backend.active_slot().ok()
    }

    pub fn apply(
        &mut self,
        manifest: &OtaManifest,
        image: &[u8],
    ) -> Result<Slot, OtaError> {
        let Self {
            engine,
            backend,
            board,
            current_version,
            reboot_backend: _,
        } = self;
        let policy = OtaPolicy {
            board: *board,
            current_version: current_version.as_deref(),
        };
        engine.apply(&mut **backend, manifest, image, &policy)
    }
}

fn read_current_version() -> Option<String> {
    let fd = SmallFd::open_readonly("/etc/version").ok()?;
    let mut buf = [0u8; 64];
    let len = fd.read(&mut buf).ok()?;
    if len == 0 || len == buf.len() {
        return None;
    }
    let text = core::str::from_utf8(&buf[..len]).ok()?.trim();
    valid_version_label(text).then(|| String::from(text))
}

fn forbidden() -> RouteResponse {
    RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}")
}

fn json_body(code: &'static str, body: String) -> RouteResponse {
    let mut response = RouteResponse::json(code, b"");
    response.body = alloc::borrow::Cow::Owned(body.into_bytes());
    response
}

fn error_response(error: OtaError) -> RouteResponse {
    match error {
        OtaError::DowngradeRequiresOverride => json_body(
            "409 Conflict",
            String::from(
                "{\"error\":\"downgrade_requires_override\",\"warning\":\"allow_downgrade_required\"}",
            ),
        ),
        OtaError::Oversized => RouteResponse::json(
            "413 Payload Too Large",
            b"{\"error\":\"upload_too_large\"}",
        ),
        OtaError::Busy => RouteResponse::json("409 Conflict", b"{\"error\":\"ota_busy\"}"),
        OtaError::InvalidState => {
            RouteResponse::json("409 Conflict", b"{\"error\":\"invalid_state\"}")
        }
        OtaError::FlashWriteFailed
        | OtaError::BackendUnavailable
        | OtaError::ActiveSlotUnknown => json_body(
            "503 Service Unavailable",
            format!("{{\"error\":\"{}\"}}", error.code()),
        ),
        _ => json_body(
            "400 Bad Request",
            format!("{{\"error\":\"{}\"}}", error.code()),
        ),
    }
}

pub(super) fn is_octet_stream_content_type(value: Option<&str>) -> bool {
    value.is_some_and(|raw| {
        let trimmed = raw.trim();
        trimmed.eq_ignore_ascii_case("application/octet-stream")
            || trimmed.eq_ignore_ascii_case("application/firmware")
    })
}

fn is_local_write_gate(req: &HttpRequest<'_>, ctx: &DeviceToolsContext<'_>) -> bool {
    if !is_local_management_host(ctx.expected_local_host)
        || req.host != ctx.expected_local_host
        || req.action_header != Some("1")
    {
        return false;
    }
    // The local listener is plaintext HTTP only; exact same-origin is
    // `http://<host>` (an `https://` or foreign Host/Origin is rejected).
    req.origin == Some(format!("http://{}", ctx.expected_local_host).as_str())
}

fn is_local_diagnostics_read_gate(req: &HttpRequest<'_>, ctx: &DeviceToolsContext<'_>) -> bool {
    if !is_local_management_host(ctx.expected_local_host) || req.host != ctx.expected_local_host {
        return false;
    }
    // A missing Origin is normal for same-origin GETs; a supplied Origin must
    // be the exact plaintext same origin served by the local diagnostics AP.
    match req.origin {
        Some(origin) => origin == format!("http://{}", ctx.expected_local_host),
        None => true,
    }
}

fn slot_json(slot: Option<Slot>) -> String {
    match slot {
        Some(slot) => format!("\"{}\"", slot.label()),
        None => String::from("null"),
    }
}

fn status_route(
    req: &HttpRequest<'_>,
    tools: Option<&mut DeviceToolsContext<'_>>,
) -> RouteResponse {
    if req.method != "GET" {
        return RouteResponse::method_not_allowed("GET");
    }
    let Some(ctx) = tools else {
        return forbidden();
    };
    if !is_local_diagnostics_read_gate(req, ctx) {
        return forbidden();
    }
    let ota_enabled = ctx.ota_write_enabled;
    let Some(service) = ctx.ota.as_deref_mut() else {
        return RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"ota_unavailable\"}",
        );
    };
    let state = service.engine.state().clone();
    let state_label = state.label();
    let backend_active = service.active_slot_for_status();
    let mut error = service.last_error_code();
    let (active_slot, target_slot, boot_attempts) = match &state {
        OtaState::WritingInactive { slot } => (Some(slot.other()), Some(*slot), 0u8),
        OtaState::PendingReboot { slot, boot_attempts } => {
            (Some(slot.other()), Some(*slot), *boot_attempts)
        }
        OtaState::Confirmed { slot } => (Some(*slot), Some(*slot), 0u8),
        _ => {
            let active = backend_active;
            (active, active.map(Slot::other), 0u8)
        }
    };
    if error.is_none() && active_slot.is_none() {
        error = Some("active_slot_unknown");
    }
    let error_json = match error {
        Some(code) => format!("\"{code}\""),
        None => String::from("null"),
    };
    let body = format!(
        "{{\"state\":\"{state_label}\",\"ota_enabled\":{ota_enabled},\"active_slot\":{active},\"target_slot\":{target},\"boot_attempts\":{boot_attempts},\"error\":{error}}}",
        active = slot_json(active_slot),
        target = slot_json(target_slot),
        error = error_json,
    );
    json_body("200 OK", body)
}

fn reboot_route(
    req: &HttpRequest<'_>,
    tools: Option<&mut DeviceToolsContext<'_>>,
) -> RouteResponse {
    if req.method != "POST" {
        return RouteResponse::method_not_allowed("POST");
    }
    let Some(ctx) = tools else {
        return forbidden();
    };
    if !is_local_write_gate(req, ctx) {
        return forbidden();
    }
    if !ctx.ota_write_enabled {
        return RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"ota_disabled\"}",
        );
    }
    let Some(service) = ctx.ota.as_deref_mut() else {
        return RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"ota_unavailable\"}",
        );
    };
    if !matches!(service.engine.state(), OtaState::PendingReboot { .. }) {
        return RouteResponse::json("409 Conflict", b"{\"error\":\"no_pending_update\"}");
    }
    match service.reboot_backend.request_reboot() {
        Ok(()) => json_body(
            "202 Accepted",
            String::from("{\"status\":\"reboot_requested\"}"),
        ),
        Err(()) => RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"reboot_unavailable\"}",
        ),
    }
}

pub(super) fn route(
    req: &HttpRequest<'_>,
    tools: Option<&mut DeviceToolsContext<'_>>,
) -> Option<RouteResponse> {
    if req.path == STATUS_PATH {
        return Some(status_route(req, tools));
    }
    if req.path == REBOOT_PATH {
        return Some(reboot_route(req, tools));
    }
    if req.path != UPDATE_PATH {
        return None;
    }
    if req.method != "POST" {
        return Some(RouteResponse::method_not_allowed("POST"));
    }
    let Some(ctx) = tools else {
        return Some(forbidden());
    };
    // Same local-management gates as the existing action/identifier POSTs.
    if !is_local_write_gate(req, ctx) {
        return Some(forbidden());
    }
    if !ctx.ota_write_enabled {
        return Some(RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"ota_disabled\"}",
        ));
    }
    let Some(service) = ctx.ota.as_deref_mut() else {
        return Some(RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"ota_unavailable\"}",
        ));
    };
    if !is_octet_stream_content_type(req.content_type) {
        return Some(RouteResponse::json(
            "415 Unsupported Media Type",
            b"{\"error\":\"unsupported_media_type\"}",
        ));
    }
    let Some(raw_manifest) = req.firmware_manifest else {
        return Some(RouteResponse::json(
            "400 Bad Request",
            b"{\"error\":\"invalid_manifest\"}",
        ));
    };
    let manifest = match OtaManifest::parse(raw_manifest) {
        Ok(manifest) => manifest,
        Err(error) => return Some(error_response(error)),
    };
    Some(match service.apply(&manifest, req.body) {
        Ok(slot) => json_body(
            "202 Accepted",
            format!(
                "{{\"status\":\"pending_reboot\",\"slot\":\"{}\",\"boot_attempts\":0}}",
                slot.label()
            ),
        ),
        Err(error) => error_response(error),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ota_ab::test_support::FakeFlashBackend;
    use crate::ota_ab::{FIT_HEADER_SIZE, FIT_MAGIC, SCHEMA_VERSION, SLOT_SIZE, OtaState, sha256_hex};
    use crate::web::{parse_http_request, route_request_with_tools};
    use alloc::vec;
    use alloc::vec::Vec;

    const HOST: &str = "192.168.50.2:8080";

    fn fit_image(payload: &[u8]) -> Vec<u8> {
        let mut image = vec![0u8; FIT_HEADER_SIZE.max(payload.len() + FIT_HEADER_SIZE)];
        let total = image.len();
        image[0..4].copy_from_slice(&FIT_MAGIC.to_be_bytes());
        image[4..8].copy_from_slice(&(total as u32).to_be_bytes());
        image[FIT_HEADER_SIZE..].copy_from_slice(payload);
        image
    }

    fn manifest_json(image: &[u8]) -> String {
        format!(
            "{{\"schema_version\":{SCHEMA_VERSION},\"board\":\"{YUNLIAN_BOARD}\",\"version\":\"2.0.0\",\"sha256\":\"{}\",\"allow_downgrade\":false}}",
            sha256_hex(image)
        )
    }

    fn base_ctx<'a>(service: &'a mut OtaService) -> DeviceToolsContext<'a> {
        DeviceToolsContext {
            expected_local_host: HOST,
            now_unix: 1_700_000_000,
            now_monotonic_ms: 50_000,
            snapshot_dir: None,
            usb_udc_dir: None,
            phone_session_only: false,
            phone_identifiers_enabled: false,
            expected_uid: unsafe { libc::geteuid() },
            platform_radio: None,
            live_host_diagnostics: false,
            wifi_disconnects: None,
            event_ring: None,
            headunit_json: None,
            now_playing_json: None,
            bt_metrics_json: None,
            unknown_protocol_json: None,
            wifi_json: None,
            firmware_json: None,
            actions: None,
            fallback_scanner: None,
            ota_write_enabled: false,
            ota: Some(service),
        }
    }

    fn request(headers: &str, body: &[u8]) -> Vec<u8> {
        let mut raw = format!(
            "POST {UPDATE_PATH} HTTP/1.1\r\nHost: {HOST}\r\n{headers}Content-Length: {}\r\n\r\n",
            body.len()
        )
        .into_bytes();
        raw.extend_from_slice(body);
        raw
    }

    fn good_headers(image: &[u8]) -> String {
        format!(
            "Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\n{MANIFEST_HEADER}: {}\r\n",
            manifest_json(image)
        )
    }

    fn service(active: Slot) -> (OtaService, alloc::rc::Rc<core::cell::RefCell<crate::ota_ab::test_support::FakeFlashState>>) {
        let backend = FakeFlashBackend::new(active);
        let handle = backend.handle();
        let svc = OtaService::new(
            Box::new(backend),
            YUNLIAN_BOARD,
            Some(String::from("1.0.0")),
        );
        {
            let mut state = handle.borrow_mut();
            state.a = vec![0xAA; 16];
            state.b = vec![0xBB; 16];
        }
        (svc, handle)
    }

    #[test]
    fn ota_ab_route_disabled_by_default_returns_503_without_writing() {
        let image = fit_image(b"disabled");
        let (mut svc, handle) = service(Slot::A);
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "503 Service Unavailable");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"ota_disabled\"}");
        assert!(handle.borrow().writes.is_empty());
        assert_eq!(handle.borrow().a, vec![0xAA; 16]);
        assert_eq!(*svc.engine().state(), OtaState::Idle);
    }

    #[test]
    fn ota_ab_route_rejects_non_post_and_unauthorized_requests() {
        let image = fit_image(b"auth");
        let (mut svc, handle) = service(Slot::A);

        // Non-POST is rejected before the auth/disabled gates.
        let raw = format!("GET {UPDATE_PATH} HTTP/1.1\r\nHost: {HOST}\r\n\r\n").into_bytes();
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "405 Method Not Allowed");
        assert_eq!(response.allowed_methods, "POST");

        let mut bad_host_raw = format!(
            "POST {UPDATE_PATH} HTTP/1.1\r\nHost: evil.example\r\nOrigin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Length: {}\r\n\r\n",
            image.len()
        )
        .into_bytes();
        bad_host_raw.extend_from_slice(&image);
        let req = parse_http_request(&bad_host_raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "403 Forbidden");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"forbidden\"}");

        let cases = [
            format!("Origin: http://evil.example\r\nX-CatPlay-Action: 1\r\n"),
            format!("X-CatPlay-Action: 0\r\nOrigin: http://{HOST}\r\n"),
            format!("Origin: http://{HOST}\r\n"),
        ];
        for headers in cases {
            let raw = request(&headers, &image);
            let req = parse_http_request(&raw).unwrap();
            let mut ctx = base_ctx(&mut svc);
            ctx.ota_write_enabled = true;
            let response = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(response.code, "403 Forbidden", "{headers}");
            assert_eq!(response.body.as_ref(), b"{\"error\":\"forbidden\"}");
        }
        assert!(handle.borrow().writes.is_empty());
        assert_eq!(*svc.engine().state(), OtaState::Idle);

        // Enabled route rejects wrong media type and missing manifest.
        let raw = request(&format!("Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: text/plain\r\n"), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "415 Unsupported Media Type");

        let raw = request(&format!("Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\n"), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "400 Bad Request");
        assert!(handle.borrow().writes.is_empty());
    }

    #[test]
    fn ota_ab_route_enabled_writes_only_inactive_slot_and_rejects_hash_mismatch() {
        // Invalid hash: rejected before touching flash.
        let bad_image = fit_image(b"bad");
        let mut bad_manifest = manifest_json(&bad_image);
        bad_manifest = bad_manifest.replace(&sha256_hex(&bad_image), &"00".repeat(32));
        let builders = |manifest: String| {
            format!(
                "Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\n{MANIFEST_HEADER}: {manifest}\r\n"
            )
        };
        let (mut svc, handle) = service(Slot::A);
        let raw = request(&builders(bad_manifest), &bad_image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "400 Bad Request");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"hash_mismatch\"}");
        assert!(handle.borrow().writes.is_empty());
        assert_eq!(handle.borrow().a, vec![0xAA; 16]);
        assert_eq!(*svc.engine().state(), OtaState::Failed);

        // Valid upload writes fit_b (active fit_a is untouched).
        let image = fit_image(b"good-image");
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "202 Accepted");
        assert_eq!(
            response.body.as_ref(),
            b"{\"status\":\"pending_reboot\",\"slot\":\"fit_b\",\"boot_attempts\":0}"
        );
        {
            let state = handle.borrow();
            assert_eq!(*state.writes, vec![(Slot::B, image.len())]);
            assert_eq!(state.a, vec![0xAA; 16]);
            assert_eq!(state.b, image);
        }
        assert_eq!(
            *svc.engine().state(),
            OtaState::PendingReboot {
                slot: Slot::B,
                boot_attempts: 0
            }
        );

        // A second upload while pending reboot is refused as busy.
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "409 Conflict");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"ota_busy\"}");
        assert_eq!(handle.borrow().writes.len(), 1);

        // Active-slot safety in the other direction: fit_b active writes fit_a.
        let (mut svc, handle) = service(Slot::B);
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "202 Accepted");
        assert_eq!(
            response.body.as_ref(),
            b"{\"status\":\"pending_reboot\",\"slot\":\"fit_a\",\"boot_attempts\":0}"
        );
        assert_eq!(handle.borrow().b, vec![0xBB; 16]);
        assert_eq!(handle.borrow().a, image);
    }

    #[test]
    fn ota_ab_route_manifest_validation_and_oversize_bound() {
        assert_eq!(MAX_UPLOAD_BYTES, SLOT_SIZE);
        let image = fit_image(b"manifest-route");
        let (mut svc, handle) = service(Slot::A);
        let wrong_board = format!(
            "{{\"schema_version\":1,\"board\":\"catplay,wrong\",\"version\":\"2.0.0\",\"sha256\":\"{}\",\"allow_downgrade\":false}}",
            sha256_hex(&image)
        );
        let raw = request(
            &format!(
                "Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\n{MANIFEST_HEADER}: {wrong_board}\r\n"
            ),
            &image,
        );
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "400 Bad Request");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"wrong_board\"}");
        assert!(handle.borrow().writes.is_empty());

        let downgrade = format!(
            "{{\"schema_version\":1,\"board\":\"{YUNLIAN_BOARD}\",\"version\":\"0.1.0\",\"sha256\":\"{}\",\"allow_downgrade\":false}}",
            sha256_hex(&image)
        );
        let raw = request(
            &format!(
                "Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\n{MANIFEST_HEADER}: {downgrade}\r\n"
            ),
            &image,
        );
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "409 Conflict");
        assert!(response.body.as_ref().starts_with(b"{\"error\":\"downgrade_requires_override\""));
        assert!(handle.borrow().writes.is_empty());
    }
    struct FakeRebootBackend {
        calls: alloc::rc::Rc<core::cell::RefCell<u32>>,
        succeed: bool,
    }

    impl RebootBackend for FakeRebootBackend {
        fn request_reboot(&mut self) -> Result<(), ()> {
            *self.calls.borrow_mut() += 1;
            if self.succeed {
                Ok(())
            } else {
                Err(())
            }
        }
    }

    fn service_with_reboot(
        active: Slot,
        succeed: bool,
    ) -> (
        OtaService,
        alloc::rc::Rc<core::cell::RefCell<u32>>,
        alloc::rc::Rc<core::cell::RefCell<crate::ota_ab::test_support::FakeFlashState>>,
    ) {
        let backend = FakeFlashBackend::new(active);
        let handle = backend.handle();
        {
            let mut state = handle.borrow_mut();
            state.a = vec![0xAA; 16];
            state.b = vec![0xBB; 16];
        }
        let calls = alloc::rc::Rc::new(core::cell::RefCell::new(0u32));
        let svc = OtaService::new_with_reboot(
            Box::new(backend),
            Box::new(FakeRebootBackend {
                calls: calls.clone(),
                succeed,
            }),
            YUNLIAN_BOARD,
            Some(String::from("1.0.0")),
        );
        (svc, calls, handle)
    }

    fn status_req(host: &str, extra_headers: &str) -> Vec<u8> {
        format!(
            "GET {STATUS_PATH} HTTP/1.1\r\nHost: {host}\r\n{extra_headers}\r\n"
        )
        .into_bytes()
    }

    fn reboot_req(host: &str, headers: &str) -> Vec<u8> {
        format!("POST {REBOOT_PATH} HTTP/1.1\r\nHost: {host}\r\n{headers}Content-Length: 0\r\n\r\n")
            .into_bytes()
    }

    #[test]
    fn ota_ab_status_route_is_read_only_and_reports_bounded_state() {
        let (mut svc, calls, handle) = service_with_reboot(Slot::A, true);
        let raw = status_req(HOST, "");
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "200 OK");
        assert_eq!(
            response.body.as_ref(),
            b"{\"state\":\"idle\",\"ota_enabled\":false,\"active_slot\":\"fit_a\",\"target_slot\":\"fit_b\",\"boot_attempts\":0,\"error\":null}"
        );
        assert!(handle.borrow().writes.is_empty());
        assert_eq!(*calls.borrow(), 0);

        // Method is GET only; Allow header is set by route metadata.
        let raw = format!("POST {STATUS_PATH} HTTP/1.1\r\nHost: {HOST}\r\n\r\n").into_bytes();
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "405 Method Not Allowed");
        assert_eq!(response.allowed_methods, "GET");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"method_not_allowed\"}");

        // LocalDiagnostics gate: missing context, wrong Host, wrong Origin.
        let raw = status_req(HOST, "");
        let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req, None).code, "403 Forbidden");
        let denied_cases = [
            (String::from("evil.example"), String::new()),
            (String::from(HOST), String::from("Origin: http://evil.example\r\n")),
            (String::from(HOST), format!("Origin: https://{HOST}\r\n")),
            (String::from(HOST), format!("Origin: http://{HOST}:1\r\n")),
        ];
        for (host, extra) in &denied_cases {
            let raw = status_req(host, extra);
            let req = parse_http_request(&raw).unwrap();
            let mut ctx = base_ctx(&mut svc);
            let response = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(response.code, "403 Forbidden", "{host} {extra:?}");
        }
        // Same-origin Origin is accepted for the read-only status route.
        let raw = status_req(HOST, &format!("Origin: http://{HOST}\r\n"));
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "200 OK");

        // Pending update status exposes state, slots, attempts and no secrets.
        let image = fit_image(b"status-pending");
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "202 Accepted");
        let raw = status_req(HOST, "");
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "200 OK");
        assert_eq!(
            response.body.as_ref(),
            b"{\"state\":\"pending_reboot\",\"ota_enabled\":true,\"active_slot\":\"fit_a\",\"target_slot\":\"fit_b\",\"boot_attempts\":0,\"error\":null}"
        );

        svc.engine_mut().record_boot_attempt().unwrap();
        let raw = status_req(HOST, "");
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert!(response.body.as_ref().starts_with(b"{\"state\":\"pending_reboot\""));
        assert!(response.body.as_ref().ends_with(b",\"boot_attempts\":1,\"error\":null}"));
        assert!(!response.body.as_ref().windows(4).any(|w| w == b"/dev" || w == b"mtd"));

        // Failed upload reports only the safe static error code.
        let (mut svc2, _, _) = service_with_reboot(Slot::A, true);
        let bad = fit_image(b"bad-status");
        let mut bad_manifest = manifest_json(&bad);
        bad_manifest = bad_manifest.replace(&sha256_hex(&bad), &"00".repeat(32));
        let raw = request(
            &format!(
                "Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\n{MANIFEST_HEADER}: {bad_manifest}\r\n"
            ),
            &bad,
        );
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc2);
        ctx.ota_write_enabled = true;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "400 Bad Request");
        let raw = status_req(HOST, "");
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc2);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(
            response.body.as_ref(),
            b"{\"state\":\"failed\",\"ota_enabled\":true,\"active_slot\":\"fit_a\",\"target_slot\":\"fit_b\",\"boot_attempts\":0,\"error\":\"hash_mismatch\"}"
        );
    }

    #[test]
    fn ota_ab_reboot_route_is_strictly_gated_and_uses_fake_backend() {
        let image = fit_image(b"reboot-gate");
        let (mut svc, calls, handle) = service_with_reboot(Slot::A, true);
        // Unauthorized gates reject before capability/state/backend.
        for headers in [
            "".to_string(), // missing Origin and action
            format!("Origin: http://bad.example\r\nX-CatPlay-Action: 1\r\n"),
            format!("Origin: http://{HOST}\r\n"),
            format!("Origin: https://{HOST}\r\nX-CatPlay-Action: 1\r\n"),
            format!("Origin: http://{HOST}\r\nX-CatPlay-Action: 0\r\n"),
        ] {
            let raw = reboot_req(HOST, &headers);
            let req = parse_http_request(&raw).unwrap();
            let mut ctx = base_ctx(&mut svc);
            ctx.ota_write_enabled = true;
            assert_eq!(
                route_request_with_tools(&req, Some(&mut ctx)).code,
                "403 Forbidden",
                "{headers:?}"
            );
            assert_eq!(*calls.borrow(), 0);
        }
        let raw = reboot_req(
            HOST,
            &format!("Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\n"),
        );
        let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req, None).code, "403 Forbidden");

        // Non-POST method is rejected with Allow: POST.
        let raw = format!("GET {REBOOT_PATH} HTTP/1.1\r\nHost: {HOST}\r\n\r\n").into_bytes();
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "405 Method Not Allowed");
        assert_eq!(response.allowed_methods, "POST");

        // Capability off returns 503 ota_disabled even when state is idle.
        let reboot_headers = format!(
            "Origin: http://{HOST}\r\nX-CatPlay-Action: 1\r\n"
        );
        let raw = reboot_req(HOST, &reboot_headers);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = false;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "503 Service Unavailable");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"ota_disabled\"}");
        assert_eq!(*calls.borrow(), 0);

        // Enabled but Idle (no pending update) is 409 no_pending_update.
        let raw = reboot_req(HOST, &reboot_headers);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "409 Conflict");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"no_pending_update\"}");
        assert_eq!(*calls.borrow(), 0);

        // Upload to PendingReboot, then the reboot action succeeds via fake.
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        assert_eq!(
            route_request_with_tools(&req, Some(&mut ctx)).code,
            "202 Accepted"
        );
        let raw = reboot_req(HOST, &reboot_headers);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "202 Accepted");
        assert_eq!(response.body.as_ref(), b"{\"status\":\"reboot_requested\"}");
        assert_eq!(*calls.borrow(), 1);
        assert_eq!(
            *svc.engine().state(),
            OtaState::PendingReboot {
                slot: Slot::B,
                boot_attempts: 0
            }
        );
        assert_eq!(handle.borrow().writes.len(), 1);

        // Failing backend fails closed with 503 reboot_unavailable.
        let (mut svc_fail, calls_fail, _) = service_with_reboot(Slot::A, false);
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc_fail);
        ctx.ota_write_enabled = true;
        assert_eq!(
            route_request_with_tools(&req, Some(&mut ctx)).code,
            "202 Accepted"
        );
        let raw = reboot_req(HOST, &reboot_headers);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc_fail);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "503 Service Unavailable");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"reboot_unavailable\"}");
        assert_eq!(*calls_fail.borrow(), 1);

        // Default production/test constructor has no real reboot backend.
        let (mut svc_default, handle_default) = service(Slot::A);
        let raw = request(&good_headers(&image), &image);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc_default);
        ctx.ota_write_enabled = true;
        assert_eq!(
            route_request_with_tools(&req, Some(&mut ctx)).code,
            "202 Accepted"
        );
        let raw = reboot_req(HOST, &reboot_headers);
        let req = parse_http_request(&raw).unwrap();
        let mut ctx = base_ctx(&mut svc_default);
        ctx.ota_write_enabled = true;
        let response = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(response.code, "503 Service Unavailable");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"reboot_unavailable\"}");
        assert_eq!(handle_default.borrow().writes.len(), 1);
    }
}
