//! Measured per-station Wi-Fi disconnects for wifi-v1 `disconnects` (#1111).
//!
//! Source: cfg80211 `NL80211_CMD_DEL_STATION` events on the nl80211 "mlme"
//! multicast group. The pinned AIC8800 fdrv calls `cfg80211_del_sta()` for
//! every AP station it removes (including `stop_ap`), so each event is one
//! observed station disconnect on the AP interface.
//!
//! The value is the number of events for the AP interface since this process
//! subscribed. It is null before a subscription exists, and null for the rest
//! of the process once any event may have been missed: the kernel reports a
//! receive-queue overflow as `ENOBUFS`, and truncated or malformed datagrams,
//! interface re-creation (ifindex change) or a value above the schema bound
//! also poison the count. A count is never restarted, guessed or inferred.
//! Station addresses are never stored, logged or exported.
//!
//! `tx_retries` is a bounded, request-time `NL80211_CMD_GET_STATION` dump of
//! the AP interface, read only when hostapd reports exactly one associated
//! station. It is the kernel's `NL80211_STA_INFO_TX_RETRIES` for that station
//! and null when the attribute is absent (unsupported), the dump has zero or
//! several stations (ambiguous), or the reply is incomplete, late, out of
//! sequence or from a re-created interface (stale). No proxy is substituted:
//! hostapd 2.11 `STA` output has no retry field, and the pinned AIC8800 SDIO
//! fdrv (radxa-pkg/aic8800 6e076049) `rwnx_fill_station_info()` fills
//! `TX_FAILED` but not `TX_RETRIES`, and `rwnx_tx.c` requests firmware TX
//! confirmations only for action/(re)assoc-response management frames and
//! EAPOL/WAI, so data-frame retries are not observable on that driver. On the
//! pinned driver the value therefore stays null; a driver that fills the
//! attribute produces it without firmware changes.

extern crate alloc;

use alloc::vec::Vec;
use core::ffi::CStr;

pub(super) const MAX_DISCONNECTS: u64 = 1_000_000_000;
const NETLINK_RCVBUF: libc::c_int = 64 * 1024;
const MAX_DATAGRAM: usize = 8192;
const MAX_DRAIN: usize = 64;
const FAMILY_TIMEOUT_MS: libc::c_int = 200;

const GENL_ID_CTRL: u16 = 0x10;
const CTRL_CMD_GETFAMILY: u8 = 3;
const CTRL_ATTR_FAMILY_ID: u16 = 1;
const CTRL_ATTR_FAMILY_NAME: u16 = 2;
const CTRL_ATTR_MCAST_GROUPS: u16 = 7;
const CTRL_ATTR_MCAST_GRP_NAME: u16 = 1;
const CTRL_ATTR_MCAST_GRP_ID: u16 = 2;
const NL80211_CMD_GET_STATION: u8 = 17;
/// Station dump entries are sent as NEW_STATION messages.
const NL80211_CMD_NEW_STATION_REPLY: u8 = 19;
const NL80211_CMD_DEL_STATION: u8 = 20;
const NL80211_ATTR_IFINDEX: u16 = 3;
const NL80211_ATTR_STA_INFO: u16 = 21;
const NL80211_STA_INFO_TX_RETRIES: u16 = 11;
const MAX_TX_RETRIES: u64 = 1_000_000_000;
const STATION_DUMP_POLL_MS: libc::c_int = 50;
const STATION_DUMP_MAX_DATAGRAMS: usize = 8;
const NLM_F_DUMP: u16 = 0x300;
const NLMSG_ERROR: u16 = 2;
const NLMSG_DONE: u16 = 3;
const NLMSG_OVERRUN: u16 = 4;
const NLM_F_REQUEST: u16 = 1;
const NLA_TYPE_MASK: u16 = 0x3fff;
const NLMSG_HDRLEN: usize = 16;
const GENL_HDRLEN: usize = 4;
const NLA_HDRLEN: usize = 4;

const fn align4(n: usize) -> usize { (n + 3) & !3 }

/// Exact event counter for one subscription epoch.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct DisconnectCounter {
    count: u64,
    lost: bool,
}

impl DisconnectCounter {
    pub(super) const fn new() -> Self { Self { count: 0, lost: false } }

    pub(super) fn record(&mut self, events: u64) {
        match self.count.checked_add(events) {
            Some(n) if n <= MAX_DISCONNECTS => self.count = n,
            _ => self.lost = true,
        }
    }

