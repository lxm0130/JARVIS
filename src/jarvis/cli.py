"""Unified CLI for JARVIS MCP Server, Vision Agent, diagnostics, and calibration."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from jarvis.brain.agent import AgentOrchestrator
from jarvis.brain.mcp_client import InProcessControlClient, MCPControlClient
from jarvis.brain.vlm_provider import OpenAICompatibleVLMProvider
from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.root_executor import RootExecutor
from jarvis.mcp_server.server import create_mcp_server, run_server

app = typer.Typer(help="JARVIS: Root Android Atomic Control MCP Server & Vision Agent")
console = Console()
err_console = Console(stderr=True)


@app.command()
def serve(
    driver: str | None = typer.Option(None, help="Driver: mock | adb | daemon"),
    transport: str | None = typer.Option(None, help="MCP transport: stdio | streamable-http"),
    host: str | None = typer.Option(None, help="Bind host for streamable-http"),
    port: int | None = typer.Option(None, help="Bind port for streamable-http"),
    serial: str | None = typer.Option(None, help="ADB device serial (e.g. 192.168.1.157:5555)"),
    with_agent: bool = typer.Option(False, help="Run autonomous agent worker consuming Mobile PWA messages"),
    no_hub: bool = typer.Option(False, help="Disable Mobile PWA Session Hub web UI"),
) -> None:
    """Start the JARVIS atomic control MCP Server (and optional Mobile PWA Interaction Box)."""
    settings = JarvisSettings()
    if driver:
        settings.driver = driver  # type: ignore[assignment]
    if transport:
        settings.mcp_transport = transport  # type: ignore[assignment]
    if host:
        settings.mcp_host = host
    if port:
        settings.mcp_port = port
    if serial:
        settings.adb_serial = serial
    if no_hub:
        settings.hub_enabled = False

    # Never write non-JSON-RPC logs to stdout in stdio transport mode
    target_console = err_console if settings.mcp_transport == "stdio" else console
    target_console.print(
        f"[bold green]Starting JARVIS MCP Server[/bold green] "
        f"driver={settings.driver} transport={settings.mcp_transport} "
        f"bind={settings.mcp_host}:{settings.mcp_port} hub={settings.hub_enabled} agent_worker={with_agent}"
    )
    if settings.hub_enabled:
        hub_host = settings.hub_host if settings.mcp_transport == "stdio" else settings.mcp_host
        hub_port = settings.hub_port if settings.mcp_transport == "stdio" else settings.mcp_port
        token_qs = f"?token={settings.mcp_auth_token}" if settings.mcp_auth_token else ""
        target_console.print(
            f"[bold cyan]Mobile PWA Interaction Box:[/bold cyan] http://{hub_host}:{hub_port}/{token_qs}"
        )
    run_server(settings, with_agent_worker=with_agent)


@app.command()
def doctor(
    serial: str | None = typer.Option(None, help="ADB serial (USB or ip:port)"),
    adb_path: str | None = typer.Option(None, help="Path to adb executable"),
) -> None:
    """Check ADB connectivity, display resolution, rotation, Root access, and SELinux state."""
    settings = JarvisSettings()
    executor = RootExecutor(
        adb_path=adb_path or settings.adb_path,
        serial=serial or settings.adb_serial,
        use_root=settings.use_root,
    )
    drv = AdbRootDriver(executor=executor)

    async def _probe() -> None:
        info = await drv.get_device_info()
        fg = await drv.get_foreground()
        table = Table(title="JARVIS Android Device Doctor")
        table.add_column("Property", style="cyan")
        table.add_column("Value", style="white")
        table.add_row("Serial", info.serial)
        table.add_row("Model", info.model)
        table.add_row("Android Version", f"{info.android_version} (API {info.api_level})")
        table.add_row("Physical Resolution", f"{info.physical_width} x {info.physical_height}")
        table.add_row("Rotation", f"{info.rotation} deg")
        table.add_row("Root Available (su)", "YES (uid=0)" if info.root_available else "NO")
        table.add_row("SELinux Mode", info.selinux_mode)
        table.add_row("Foreground", f"{fg.package} / {fg.activity}")
        console.print(table)

    asyncio.run(_probe())


@app.command()
def run(
    goal: str = typer.Argument(..., help="Natural-language goal to execute on the Android device"),
    mcp_url: str | None = typer.Option(None, help="Remote MCP Streamable HTTP URL (e.g. http://127.0.0.1:8765/mcp)"),
    in_process: bool = typer.Option(False, help="Run against in-process AtomicControlService instead of remote MCP"),
    driver: str | None = typer.Option(None, help="Override driver when --in-process is used (mock|adb)"),
    max_steps: int | None = typer.Option(None, help="Override max steps"),
) -> None:
    """Run the JARVIS visual agent loop to accomplish a goal."""
    settings = JarvisSettings()
    if driver:
        settings.driver = driver  # type: ignore[assignment]
    if max_steps:
        settings.max_steps = max_steps

    vlm = OpenAICompatibleVLMProvider(
        api_key=settings.vlm_api_key,
        model=settings.vlm_model,
        base_url=settings.vlm_base_url,
        timeout=settings.vlm_timeout_seconds,
    )

    async def _execute() -> None:
        if in_process:
            _, service = create_mcp_server(settings)
            client = InProcessControlClient(service)
        else:
            url = mcp_url or f"http://{settings.mcp_host}:{settings.mcp_port}/mcp"
            client = MCPControlClient(
                transport="streamable-http",
                url=url,
                auth_token=settings.mcp_auth_token,
            )

        async with client:
            orchestrator = AgentOrchestrator(
                client=client,
                vlm=vlm,
                max_steps=settings.max_steps,
                stuck_threshold=settings.stuck_threshold,
                min_dhash_diff=settings.min_dhash_diff,
                post_action_wait_ms=settings.post_action_wait_ms,
                enable_fast_path=settings.enable_fast_path,
            )
            result = await orchestrator.run(goal)
            console.print_json(json.dumps(result.__dict__, ensure_ascii=False, default=str))

    asyncio.run(_execute())


@app.command()
def snapshot(
    output: Annotated[Path, typer.Option(help="Path to save captured screenshot")] = Path("captures/screen.jpg"),
    serial: str | None = typer.Option(None, help="ADB serial"),
) -> None:
    """Take a single guarded screenshot and print resolution, scale, and dHash."""
    import base64

    settings = JarvisSettings()
    if serial:
        settings.adb_serial = serial
    _, service = create_mcp_server(settings)

    async def _snap() -> None:
        data = await service.get_screen()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(base64.b64decode(data["image_base64"]))
        meta = {k: v for k, v in data.items() if k != "image_base64"}
        meta["saved_to"] = str(output)
        console.print_json(json.dumps(meta, ensure_ascii=False))

    asyncio.run(_snap())


if __name__ == "__main__":
    app()
