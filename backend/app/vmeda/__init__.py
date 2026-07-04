"""
VMEDA Orchestration — Multi-Instance, Multi-Platform Release Architecture

V  Viewport   — Web, iOS, macOS client surfaces
M  Mesh       — Parallel Claude agent orchestrator pool
E  Event      — Redis Streams coordination bus
D  Deployment — Fly.io / TestFlight / App Store release pipeline
A  Automation — Claude Code CLI build & deploy automation
"""
from app.vmeda.coordinator import vmeda_coordinator
from app.vmeda.layers import VMEDALayer, PlatformTarget

__all__ = ["vmeda_coordinator", "VMEDALayer", "PlatformTarget"]
