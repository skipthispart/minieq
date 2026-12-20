#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${MINIEQ_REPO_URL:-https://github.com/skipthispart/minieq.git}"
TARBALL_URL="${MINIEQ_TARBALL_URL:-https://github.com/skipthispart/minieq/archive/refs/heads/main.tar.gz}"

DATA="${XDG_DATA_HOME:-$HOME/.local/share}/minieq"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
err() { printf '\033[1;31m!!\033[0m %s\n' "$*" >&2; }

install_deps() {
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update
    sudo apt-get install -y python3 python3-numpy python3-scipy python3-tk pulseaudio-utils
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y python3 python3-numpy python3-scipy python3-tkinter pulseaudio-utils
  elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm python python-numpy python-scipy tk libpulse
  elif command -v zypper >/dev/null 2>&1; then
    sudo zypper install -y python3 python3-numpy python3-scipy python3-tk pulseaudio-utils
  else
    err "No supported package manager found. Install the dependencies manually."
    exit 1
  fi
}

deps_ok() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -c 'import numpy, scipy, tkinter' >/dev/null 2>&1 || return 1
  command -v pactl >/dev/null 2>&1 || return 1
  if command -v ldconfig >/dev/null 2>&1 \
      && ldconfig -p 2>/dev/null | grep 'libpulse-simple\.so\.0' >/dev/null; then
    return 0
  fi
  command -v parec >/dev/null 2>&1 || command -v pacat >/dev/null 2>&1
}

if [ "${1:-}" = "--no-deps" ]; then
  say "Skipping dependency installation (--no-deps)"
elif deps_ok; then
  say "Dependencies already available"
else
  say "Installing dependencies"
  install_deps
fi

SCRIPT_PATH="${BASH_SOURCE[0]:-}"
SRC=""
if [ -n "$SCRIPT_PATH" ]; then
  SCRIPT_DIR="$(cd "$(dirname "$SCRIPT_PATH")" 2>/dev/null && pwd || true)"
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/main.py" ] \
      && [ -d "$SCRIPT_DIR/minieq" ]; then
    SRC="$SCRIPT_DIR"
  fi
fi

if [ -z "$SRC" ]; then
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  say "Downloading MiniEQ from $REPO_URL"
  if command -v git >/dev/null 2>&1 \
      && git clone --depth 1 -q "$REPO_URL" "$TMP/minieq" 2>/dev/null; then
    SRC="$TMP/minieq"
  else
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL "$TARBALL_URL" | tar -xz -C "$TMP"
    elif command -v wget >/dev/null 2>&1; then
      wget -qO- "$TARBALL_URL" | tar -xz -C "$TMP"
    else
      err "git or curl/wget is required to download MiniEQ."
      exit 1
    fi
    SRC="$TMP/minieq-main"
  fi
  if [ ! -f "$SRC/main.py" ] || [ ! -d "$SRC/minieq" ]; then
    err "Could not download the MiniEQ repository."
    exit 1
  fi
fi

say "Copying files to $DATA"
mkdir -p "$DATA/minieq" "$BIN_DIR" "$APPS_DIR"
install -m 755 "$SRC/main.py" "$DATA/main.py"
install -m 644 "$SRC/minieq/"*.py "$DATA/minieq/"

say "Creating launcher $BIN_DIR/minieq"
cat > "$BIN_DIR/minieq" <<EOF
#!/usr/bin/env bash
exec python3 "$DATA/main.py" "\$@"
EOF
chmod 755 "$BIN_DIR/minieq"

say "Registering desktop entry"
sed "s|@EXEC@|$BIN_DIR/minieq|g" "$SRC/packaging/minieq.desktop" > "$APPS_DIR/minieq.desktop"
chmod 644 "$APPS_DIR/minieq.desktop"
command -v update-desktop-database >/dev/null 2>&1 \
  && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

say "Done. Open MiniEQ from your app menu or run: minieq"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) err "$BIN_DIR is not in PATH. Add: export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
