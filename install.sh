#!/bin/sh
# Install for the current user. Run with --uninstall to remove.
set -eu

name=nemo-folder-layouts.py
dest="${XDG_DATA_HOME:-$HOME/.local/share}/nemo-python/extensions"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$dest/$name"
    echo "Removed. Your saved layouts are still in ${XDG_CONFIG_HOME:-$HOME/.config}/nemo-folder-layouts"
else
    mkdir -p "$dest"
    cp "$(dirname "$0")/$name" "$dest/$name"
    echo "Installed to $dest"
fi
echo "Restart Nemo to apply: nemo -q (this closes open Nemo windows)"
