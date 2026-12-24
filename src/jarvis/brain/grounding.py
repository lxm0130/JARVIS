"""GUI Grounding provider extension point (e.g. UI-TARS, OS-Atlas, Qwen-VL Grounding)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from jarvis.models.screen import ScreenCapture


@dataclass(frozen=True)
class GroundingResult:
    x: float
    y: float
    confidence: float = 1.0
    provider: str = "passthrough"


class GroundingProvider(ABC):
    """Resolves a natural-language UI target description into normalized [0..1000] coordinates."""

    @abstractmethod
    async def locate(
        self,
        screen: ScreenCapture,
        target_description: str,
        fallback_xy: tuple[float, float] | None = None,
    ) -> GroundingResult | None:
        """Return grounded normalized coordinates for `target_description`."""


class PassthroughGrounding(GroundingProvider):
    """Default grounding adapter that uses coordinates already predicted by the main VLM."""

    async def locate(
        self,
        screen: ScreenCapture,
        target_description: str,
        fallback_xy: tuple[float, float] | None = None,
    ) -> GroundingResult | None:
        del screen, target_description
        if fallback_xy is None:
            return None
        return GroundingResult(x=fallback_xy[0], y=fallback_xy[1], confidence=1.0, provider="passthrough")
