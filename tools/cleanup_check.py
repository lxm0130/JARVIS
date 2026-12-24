"""Post-debugging cleanup & security hygiene verification script.

Checks:
1. Lists and optionally removes all `adb forward` / `adb reverse` port rules.
2. Verifies SELinux remains Enforcing (never downgraded).
3. Verifies no temporary `/data/local/tmp/jarvis_*` residue remains.
4. Optionally disconnects remote TCP ADB sessions when debugging finishes.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

from jarvis.config import JarvisSettings


def _run(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def main() -> int:
    settings = JarvisSettings()
    parser = argparse.ArgumentParser(description="Audit and clean temporary ADB forwards, ports, and files.")
    parser.add_argument("--adb", default=settings.adb_path)
    parser.add_argument("--serial", default=settings.adb_serial)
    parser.add_argument("--remove-forwards", action="store_true", help="Remove all adb forward and reverse rules")
    parser.add_argument("--disconnect", action="store_true", help="Disconnect remote TCP ADB endpoint after checks")
    args = parser.parse_args()

    prefix = [args.adb] + (["-s", args.serial] if args.serial else [])

    if args.serial and ":" in args.serial:
        _run([args.adb, "connect", args.serial])

    print("=== 1. ADB Port Forward / Reverse Rules ===")
    _, fwd, _ = _run([*prefix, "forward", "--list"])
    _, rev, _ = _run([*prefix, "reverse", "--list"])
    print(f"Forward rules : {fwd or '(none)'}")
    print(f"Reverse rules : {rev or '(none)'}")
    if args.remove_forwards:
        _run([*prefix, "forward", "--remove-all"])
        _run([*prefix, "reverse", "--remove-all"])
        print("[+] Cleared all forward/reverse rules.")

    print("\n=== 2. SELinux Integrity Check ===")
    rc, se_out, se_err = _run([*prefix, "shell", "su -c getenforce"])
    print(f"SELinux mode  : {se_out if rc == 0 else se_err}")
    if se_out.lower() != "enforcing":
        print("[!] Warning: SELinux is not Enforcing (JARVIS never modifies SELinux).")

    print("\n=== 3. Temporary File Check (/data/local/tmp/jarvis_*) ===")
    _, tmp_out, _ = _run([*prefix, "shell", "ls -la /data/local/tmp/jarvis_* 2>/dev/null || true"])
    print(f"Temp files    : {tmp_out or '(none)'}")

    if args.disconnect and args.serial and ":" in args.serial:
        print(f"\n=== 4. Disconnecting Remote ADB ({args.serial}) ===")
        _, disc_out, _ = _run([args.adb, "disconnect", args.serial])
        print(disc_out)

    print("\n[OK] Cleanup audit finished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