    pub(super) fn poison(&mut self) { self.lost = true; }

    pub(super) fn value(&self) -> Option<u64> { (!self.lost).then_some(self.count) }
}

/// One netlink message: (type, sequence, payload after the netlink header).
fn nl_messages_seq(buf: &[u8]) -> Result<Vec<(u16, u32, &[u8])>, ()> {
    let mut out = Vec::new();
    let mut off = 0;
    while off < buf.len() {
        if buf.len() - off < NLMSG_HDRLEN { return Err(()); }
        let len = u32::from_ne_bytes(buf[off..off + 4].try_into().map_err(|_| ())?) as usize;
        let ty = u16::from_ne_bytes([buf[off + 4], buf[off + 5]]);
        let seq = u32::from_ne_bytes(buf[off + 8..off + 12].try_into().map_err(|_| ())?);
        if len < NLMSG_HDRLEN || len > buf.len() - off { return Err(()); }
        out.push((ty, seq, &buf[off + NLMSG_HDRLEN..off + len]));
        off += align4(len).min(buf.len() - off);
    }
    Ok(out)
}

fn nl_messages(buf: &[u8]) -> Result<Vec<(u16, &[u8])>, ()> {
    Ok(nl_messages_seq(buf)?.into_iter().map(|(t, _, p)| (t, p)).collect())
}

/// Bounded attribute walk: (type without flags, payload).
fn nl_attrs(mut buf: &[u8]) -> Result<Vec<(u16, &[u8])>, ()> {
    let mut out = Vec::new();
    while !buf.is_empty() {
        if buf.len() < NLA_HDRLEN { return Err(()); }
        let len = u16::from_ne_bytes([buf[0], buf[1]]) as usize;
        let ty = u16::from_ne_bytes([buf[2], buf[3]]) & NLA_TYPE_MASK;
        if len < NLA_HDRLEN || len > buf.len() { return Err(()); }
        out.push((ty, &buf[NLA_HDRLEN..len]));
        buf = &buf[align4(len).min(buf.len())..];
    }
    Ok(out)
}

fn attr_u32(payload: &[u8]) -> Option<u32> {
    Some(u32::from_ne_bytes(payload.get(..4)?.try_into().ok()?)).filter(|_| payload.len() == 4)
}

/// Resolve the nl80211 family id and a named multicast group from a
/// CTRL_CMD_GETFAMILY reply. Any error message or malformed data fails.
pub(super) fn parse_family_reply(buf: &[u8], group: &str) -> Option<(u16, u32)> {
    for (ty, payload) in nl_messages(buf).ok()? {
        if ty == NLMSG_ERROR || ty == NLMSG_OVERRUN { return None; }
        if ty != GENL_ID_CTRL || payload.len() < GENL_HDRLEN { continue; }
        let mut family = None;
        let mut group_id = None;
        for (aty, value) in nl_attrs(&payload[GENL_HDRLEN..]).ok()? {
            match aty {
                CTRL_ATTR_FAMILY_ID if value.len() == 2 => {
                    family = Some(u16::from_ne_bytes([value[0], value[1]]));
                }
                CTRL_ATTR_MCAST_GROUPS => {
                    for (_, entry) in nl_attrs(value).ok()? {
                        let mut name = None;
                        let mut id = None;
                        for (gty, gval) in nl_attrs(entry).ok()? {
                            match gty {
                                CTRL_ATTR_MCAST_GRP_NAME => name = CStr::from_bytes_until_nul(gval).ok(),
                                CTRL_ATTR_MCAST_GRP_ID => id = attr_u32(gval),
                                _ => {}
                            }
                        }
                        if name.is_some_and(|n| n.to_bytes() == group.as_bytes()) {
                            group_id = id;
                        }
                    }
                }
                _ => {}
            }
        }
        return family.zip(group_id).filter(|(f, g)| *f != 0 && *g != 0);
    }
    None
}

/// Count DEL_STATION events for `ifindex` in one kernel datagram. Other
/// nl80211 commands and other interfaces are ignored; malformed data or an
/// overrun marker is an error so the caller poisons the epoch.
pub(super) fn count_del_station(buf: &[u8], family: u16, ifindex: u32) -> Result<u64, ()> {
    let mut events = 0u64;
    for (ty, payload) in nl_messages(buf)? {
        match ty {
            NLMSG_OVERRUN | NLMSG_ERROR => return Err(()),
            NLMSG_DONE => continue,
            t if t == family => {}
            _ => continue,
        }
        if payload.len() < GENL_HDRLEN { return Err(()); }
        if payload[0] != NL80211_CMD_DEL_STATION { continue; }
        let attrs = nl_attrs(&payload[GENL_HDRLEN..])?;
        let ifx = attrs.iter().find(|(t, _)| *t == NL80211_ATTR_IFINDEX).and_then(|(_, v)| attr_u32(v));
        match ifx {
            Some(i) if i == ifindex => events += 1,
            Some(_) => {}
            None => return Err(()),
        }
    }
    Ok(events)
}

