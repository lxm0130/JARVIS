"""Optional voice audio transcription backend for `/api/voice` fallback."""

from __future__ import annotations

from abc import ABC, abstractmethod

import httpx


class VoiceTranscriber(ABC):
    """Transcribes uploaded audio clips into text instructions."""

    @abstractmethod
    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "voice.m4a",
        content_type: str = "audio/mp4",
    ) -> str:
        """Return transcribed text from raw audio bytes."""


class OpenAICompatibleVoiceTranscriber(VoiceTranscriber):
    """Posts audio to an OpenAI-compatible `/audio/transcriptions` endpoint (Whisper / Gemini proxy)."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "whisper-1",
        language: str = "zh",
        timeout: float = 45.0,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.language = language
        self.timeout = timeout

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "voice.m4a",
        content_type: str = "audio/mp4",
    ) -> str:
        url = f"{self.base_url}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        files = {"file": (filename, audio_bytes, content_type)}
        data = {"model": self.model}
        if self.language:
            data["language"] = self.language

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=headers, files=files, data=data)
            resp.raise_for_status()
            payload = resp.json()
            return str(payload.get("text", "")).strip()
