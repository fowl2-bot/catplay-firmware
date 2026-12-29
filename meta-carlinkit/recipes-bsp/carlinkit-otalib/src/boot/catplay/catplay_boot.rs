use crate::{SystemUtil, boot::catplay::CatplayConfig, dmesg};
use heapless::Vec;

const PRIVATE_SNAPSHOT_DIR: &str = "/run/catplay";

pub struct CatPlay(());

/// Prepare the fixed private snapshot directory before the CatPlay runtime
/// starts. The runtime re-validates ownership/mode and fails closed on any
/// mismatch; failure here only disables telemetry export, never CarPlay.
fn prepare_private_snapshot_dir() -> Result<(), &'static str> {
    let path = c"/run/catplay";
    let created = unsafe { libc::mkdir(path.as_ptr(), 0o700) };
    if created != 0 {
        let errno = unsafe { *libc::__errno_location() };
        if errno != libc::EEXIST {
            return Err("failed to create /run/catplay");
        }
    }
    let fd = unsafe {
        libc::open(
            path.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        )
    };
    if fd < 0 {
        return Err("/run/catplay is not a real directory");
    }
    let chmod_ret = unsafe { libc::fchmod(fd, 0o700) };
    let chown_ret = unsafe { libc::fchown(fd, 0, 0) };
    unsafe { libc::close(fd) };
    if chmod_ret != 0 {
        return Err("failed to set /run/catplay mode 0700");
    }
    if chown_ret != 0 {
        return Err("failed to set /run/catplay owner 0:0");
    }
    Ok(())
}

impl CatPlay {
    pub fn start(
        params: &CatplayConfig<'_>,
        rust_log_level: Option<&str>,
        tracing: bool,
    ) -> Result<(), &'static str> {
        SystemUtil::mkdir_if_missing("/etc/catplay")
            .map_err(|_| "failed to create catplay config directory")?;
        SystemUtil::unlink_if_exists("/etc/catplay/catplay.conf")
            .map_err(|_| "failed to remove previous catplay config")?;

        let cfg = params
            .format()
            .map_err(|_| "failed to format catplay config")?;

        SystemUtil::write_file("/etc/catplay/catplay.conf", cfg.as_str())
            .map_err(|_| "failed to write catplay config")?;

        let snapshot_export = match prepare_private_snapshot_dir() {
            Ok(()) => true,
            Err(err) => {
                dmesg!(
                    "[boot] WARN: private CatPlay snapshot directory {PRIVATE_SNAPSHOT_DIR} unavailable: {err}; continuing without telemetry export"
                );
                false
            }
        };

        dmesg!("[dmesg] CatPlay forking now");
        let mut env = Vec::<(&str, &str), 4>::new();
        if let Some(level) = rust_log_level {
            env.push(("RUST_LOG", level))
                .map_err(|_| "too many catplay environment variables")?;
        }
        if tracing {
            env.push(("CATPLAY_TRACING", "1"))
                .map_err(|_| "too many catplay environment variables")?;
        }
        if snapshot_export {
            env.push(("CATPLAY_PRIVATE_SNAPSHOT_EXPORT", "1"))
                .map_err(|_| "too many catplay environment variables")?;
        }
        SystemUtil::run_shell_with_env("/etc/init.d/catplay start", env.as_slice())
            .map_err(|_| "failed to start catplay service")
    }
}