fn read_ifindex(path: &CStr) -> Option<u32> {
    let raw = super::deep::read_bounded_regular(path, 32).ok()?;
    let value = core::str::from_utf8(&raw).ok()?.trim().parse::<u32>().ok()?;
    (value != 0).then_some(value)
}

struct NlSocket(libc::c_int);

impl Drop for NlSocket {
    fn drop(&mut self) { unsafe { libc::close(self.0) }; }
}

fn errno() -> libc::c_int { unsafe { *libc::__errno_location() } }

/// Receive one datagram, accepting only kernel-originated (nl_pid 0) data.
enum Recv { Empty, Data(usize), Foreign, Lost }

fn recv_kernel(fd: libc::c_int, buf: &mut [u8], flags: libc::c_int) -> Recv {
    let mut from: libc::sockaddr_nl = unsafe { core::mem::zeroed() };
    let mut from_len = core::mem::size_of::<libc::sockaddr_nl>() as libc::socklen_t;
    let n = unsafe {
        libc::recvfrom(fd, buf.as_mut_ptr().cast(), buf.len(), flags | libc::MSG_TRUNC,
            &mut from as *mut _ as *mut libc::sockaddr, &mut from_len)
    };
    if n < 0 {
        let e = errno();
        return if e == libc::EAGAIN || e == libc::EWOULDBLOCK || e == libc::EINTR { Recv::Empty } else { Recv::Lost };
    }
    if n as usize > buf.len() { return Recv::Lost; }
    if from.nl_pid != 0 { return Recv::Foreign; }
    Recv::Data(n as usize)
}

struct Subscription {
    socket: NlSocket,
    family: u16,
    ifindex: u32,
    counter: DisconnectCounter,
}

/// Open a non-blocking generic netlink socket and resolve the nl80211 family
/// id and "mlme" multicast group. Any failure or timeout is an error.
fn open_nl80211() -> Result<(NlSocket, u16, u32), ()> {
    let fd = unsafe {
        libc::socket(libc::AF_NETLINK, libc::SOCK_RAW | libc::SOCK_CLOEXEC | libc::SOCK_NONBLOCK, libc::NETLINK_GENERIC)
    };
    if fd < 0 { return Err(()); }
    let socket = NlSocket(fd);
    let mut addr: libc::sockaddr_nl = unsafe { core::mem::zeroed() };
    addr.nl_family = libc::AF_NETLINK as libc::sa_family_t;
    if unsafe { libc::bind(fd, &addr as *const _ as *const libc::sockaddr,
        core::mem::size_of::<libc::sockaddr_nl>() as libc::socklen_t) } != 0 {
        return Err(());
    }
    let rcvbuf = NETLINK_RCVBUF;
    unsafe {
        libc::setsockopt(fd, libc::SOL_SOCKET, libc::SO_RCVBUF, &rcvbuf as *const _ as *const libc::c_void,
            core::mem::size_of::<libc::c_int>() as libc::socklen_t);
    }
    let name = b"nl80211\0";
    let mut attrs = Vec::new();
    push_attr(&mut attrs, CTRL_ATTR_FAMILY_NAME, name);
    send_request(fd, GENL_ID_CTRL, NLM_F_REQUEST, 1, CTRL_CMD_GETFAMILY, 1, &attrs)?;
    let mut pollfd = libc::pollfd { fd, events: libc::POLLIN, revents: 0 };
    if unsafe { libc::poll(&mut pollfd, 1, FAMILY_TIMEOUT_MS) } <= 0 { return Err(()); }
    let mut buf = alloc::vec![0u8; MAX_DATAGRAM];
    let Recv::Data(n) = recv_kernel(fd, &mut buf, 0) else { return Err(()) };
    let (family, group) = parse_family_reply(&buf[..n], "mlme").ok_or(())?;
    Ok((socket, family, group))
}

