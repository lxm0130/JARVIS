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
  *) echo "bash deploy/termux.sh install|start|stop|restart|status|check|boot-on|boot-off"; exit 2 ;;
esac
