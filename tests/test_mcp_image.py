"""Exercise MCP 2.x result conversion, not just AtomicControlService dictionaries."""

import base64
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from jarvis.brain.mcp_client import MCPControlClient
from jarvis.config import JarvisSettings
from jarvis.mcp_server.server import create_mcp_server


@pytest.mark.parametrize("phone", [True, False])
async def test_mcp_screen_tools_roundtrip(phone):
    settings = JarvisSettings(_env_file=None, driver="mock", phone_keys=phone)
    server, _ = create_mcp_server(settings)
    assert len(await server.list_tools()) == 11
    client = MCPControlClient()
    for name in ("get_screen", "wait_for_screen_settle"):
        args = {} if name == "get_screen" else {"max_wait_ms": 100}
        result = await server.call_tool(name, args)
        assert [b.type for b in result.content] == (["text", "image"] if phone else ["text"])
        meta = json.loads(result.content[0].text)
        assert meta == result.structured_content
        frame = meta.get("screen", meta)
        if phone:
            assert "image_base64" not in frame
            image = result.content[1]
            assert image.mime_type == frame["mime_type"]
            assert image.data not in result.content[0].text
            with Image.open(io.BytesIO(base64.b64decode(image.data, validate=True))) as decoded:
                assert decoded.size == (frame["scaled_width"], frame["scaled_height"])
                decoded.verify()
        else:
            assert frame["image_base64"]

        # In-process protocol session, camel-case compatibility, and JSON text fallback.
        for reply in (
            result,
            SimpleNamespace(structuredContent=meta, content=result.content),
            SimpleNamespace(content=result.content),
        ):
            client._session = SimpleNamespace(call_tool=AsyncMock(return_value=reply))
            if name == "get_screen":
                capture = await client.get_screen()
            else:
                capture, changed = await client.wait_for_screen_settle()
                assert changed == meta["changed"]
            assert capture.dhash == frame["dhash"]
            assert capture.image_base64 == (result.content[1].data if phone else frame["image_base64"])
        if phone:
            assert "image_base64" not in json.dumps(result.structured_content)
