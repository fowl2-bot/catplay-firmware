# WebUI TLS certificate drop-in (#1132)

**HTTPS is not served yet.** The firmware links no TLS library. This release only
validates a certificate and key that you install after flashing, and reports the
result. The WebUI stays plain HTTP on `:8080` whether or not the files are
present. A browser feature that needs a secure context still will not work.

The firmware ships no certificate or private key.

## Files

| Path | Rules |
| --- | --- |
| `/persist/c2a_config/tls_cert.pem` | PEM `CERTIFICATE` block(s), leaf first |
| `/persist/c2a_config/tls_key.pem` | one unencrypted PEM private key, mode `0600` or `0400` |

Both must be regular files (no symlinks) of at most 16 KiB.

## 1. Create a local CA and a server certificate (on your computer)

```sh
umask 077
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
  -days 825 -subj "/CN=CatPlay local CA" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -keyout ca_key.pem -out ca.pem

openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
  -subj "/CN=192.168.50.2" -keyout tls_key.pem -out server.csr

printf '%s\n' "subjectAltName=IP:192.168.50.2" "basicConstraints=CA:FALSE" \
  "keyUsage=critical,digitalSignature" "extendedKeyUsage=serverAuth" > server.ext

openssl x509 -req -in server.csr -CA ca.pem -CAkey ca_key.pem -CAcreateserial \
  -days 397 -extfile server.ext -out tls_cert.pem
```

Keep `ca_key.pem` on your computer. Never copy it to the dongle or the phone.

## 2. Install on the dongle

Join the dongle's Wi-Fi with SSH enabled (`ssh_enabled`), then:

```sh
ssh root@192.168.50.2 'umask 077; mkdir -p /persist/c2a_config &&
  cd /persist/c2a_config && rm -f tls_cert.pem tls_key.pem'
ssh root@192.168.50.2 'umask 077; cat > /persist/c2a_config/tls_cert.pem' < tls_cert.pem
ssh root@192.168.50.2 'umask 077; cat > /persist/c2a_config/tls_key.pem' < tls_key.pem
ssh root@192.168.50.2 sync
```

Check the result (no reboot needed; the files are read on each request):

```sh
curl http://192.168.50.2:8080/api/v1/tls
# {"configured":true,"reason":"ready","https_serving":false}
```

`configured` means the files passed the safety and PEM framing checks. It does
not check expiry, the certificate contents, or that the key matches.

| `reason` | Meaning |
| --- | --- |
| `ready` | both files passed |
| `missing` | a file or the directory is absent |
| `unreadable` | open or read failed |
| `insecure_file` | symlink or not a regular file/directory |
| `insecure_key_mode` | key mode is not `0600` or `0400` |
| `too_large` | a file exceeds 16 KiB |
| `malformed_certificate` | certificate PEM framing is invalid |
| `malformed_key` | key PEM framing is invalid, encrypted, or more than one block |

To remove: `ssh root@192.168.50.2 'rm -f /persist/c2a_config/tls_*.pem; sync'`.

## Optional: trust the CA on an iPhone (useful once HTTPS is served)

1. AirDrop or email `ca.pem` (the certificate only) to the iPhone.
2. Settings → General → VPN & Device Management: install the downloaded profile.
3. Settings → General → About → Certificate Trust Settings: enable full trust
   for "CatPlay local CA".

A trusted CA can vouch for any site to that phone. Protect `ca_key.pem`, and
remove the profile when you no longer need it.

## Security limits

The WebUI is open to anyone on the dongle's Wi-Fi, and that includes enabling
root SSH. Such a person can read `tls_key.pem`. Use a key made only for this
dongle.

## Adding TLS termination

`web::tls::load` returns the validated PEM bytes and is the intended input for a
listener. `openssl-slim` (static `libssl`) already has a recipe in
`meta-catplay`, but `carlinkit-otalib` does not link it. Linking it needs FFI
bindings, a recipe dependency, a second listener, and a binary size check. A
listener must also keep `:8080` plain and report `https_serving: true` only
after the TLS library accepts the certificate and key.
