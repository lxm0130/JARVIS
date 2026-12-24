"""Multimodal Vision-Language Model providers (OpenAI / OpenRouter compatible)."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any, Literal

from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from jarvis.brain.prompts import SYSTEM_PROMPT
from jarvis.models.screen import ForegroundInfo, ScreenCapture


class PlannedStep(BaseModel):
    """Structured next-action output produced by the VLM planner."""

    thought: str = ""
    intent_summary: str = ""
    risk_level: Literal["low", "medium", "high"] = "low"
    action: Literal["tap", "swipe", "input_text", "keyevent", "start_activity", "wait", "done"]
    args: dict[str, Any] = Field(default_factory=dict)


class VLMProvider(ABC):
    """Abstract interface for visual planning models."""

    @abstractmethod
    async def plan_next_step(
        self,
        goal: str,
        screen: ScreenCapture,
        foreground: ForegroundInfo,
        history: list[dict[str, Any]],
        feedback: str = "",
    ) -> PlannedStep:
        """Inspect current screenshot and trajectory, then return the next atomic action."""


_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_planned_step(raw_content: str) -> PlannedStep:
    """Extract and validate JSON output even if wrapped in markdown fences."""
    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = _JSON_BLOCK_RE.search(cleaned)
        if not match:
            raise ValueError(f"VLM did not return valid JSON: {raw_content[:200]}") from None
        data = json.loads(match.group(0))
    return PlannedStep.model_validate(data)


class OpenAICompatibleVLMProvider(VLMProvider):
    """OpenAI / OpenRouter / vLLM compatible multimodal vision planner."""

    def __init__(
        self,
        api_key: str,
        model: str = "openai/gpt-4o-mini",
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float = 60.0,
    ) -> None:
        if not api_key:
            raise ValueError("JARVIS_VLM_API_KEY is required for OpenAICompatibleVLMProvider")
        self.model = model
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout)

    async def plan_next_step(
        self,
        goal: str,
        screen: ScreenCapture,
        foreground: ForegroundInfo,
        history: list[dict[str, Any]],
        feedback: str = "",
    ) -> PlannedStep:
        recent_history = history[-6:]
        user_text = (
            f"Goal: {goal}\n"
            f"Foreground: package={foreground.package}, activity={foreground.activity}\n"
            f"Screen: physical={screen.physical_width}x{screen.physical_height}, "
            f"scaled={screen.scaled_width}x{screen.scaled_height}, rotation={screen.rotation}\n"
            f"Recent history: {json.dumps(recent_history, ensure_ascii=False)}\n"
        )
        if feedback:
            user_text += f"Feedback from last step: {feedback}\n"
        user_text += "Output the next single atomic action as strict JSON."

        data_url = f"data:{screen.mime_type};base64,{screen.image_base64}"
        response = await self.client.chat.completions.create(
            model=self.model,
            temperature=0.1,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        {"type": "image_url", "image_url": {"url": data_url, "detail": "high"}},
                    ],
                },
            ],
        )
        content = response.choices[0].message.content or ""
        return parse_planned_step(content)
