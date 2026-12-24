"""Brain layer: MCP Client, VLM/Grounding providers, Fast-Path router, and Agent loop."""

from jarvis.brain.agent import AgentOrchestrator, AgentRunResult
from jarvis.brain.fast_path import FastPathRouter
from jarvis.brain.grounding import GroundingProvider, GroundingResult, PassthroughGrounding
from jarvis.brain.mcp_client import ControlClient, InProcessControlClient, MCPControlClient
from jarvis.brain.vlm_provider import OpenAICompatibleVLMProvider, PlannedStep, VLMProvider

__all__ = [
    "AgentOrchestrator",
    "AgentRunResult",
    "ControlClient",
    "FastPathRouter",
    "GroundingProvider",
    "GroundingResult",
    "InProcessControlClient",
    "MCPControlClient",
    "OpenAICompatibleVLMProvider",
    "PlannedStep",
    "PassthroughGrounding",
    "VLMProvider",
]
