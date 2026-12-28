#[path = "/data/workspace/v851se-stream-runtime/meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/catplay/catplay_formatter.rs"]
mod formatter;
#[allow(dead_code)]
#[path = "/data/workspace/catplay-airplay/c2a/catplay_c2a/src/config.rs"]
mod config;

fn main() {
    let formatted = formatter::CatplayConfig {
        ssid: "CatPlay-RAM-smoke",
        wpa_passphrase: "",
        channel: None,
        wlan_dev: "wlan0",
        hci_dev: "hci0",
        name: "CatPlay RAM smoke",
        udc: "musb-hdrc.2.auto",
        udc_extra: None,
        mfi_bus: "0",
        mfi_dev_addr: "0x10",
        mfi_server_bind: "127.0.0.1:9000",
        disable_gadget: true,
    }
    .format()
    .unwrap();
    let mut document: toml::Table = toml::from_str(formatted.as_str()).unwrap();
    document.remove("persist_dir");
    document["mfi"]["selftest"] = true.into();
    document["mfi"]["server"]["enabled"] = false.into();

    let rendered = toml::to_string_pretty(&document).unwrap();
    let config: config::AppConfig = toml::from_str(&rendered).unwrap();
    let i2c = config.mfi.i2c.unwrap();
    assert_eq!((i2c.bus_offset, i2c.dev_addr), (0, 0x10));
    assert!(config.mfi.selftest);
    assert!(config.persist_dir.is_none());
    assert!(!config.gadget.enabled && !config.wifi.enabled && !config.bluetooth.enabled);
    assert!(!config.mfi.server.unwrap().enabled);
    print!("{rendered}");
}
