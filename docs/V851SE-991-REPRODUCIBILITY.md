# V851SE #991 reproducibility inputs and evidence

Offline record for issue #1065 (follow-up to #991 v8). Machine-readable data:
[V851SE-991-BUILD-INPUTS.json](V851SE-991-BUILD-INPUTS.json).

- **Scope:** read-only inspection of the isolated jLap build tree plus one private
  temporary U-Boot extraction. No BitBake build, flash, device, RF, hardware,
  shared-mirror write, host-policy change or external transfer.
- **Build host:** `jlap-build`, build root `/home/fowl/v851se-991-build`.
- **Candidate:** deploy timestamp `20261222073712`, artifacts under
  `tmp/deploy/images/v851se-yunlian` and `artifacts/`.

## 1. Build-input provenance (no hidden local changes)

`artifacts/MANIFEST.txt` declares `firmware_head: b50fcb5e60f7cb69534ec30e0bcebc86ec91902d`,
and the build tree is detached at exactly that commit. The tree is **dirty**, but the
dirty content is not unidentified: it is byte-identical to the local commit
`build/v851se-991@0260330061bfab0faf868292b5c79e30f707a234` (tree
`b28ea89254c91069c4a2cda33add66faf1adf898`, parent `b50fcb5e`). Every delta path
matches that commit's blob ID via `git hash-object`.

Consequences:

- Provenance must cite `0260330` (tree `b28ea89...`), not only `b50fcb5e`, for the
  actual build inputs.
- `0260330` exists only on the local branch `build/v851se-991` on `jlap-build`; it is
  not on `origin`. The exact files are therefore also committed in this repository at
  their original paths (commit `c15cd0cebef6d2de296ea8dfa01416c4f3f6c6c5`, content unchanged) so the input set is durable.
- No file was modified on the build tree; nothing was adopted from another worker's
  live scope.

| Path | Status | Bytes | SHA-256 | Blob in 0260330 |
|---|---|---:|---|---|
| `meta-carlinkit/recipes-bsp/carlinkit-otalib/carlinkit-otalib_git.bbappend` | untracked | 964 | `0b76d4e149570c711a3aa04aca6798b7a5c13a63b7d60f966a7abe2484637e3f` | `969e17af3969a7843568a2d464693205713a6e1b` |
| `meta-carlinkit/recipes-bsp/carlinkit-otalib/files/0001-musl-stat-mtime.patch` | untracked | 3776 | `3a8bc01ed27d8f4df54072315c037e7f5faef1644072e5d9246fd9e1f626bd7e` | `a662e1c969f3a76a875522cddc028cde910a39ac` |
| `meta-carlinkit/recipes-bsp/carlinkit-otalib/files/0002-println-expression-position.patch` | untracked | 767 | `94555ee54d61354b6e78810db88ca53a0de5d8c27fa88316c6d25637c318d222` | `b4426e4629747446622235f797b77f88413b71de` |
| `meta-catplay/recipes-apps/catplay-bench_git.bbappend` | untracked | 296 | `5134926399f750af5bfc8a3b8d3a6407e4ffceb80191b520004e8374bdd7e0d7` | `3a82f45629abdde668d7ac95b4bf005fc898f0bc` |
| `meta-catplay/recipes-apps/catplay_git.bbappend` | untracked | 501 | `74b5dd209c3189a4ab65bf7a549b985bad25e9db0905a3e6105cd0183bf8380a` | `db07d56f14a65305427b1a0dc4df410cb7ca0546` |
| `meta-catplay/recipes-apps/files/0001-mfi-slot-stable-atomic.patch` | untracked | 1405 | `636125233a32356f930d043ceb7e54fa1b011ed62b94e06f6ed6881fcb3c9374` | `88e8b6bd5cf8bc3edc630c080ae83d1b17a70110` |
| `meta-catplay/recipes-support/glib-2.0/files/0001-meson-require-strlcpy-declaration.patch` | untracked | 2016 | `4d6264b8a2f6e9f40dac49990ad878e0c2421ac1f65b4a3019cfd52e004ed4cc` | `7fa526505bd635dc0c9ee9bbebf4555732cdaf30` |
| `meta-catplay/recipes-support/glib-2.0/files/0002-meson-require-declaration-for-free_sized.patch` | untracked | 1378 | `c5ce5fab97b3eed74896430c4bd8450024ca7e51b1d66e02aaa1a75575f292d4` | `99be3ba4908e702748128621096da589d6d1010b` |
| `meta-catplay/recipes-support/glib-2.0/glib-2.0_%.bbappend` | untracked | 463 | `0afa4de237d857e0446ab8641a846901f7a0ede0577615add3e1a56a7d6a92ea` | `de23d806a0061e24e71890d5e98d247ee780c64a` |
| `meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0062-v851s-conditional-mmc-new-mode.patch` | modified | 983 | `cff5448fb3875d0f4a62d358d15adcbc1bc8d7328ac8e79cecfed0f486170b70` | `112071f7b94c36603451d01ca7f162c51613f8b5` |

