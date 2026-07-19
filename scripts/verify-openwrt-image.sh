#!/bin/sh
# Verify the known-good UEFI image before writing it to the OpenWrt host.
set -eu

EXPECTED_SHA256="cfd41405d097624051ff44402d797df8020eed27592fa44dad8791d2327e34df"

if [ "$#" -ne 1 ]; then
    echo "usage: $0 /path/to/immortalwrt-x86-64-generic-squashfs-combined-efi.img.gz" >&2
    exit 2
fi

IMAGE="$1"
if [ ! -f "$IMAGE" ]; then
    echo "image not found: $IMAGE" >&2
    exit 2
fi

if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum "$IMAGE" | awk '{print $1}')
elif command -v shasum >/dev/null 2>&1; then
    actual=$(shasum -a 256 "$IMAGE" | awk '{print $1}')
else
    echo "need sha256sum or shasum" >&2
    exit 2
fi

if [ "$actual" != "$EXPECTED_SHA256" ]; then
    echo "checksum mismatch" >&2
    echo "expected: $EXPECTED_SHA256" >&2
    echo "actual:   $actual" >&2
    exit 1
fi

echo "verified: $IMAGE"