fn push_attr(out: &mut Vec<u8>, ty: u16, payload: &[u8]) {
    out.extend_from_slice(&((NLA_HDRLEN + payload.len()) as u16).to_ne_bytes());
    out.extend_from_slice(&ty.to_ne_bytes());
    out.extend_from_slice(payload);
    while out.len() % 4 != 0 { out.push(0); }
}

fn send_request(fd: libc::c_int, ty: u16, flags: u16, seq: u32, cmd: u8, version: u8, attrs: &[u8]) -> Result<(), ()> {
    let total = NLMSG_HDRLEN + GENL_HDRLEN + attrs.len();
    let mut req = Vec::with_capacity(total);
    req.extend_from_slice(&(total as u32).to_ne_bytes());
    req.extend_from_slice(&ty.to_ne_bytes());
    req.extend_from_slice(&flags.to_ne_bytes());
    req.extend_from_slice(&seq.to_ne_bytes());
    req.extend_from_slice(&0u32.to_ne_bytes());
    req.extend_from_slice(&[cmd, version, 0, 0]);
    req.extend_from_slice(attrs);
    let mut kernel: libc::sockaddr_nl = unsafe { core::mem::zeroed() };
    kernel.nl_family = libc::AF_NETLINK as libc::sa_family_t;
    let sent = unsafe {
        libc::sendto(fd, req.as_ptr().cast(), req.len(), 0, &kernel as *const _ as *const libc::sockaddr,
            core::mem::size_of::<libc::sockaddr_nl>() as libc::socklen_t)
    };
    if sent == req.len() as libc::ssize_t { Ok(()) } else { Err(()) }
}

/// Accumulates one GET_STATION dump reply for a single request sequence.
/// Station addresses are skipped, never copied.
#[derive(Debug)]
pub(super) struct StationDump {
    family: u16,
    ifindex: u32,
    seq: u32,
    stations: u32,
    retries: Option<u32>,
    missing: bool,
    done: bool,
    failed: bool,
}

impl StationDump {
    pub(super) fn new(family: u16, ifindex: u32, seq: u32) -> Self {
        Self { family, ifindex, seq, stations: 0, retries: None, missing: false, done: false, failed: false }
    }

    pub(super) fn complete(&self) -> bool { self.done || self.failed }

    /// Feed one kernel datagram. Messages for other sequences are stale
    /// replies and fail the read rather than being mixed in.
    pub(super) fn feed(&mut self, buf: &[u8]) {
        if self.complete() { return; }
        let Ok(messages) = nl_messages_seq(buf) else { self.failed = true; return };
        for (ty, seq, payload) in messages {
            if seq != self.seq { self.failed = true; return; }
            match ty {
                NLMSG_DONE => { self.done = true; return; }
                NLMSG_ERROR | NLMSG_OVERRUN => { self.failed = true; return; }
                t if t == self.family => {}
                _ => { self.failed = true; return; }
            }
            if payload.len() < GENL_HDRLEN || payload[0] != NL80211_CMD_NEW_STATION_REPLY {
                self.failed = true;
                return;
            }
            let Ok(attrs) = nl_attrs(&payload[GENL_HDRLEN..]) else { self.failed = true; return };
            let ifx = attrs.iter().find(|(t, _)| *t == NL80211_ATTR_IFINDEX).and_then(|(_, v)| attr_u32(v));
            if ifx != Some(self.ifindex) { self.failed = true; return; }
            self.stations = self.stations.saturating_add(1);
            let info = attrs.iter().find(|(t, _)| *t == NL80211_ATTR_STA_INFO).map(|(_, v)| *v);
            let retries = match info.map(nl_attrs) {
                Some(Ok(nested)) => nested.iter()
                    .find(|(t, _)| *t == NL80211_STA_INFO_TX_RETRIES)
                    .and_then(|(_, v)| attr_u32(v)),
                Some(Err(())) => { self.failed = true; return; }
                None => None,
            };
            match retries {
                Some(r) => self.retries = Some(r),
                None => self.missing = true,
            }
        }
    }

    /// Exact value only for a complete dump of exactly one station that
    /// carries the attribute; otherwise unknown.
    pub(super) fn result(&self) -> Option<u64> {
        if !self.done || self.failed || self.stations != 1 || self.missing { return None; }
        self.retries.map(u64::from).filter(|r| *r <= MAX_TX_RETRIES)
    }
}

