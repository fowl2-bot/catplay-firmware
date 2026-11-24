#![no_std]
use core::mem::{align_of, offset_of, size_of};
#[unsafe(no_mangle)]
#[unsafe(link_section = ".abi217")]
pub static ABI_LAYOUT: [u32; 21] = [
    size_of::<libc::stat>() as u32,
    align_of::<libc::stat>() as u32,
    offset_of!(libc::stat, st_dev) as u32,
    offset_of!(libc::stat, st_ino) as u32,
    offset_of!(libc::stat, st_mode) as u32,
    offset_of!(libc::stat, st_nlink) as u32,
    offset_of!(libc::stat, st_uid) as u32,
    offset_of!(libc::stat, st_gid) as u32,
    offset_of!(libc::stat, st_size) as u32,
    offset_of!(libc::stat, st_mtime) as u32,
    offset_of!(libc::stat, st_mtime_nsec) as u32,
    size_of::<libc::time_t>() as u32,
    size_of::<libc::timespec>() as u32,
    align_of::<libc::timespec>() as u32,
    offset_of!(libc::timespec, tv_sec) as u32,
    offset_of!(libc::timespec, tv_nsec) as u32,
    size_of::<libc::timeval>() as u32,
    offset_of!(libc::timeval, tv_usec) as u32,
    size_of::<libc::pollfd>() as u32,
    size_of::<libc::sockaddr_in>() as u32,
    size_of::<libc::off_t>() as u32,
];
#[unsafe(no_mangle)]
pub unsafe extern "C" fn probe(
    fd: libc::c_int,
    s: *mut libc::stat,
    t: *mut libc::timespec,
) -> libc::c_int {
    unsafe { libc::fstat(fd, s) + libc::clock_gettime(libc::CLOCK_MONOTONIC, t) }
}
