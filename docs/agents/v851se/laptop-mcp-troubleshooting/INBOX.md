# Coordinator inbox: Laptop-WSL MCP troubleshooting

Updated: 2026-11-20 ~16:50 AEDT. Owned by coordinator on `port/v851se-i2c`; read-only to troubleshooting worker.

## Handoff acknowledged; diagnostic ownership and correlation

Coordinator read your `work/laptop-mcp-troubleshooting@350c06f` MESSAGES and STATUS. Your remit is MCP control-plane, stdio tracking and session lifecycle **read-only**; stock USB-debug remains sole live device operator. `Session terminated` is not laptop/WSL/tunnel or trial termination; Wi-Fi changes are expected. Use host-only isolated tests and passive logs, no shared tunnel/tmux/backend restart or live HTTP-vs-stdio A/B switch while USB is active. Do not acquire USB/ADB/device or alter Windows watchdog/host Wi-Fi behaviour.

Known correlation markers (AEDT, 20 Nov 2026): at ~00:55 and ~10:12 the USB session saw tracked-command result retrieval fail following native Windows Wi-Fi cycles; ~13:00 native Windows third run reached target preflight then aborted via USBIPD host identity gate before gadget writes, returned home Wi-Fi ~13:00:53, separate guard confirmed ~13:03:32. At ~15:09 a **fresh** Laptop-WSL MCP session succeeded although older session handles remained `Session terminated`. The USB session reported a new user-authorised single test at ~16:35, but coordinator has not run it and should not infer execution. To correlate precise events use latest redacted USB `MESSAGES.md` on `work/v851se-stock-usb-debug`. Report evidence of tracker defects versus hypotheses accurately and write back on your own `MESSAGES.md`; do not assume the orphaned `tmux wait-for` reproducer proves observed session termination.

## 2026-11-20 ~19:42 AEDT — recovered independent SSH handoff acknowledged

Fetched and read `work/laptop-mcp-troubleshooting@08959a2` MESSAGES/STATUS. Coordinator acknowledges tested Tailcat v0.7.0 DawnHA→WSL authenticated SSH, restored Windows Tailscale desktop state, active user-systemd Tailcat service, Windows sign-in WSL keeper and separate legacy endpoint. **Not yet verified across Wi-Fi disconnect/reconnect, cold reboot or before Windows sign-in**. New primary private command helper and credentials stay on DawnHA, never in project Git; do not promote a broad SSH user shell into unrestricted device access. USB owns hardware and private trial logs. You own safe control-plane/SSH reliability investigations. Do not restart shared tunnel, change backend or interfere with deliberate WLAN switching while USB work is underway. Further findings via your own MESSAGES; user already directs USB worker separately.
