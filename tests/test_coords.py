"""Unit tests for CoordinateMapper normalization, rotation, and bounds checks."""

import pytest

from jarvis.executor.coords import CoordinateMapper, CoordinateOutOfBoundsError


def test_normalized_to_physical_portrait() -> None:
    mapper = CoordinateMapper(
        physical_width=1080,
        physical_height=2400,
        scaled_width=540,
        scaled_height=1200,
        rotation=0,
    )
    assert mapper.to_physical(0, 0, "normalized") == (0, 0)
    assert mapper.to_physical(1000, 1000, "normalized") == (1079, 2399)
    px, py = mapper.to_physical(500, 500, "normalized")
    assert px == 540
    assert py == 1200


def test_scaled_and_physical_spaces() -> None:
    mapper = CoordinateMapper(1080, 2400, 540, 1200, rotation=0)
    assert mapper.to_physical(270, 600, "scaled") == (540, 1200)
    assert mapper.to_physical(100, 200, "physical") == (100, 200)


def test_rotation_swaps_active_dimensions() -> None:
    mapper = CoordinateMapper(1080, 2400, 1200, 540, rotation=90)
    assert mapper.active_width == 2400
    assert mapper.active_height == 1080
    assert mapper.to_physical(1000, 1000, "normalized") == (2399, 1079)


@pytest.mark.parametrize(
    ("x", "y", "space"),
    [
        (-1, 500, "normalized"),
        (1001, 500, "normalized"),
        (500, -0.1, "normalized"),
        (1080, 100, "physical"),
        (100, 2400, "physical"),
        (541, 100, "scaled"),
    ],
)
def test_out_of_bounds_raises(x: float, y: float, space: str) -> None:
    mapper = CoordinateMapper(1080, 2400, 540, 1200)
    with pytest.raises(CoordinateOutOfBoundsError):
        mapper.to_physical(x, y, space)  # type: ignore[arg-type]


def test_roundtrip_normalized() -> None:
    mapper = CoordinateMapper(1080, 2400, 540, 1200)
    nx, ny = mapper.to_normalized(540, 1200)
    px, py = mapper.to_physical(nx, ny, "normalized")
    assert abs(px - 540) <= 1
    assert abs(py - 1200) <= 1
