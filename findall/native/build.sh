#!/bin/sh
set -eu
target="${1:-$HOME/.cache/find-book/library}"
mkdir -p "$target"
/usr/bin/clang -O2 -mmacosx-version-min=13.0 -fobjc-arc -framework AppKit -framework CoreText -framework CoreGraphics "$(dirname "$0")/typeset.m" -o "$target/typeset.new"
mv "$target/typeset.new" "$target/typeset"
