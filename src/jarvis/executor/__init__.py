"""Execution layer: coordinate mapping, RootExecutor, frame stream buffer, and device drivers."""

from jarvis.executor.adb_driver import AdbRootDriver
from jarvis.executor.base import DeviceDriver
from jarvis.executor.coords import CoordinateMapper, CoordinateOutOfBoundsError
from jarvis.executor.daemon_driver import OnDeviceDaemonDriver
from jarvis.executor.daemon_server import build_daemon_app, create_local_driver, run_daemon_server
from jarvis.executor.frame_stream import FrameStreamBuffer, FrameStreamProvider
from jarvis.executor.mock_driver import MockDriver
from jarvis.executor.root_executor import (
    LocalRootExecutor,
    RootAction,
    RootExecutor,
    RootSecurityError,
)
from jarvis.executor.scrcpy_stream import MJPEGFrameExtractor, ScrcpyFrameStream

__all__ = [
    "AdbRootDriver",
    "CoordinateMapper",
    "CoordinateOutOfBoundsError",
    "DeviceDriver",
    "FrameStreamBuffer",
    "FrameStreamProvider",
    "LocalRootExecutor",
    "MJPEGFrameExtractor",
    "MockDriver",
    "OnDeviceDaemonDriver",
    "RootAction",
    "RootExecutor",
    "RootSecurityError",
    "ScrcpyFrameStream",
    "build_daemon_app",
    "create_local_driver",
    "run_daemon_server",
]
