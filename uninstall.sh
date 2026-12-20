#!/usr/bin/env bash
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}/minieq"
BIN_FILE="$HOME/.local/bin/minieq"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP="$APPS_DIR/minieq.desktop"
LOCK_FILE="${XDG_RUNTIME_DIR:-/tmp}/minieq-$(id -u).lock"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }

if command -v pkill >/dev/null 2>&1 && pkill -TERM -f "$DATA/main.py" 2>/dev/null; then
  sleep 0.3
fi

if command -v pactl >/dev/null 2>&1; then
  if pactl list short sinks 2>/dev/null | grep 'MiniEQ' >/dev/null; then
    say "Restoring audio routing"
    CUR="$(pactl get-default-sink 2>/dev/null || true)"
    if [ "$CUR" = "MiniEQ" ]; then
      OTHER="$(pactl list short sinks | awk '$2!="MiniEQ"{print $2; exit}')"
      if [ -n "$OTHER" ]; then
        pactl set-default-sink "$OTHER" || true
        pactl list short sink-inputs | awk '{print $1}' | while read -r id; do
          [ -n "$id" ] && pactl move-sink-input "$id" "$OTHER" || true
        done
      fi
    fi
    pactl list short modules \
      | awk '/module-null-sink/ && /sink_name=MiniEQ/ {print $1}' \
      | while read -r mid; do
          [ -n "$mid" ] && pactl unload-module "$mid" || true
        done
  fi
fi

if [ -e "$DATA" ] || [ -e "$BIN_FILE" ] || [ -e "$DESKTOP" ]; then
  say "Removing files"
  rm -rf "$DATA"
  rm -f "$BIN_FILE" "$DESKTOP"
  if [ -d "$APPS_DIR" ] && command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
  fi
  rm -f "$LOCK_FILE"
  say "Removed."
else
  say "MiniEQ is not installed; no files to remove."
fi