The 0062 change is only the `Upstream-Status: Inappropriate [CatPlay V851S board port]`
line (base blob `b28ac6bcf0eff4a2407d2717e88deb7fecb7ce82`). The other files are local
build fixes (cargo job cap, musl/glib patches, web-asset byte restoration, MFi CAS patch),
documented in their own headers.

## 2. U-Boot `3cb2cbbc` offline reuse from the local shallow tarball

- Tarball: `/home/fowl/v851se-991-build/downloads/gitshallow_github.com.u-boot.u-boot.git_3cb2cbb-1_main.tar.gz`
  (canonical resolved path `/archive/991-jlap/downloads/gitshallow_github.com.u-boot.u-boot.git_3cb2cbb-1_main.tar.gz`)
- Size: **58,056,517 bytes**; SHA-256 **`4ebc25ddfa0a946988e0d46fb6bda9600223590430e8b7a347555c909bfa89d2`**
  (matches `uboot_dl_seed` in `artifacts/MANIFEST.txt`)
- Pin: `3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`
- The bare mirror `downloads/git2/github.com.u-boot.u-boot.git` is **absent** (only its
  `.done` marker). The shallow tarball is the reusable source and must be preserved.
  **No shared mirror was written.**

Proof method (`check-uboot-shallow-reuse.py`): extract the tarball into a private temp
directory, remove the extracted `origin` remote, then resolve the pin with an empty
`HOME`, no system/global Git config, `GIT_ALLOW_PROTOCOL=file`, and dead HTTP proxies.
Transcript (paths shortened; temp directory removed afterwards):

```text
$ sha256sum gitshallow_github.com.u-boot.u-boot.git_3cb2cbb-1_main.tar.gz
4ebc25ddfa0a946988e0d46fb6bda9600223590430e8b7a347555c909bfa89d2  ...
$ stat -c %s ...
58056517
$ git -C "$tmp" remote -v            # before removal
origin  https://github.com/u-boot/u-boot.git (fetch)
origin  https://github.com/u-boot/u-boot.git (push)
$ git -C "$tmp" remote remove origin
$ env HOME="$tmp/home" GIT_CONFIG_NOSYSTEM=1 GIT_ALLOW_PROTOCOL=file \
      GIT_TERMINAL_PROMPT=0 http_proxy=http://127.0.0.1:1 \
      https_proxy=http://127.0.0.1:1 git -C "$tmp" checkout -B main 3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7
Switched to a new branch 'main'
$ ... git rev-parse HEAD
3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7
$ ... git cat-file -t 3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7
commit
$ ... git log -1 --format='%H %ci %s'
3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7 2026-11-11 12:48:04 -0600 Merge patch series "imagemap: structural and cosmetic review follow-ups"
$ cat "$tmp/.git/shallow"
3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7
$ git -C "$tmp" remote -v            # after removal: empty
```

Result: **PASS** - the pinned commit resolves from the tarball alone with no network
and no mirror. This proves object reuse, not a device boot.

Re-run with the in-tree checker (read-only; extracts to a private temp dir):

```sh
python3 .ci/check-uboot-shallow-reuse.py \
  --tarball <tarball> \
  --sha256 4ebc25ddfa0a946988e0d46fb6bda9600223590430e8b7a347555c909bfa89d2
```

Final run output:

