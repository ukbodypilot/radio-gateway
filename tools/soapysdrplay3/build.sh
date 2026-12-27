#!/usr/bin/env bash
# Build the SDRplay driver for SoapySDR (SoapySDRPlay3) in USB bulk mode, with
# our patches, as an Arch package, and install it. Run as a normal user.
#
#   tools/soapysdrplay3/build.sh              # build + install
#   tools/soapysdrplay3/build.sh --no-install # build only, package left in $PWD
#   tools/soapysdrplay3/build.sh --check      # exit 0 if a bulk-mode driver is installed
#
# scripts/install.sh runs this in its SDR step. What and why: README.md here.
set -euo pipefail

if [[ "${1:-}" == "--check" ]]; then
    # the driver only contains this message when built for bulk mode
    grep -aqs 'USB mode bulk' /usr/lib/SoapySDR/modules*/libsdrPlaySupport.so
    exit $?
fi
[[ $EUID -ne 0 ]] || { echo "run this as a normal user: makepkg refuses root" >&2; exit 1; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$PWD"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cp "$HERE"/PKGBUILD "$HERE"/*.install "$HERE"/*.patch "$WORK/"
cd "$WORK"
if [[ "${1:-}" == "--no-install" ]]; then
    PKGDEST="$OUT" makepkg --noconfirm
else
    makepkg -si --noconfirm
    echo "installed (restart sdrplay.service and rtl_airband to use it)"
fi
