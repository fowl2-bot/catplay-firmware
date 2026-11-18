# Wireless networking status

2026-11-19 | `work/v851se-wireless` | **offline implementation + CI passed; hardware not tested**

- Last pushed implementation commit: `b65832aa899123d227338a7a7ddce2ef25f85f1f` (driver/firmware packaging hardening, host tests, matrix, dedicated CI).
- Validation: `python3 -m unittest discover -s tools/v851se-wireless -p 'test_*.py' -v` — 6 host contract tests passed, 3 source-dependent tests skipped without a source path. `AIC8800_SOURCE=/data/workspace/v851se-wireless-sources/aic8800` with exact `6e076049b719ac2ff7ce5c92786a680407b11cdb` — all 9 tests passed. `git diff --check` passed.
- GitHub Actions: [wireless offline contract run #44338266104](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338266104) **success** (pinned public SDK fetched/verified; no firmware binary artifacts uploaded).
- Current approach: retain AIC8800 vendor SDIO BSP/FDRV with existing cfg80211 AP callbacks and built-in HCI UART transport; station-only upstream v5 does not replace SoftAP. See [radio matrix](../../../V851SE-WIRELESS-2026-11-19.md).
- Completed: installed D80 firmware matches six runtime-requested U02 binaries; unused D80 extras no longer silently staged; other family packages preserved; firmware files 0644; missing blobs fail install; QA suppression removed; vendor patch failure propagation fixed; mocks and pinned-source offline checks added.
- Not established: Linux 7.2.13 kernel module compile/load, SDIO enumeration, Bluetooth firmware initialization, hostapd WPA2/AP association, dynamic regulatory channel, DHCP, iOS pairing, concurrent STA/AP, signal/stability or commercial firmware redistribution rights. No image was flashed or hardware accessed.
- Cross-stream requests (see MESSAGES.md): kernel validate SDIO/UART/flow/CLK; runtime recognise V851SE board and AP settings; integration compile actual driver and capture QA + package manifest.
- Next: verify the integration stream's first full Yocto build outcome. If the aic8800 recipe fails, fix only owned driver recipe/patches and re-run. Keep public firmware release gate closed until licensing and recovery are resolved.