```text
tarball_path: /archive/991-jlap/downloads/gitshallow_github.com.u-boot.u-boot.git_3cb2cbb-1_main.tar.gz
tarball_bytes: 58056517
tarball_sha256: 4ebc25ddfa0a946988e0d46fb6bda9600223590430e8b7a347555c909bfa89d2
expected_revision: 3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7
resolved_revision: 3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7
object_type: commit
subject: Merge patch series "imagemap: structural and cosmetic review follow-ups"
remotes_removed: ['origin']
shallow_marker_contains_pin: True
network_allowed: False
```

## 3. Artifact manifest (complete hashes and sizes)

All regular files in the deploy directory, sorted. Every entry was hashed read-only.
`artifacts/MANIFEST.txt` (`1630 B`, SHA-256
`304340ecd03716a431befce742e5c9d6bd5367564600271b66fbb12dfdaea2fe`) is incomplete:
it has no country/source and omits kernel, DTB, SPL/U-Boot, FIT `.its`, ubinize config,
initrd manifest, SPDX and testdata hashes. This table supersedes it for those files.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `c2a-initrd-image-v851se-yunlian-20261222073712.erofs-lz4hc` | 10260480 | `a9d9cab505746c40e63f306ff464a29feac32e67701af5410ef2368d5ae51998` |
| `c2a-initrd-image-v851se-yunlian-20261222073712.manifest` | 2292 | `1c8fcbdf14a00a6254aba838cc2191b04d286c8c6e019823ff3e6e206af56983` |
| `c2a-initrd-image-v851se-yunlian-20261222073712.spdx.json` | 3623429 | `87082387cad69d1d1b5bc2912727c8b5d51eadf7e527b635b491ed2e2e5df65a` |
| `c2a-initrd-image-v851se-yunlian-20261222073712.tar.gz` | 7987936 | `69b7bb4fb472cec79d3ec7e4ff77dee5911dec4ce8f831721460285cf39a246f` |
| `c2a-initrd-image-v851se-yunlian-20261222073712.testdata.json` | 413026 | `e219ae2117e0df8602ff62229532d86b1ef613793379fc8cb024feb22eaf27fb` |
| `c2a-system-image-v851se-yunlian.rootfs-20261221193423.manifest` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `c2a-system-image-v851se-yunlian.rootfs-20261221193423.testdata.json` | 413991 | `411c78f7a6685655f7655e278783b0ae4dee14c33c720a2abf1a1f2ce9749916` |
| `c2a-system-image-v851se-yunlian.rootfs-20261222073712.spdx.json` | 12626 | `1d3735403708ef88d95e2315c374a1edab43ba3019c09ce4ebe3b262f623d6df` |
| `c2a-system-image-v851se-yunlian.rootfs-20261222073712.tar.gz` | 277 | `4e8419250847c78c05175c497a6f85a1d8ee6005a8da2ca37f4c3b9c238f1a7f` |
| `c2a-system-image-v851se-yunlian.rootfs-20261222073712.ubi` | 1966080 | `9f8c636702a6a6aad92b7f71a76bae936db7186e2aa5992a003f9b08b0b5e0a9` |
| `c2a-system-image-v851se-yunlian.rootfs-20261222073712.ubifs` | 1650688 | `b4c4e337f938ccfd2e8ea086d12c26f2c0db6e9ea1317896b2ae7ddb30151756` |
| `devicetree/v851se-yunlian.dtb` | 32412 | `0feaea6622bcc48fb598aa91e2a10015c77925f163f0b6e45f407eba6b691814` |
| `devicetree/v851se-yunlian.dtb.gz` | 5188 | `9187b78b8b9685b8661ff190809918ee9004c776a8006f435a1a4a0e6ecf237a` |
| `fit-image.its` | 1671 | `1919ba30d9ec7e07ae4694afbd0da697ccc39b071ed7d66878fa1bd30ccec35d` |
| `fitImage` | 3739103 | `f6388bf409954928ba327389abbf8cafa69295687fb4f72b4a29a0a2876934d6` |
| `linux-defconfig-v851se-yunlian-7.2.13+git-r7.txt` | 92133 | `10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10` |
| `linux-vmlinux-v851se-yunlian-7.2.13+git-r7.gz` | 4541686 | `35abe5279c86bf19b164b329e1fbb2204625495f20a79143c0aa3dc96c9ab9d7` |
| `linux.bin` | 3705336 | `7b65cac395db2a1aa74eda08a3182264beb125b367e94d83081169a499b87869` |
| `linux_comp` | 4 | `140bedbf9c3f6d56a9846d2ba7088798683f4da0c248231336e6a05679e4fdfe` |
| `modules--7.2.13+git0+3c172eede0-r7-v851se-yunlian-20261222065528.tgz` | 43050 | `88b69ccdb200cf28b74858b3972d24a1fa143cbbde6b68bbf480230b697e8c1b` |
| `ubinize-c2a-system-image-v851se-yunlian.rootfs-20261222073712.cfg` | 277 | `ad30f76ebea2cffa1b1114c7e67b9215802c7db44514f24fe857df1237af9ea3` |
| `v851se-yunlian-u-boot-fel.egon.bin` | 57344 | `2d20a7971e2dec78c789e7fd5840d18fb85be685caf8ea9481707d16bf8f7bc0` |
| `v851se-yunlian-u-boot-proper.bin` | 208240 | `3f8b5b0c8d90b79ef7fd6559d1cd5e4fae946103a13cbe6ba95335b945c84764` |
| `v851se-yunlian-u-boot-spl.egon.bin` | 57344 | `bf3f9518d32b010740060480b32d13d2c2711c60b815bdcb8503dc0060d6b151` |
| `v851se-yunlian-u-boot-staging-proper.bin` | 208280 | `c229dc07cd0134e1e470a68955c688d1c94bedd29360bcc9cd9141c7ac604237` |
| `v851se-yunlian-u-boot-staging.egon.bin` | 57344 | `6c94a417638e509f8c3fbc2dd44a34dd2027a789765b967bd76c5137ef1d5c8f` |
| `zImage--7.2.13+git0+3c172eede0-r7-v851se-yunlian-20261222065528.bin` | 3705336 | `7b65cac395db2a1aa74eda08a3182264beb125b367e94d83081169a499b87869` |

