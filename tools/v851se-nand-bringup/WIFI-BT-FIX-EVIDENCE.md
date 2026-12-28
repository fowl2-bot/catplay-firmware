# AIC8800 Wi-Fi/BT Fix Evidence & Phase-2 Preflight Snapshot

**Status date:** 2026-11-26  
**Decision:** Do **not** reboot the live dongle to reproduce the earlier broken Wi-Fi-only boot. Preserve the active USB session so Phase 2A can perform the protection-preserving raw SPI-NAND dump directly over USB-NCM without a reboot.

---

## 1. Decision: Why We Keep the Live Session Up Instead of Reproducing the Broken Boot

- Following the DawnHA restart, the target Carlinkit Mini SE dongle remains live and healthy in RAM-boot (`7.2.13-c2a`, `zero_nand=1`, uptime `43546.82 s` ≈ 12.1 hours) with both **COM4** serial control and **USB-NCM** (`10.42.0.2/24` ↔ `10.42.0.1/24`) active.
- Reproducing the historical broken Wi-Fi-only case would force us to tear down this healthy session and repeat the full `FEL → SPL → U-Boot proper → FIT` bootstrap solely to confirm behavior that is already explained cleanly by driver source inspection, kernel build configuration, device tree, and live `dmesg`.
- **Stage-N1 rule:** Retain the proven 6-module load sequence (`aic8800_bsp`, `aic8800_fdrv`, `crc_ccitt`, `btrtl`, `hci_uart`, `aic8800_btlpm`) in all Stage-N1 NAND runtime flows.

---

## 2. Verified Source-Code, Kernel Config & DT Root-Cause Analysis

### 2.1 How the 6-module sequence interacts with AIC8800D80

- **`aic8800_bsp.ko` (`aic_bsp_driver.c` lines 2147, 2205–2212):** For AIC8800D80 (`btenable = 1`, `btmode = AICBT_BTMODE_BT_ONLY_COANT`), `aic_bsp_driver` already executes `aicbt_init()` unconditionally **before** `aicwifi_init()` when `aic8800_fdrv.ko` (`rwnx_main.c:6402`) calls `aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON)`.
- **Kernel `.config` (`/data/workspace/v851se-integration-20261121-reviewed/build/issue87-private/kernel/.config`):**
  - `CONFIG_RFKILL` is unset.
  - `CONFIG_SUPPORT_LPM=n`.
  - Neither `/sys/class/rfkill` nor `/proc/bluetooth/sleep` exists on the running dongle.
  - Consequently, `aic8800_btlpm.ko` does **not** drive Bluetooth wake GPIOs or call `aicbsp_set_subsys(AIC_BLUETOOTH, ...)`.
- **`hci_uart.ko` (`0014-bluetooth-add-basic-HCI-driver-for-AIC8800.patch`):**
  - Binds `compatible = "aic,aic-bt"` under `serial@2500800` (`uart2`, `PE10–PE13`, `uart-has-rtscts` in `board-ram-only-l3b.dts:320-342`).
  - Exercises UART2 flow control / HCI Reset (`0x0c03`) and introduces settle timing prior to `hostapd` start.

### 2.2 Bonus Bluetooth bring-up catch (from live `dmesg` + DT)

Live `dmesg` and device-tree inspection surfaced a concrete UART2 conflict/baud mismatch on the Bluetooth serdev path:

1. **Console / BT UART2 sharing:** Live `dmesg` records `[0.109779] 2500800.serial: ttyS0`, meaning the kernel serial console is attached to UART2 (`0x2500800`) at the same time `aic,aic-bt` is bound beneath `serial@2500800`.
2. **HCI Reset timeout (`-110`):** Live `dmesg` records `[35.764538] Bluetooth: hci0: Opcode 0x0c03 failed: -110`.
3. **Baud rate mismatch:** DT `bluetooth` specifies `max-speed = <0x1c200>` (**115,200 baud**), whereas `aic_bsp_driver.c` defaults AIC8800D80 BT UART baud to **1,500,000 baud** unless `c2a,uart_baud` is configured on `mmc@4021000`.
4. **Actionable follow-up (post-NAND bring-up, when full Bluetooth HCI is required):** Move the kernel console off `uart2` (`0x2500800`) and align `max-speed` / `c2a,uart_baud`. This does **not** block Wi-Fi/AP operation or Stage-N1 NAND bring-up.

---

## 3. Live 12.1-Hour Soak & Phase-2 Preflight Snapshot (Read-Only)

All checks below were observed read-only after the DawnHA restart via `/data/workspace/git-remotes/bin/jlap normal` and live `COM4` (`STATUS` / `MEM` / `SH`), with zero dongle reboots and zero NAND writes:

| Check | Verified Observation |
| --- | --- |
| **Host (`jLap`)** | Tailcat 0.8.0 reachable; Wi-Fi `Kronos`; Ethernet Up (100 Mbps); `C:` free `51.47 GB` (`51,471,945,728` bytes) |
| **USB device** | Bus/Port `2-4`: `1d6b:0104` (`USB Serial Device (COM4), UsbNcm Host Device`, `Not shared`) |
| **OS & gadget (`COM4 STATUS`)** | `Linux 7.2.13-c2a`, `udc=musb-hdrc.2.auto`, `udc_state=configured`, `ncm=1`, `zero_nand=1`, `uptime="43546.82 43504.46"` (~12.1 h) |
| **Memory (`COM4 MEM`)** | `MemTotal=56520 kB`, `MemFree=37576 kB`, `MemAvailable=36800 kB` |
| **Device nodes** | `/dev/mem` (`1,1`), `/dev/watchdog` (`10,130`), `/dev/watchdog0` (`252,0`) present; `/dev/mtd*` absent |
| **Kernel `.config` (`/dev/mem`)** | `CONFIG_DEVMEM=y` and `# CONFIG_STRICT_DEVMEM is not set` — permits userspace read-only SPI0 raw NAND dumping via `/dev/mem` |
| **SPI0 clock state** | `/sys/kernel/debug/clk/clk_summary` (read-only): `spi0` (24 MHz, `enable=0`) and `bus-spi0` (200 MHz, `enable=0`) gated off (`spi0` disabled in RAM-only DT) |
| **USB-NCM transport** | `usb0` is `10.42.0.2/24` UP; `jLap` `Ethernet 2` (ifIndex 47, 426 Mbps) holds `10.42.0.1/24` (`-SkipAsSource`), ARP neighbor `10.42.0.2` (`02-56-85-1E-00-02`). Client sockets on `jLap` must bind local source IP `10.42.0.1`. |
| **Wi-Fi soak (`wlan0`)** | `<REDACTED-WLAN-MAC>`, `192.168.50.1/24`, `RX packets:85 errors:0 dropped:0`, `TX packets:121 errors:0 dropped:0` |
| **Loaded AIC8800 modules** | `aic8800_bsp`, `aic8800_fdrv`, `crc_ccitt`, `btrtl`, `hci_uart`, `aic8800_btlpm` |
| **WSL `xfel` execution note (Phase 2B)** | `Ubuntu-20.04` is registered under interactive user `JLAP\fowlt` (not SSH user `jLap`); Phase 2B FEL commands must use the existing interactive scheduled-task pattern in `/data/workspace/v851se-stock-usb-offline/tools/carlinkit-diag/l3b/bt-boot/start-clean-task.ps1` |