/// Bounded request-time read of `NL80211_STA_INFO_TX_RETRIES` for the single
/// station on the AP interface. Generic netlink answers synchronously, so the
/// polls normally return at once; the worst case is the 200 ms family lookup
/// plus 8 x 50 ms. Failure is null, never a route error.
pub(crate) fn station_tx_retries(ifindex_path: &CStr) -> Option<u64> {
    let ifindex = read_ifindex(ifindex_path)?;
    let (socket, family, _) = open_nl80211().ok()?;
    let mut attrs = Vec::new();
    push_attr(&mut attrs, NL80211_ATTR_IFINDEX, &ifindex.to_ne_bytes());
    let seq = 2;
    send_request(socket.0, family, NLM_F_REQUEST | NLM_F_DUMP, seq, NL80211_CMD_GET_STATION, 0, &attrs).ok()?;
    let mut dump = StationDump::new(family, ifindex, seq);
    let mut buf = alloc::vec![0u8; MAX_DATAGRAM];
    for _ in 0..STATION_DUMP_MAX_DATAGRAMS {
        let mut pollfd = libc::pollfd { fd: socket.0, events: libc::POLLIN, revents: 0 };
        if unsafe { libc::poll(&mut pollfd, 1, STATION_DUMP_POLL_MS) } <= 0 { return None; }
        match recv_kernel(socket.0, &mut buf, libc::MSG_DONTWAIT) {
            Recv::Data(n) => dump.feed(&buf[..n]),
            Recv::Foreign | Recv::Empty => continue,
            Recv::Lost => return None,
        }
        if dump.complete() { break; }
    }
    // The interface must not have been re-created while the dump ran.
    if read_ifindex(ifindex_path) != Some(ifindex) { return None; }
    dump.result()
}

/// Read retries only when hostapd reports exactly one associated station.
pub(super) fn single_station_tx_retries(
    client_count: Option<u16>,
    read: impl FnOnce() -> Option<u64>,
) -> Option<u64> {
    if client_count == Some(1) { read() } else { None }
}

impl Subscription {
    fn open(ifindex_path: &CStr) -> Result<Self, ()> {
        let ifindex = read_ifindex(ifindex_path).ok_or(())?;
        let (socket, family, group) = open_nl80211()?;
        let fd = socket.0;
        if unsafe {
            libc::setsockopt(fd, libc::SOL_NETLINK, libc::NETLINK_ADD_MEMBERSHIP,
                &group as *const _ as *const libc::c_void, core::mem::size_of::<u32>() as libc::socklen_t)
        } != 0 {
            return Err(());
        }
        // The interface must be the same one before and after joining; a
        // re-created wlan0 between the two reads would be a different epoch.
        if read_ifindex(ifindex_path) != Some(ifindex) { return Err(()); }
        Ok(Self { socket, family, ifindex, counter: DisconnectCounter::new() })
    }

    fn drain(&mut self, buf: &mut [u8]) {
        for _ in 0..MAX_DRAIN {
            match recv_kernel(self.socket.0, buf, libc::MSG_DONTWAIT) {
                Recv::Empty => return,
                Recv::Foreign => continue,
                Recv::Lost => { self.counter.poison(); return; }
                Recv::Data(n) => match count_del_station(&buf[..n], self.family, self.ifindex) {
                    Ok(events) => self.counter.record(events),
                    Err(()) => { self.counter.poison(); return; }
                },
            }
        }
    }
}

enum State {
    Pending,
    Active(Subscription),
    Lost,
}

/// Long-lived producer owned by the production web server process.
pub(crate) struct WifiDisconnectProducer {
    ifindex_path: &'static CStr,
    state: State,
    buf: Vec<u8>,
}

impl WifiDisconnectProducer {
    pub(crate) fn new(ifindex_path: &'static CStr) -> Self {
        Self { ifindex_path, state: State::Pending, buf: Vec::new() }
    }

    /// Subscribe if not yet subscribed, then drain queued events.
    pub(crate) fn service(&mut self) {
        if matches!(self.state, State::Pending) {
            if let Ok(sub) = Subscription::open(self.ifindex_path) {
                self.state = State::Active(sub);
            }
        }
        if let State::Active(sub) = &mut self.state {
            if self.buf.len() != MAX_DATAGRAM { self.buf = alloc::vec![0u8; MAX_DATAGRAM]; }
            sub.drain(&mut self.buf);
            if sub.counter.value().is_none() || read_ifindex(self.ifindex_path) != Some(sub.ifindex) {
                self.state = State::Lost;
                self.buf = Vec::new();
            }
        }
    }

