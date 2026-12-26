#!/bin/sh
set -eu
umask 077
dest="${1:-$HOME/.cache/find-book/bin}"
mkdir -p "$dest"
/usr/bin/clang -O2 -mmacosx-version-min=13.0 -fobjc-arc -framework Foundation -framework Vision "$(dirname "$0")/ocr.m" -o "$dest/findall-ocr.new"
mv "$dest/findall-ocr.new" "$dest/findall-ocr"
