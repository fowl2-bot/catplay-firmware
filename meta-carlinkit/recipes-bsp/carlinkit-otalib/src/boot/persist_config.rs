use core::fmt::Write;

use heapless::String;

use crate::{dmesg, nostd::SmallFd};

const CONFIG_PATH: &str = "/persist/config.txt";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ConfigState {
    /// No config file was present. Defaults are used (CarPlay stays enabled).
    Missing,
    /// The file was read and parsed without recognised corruption.
    Valid,
    /// The file existed but was malformed, truncated or had invalid values.
    /// Callers must fail safely toward a reachable diagnostic device.
    Corrupt,
}

pub struct PersistConfig {
    pub wifi_name: Option<String<64>>,
    pub wifi_password: Option<String<64>>,
    pub wifi_channel: Option<String<8>>,
    pub bluetooth_name: Option<String<64>>,

    /// Can be set to `DEBUG`, however this is no-op on production builds
    /// which strip all `debug!` statements due to heavy binary bloat.
    pub rust_log_level: Option<String<32>>,
    /// Dumps iAP2 and RTSP sessions to /tmp/
    /// bypassing default CatPlay verbosity levels.
    pub catplay_tracing: bool,

    /// Delay g_iphone start by N seconds.
    /// This allows time to connect to the dongle and start live tailing the logs
    /// for incompatible cars that attempt to very quickly cut the power upon detecting incompatibility.
    pub g_iphone_start_delay: Option<u32>,
    /// **DO NOT** enable this option permanently unless you are diagnosing
    /// compatibility with cars that cut the power upon detecting incompatibility.
    pub log_persist: bool,
    /// V851SE Yunlian: set to `false`/`0`/`no`/`off` to force diagnostics
    /// (USB recovery gadget) instead of CarPlay. Missing/invalid values keep
    /// the default `true` except that malformed config is treated as corrupt.
    pub carplay_enabled: bool,
}

impl Default for PersistConfig {
    fn default() -> Self {
        Self {
            wifi_name: None,
            wifi_password: None,
            wifi_channel: None,
            bluetooth_name: None,
            rust_log_level: None,
            catplay_tracing: false,
            g_iphone_start_delay: None,
            log_persist: false,
            carplay_enabled: true,
        }
    }
}

impl PersistConfig {
    pub fn load() -> Self {
        Self::load_with_status().0
    }

    pub fn load_with_status() -> (Self, ConfigState) {
        let Ok(fd) = SmallFd::open_readonly(CONFIG_PATH) else {
            return (Self::default(), ConfigState::Missing);
        };

        let mut buf = [0u8; 4096];
        let mut len = 0;
        let mut read_corrupt = false;
        while len < buf.len() {
            match fd.read(&mut buf[len..]) {
                Ok(0) => break,
                Err(_) => {
                    read_corrupt = true;
                    break;
                }
                Ok(n) => len += n,
            }
        }
        if len == buf.len() {
            dmesg!("[boot] /persist/config.txt is too large; treating as corrupt");
            read_corrupt = true;
        }

        let (config, state) = parse_config_bytes(&buf[..len]);
        if read_corrupt {
            (config, ConfigState::Corrupt)
        } else {
            (config, state)
        }
    }

    pub fn wifi_ssid(&self, suffix: &str) -> String<80> {
        self.wifi_ssid_with_unify(suffix, false)
    }

    /// Opt-in naming unification changes only the default base name; explicit
    /// /persist/config.txt wifi_name overrides always win.
    pub fn wifi_ssid_with_unify(&self, suffix: &str, unify_device_names: bool) -> String<80> {
        let mut ssid = String::new();
        let base = self.wifi_name.as_deref().unwrap_or(if unify_device_names {
            "CatPlay"
        } else {
            "C2A"
        });
        let _ = write!(ssid, "{}{}", base, suffix);
        ssid
    }

    pub fn wifi_password(&self) -> &str {
        self.wifi_password.as_deref().unwrap_or("lovec@ts")
    }

    pub fn wifi_channel<'a>(&'a self, fallback: &'a str) -> &'a str {
        self.wifi_channel.as_deref().unwrap_or(fallback)
    }

    pub fn bluetooth_name(&self) -> &str {
        self.bluetooth_name_with_unify(false)
    }

    pub fn bluetooth_name_with_unify(&self, unify_device_names: bool) -> &str {
        self.bluetooth_name.as_deref().unwrap_or(if unify_device_names {
            "CatPlay"
        } else {
            "CatDongle"
        })
    }
}

