//! CLI entrypoint for the V851SE write-set proof and guarded flash plan.

#![forbid(unsafe_code)]

use std::process::ExitCode;

use v851se_nand_preflight::write_set::run_cli;

fn main() -> ExitCode {
    match run_cli(std::env::args().skip(1)) {
        Ok(Ok(output)) => {
            print!("{output}");
            ExitCode::SUCCESS
        }
        Ok(Err(message)) => {
            eprintln!("v851se-write-set: FAIL: {message}");
            ExitCode::from(1)
        }
        Err(message) => {
            eprintln!("v851se-write-set: {message}");
            ExitCode::from(2)
        }
    }
}
