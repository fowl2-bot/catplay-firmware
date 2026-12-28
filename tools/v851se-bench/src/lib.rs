//! Host-side RAM-only runner for the #991 V851SE app-smoke test (rev2).
//!
//! Enforces compile-time-pinned hashes, device protocol line limits, closed
//! RAM-only `xfel` subcommands, a typestate machine preventing stage execution
//! before boot verification and hash pinning, and mandatory host NCM cleanup +
//! Stage-N1 RTC S3 recovery on every exit path after leaving Stage-N1.

pub mod pins;
pub mod protocol;
pub mod runner;
pub mod signals;
pub mod transport;
pub mod userspace;
