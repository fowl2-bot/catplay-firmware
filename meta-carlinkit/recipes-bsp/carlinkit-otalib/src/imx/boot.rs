use crate::{SystemUtil, dmesg, modprobe_util::ModprobeUtil};

pub struct ImxBootUtil {}

impl ImxBootUtil {
    // It's not clear what exactly GPIO6 does (original comment is "set quickly charge mode").
    // It's likely controlling a "charger id" chip either at the USB-C end or the USB-A end.
    pub fn setup_charger() {
        let _ = SystemUtil::run_shell(
            "echo 6 > /sys/class/gpio/export; echo out > /sys/class/gpio/gpio6/direction; echo 0 > /sys/class/gpio/gpio6/value",
        );
        let _ = SystemUtil::run_shell("sleep 0.1; echo 1 >/sys/class/gpio/gpio6/value");
    }

    /// Start RGB driver.
    pub fn setup_rgb() {
        dmesg!("[boot] Starting RGB");
        let _ = ModprobeUtil::modprobe("carlinkit_rgb");
        let _ = SystemUtil::run_shell("echo 255 > /sys/class/leds/rgb/brightness");
        let _ = SystemUtil::run_shell("echo 255 0 0 > /sys/class/leds/rgb/multi_intensity");
    }

    /// Setup "extra UDC" (the USB-A port) for mass storage/charging and main UDC for CatPlay.
    ///
    /// Role-switch controller names are read from the DT boot-params node; a
    /// missing node leaves the roles untouched (fail closed) rather than
    /// guessing a reference board's controllers.
    pub fn setup_usb(hardware: Option<&crate::boot::BootHardware>) {
        dmesg!("[boot] Starting charger id");
        let _ = ModprobeUtil::modprobe("ci_hdrc_imx");
        let Some(hardware) = hardware else {
            dmesg!("[boot] USB role setup skipped: missing DT boot-params");
            return;
        };
        if let Some(role_switch) = hardware.extra_role_switch.as_deref() {
            if let Ok(path) =
                heapless::format!(256; "/sys/class/usb_role/{role_switch}-role-switch/role")
            {
                let _ = SystemUtil::write_file(&path, "host");
            }
        }
        if let Ok(path) = heapless::format!(
            256;
            "/sys/class/usb_role/{}-role-switch/role",
            hardware.main_role_switch
        ) {
            let _ = SystemUtil::write_file(&path, "device");
        }
    }
}
