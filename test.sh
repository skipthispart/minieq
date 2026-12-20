#!/usr/bin/env bash
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SRC"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 was not found. Install Python 3 first." >&2
  exit 1
fi

if ! python3 -c 'import numpy, scipy' >/dev/null 2>&1; then
  cat >&2 <<'MSG'
Missing test dependencies (numpy, scipy).
Install them with one of:
  Debian/Ubuntu : sudo apt install python3-numpy python3-scipy python3-tk pulseaudio-utils
  Fedora        : sudo dnf install python3-numpy python3-scipy python3-tkinter pulseaudio-utils
  Arch          : sudo pacman -S python-numpy python-scipy tk libpulse
MSG
  exit 1
fi

exec python3 -m unittest discover -s tests -v "$@"
