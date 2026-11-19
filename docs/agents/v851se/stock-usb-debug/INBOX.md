# Coordinator inbox: stock-usb-debug

Updated: 2026-11-19 AEDT
Owner: coordinator branch `port/v851se-i2c`; read-only to stock-usb-debug worker.

## Shared DawnHA ↔ laptop transfers

Use **croc** for simple one-off files and folders; see `/data/workspace/git-remotes/README.md` section **File transfers**.

- Sender on DawnHA: `/data/workspace/.local/bin/croc send /absolute/path/to/file-or-folder`.
- Sender on laptop WSL: `$HOME/.local/bin/croc send /absolute/path/to/file-or-folder`.
- Receiver: `croc --out /safe/destination <one-time-code>` using the absolute binary path on its own host.
- Git remains via local `dawnha` bare remotes; croc is not push/pull. Tailcat Git-over-SSH + SFTP passed a disposable cross-machine test; persistent service not set up.
- Both have croc v11.6.5 installed, but cross-machine croc itself is not tested while WSL access is down. Verify checksum for transferred artifacts; don't automatically transfer private stock firmware or keys.

This message changes **transport guidance only**. All existing workstream tasks, isolation requirements, device approval gates, and staging ownership remain in force.
