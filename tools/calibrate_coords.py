"""Screen coordinate calibration & visual grid verification tool.

Captures a live screenshot, draws a [0..1000] normalized coordinate grid overlay,
and optionally executes a verified single-step tap with marker annotation.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.coords import CoordinateMapper
from jarvis.executor.root_executor import RootExecutor


def draw_calibration_grid(
    image: Image.Image,
    marker_norm: tuple[float, float] | None = None,
) -> Image.Image:
    canvas = image.copy().convert("RGB")
    draw = ImageDraw.Draw(canvas)
    w, h = canvas.size

    for step in range(100, 1000, 100):
        x = round((step / 1000.0) * (w - 1))
        y = round((step / 1000.0) * (h - 1))
        draw.line([(x, 0), (x, h)], fill=(0, 220, 255), width=1)
        draw.line([(0, y), (w, y)], fill=(0, 220, 255), width=1)
        draw.text((x + 4, 8), str(step), fill=(255, 255, 0))
        draw.text((8, y + 4), str(step), fill=(255, 255, 0))

    if marker_norm is not None:
        mx = round((marker_norm[0] / 1000.0) * (w - 1))
        my = round((marker_norm[1] / 1000.0) * (h - 1))
        r = 16
        draw.ellipse([(mx - r, my - r), (mx + r, my + r)], outline=(255, 40, 40), width=4)
        draw.line([(mx - r - 8, my), (mx + r + 8, my)], fill=(255, 40, 40), width=2)
        draw.line([(mx, my - r - 8), (mx, my + r + 8)], fill=(255, 40, 40), width=2)
        draw.text((mx + r + 6, my - 10), f"({marker_norm[0]:.0f},{marker_norm[1]:.0f})", fill=(255, 80, 80))

    return canvas


async def main() -> int:
    settings = JarvisSettings()
    parser = argparse.ArgumentParser(description="Capture screen with [0..1000] grid and test coordinate mapping.")
    parser.add_argument("--adb", default=settings.adb_path)
    parser.add_argument("--serial", default=settings.adb_serial)
    parser.add_argument("--out", type=Path, default=Path("captures/calibration_grid.png"))
    parser.add_argument("--tap", nargs=2, type=float, metavar=("NORM_X", "NORM_Y"), help="Optional normalized [0..1000] tap test")
    args = parser.parse_args()

    executor = RootExecutor(adb_path=args.adb, serial=args.serial, use_root=settings.use_root)
    driver = AdbRootDriver(executor=executor)

    screen = await driver.get_screen()
    img = Image.open(io.BytesIO(base64.b64decode(screen.image_base64)))
    mapper = CoordinateMapper(
        physical_width=screen.physical_width,
        physical_height=screen.physical_height,
        scaled_width=screen.scaled_width,
        scaled_height=screen.scaled_height,
        rotation=0,
    )

    marker = (args.tap[0], args.tap[1]) if args.tap else None
    annotated = draw_calibration_grid(img, marker_norm=marker)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    annotated.save(args.out)

    print(f"Physical : {screen.physical_width}x{screen.physical_height} (rotation={screen.rotation} deg)")
    print(f"Scaled   : {screen.scaled_width}x{screen.scaled_height} (scale={screen.scale_x:.3f}, {screen.scale_y:.3f})")
    print(f"Backend  : {screen.capture_backend} | dHash={screen.dhash}")
    print(f"Saved    : {args.out}")

    if marker is not None:
        px, py = mapper.to_physical(marker[0], marker[1], coord_space="normalized")
        print(f"[*] Executing calibration tap: norm=({marker[0]}, {marker[1]}) -> physical=({px}, {py})")
        res = await driver.tap(marker[0], marker[1], coord_space="normalized")
        print(f"Result   : ok={res.ok} status={res.status} msg={res.message}")

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
