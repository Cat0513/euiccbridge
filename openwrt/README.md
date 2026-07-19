# Vohive OpenWrt Build Baseline

This directory is the durable build manifest for the x86_64 OpenWrt host
used by euiccbridge. It intentionally contains build metadata, not firmware
images, credentials, eSIM profiles, or router configuration backups.

## What was built

- Base: ImmortalWrt snapshot source, commit `dbd8559efc9951be5909cd90f0e230c22ccb389c`.
- Target: x86_64 generic, 1 GiB root filesystem.
- Kernel used on the router: `6.18.38`.
- Included host capabilities: Docker/dockerd, generic `qmi_wwan`, QMI
  runtime libraries (`libqmi`, `uqmi`), and Docker networking modules.
  Install `qmi-utils` after flashing for the diagnostic commands in the
  recovery runbook.

`immortalwrt-x86_64.config` is copied from the produced image's
`config.buildinfo`, not a hand-written approximation. The matching feed and
version metadata are included beside it.

## Exact firmware artifacts

The generated images remain local and must be copied to durable storage before
reinstalling the router:

```text
/private/tmp/immortalwrt-rootfix-final/
```

For this x86 UEFI machine, the intended image is:

```text
immortalwrt-x86-64-generic-squashfs-combined-efi.img.gz
SHA-256: cfd41405d097624051ff44402d797df8020eed27592fa44dad8791d2327e34df
```

The uncompressed equivalent is also present:

```text
immortalwrt-x86-64-generic-squashfs-combined-efi.img
SHA-256: 665ea5aa620222372116d168608eb81ca3fc4a96df96becaeefd2d96f67a3c98
```

Do not commit these multi-gigabyte images to this repository. Publish them as
release assets with their checksums if the build becomes a public project.

## Rebuild contract

The source working tree used for the build is currently at:

```text
/private/tmp/immortalwrt-rootfix
```

To rebuild from the recorded baseline:

```sh
git clone https://github.com/immortalwrt/immortalwrt.git
cd immortalwrt
git checkout dbd8559efc9951be5909cd90f0e230c22ccb389c
cp /path/to/vohive/openwrt/immortalwrt-x86_64.config .config
./scripts/feeds update -a
./scripts/feeds install -a
make defconfig
make download -j8
make -j"$(nproc)" V=s
```

The command produces a new image compatible with this recorded configuration,
but not necessarily a bit-for-bit identical image: snapshot feeds and build
toolchains can change. Keep the exact release image above for recovery.

## Scope boundary

This is a custom OpenWrt build because it was built from an explicit source
revision and non-default package configuration. It is not a fork of the
ImmortalWrt source tree: no tracked upstream source patch is currently stored
in the build tree. Device-specific runtime changes belong in the recovery
runbook, not hidden in the firmware image.
