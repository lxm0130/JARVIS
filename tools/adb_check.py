"""Standalone ADB & Root health check script (read-only, non-invasive)."""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys

from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.root_executor import RootExecutor


def list_adb_devices(adb_path: str) -> str:
    proc = subprocess.run([adb_path, "devices", "-l"], capture_output=True, text=True, check=False)
    return proc.stdout.strip() or proc.stderr.strip()


def connect_remote_adb(adb_path: str, endpoint: str) -> str:
    proc = subprocess.run([adb_path, "connect", endpoint], capture_output=True, text=True, check=False)
    return (proc.stdout + "\n" + proc.stderr).strip()


async def main() -> int:
    settings = JarvisSettings()
    parser = argparse.ArgumentParser(description="Check ADB devices, resolution, rotation, and Root channel.")
    parser.add_argument("--adb", default=settings.adb_path, help="Path to adb binary")
    parser.add_argument("--serial", default=settings.adb_serial, help="Target serial (USB or ip:port)")
    parser.add_argument("--connect", default=None, help="Optional remote ADB endpoint to connect first (ip:port)")
    args = parser.parse_args()

    if args.connect:
        print(f"[*] Connecting to remote ADB: {args.connect}")
        print(connect_remote_adb(args.adb, args.connect))
        args.serial = args.serial or args.connect

    print("[*] adb devices -l:")
    devices_out = list_adb_devices(args.adb)
    print(devices_out)

    if "unauthorized" in devices_out:
        print("\n[!] Device is unauthorized. Please accept the RSA USB debugging prompt on the phone screen.")
        return 2

    executor = RootExecutor(adb_path=args.adb, serial=args.serial, use_root=settings.use_root)
    driver = AdbRootDriver(executor=executor)

    try:
        info = await driver.get_device_info()
        fg = await driver.get_foreground()
    except Exception as exc:
        print(f"\n[!] Failed to inspect device: {exc}")
        return 1

    print("\n=== Device Summary ===")
    print(f"Serial       : {info.serial}")
    print(f"Model        : {info.model}")
    print(f"Android      : {info.android_version} (API {info.api_level})")
    print(f"Resolution   : {info.physical_width} x {info.physical_height}")
    print(f"Rotation     : {info.rotation} deg")
    print(f"Root (su)    : {'OK (uid=0)' if info.root_available else 'UNAVAILABLE'}")
    print(f"SELinux      : {info.selinux_mode}")
    print(f"Foreground   : {fg.package} / {fg.activity}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
