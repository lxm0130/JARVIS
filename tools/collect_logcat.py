"""Read-only targeted logcat collection script for ADB debugging."""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from jarvis.config import JarvisSettings


def main() -> int:
    settings = JarvisSettings()
    parser = argparse.ArgumentParser(description="Collect recent filtered Android logcat output (read-only).")
    parser.add_argument("--adb", default=settings.adb_path)
    parser.add_argument("--serial", default=settings.adb_serial)
    parser.add_argument("--lines", type=int, default=300, help="Number of recent log lines to dump")
    parser.add_argument("--filter", default="", help="Optional case-insensitive substring filter (e.g. ActivityTaskManager)")
    parser.add_argument("--out", type=Path, default=None, help="Output file path (defaults to logs/logcat_<timestamp>.log)")
    args = parser.parse_args()

    cmd = [args.adb]
    if args.serial:
        cmd.extend(["-s", args.serial])
    cmd.extend(["logcat", "-d", "-t", str(args.lines), "-v", "time"])

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0:
        print(f"[!] logcat failed: {proc.stderr}", file=sys.stderr)
        return proc.returncode

    lines = proc.stdout.splitlines()
    if args.filter:
        needle = args.filter.lower()
        lines = [line for line in lines if needle in line.lower()]

    out_path = args.out or Path("logs") / f"logcat_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved {len(lines)} logcat lines to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
