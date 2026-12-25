#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
state="$HOME/.local/state/jarvis"
boot="$HOME/.termux/boot/50-jarvis"
python="$state/venv/bin/python"
case "${1:-help}" in
  install)
    [[ $(id -u) != 0 && -n ${PREFIX:-} ]] && command -v pkg >/dev/null || {
      echo "Run as the regular Termux user." >&2; exit 1; }
    mkdir -p "$state"
    chmod 700 "$state"
    pkg install -y python python-pip python-pillow python-cryptography maturin rust clang make pkg-config libffi openssl curl tar
    python -m venv --system-site-packages "$state/venv"
    export PATH="$state/venv/bin:$PATH" CARGO_BUILD_JOBS=2
    "$python" -m pip install 'setuptools>=69' wheel
    # Termux ships the native maturin CLI without its Python PEP 517 backend.
    backend="$state/maturin-1.17.0"
    if ! "$python" -c 'import maturin' 2>/dev/null; then
      archive="$state/maturin-1.17.0.tar.gz"
      curl -fsSL --retry 3 https://files.pythonhosted.org/packages/source/m/maturin/maturin-1.17.0.tar.gz -o "$archive"
      echo "6e87a58a05273777d737c76bf2a49af8fb7cfb9520b86f65cefc1791aea01279  $archive" | sha256sum -c -
      tar -xzf "$archive" -C "$state" maturin-1.17.0/maturin
    fi
    PYTHONPATH="$backend" "$python" -m pip install --no-build-isolation 'pydantic>=2.12,<3' jiter rpds-py
    "$python" -m pip install -e "$root"
    "$python" -m jarvis.cli serve --help >/dev/null
    "$python" "$root/deploy/standalone.py" init
    ;;
  vision-install)
    [[ -x "$python" && $(uname -o) == Android ]] || { echo "Run install on Termux first"; exit 1; }
    command -v ffmpeg >/dev/null || pkg install -y ffmpeg
    ffmpeg -version | sed -n '1p'
    echo "Set JARVIS_VISION_MODE=hybrid in $state/.env and restart when idle."
    ;;
  cli-install)
    [[ -x "$python" && $(uname -o) == Android && $(uname -m) == aarch64 ]] || {
      echo "Requires installed JARVIS on ARM64 Termux"; exit 1; }
    command -v codex >/dev/null || pkg install -y codex
    mkdir -p "$state/bin"
    if [[ ! -x "$state/bin/agy" ]]; then
      tmp=$(mktemp -d "$state/cli.XXXXXXXX")
      curl -fsSL --retry 3 https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.4-4620199824064512/android-arm/cli_android_arm64.tar.gz -o "$tmp/agy.tgz"
      echo "9aa1b708783fe366e88b275c5bcfad0be29860e1b21bdb5e2e785a883f5af02bfed51e62b6fb4e79cd47af617ccbfa8974096efde271b38125ba9bd1d51651fc  $tmp/agy.tgz" | sha512sum -c -
      tar -xOzf "$tmp/agy.tgz" antigravity > "$tmp/agy"
      chmod 700 "$tmp/agy"
      mv "$tmp/agy" "$state/bin/agy"
      rm -- "$tmp/agy.tgz"
      rmdir "$tmp"
    fi
    codex --version
    "$state/bin/agy" --version
    echo "Restart JARVIS when idle."
    ;;
  boot-on)
    [[ -x "$python" && -f "$state/.env" ]] || { echo "Run install first"; exit 1; }
    mkdir -p "$(dirname "$boot")"
    if [[ -e "$boot" ]] && ! grep -qx '# JARVIS standalone' "$boot"; then
      echo "Unmanaged boot file: $boot"; exit 1
    fi
    {
      echo '#!/data/data/com.termux/files/usr/bin/bash'
      echo '# JARVIS standalone'
      printf 'exec bash %q start\n' "$root/deploy/termux.sh"
    } > "$boot"
    chmod 700 "$boot"
    echo "Hook installed. Install and open Termux:Boot once."
    ;;
  boot-off)
    if [[ -f "$boot" ]] && grep -qx '# JARVIS standalone' "$boot"; then
      rm -- "$boot"
    fi
    ;;
  start|stop|status|restart|check)
    [[ -x "$python" ]] || { echo "Run install first"; exit 1; }
    exec "$python" "$root/deploy/standalone.py" "$1"
    ;;
  *) echo "bash deploy/termux.sh install|cli-install|vision-install|start|stop|restart|status|check|boot-on|boot-off"; exit 2 ;;
esac
