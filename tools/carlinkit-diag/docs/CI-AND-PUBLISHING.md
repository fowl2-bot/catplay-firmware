# Continuous integration and publishing

GitHub Actions runs Python unit tests on Linux and Windows (Python 3.10 and 3.13), checks shell/PowerShell syntax, and rejects accidentally tracked firmware images, secrets and raw USB capture files. Successful runs upload a reproducible `carlinkit-diagnostics.zip` artifact for 30 days.

Run offline locally:

```sh
python -m unittest discover -s tests -v
python scripts/check_tracked_files.py
python scripts/package.py
```

The PowerShell parser step runs on the Windows CI machine but **does not execute USB probes**. Tests use synthetic data; CI cannot validate USBIPD, WSL passthrough, serial console, vendor drivers or actual device hardware.

## Placement in the firmware fork

This toolkit lives under `tools/carlinkit-diag/` in a dedicated branch of
`fowl2-bot/catplay-firmware`. Its GitHub Actions workflow is
`.github/workflows/carlinkit-diagnostics.yml` at repository root.

The workflow runs only for changes to the toolkit or its workflow (and may
be started manually). It does not invoke firmware builds, flashing or
hardware-dependent commands. For locally collected reports, check for serial
numbers or other identifiers before sharing or committing; capture directories
are deliberately ignored.

Fork Actions may need to be enabled on GitHub before workflows can run.

No proprietary firmware images are included in the repository or artifact.
