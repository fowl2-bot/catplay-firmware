use core::mem::size_of;

use crate::dmesg;

/// UDP port and payload used only by the deliberate diagnostics probe.
/// A car head unit or ordinary OS never sends this exact payload, even if it
/// brings up CDC-NCM and emits DHCP, IPv6 RS/NS or ARP traffic automatically.
pub const DIAGNOSTIC_PROBE_PORT: u16 = 19997;
pub const DIAGNOSTIC_PROBE_MAGIC: &[u8] = b"CARLINKIT-DIAG-PROBE-V1\n";
/// Device-side IPv6 link-local address assigned to the recovery NCM gadget.
/// Link-local needs no DHCP round trip and is usable once the host interface's
/// own IPv6 link-local address leaves tentative/DAD.
pub const DIAGNOSTIC_PROBE_IPV6: &str = "fe80::2";

pub(crate) fn is_diagnostic_magic(payload: &[u8]) -> bool {
    payload == DIAGNOSTIC_PROBE_MAGIC
}

/// Non-blocking UDP listener for the deliberate boot-window probe. Bound to
/// `[::]:19997` only while observing the initial diagnostics window.
pub struct DiagnosticProbeListener {
    fd: libc::c_int,
}

impl DiagnosticProbeListener {
    pub fn open() -> Result<Self, &'static str> {
        let fd = unsafe {
            libc::socket(
                libc::AF_INET6,
                libc::SOCK_DGRAM | libc::SOCK_CLOEXEC | libc::SOCK_NONBLOCK,
                0,
            )
        };
        if fd < 0 {
            return Err("cannot open diagnostic probe socket");
        }
        let yes: libc::c_int = 1;
        unsafe {
            libc::setsockopt(
                fd,
                libc::SOL_SOCKET,
                libc::SO_REUSEADDR,
                &yes as *const _ as *const libc::c_void,
                size_of::<libc::c_int>() as libc::socklen_t,
            );
        }
        let mut addr: libc::sockaddr_in6 = unsafe { core::mem::zeroed() };
        addr.sin6_family = libc::AF_INET6 as libc::sa_family_t;
        addr.sin6_port = DIAGNOSTIC_PROBE_PORT.to_be();
        let rc = unsafe {
            libc::bind(
                fd,
                &addr as *const _ as *const libc::sockaddr,
                size_of::<libc::sockaddr_in6>() as libc::socklen_t,
            )
        };
        if rc < 0 {
            unsafe { libc::close(fd) };
            return Err("cannot bind diagnostic probe port");
        }
        Ok(Self { fd })
    }

    /// Drain pending datagrams and return true only for the exact magic
    /// payload. Ordinary DHCP/IPv6/ARP packets are intentionally ignored.
    pub fn recv_magic(&self) -> bool {
        let mut matched = false;
        let mut buf = [0u8; 64];
        loop {
            let n = unsafe {
                libc::recvfrom(
                    self.fd,
                    buf.as_mut_ptr().cast(),
                    buf.len(),
                    libc::MSG_DONTWAIT,
                    core::ptr::null_mut(),
                    core::ptr::null_mut(),
                )
            };
            if n > 0 {
                if is_diagnostic_magic(&buf[..n as usize]) {
                    matched = true;
                }
                continue;
            }
            if n < 0 {
                let errno = unsafe { *libc::__errno_location() };
                if errno == libc::EINTR {
                    continue;
                }
            }
            break;
        }
        matched
    }
}

impl Drop for DiagnosticProbeListener {
    fn drop(&mut self) {
        unsafe { libc::close(self.fd) };
    }
}

pub(crate) fn log_probe_listener_error(err: &'static str) {
    dmesg!("[boot] ERROR: diagnostic magic probe listener failed: {err}");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_exact_magic_payload_matches() {
        assert!(is_diagnostic_magic(DIAGNOSTIC_PROBE_MAGIC));
        assert_eq!(DIAGNOSTIC_PROBE_PORT, 19997);
        assert_eq!(DIAGNOSTIC_PROBE_IPV6, "fe80::2");
        for payload in [
            b"".as_slice(),
            b"CARLINKIT-DIAG-PROBE-V1",
            b"CARLINKIT-DIAG-PROBE-V1\n\n",
            b"CARLINKIT-DIAG-PROBE-V2\n",
            b"carplay",
        ] {
            assert!(!is_diagnostic_magic(payload), "payload={payload:?}");
        }
    }

    #[test]
    fn dhcp_ipv6_rs_ns_and_arp_traffic_never_match_magic() {
        // Typical automatic OS/head-unit traffic shapes. These are illustrative
        // payloads: whatever their exact bytes, only the exact magic matches.
        let samples: &[&[u8]] = &[
            // DHCP: BOOTP request header (op=1, htype=1, hlen=6, xid...)
            &[1, 1, 6, 0, 0x12, 0x34, 0x56, 0x78, 0, 0, 0x80, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            // IPv6 Router Solicitation (ICMPv6 type 133, code 0)
            &[0x86, 0x00, 0x12, 0x34, 0x00, 0x00, 0x00, 0x01],
            // IPv6 Neighbor Solicitation (ICMPv6 type 135, code 0)
            &[0x87, 0x00, 0x56, 0x78, 0x00, 0x00, 0x00, 0x01],
            // ARP Ethernet/IPv4 request
            &[0x00, 0x01, 0x08, 0x00, 0x06, 0x04, 0x00, 0x01],
            // DHCPv6 Solicit (msg type 1 + xid)
            &[0x01, 0xab, 0xcd, 0xef, 0x00, 0x01, 0x00, 0x0e],
        ];
        for payload in samples {
            assert!(!is_diagnostic_magic(payload), "traffic={payload:?}");
        }
    }
}
