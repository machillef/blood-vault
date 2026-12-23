#!/bin/sh
# Runs the Blood compiler for this repo, nice and with a memory cap where systemd allows it.
#   BLOOD       the compiler (default: blood on PATH)
#   BLOOD_PKG   the package folder to work in (default: the repo root)
#   BLOOD_ENV   a file to source first, for example one that sets BLOOD_CC
set -eu
cd "$(dirname "$0")"
if [ -n "${BLOOD_ENV:-}" ]; then . "$BLOOD_ENV"; fi
cd "${BLOOD_PKG:-.}"
if systemd-run --user --scope -q true 2>/dev/null; then
    exec systemd-run --user --scope -q -p MemoryMax=6G -p MemorySwapMax=0 nice "${BLOOD:-blood}" "$@"
fi
exec nice "${BLOOD:-blood}" "$@"
