#!/bin/busybox sh
set -eu
umask 077

root=${CATPLAY_ROOTFS:?}
persist=${CATPLAY_PERSIST:?}/catplay
mkdir -p "$persist" /lib
mkdir -p /lib/firmware/aic8800_fw
cp -R "$root/lib/firmware/aic8800_fw/." /lib/firmware/aic8800_fw
for file in passwd group; do cp "$root/etc/$file" "/etc/$file"; done
loader="$root/lib/ld-musl-armhf.so.1"
libs="$root/usr/lib:$root/lib"

for module in aic8800_bsp aic8800_fdrv; do
    if ! grep -qw "$(printf %s "$module" | tr - _)" /proc/modules; then
        insmod "$root/lib/modules/7.2.13-c2a/updates/$module.ko"
    fi
done

# Diagnostic variant: earlier BT module load order.
for module in crc-ccitt btrtl hci_uart aic8800_btlpm; do
    if ! grep -qw "$(printf %s "$module" | tr - _)" /proc/modules; then
        insmod "$root/lib/modules/7.2.13-c2a/updates/$module.ko"
    fi
done
echo CATPLAY_BT_MODULES_LOADED

if [ ! -s "$persist/wifi-key" ]; then
    hexdump -n 12 -e '12/1 "%02x"' /dev/urandom > "$persist/wifi-key.new" 
    [ "$(wc -c < "$persist/wifi-key.new")" -eq 24 ]
    mv "$persist/wifi-key.new" "$persist/wifi-key"
fi
key=$(cat "$persist/wifi-key")
[ "${#key}" -eq 24 ]
printf '%s\n' "$key" > /run/catplay-wifi-key
mkdir -p /run/catplay-wifi
cat "$root"/etc/catplay-wifi/hostapd.conf > /run/catplay-wifi/hostapd.conf
printf 'wpa_passphrase=%s\n' "$key" >> /run/catplay-wifi/hostapd.conf

ip link set wlan0 up
ip addr replace 192.168.50.1/24 dev wlan0
if ! "$loader" --library-path "$libs" "$root/usr/bin/hostapd" -B -P /run/catplay-wifi/hostapd.pid /run/catplay-wifi/hostapd.conf; then
    ip addr del 192.168.50.1/24 dev wlan0
    exit 1
fi
if ! "$loader" --library-path "$libs" "$root/usr/bin/dnsmasq" --conf-file="$root"/etc/catplay-wifi/dnsmasq.conf; then
    kill "$(cat /run/catplay-wifi/hostapd.pid)"
    ip addr del 192.168.50.1/24 dev wlan0
    exit 1
fi
echo CATPLAY_WIFI_STARTED
