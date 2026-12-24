"""Coordinate normalization, scaling, and strict bounds validation."""

from __future__ import annotations

from dataclasses import dataclass

from jarvis.models.actions import CoordSpace


class CoordinateOutOfBoundsError(ValueError):
    """Raised when a requested coordinate falls outside valid device bounds."""


@dataclass(frozen=True)
class CoordinateMapper:
    """Maps normalized [0..1000], scaled image, or physical coordinates to exact device pixels."""

    physical_width: int
    physical_height: int
    scaled_width: int
    scaled_height: int
    rotation: int = 0
    norm_scale: float = 1000.0

    def __post_init__(self) -> None:
        if self.physical_width <= 0 or self.physical_height <= 0:
            raise ValueError("Physical dimensions must be positive integers")
        if self.scaled_width <= 0 or self.scaled_height <= 0:
            raise ValueError("Scaled dimensions must be positive integers")
        if self.rotation not in (0, 90, 180, 270):
            raise ValueError(f"Unsupported rotation angle: {self.rotation}")

    @property
    def active_width(self) -> int:
        """Effective width in current display orientation."""
        return self.physical_height if self.rotation in (90, 270) else self.physical_width

    @property
    def active_height(self) -> int:
        """Effective height in current display orientation."""
        return self.physical_width if self.rotation in (90, 270) else self.physical_height

    @property
    def scale_x(self) -> float:
        return self.scaled_width / self.active_width

    @property
    def scale_y(self) -> float:
        return self.scaled_height / self.active_height

    def to_physical(
        self,
        x: float,
        y: float,
        coord_space: CoordSpace = "normalized",
    ) -> tuple[int, int]:
        """Convert coordinates in the given space into validated physical pixels."""
        w = self.active_width
        h = self.active_height

        if coord_space == "normalized":
            if not (0.0 <= x <= self.norm_scale and 0.0 <= y <= self.norm_scale):
                raise CoordinateOutOfBoundsError(
                    f"Normalized coordinate ({x}, {y}) outside [0, {self.norm_scale}]"
                )
            px = round((x / self.norm_scale) * (w - 1))
            py = round((y / self.norm_scale) * (h - 1))
        elif coord_space == "scaled":
            if not (0.0 <= x <= self.scaled_width and 0.0 <= y <= self.scaled_height):
                raise CoordinateOutOfBoundsError(
                    f"Scaled coordinate ({x}, {y}) outside [0, {self.scaled_width}]x[0, {self.scaled_height}]"
                )
            px = round(x / self.scale_x)
            py = round(y / self.scale_y)
        elif coord_space == "physical":
            if not (0.0 <= x < w and 0.0 <= y < h):
                raise CoordinateOutOfBoundsError(
                    f"Physical coordinate ({x}, {y}) outside [0, {w})x[0, {h})"
                )
            px = round(x)
            py = round(y)
        else:
            raise ValueError(f"Unsupported coord_space: {coord_space}")

        # Clamp rounding edge case (e.g. scaled_width exact boundary) after strict validation
        px = max(0, min(w - 1, px))
        py = max(0, min(h - 1, py))
        return px, py

    def to_normalized(self, px: int, py: int) -> tuple[float, float]:
        """Convert physical pixels into [0..1000] normalized coordinates."""
        w = self.active_width
        h = self.active_height
        if not (0 <= px < w and 0 <= py < h):
            raise CoordinateOutOfBoundsError(
                f"Physical coordinate ({px}, {py}) outside [0, {w})x[0, {h})"
            )
        nx = round((px / max(1, w - 1)) * self.norm_scale, 2)
        ny = round((py / max(1, h - 1)) * self.norm_scale, 2)
        return nx, ny