    /// File descriptor to poll for new events, if subscribed.
    pub(crate) fn poll_fd(&self) -> Option<libc::c_int> {
        match &self.state { State::Active(sub) => Some(sub.socket.0), _ => None }
    }

    /// Still waiting for nl80211/wlan0 to appear.
    pub(crate) fn pending(&self) -> bool { matches!(self.state, State::Pending) }

    /// Drain, then report the exact count, or null if never subscribed or lost.
    pub(crate) fn disconnects(&mut self) -> Option<u64> {
        self.service();
        match &self.state { State::Active(sub) => sub.counter.value(), _ => None }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn nla(ty: u16, payload: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend_from_slice(&((NLA_HDRLEN + payload.len()) as u16).to_ne_bytes());
        out.extend_from_slice(&ty.to_ne_bytes());
        out.extend_from_slice(payload);
        while out.len() % 4 != 0 { out.push(0); }
        out
    }

    fn nlmsg(ty: u16, cmd: u8, attrs: &[u8]) -> Vec<u8> {
        let len = NLMSG_HDRLEN + GENL_HDRLEN + attrs.len();
        let mut out = Vec::new();
        out.extend_from_slice(&(len as u32).to_ne_bytes());
        out.extend_from_slice(&ty.to_ne_bytes());
        out.extend_from_slice(&0u16.to_ne_bytes());
        out.extend_from_slice(&0u32.to_ne_bytes());
        out.extend_from_slice(&0u32.to_ne_bytes());
        out.extend_from_slice(&[cmd, 1, 0, 0]);
        out.extend_from_slice(attrs);
        out
    }

    fn del_station(family: u16, ifindex: u32) -> Vec<u8> {
        let mut attrs = nla(NL80211_ATTR_IFINDEX, &ifindex.to_ne_bytes());
        attrs.extend(nla(6, &[0x02, 0x11, 0x22, 0x33, 0x44, 0x55]));
        nlmsg(family, NL80211_CMD_DEL_STATION, &attrs)
    }

    fn family_reply(family: u16, groups: &[(&str, u32)]) -> Vec<u8> {
        let mut attrs = nla(CTRL_ATTR_FAMILY_NAME, b"nl80211\0");
        attrs.extend(nla(CTRL_ATTR_FAMILY_ID, &family.to_ne_bytes()));
        let mut list = Vec::new();
        for (i, (name, id)) in groups.iter().enumerate() {
            let mut entry = nla(CTRL_ATTR_MCAST_GRP_ID, &id.to_ne_bytes());
            let mut n = Vec::from(name.as_bytes());
            n.push(0);
            entry.extend(nla(CTRL_ATTR_MCAST_GRP_NAME, &n));
            list.extend(nla(i as u16 + 1, &entry));
        }
        attrs.extend(nla(CTRL_ATTR_MCAST_GROUPS | 0x8000, &list));
        nlmsg(GENL_ID_CTRL, 1, &attrs)
    }


    fn nlmsg_seq(ty: u16, seq: u32, cmd: u8, attrs: &[u8]) -> Vec<u8> {
        let mut out = nlmsg(ty, cmd, attrs);
        out[8..12].copy_from_slice(&seq.to_ne_bytes());
        out
    }

    fn station_entry(family: u16, seq: u32, ifindex: u32, retries: Option<u32>) -> Vec<u8> {
        let mut attrs = nla(NL80211_ATTR_IFINDEX, &ifindex.to_ne_bytes());
        attrs.extend(nla(6, &[0x02, 0x11, 0x22, 0x33, 0x44, 0x55]));
        let mut info = nla(1, &1500u32.to_ne_bytes()); // INACTIVE_TIME
        info.extend(nla(12, &4u32.to_ne_bytes())); // TX_FAILED is not a retry count
        if let Some(r) = retries { info.extend(nla(NL80211_STA_INFO_TX_RETRIES, &r.to_ne_bytes())); }
        attrs.extend(nla(NL80211_ATTR_STA_INFO | 0x8000, &info));
        nlmsg_seq(family, seq, NL80211_CMD_NEW_STATION_REPLY, &attrs)
    }

    fn done(seq: u32) -> Vec<u8> { nlmsg_seq(NLMSG_DONE, seq, 0, &[]) }

    fn dump(datagrams: &[Vec<u8>]) -> Option<u64> {
        let mut d = StationDump::new(0x1c, 7, 2);
        for g in datagrams { d.feed(g); }
        d.result()
    }

    #[test]
    fn station_dump_reports_kernel_tx_retries_for_exactly_one_station() {
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, Some(37)), done(2)]), Some(37));
        let mut one = station_entry(0x1c, 2, 7, Some(0));
        one.extend(done(2));
        assert_eq!(dump(&[one]), Some(0), "a measured zero is a value");
    }

    #[test]
    fn station_dump_without_tx_retries_is_unsupported_not_zero_or_tx_failed() {
        // The pinned AIC8800 fdrv fills TX_FAILED but not TX_RETRIES.
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, None), done(2)]), None);
        let mut no_info = nla(NL80211_ATTR_IFINDEX, &7u32.to_ne_bytes());
        no_info.extend(nla(6, &[0; 6]));
        assert_eq!(dump(&[nlmsg_seq(0x1c, 2, NL80211_CMD_NEW_STATION_REPLY, &no_info), done(2)]), None);
        // The family rejecting the request (e.g. -EOPNOTSUPP) is unknown.
        assert_eq!(dump(&[nlmsg_seq(NLMSG_ERROR, 2, 0, &(-95i32).to_ne_bytes())]), None);
    }

    #[test]
    fn station_dump_with_zero_or_several_stations_is_ambiguous() {
        assert_eq!(dump(&[done(2)]), None);
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, Some(3)), station_entry(0x1c, 2, 7, Some(4)), done(2)]), None);
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, Some(3)), station_entry(0x1c, 2, 7, None), done(2)]), None);
        assert_eq!(single_station_tx_retries(Some(2), || Some(5)), None);
        assert_eq!(single_station_tx_retries(Some(0), || Some(5)), None);
        assert_eq!(single_station_tx_retries(None, || Some(5)), None);
        assert_eq!(single_station_tx_retries(Some(1), || Some(5)), Some(5));
        assert_eq!(single_station_tx_retries(Some(1), || None), None);
    }

    #[test]
    fn stale_incomplete_or_foreign_station_dumps_are_unknown() {
        // No NLMSG_DONE within the bound: incomplete.
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, Some(3))]), None);
        // A reply from an earlier request sequence is stale.
        assert_eq!(dump(&[station_entry(0x1c, 1, 7, Some(3)), done(2)]), None);
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, Some(3)), done(1)]), None);
        // Another interface or family, or a truncated datagram.
        assert_eq!(dump(&[station_entry(0x1c, 2, 9, Some(3)), done(2)]), None);
        assert_eq!(dump(&[station_entry(0x1d, 2, 7, Some(3)), done(2)]), None);
        let e = station_entry(0x1c, 2, 7, Some(3));
        assert_eq!(dump(&[e[..e.len() - 2].to_vec(), done(2)]), None);
        // Data after DONE is ignored, not merged.
        assert_eq!(dump(&[station_entry(0x1c, 2, 7, Some(3)), done(2), station_entry(0x1c, 2, 7, Some(9))]), Some(3));
        // Without an interface no request is sent.
        assert_eq!(station_tx_retries(c"/nonexistent/catplay-wlan0/ifindex"), None);
    }

    #[test]
    fn family_reply_resolves_only_the_named_group() {
        let reply = family_reply(0x1c, &[("config", 5), ("scan", 6), ("mlme", 8)]);
        assert_eq!(parse_family_reply(&reply, "mlme"), Some((0x1c, 8)));
        assert_eq!(parse_family_reply(&family_reply(0x1c, &[("scan", 6)]), "mlme"), None);
        assert_eq!(parse_family_reply(&family_reply(0, &[("mlme", 8)]), "mlme"), None);
        // An NLMSG_ERROR reply (family absent) or truncated data fails closed.
        assert_eq!(parse_family_reply(&nlmsg(NLMSG_ERROR, 0, &[0xfe, 0xff, 0xff, 0xff]), "mlme"), None);
        assert_eq!(parse_family_reply(&reply[..reply.len() - 3], "mlme"), None);
        assert_eq!(parse_family_reply(&[], "mlme"), None);
    }

    #[test]
    fn counts_only_del_station_for_the_ap_interface() {
        let mut dgram = del_station(0x1c, 7);
        dgram.extend(del_station(0x1c, 7));
        dgram.extend(del_station(0x1c, 9)); // other interface
        dgram.extend(nlmsg(0x1c, 19, &nla(NL80211_ATTR_IFINDEX, &7u32.to_ne_bytes()))); // NEW_STATION
        dgram.extend(nlmsg(0x1d, NL80211_CMD_DEL_STATION, &nla(NL80211_ATTR_IFINDEX, &7u32.to_ne_bytes())));
        assert_eq!(count_del_station(&dgram, 0x1c, 7), Ok(2));
        assert_eq!(count_del_station(&nlmsg(0x1c, 19, &[]), 0x1c, 7), Ok(0));
    }

    #[test]
    fn malformed_or_overrun_datagrams_are_errors_not_zero() {
        let good = del_station(0x1c, 7);
        assert_eq!(count_del_station(&good[..good.len() - 2], 0x1c, 7), Err(()));
        assert_eq!(count_del_station(&nlmsg(0x1c, NL80211_CMD_DEL_STATION, &[]), 0x1c, 7), Err(()));
        assert_eq!(count_del_station(&nlmsg(NLMSG_OVERRUN, 0, &[]), 0x1c, 7), Err(()));
        let mut bad_len = good.clone();
        bad_len[0..4].copy_from_slice(&9999u32.to_ne_bytes());
        assert_eq!(count_del_station(&bad_len, 0x1c, 7), Err(()));
    }

    #[test]
    fn counter_is_exact_until_loss_or_bound_then_null() {
        let mut c = DisconnectCounter::new();
        assert_eq!(c.value(), Some(0));
        c.record(2);
        c.record(0);
        assert_eq!(c.value(), Some(2));
        c.poison();
        assert_eq!(c.value(), None);
        c.record(1);
        assert_eq!(c.value(), None, "loss is never recovered by later events");

        let mut c = DisconnectCounter::new();
        c.record(MAX_DISCONNECTS);
        assert_eq!(c.value(), Some(MAX_DISCONNECTS));
        c.record(1);
        assert_eq!(c.value(), None, "above the schema bound is not exact");
        let mut c = DisconnectCounter::new();
        c.record(u64::MAX);
        assert_eq!(c.value(), None);
    }

    #[test]
    fn producer_without_interface_stays_null_and_unsubscribed() {
        let mut p = WifiDisconnectProducer::new(c"/nonexistent/catplay-wlan0/ifindex");
        assert_eq!(p.disconnects(), None);
        assert!(p.pending());
        assert_eq!(p.poll_fd(), None);
    }

    #[test]
    fn foreign_datagrams_are_not_counted() {
        // A userspace sender (nl_pid != 0) must not be able to inject counts.
        let a = unsafe { libc::socket(libc::AF_NETLINK, libc::SOCK_RAW | libc::SOCK_CLOEXEC, libc::NETLINK_GENERIC) };
        if a < 0 { return; } // netlink unavailable in this sandbox
        let a = NlSocket(a);
        let b = NlSocket(unsafe { libc::socket(libc::AF_NETLINK, libc::SOCK_RAW | libc::SOCK_CLOEXEC, libc::NETLINK_GENERIC) });
        let mut addr: libc::sockaddr_nl = unsafe { core::mem::zeroed() };
        addr.nl_family = libc::AF_NETLINK as libc::sa_family_t;
        let sl = core::mem::size_of::<libc::sockaddr_nl>() as libc::socklen_t;
        assert_eq!(unsafe { libc::bind(a.0, &addr as *const _ as *const libc::sockaddr, sl) }, 0);
        assert_eq!(unsafe { libc::bind(b.0, &addr as *const _ as *const libc::sockaddr, sl) }, 0);
        let mut bound: libc::sockaddr_nl = unsafe { core::mem::zeroed() };
        let mut bl = sl;
        assert_eq!(unsafe { libc::getsockname(a.0, &mut bound as *mut _ as *mut libc::sockaddr, &mut bl) }, 0);
        let msg = del_station(0x1c, 7);
        let sent = unsafe { libc::sendto(b.0, msg.as_ptr().cast(), msg.len(), 0, &bound as *const _ as *const libc::sockaddr, sl) };
        if sent < 0 { return; } // unicast between user sockets not permitted here
        let mut sub = Subscription { socket: a, family: 0x1c, ifindex: 7, counter: DisconnectCounter::new() };
        let mut buf = alloc::vec![0u8; MAX_DATAGRAM];
        let mut pollfd = libc::pollfd { fd: sub.socket.0, events: libc::POLLIN, revents: 0 };
        assert!(unsafe { libc::poll(&mut pollfd, 1, 1000) } > 0);
        sub.drain(&mut buf);
        assert_eq!(sub.counter.value(), Some(0));
    }
}
