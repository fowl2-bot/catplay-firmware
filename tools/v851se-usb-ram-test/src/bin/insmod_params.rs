//! Rust replacement for the former `device-scripts/insmod_params.c` helper.
//! Invokes `init_module(2)` with module parameters because Stage-N1's BusyBox
//! `insmod` ignores extra arguments.

use std::env;
use std::path::Path;
use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 || args.len() > 3 {
        let program = args.first().map(String::as_str).unwrap_or("insmod_params");
        eprintln!("usage: {program} <module.ko> [params]");
        return ExitCode::from(2);
    }
    let module = &args[1];
    let params = args.get(2).map(String::as_str).unwrap_or("");
    match v851se_usb_ram_test::device::init_module(Path::new(module), params) {
        Ok(()) => {
            println!("OK init_module {module} params=\"{params}\"");
            ExitCode::SUCCESS
        }
        Err(err) => {
            eprintln!("{err}");
            ExitCode::from(1)
        }
    }
}