fn parse_config_bytes(bytes: &[u8]) -> (PersistConfig, ConfigState) {
    let mut config = PersistConfig::default();
    let mut corrupt = false;
    for raw_line in bytes.split(|byte| *byte == b'\n') {
        let Ok(line) = core::str::from_utf8(raw_line) else {
            corrupt = true;
            continue;
        };
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            corrupt = true;
            continue;
        };
        let key = key.trim();
        let value = value.trim();
        if value.is_empty() {
            continue;
        }

        match key {
            "wifi_name" => set_string(&mut config.wifi_name, value),
            "wifi_password" => set_string(&mut config.wifi_password, value),
            "wifi_channel" => {
                if value
                    .parse::<u16>()
                    .is_ok_and(|channel| (1..=196).contains(&channel))
                {
                    set_string(&mut config.wifi_channel, value);
                } else {
                    corrupt = true;
                }
            }
            "bluetooth_name" => set_string(&mut config.bluetooth_name, value),
            "g_iphone_start_delay" => match value.parse::<u32>() {
                Ok(delay) => config.g_iphone_start_delay = Some(delay),
                Err(_) => corrupt = true,
            },
            "log_persist" => match parse_bool(value) {
                Some(enabled) => config.log_persist = enabled,
                None => corrupt = true,
            },
            "carplay_enabled" => match parse_bool(value) {
                Some(enabled) => config.carplay_enabled = enabled,
                None => corrupt = true,
            },
            "rust_log_level" => set_string(&mut config.rust_log_level, value),
            "catplay_tracing" => config.catplay_tracing = true,
            _ => {}
        }
    }
    let state = if corrupt {
        ConfigState::Corrupt
    } else {
        ConfigState::Valid
    };
    (config, state)
}

fn set_string<const N: usize>(slot: &mut Option<String<N>>, value: &str) {
    let mut result = String::new();
    if result.push_str(value).is_ok() {
        *slot = Some(result);
    }
}

fn parse_bool(value: &str) -> Option<bool> {
    match value {
        "true" | "1" | "yes" | "on" => Some(true),
        "false" | "0" | "no" | "off" => Some(false),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_config_enables_carplay_and_missing_file_is_not_corrupt() {
        let config = PersistConfig::default();
        assert!(config.carplay_enabled);
        let (_, state) = parse_config_bytes(b"");
        assert_eq!(state, ConfigState::Valid);
    }

    #[test]
    fn carplay_enabled_false_disables_carplay_with_all_common_bool_spellings() {
        for value in ["false", "0", "no", "off"] {
            let (config, state) = parse_config_bytes(
                format!("wifi_name=Car\ncarplay_enabled={value}\n").as_bytes(),
            );
            assert_eq!(state, ConfigState::Valid, "value={value}");
            assert!(!config.carplay_enabled, "value={value}");
            assert_eq!(config.wifi_name.as_deref(), Some("Car"));
        }
        for value in ["true", "1", "yes", "on"] {
            let (config, state) = parse_config_bytes(
                format!("carplay_enabled={value}\n").as_bytes(),
            );
            assert_eq!(state, ConfigState::Valid, "value={value}");
            assert!(config.carplay_enabled, "value={value}");
        }
    }

    #[test]
    fn missing_setting_or_unknown_keys_keep_default_carplay_enabled() {
        for source in ["wifi_name=Car\n", "# carplay_enabled=false\n", "future_key=1\n"] {
            let (config, state) = parse_config_bytes(source.as_bytes());
            assert_eq!(state, ConfigState::Valid, "source={source:?}");
            assert!(config.carplay_enabled, "source={source:?}");
        }
    }

    #[test]
    fn corrupt_config_is_reported_and_does_not_panic() {
        for source in [
            &b"not a key value line\n"[..],
            &b"carplay_enabled=maybe\n"[..],
            &b"log_persist=perhaps\n"[..],
            &b"wifi_channel=999\n"[..],
            &b"g_iphone_start_delay=soon\n"[..],
            &[0xff, 0xfe, b'\n'][..],
        ] {
            let (config, state) = parse_config_bytes(source);
            assert_eq!(state, ConfigState::Corrupt, "source={source:?}");
            assert!(config.carplay_enabled, "corrupt input must not silently choose disabled");
        }
    }

    #[test]
    fn corrupt_config_keeps_valid_other_settings_but_reports_corrupt() {
        let (config, state) = parse_config_bytes(
            b"wifi_name=Car\ncarplay_enabled=bad\nwifi_password=secret\n",
        );
        assert_eq!(state, ConfigState::Corrupt);
        assert_eq!(config.wifi_name.as_deref(), Some("Car"));
        assert_eq!(config.wifi_password.as_deref(), Some("secret"));
        assert!(config.carplay_enabled);
    }

    #[test]
    fn unified_naming_is_opt_in_and_explicit_overrides_win() {
        let default = PersistConfig::default();
        assert_eq!(default.wifi_ssid("_AP").as_str(), "C2A_AP");
        assert_eq!(default.wifi_ssid("_P2P").as_str(), "C2A_P2P");
        assert_eq!(default.bluetooth_name(), "CatDongle");
        assert_eq!(default.wifi_ssid_with_unify("_AP", true).as_str(), "CatPlay_AP");
        assert_eq!(default.wifi_ssid_with_unify("_P2P", true).as_str(), "CatPlay_P2P");
        assert_eq!(default.bluetooth_name_with_unify(true), "CatPlay");

        let (explicit, state) = parse_config_bytes(
            b"wifi_name=MyCar\nbluetooth_name=MyDongle\n",
        );
        assert_eq!(state, ConfigState::Valid);
        assert_eq!(explicit.wifi_ssid_with_unify("_AP", true).as_str(), "MyCar_AP");
        assert_eq!(explicit.wifi_ssid_with_unify("_P2P", true).as_str(), "MyCar_P2P");
        assert_eq!(explicit.bluetooth_name_with_unify(true), "MyDongle");
        assert_eq!(explicit.wifi_ssid_with_unify("_AP", false).as_str(), "MyCar_AP");
        assert_eq!(explicit.bluetooth_name_with_unify(false), "MyDongle");
    }
}
