# Windows / WSL: first dongle session (non-destructive)

## Before connecting anything

You need **only Windows PowerShell**. Extract the ZIP somewhere convenient, open PowerShell inside `carlinkit-diagnostics`, and run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-usb-session.ps1 -Tag v851se-usba
```

This captures a baseline **before** you plug anything in. When prompted:

1. Connect the **first V851SE dongle**, **USB-A only**, directly to the Windows laptop (or via a known-good data-capable cable if necessary). **Do not connect the USB-C plug simultaneously.**
2. Wait for any LED / boot activity, then press Enter.
3. The script takes **fast** USB PnP snapshots scheduled at 0, 3 and 10 seconds after Enter, reporting actual elapsed time and scan duration. It then performs a slower, opt-in-in-session metadata collection **only for new devices** (`new-device-details.json`). The detailed phase can take longer; it does not delay the 3s/10s snapshots.
4. Tell us whether the dongle lit up, appeared in Windows, and whether the PC displayed a driver/device error.

A *Windows-only* pass needs no administrator privilege, Linux tools, or `usbipd-win`. The capture is read-only, and **serial numbers and full Windows instance IDs are now preserved** by request. Note: the suffix in Windows's PnP instance ID is *not always* a physical serial number.

**Subsequent runs:** Disconnect the first dongle before testing `-Tag v851se-usbc` (USB-C, separately), `-Tag ax1800-usba` and `-Tag ax1800-usbc`. Only change plug type if you actually have a compatible USB host/cable. You need not try all four configurations immediately.

## What to send back

- The `before.json`, `after-0s.json`, `after-3s.json`, `after-10s.json` and `new-device-details.json` files, or simply the whole capture ZIP.
- The `-Tag` / dongle model, physical plug type, LED behaviour and Windows alerts.
- `after-0s.json` and `after-3s.json` if it re-enumerates or briefly appears then disappears.

The baseline and later snapshots include other USB devices already attached to the laptop; **review it before publicly posting**. Sharing privately for analysis is fine if you choose.

## Interpret the result

| Observation | Next step | Do NOT infer |
|---|---|---|
| USB VID/PID appears, normal PnP status | Identify class, interface, and driver | Shell access or recoverability |
| USB interface matches `ff/42/01` | Check whether ADB legitimately responds using a separate opt-in step | ADB root shell exists |
| Windows reports unknown/malfunctioning USB device | Record instance ID/error; later try another port/cable or plug separately | Flash is corrupted |
| No enumeration, but LED active | Possible power-only/host/device-role issue; try other plug **separately** | No Linux/USB capability |
| No LED | Check power/cable arrangement | Dongle is bricked |
| A boot-ROM/recovery-like VID/PID | Stop and identify it first | Safe to upload a bootloader |

The USB controller may require a CarPlay host/head unit to negotiate or may present different modes at different boot stages. Windows enumeration can reveal some of this but doesn't guarantee a control channel.

## If Windows recognises the dongle: optional WSL phase

WSL 2 does **not** see Windows USB devices automatically. Microsoft's supported workflow uses [`usbipd-win`](https://learn.microsoft.com/en-us/windows/wsl/connect-usb). Avoid doing this until the Windows-only evidence suggests it will help.

After confirming the dongle's BUSID in Windows `usbipd list` (do **not** guess), an elevated PowerShell prompt can `usbipd bind --busid X-Y`; then ordinary PowerShell can `usbipd attach --wsl --busid X-Y`. Ensure a WSL 2 shell is running. On WSL:

```bash
python3 usb_probe.py --output wsl-usb.json
```

This reads Linux USB sysfs only: VID/PID, interfaces, bound drivers, **serial**, speed, power and product identifiers. It doesn't perform USB control transfers. For deeper descriptor inspection, `lsusb -v` is a subsequent opt-in diagnostic; it uses standard USB descriptor requests but does not write firmware.

Afterwards, use `usbipd detach --busid X-Y` in Windows if the dongle remains connected. Binding changes PC-side sharing state; attaching hands temporary ownership to WSL, so Windows temporarily loses access.

## If ADB works (not automatic)

Only after authenticating to an ADB service you control, the included `ondevice-readonly.sh` can collect `/proc/meminfo`, `/proc/mtd`, UBI and graphics device nodes, USB controllers and the device-tree identity:

```bash
adb shell sh -s < ondevice-readonly.sh > ondevice.txt
```

The script **does not** enable ADB, exploit CGI handlers, flash, reboot, or write device storage. Running this command *requires* a real pre-existing ADB shell and cannot be used just because a USB interface looks ADB-like.

## Safety gates

- Don't plug both male connectors into two host ports at once.
- Don't press hidden recovery combinations, write raw flash, or run arbitrary update/feedback CGI routes as reconnaissance.
- Do not use CatPlay **AX1800M NOR** images on your **AX1800 NAND** device.
- Do not flash V851S3 images onto a V851SE based on the SoC family name alone.
- Save complete bootloader / factory-partition backup and establish independent recovery **before any flash**.
