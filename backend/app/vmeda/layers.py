"""
VMEDA layer definitions — five orchestration planes for scaled release.
"""
from enum import Enum
from dataclasses import dataclass, field
from typing import Any


class VMEDALayer(str, Enum):
    VIEWPORT = "viewport"       # Client delivery (web, ios, macos)
    MESH = "mesh"               # Claude multi-agent orchestration pool
    EVENT = "event"             # Redis Streams event bus
    DEPLOYMENT = "deployment"   # Release pipeline coordination
    AUTOMATION = "automation"   # Claude Code CLI automation


class PlatformTarget(str, Enum):
    BACKEND = "backend"   # FastAPI system / Fly.io
    WEB = "web"           # Base44 React PWA
    IOS = "ios"           # SwiftUI + CoreML
    MACOS = "macos"       # macOS desktop (SwiftUI Catalyst)


@dataclass
class LayerStatus:
    layer: VMEDALayer
    healthy: bool
    instances: int = 1
    active_jobs: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


LAYER_DESCRIPTIONS: dict[VMEDALayer, str] = {
    VMEDALayer.VIEWPORT: "Multi-platform client delivery — Web PWA, iOS SwiftUI, macOS desktop",
    VMEDALayer.MESH: "Parallel Claude agent orchestrator instances for high-throughput flow analysis",
    VMEDALayer.EVENT: "Redis Streams persistent event bus — replayable, fan-out capable",
    VMEDALayer.DEPLOYMENT: "Release orchestration — Fly.io API, TestFlight, App Store, web CDN",
    VMEDALayer.AUTOMATION: "Claude Code CLI — build, test, and deploy automation",
}

PLATFORM_PATHS: dict[PlatformTarget, str] = {
    PlatformTarget.BACKEND: "/Users/colingarchar/Developer/IntelliTrade-nexus/backend",
    PlatformTarget.WEB: "/Users/colingarchar/Downloads/intellitrade-copy-copy-8127567f (2)",
    PlatformTarget.IOS: "/Users/colingarchar/Developer/IntelliTrade/IntelliTrade iOS",
    PlatformTarget.MACOS: "/Users/colingarchar/Developer/IntelliTrade",
}
