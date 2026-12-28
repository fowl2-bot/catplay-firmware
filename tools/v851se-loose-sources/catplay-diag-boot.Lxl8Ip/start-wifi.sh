#!/bin/busybox sh
set -eu
umask 077
export LD_LIBRARY_PATH=/usr/lib
for module in aic8800_bsp aic8800_fdrv; do
    insmod "/lib/modules/7.2.13-c2a/updates/$module.ko"
done

key=$(hexdump -n 12 -e '12/1 "%02x"' /dev/urandom)
[ "${#key}" -eq 24 ]
printf '%s\n' "$key" > /run/catplay-wifi-key
mkdir -p /run/catplay-wifi
cat /etc/catplay-wifi/hostapd.conf > /run/catplay-wifi/hostapd.conf
printf 'wpa_passphrase=%s\n' "$key" >> /run/catplay-wifi/hostapd.conf

ip addr replace 192.168.50.1/24 dev wlan0
if ! /usr/bin/hostapd -B -P /run/catplay-wifi/hostapd.pid /run/catplay-wifi/hostapd.conf; then
    ip addr del 192.168.50.1/24 dev wlan0
    exit 1
fi
if ! /usr/bin/dnsmasq --conf-file=/etc/catplay-wifi/dnsmasq.conf; then
    kill "$(cat /run/catplay-wifi/hostapd.pid)"
    ip addr del 192.168.50.1/24 dev wlan0
    exit 1
fi
echo CATPLAY_WIFI_STARTED