Symlinks (16) point at the versioned files above, including
`c2a-system-image-v851se-yunlian.rootfs.manifest -> ...rootfs-20261221193423.manifest`,
`fitImage-its-v851se-yunlian -> fit-image.its`,
`modules-v851se-yunlian.tgz -> modules--...tgz`,
`zImage -> zImage--...bin`, and the initrd/system image aliases. Full list in the JSON.

### Configured country and source

- **Configured country: `AU`.** Source:
  `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_templates.rs`
  -> `DEFAULT_REGULATORY_COUNTRY` (PR #878, commit `c46992f`), used for both
  `HOSTAPD_ULTRA` and `P2P_ULTRA`.
- **These artifacts were built before that gate.** At their effective input commit
  `0260330` the same file has no country directive for `HOSTAPD_ULTRA` (hostapd
  default), `country_code=US` for `HOSTAPD_IMX` and `HOSTAPD_RTL8733BS`, and
  `country=CN` for `P2P_ULTRA`. The manifest therefore records both values and
  `match: false`: the produced binaries must not be labelled AU. Rebuilding from an
  AU-gated input set is required before claiming AU regulatory configuration.
  No RF, legality or compliance claim is made.

## 4. Zero-byte rootfs manifest disposition

`c2a-system-image-v851se-yunlian.rootfs.manifest` is a symlink to
`c2a-system-image-v851se-yunlian.rootfs-20261221193423.manifest`, which is 0 bytes
(SHA-256 `e3b0c442...b855`, the empty-file digest). This is **expected**: the
`c2a-system-image` is the minimal persist volume defined by
`meta-carplay/classes/c2a-x-persist.bbclass`, which sets `IMAGE_INSTALL = ""` and
`PACKAGE_INSTALL = ""` and adds only `hello.txt`. The real userspace package manifest
is the initrd one, present at 2292 bytes
(`1c8fcbdf14a00a6254aba838cc2191b04d286c8c6e019823ff3e6e206af56983`).

Disposition: keep excluded with this evidence; no offline BitBake regeneration is
warranted. If a non-empty system manifest is ever required, change the recipe inputs,
not the manifest file.

## 5. Limitations

- Hashes prove file identity, not bit-for-bit reproducibility across independent builds,
  bootability, flashability or recovery.
- The U-Boot check proves local object reuse; the tarball remains a single local copy and
  must be preserved (the bare mirror is gone).
- The AU country value is source policy. The produced candidate embeds US/CN and has no
  regulatory or hardware validation.
- No build was started and no shared state was modified.
