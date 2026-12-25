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
from jarvis.brain.model_registry import ModelRegistry
from jarvis.config import JarvisSettings
from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.daemon_server import run_daemon_server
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
def models() -> None:
    """List selectable brain model profiles (OpenRouter, direct Gemini, Codex CLI, Antigravity)."""
    settings = JarvisSettings()
    registry = ModelRegistry.from_settings(settings)
    active_id = registry.resolve_initial_model_id()

    table = Table(title="JARVIS Selectable Model Profiles")
    table.add_column("Active", style="green", justify="center")
    table.add_column("Profile ID", style="cyan")
    table.add_column("Label", style="white")
    table.add_column("Provider / Backend", style="magenta")
    table.add_column("Model", style="yellow")
    table.add_column("Status")

    for item in registry.list_public_info():
        mark = "★" if item.id == active_id else ""
        status = "[green]READY[/green]" if item.available else f"[red]{item.unavailable_reason}[/red]"
        table.add_row(mark, item.id, item.label, f"{item.provider} ({item.backend})", item.model, status)
    console.print(table)


@app.command()
def run(
    goal: str = typer.Argument(..., help="Natural-language goal to execute on the Android device"),
    model: str | None = typer.Option(
        None,
        help="Model profile ID (e.g. gemini-helium, codex-default) or any OpenRouter slug (`openrouter:provider/model`)",
    ),
    mcp_url: str | None = typer.Option(None, help="Remote MCP Streamable HTTP URL (e.g. http://127.0.0.1:8765/mcp)"),
    in_process: bool = typer.Option(False, help="Run against in-process AtomicControlService instead of remote MCP"),
    driver: str | None = typer.Option(None, help="Override driver when --in-process is used (mock|adb)"),
    max_steps: int | None = typer.Option(None, help="Override max steps"),
) -> None:
    """Run the JARVIS visual agent loop (or Codex / Antigravity CLI) to accomplish a goal."""
    settings = JarvisSettings()
    if driver:
        settings.driver = driver  # type: ignore[assignment]
    if max_steps:
        settings.max_steps = max_steps

    registry = ModelRegistry.from_settings(settings)
    chosen_id = model or registry.resolve_initial_model_id()
    profile = registry.get_profile(chosen_id)
    if profile is None:
        raise typer.BadParameter(f"Unknown model profile '{chosen_id}'. Run `jarvis models` to see options.")

    async def _execute() -> None:
        if profile.backend in ("codex", "agy"):
            runner = registry.create_cli_runner(profile.id)
            cli_res = await runner.run(goal, model_label=profile.label)
            console.print_json(json.dumps(cli_res.__dict__, ensure_ascii=False, default=str))
            return

        vlm = registry.get_vlm_provider(profile.id)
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


@app.command()
def daemon(
    host: str = typer.Option("127.0.0.1", help="Bind host (use phone Tailscale IP 100.x.y.z in production)"),
    port: int = typer.Option(9009, help="Bind port for the on-device daemon"),
    token: str | None = typer.Option(None, help="Bearer token (defaults to JARVIS_DAEMON_TOKEN)"),
    driver: str = typer.Option("local", help="On-device driver mode: local | mock"),
    use_root: bool = typer.Option(True, help="Execute whitelisted Android actions with Root (su)"),
    screen_max_dim: int | None = typer.Option(None, help="Max scaled screenshot dimension"),
    screen_quality: int | None = typer.Option(None, help="JPEG compression quality (30..95)"),
) -> None:
    """Start the lightweight on-device Root REST daemon (eliminates wireless ADB port 5555)."""
    settings = JarvisSettings()
    resolved_token = token if token is not None else settings.daemon_token
    if driver not in ("local", "mock"):
        raise typer.BadParameter("driver must be 'local' or 'mock'")
    console.print(
        f"[bold green]Starting JARVIS On-Device Daemon[/bold green] "
        f"driver={driver} bind={host}:{port} root={use_root} auth={'enabled' if resolved_token else 'disabled'}"
    )
    run_daemon_server(
        host=host,
        port=port,
        auth_token=resolved_token,
        vision=settings,
        driver_mode=driver,  # type: ignore[arg-type]
        use_root=use_root,
        screen_max_dim=screen_max_dim or settings.screen_max_dim,
        screen_quality=screen_quality or settings.screen_quality,
    )


if __name__ == "__main__":
    app()
