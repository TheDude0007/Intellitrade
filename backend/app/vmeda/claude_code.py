"""
Claude Code CLI bridge — VMEDA Automation layer.

Wraps the `claude` CLI for build, test, and deploy automation tasks.
Runs headless via `claude -p` with --print for CI/CD and release pipelines.
"""
import asyncio
import logging
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.config import get_settings
from app.vmeda.layers import PlatformTarget, PLATFORM_PATHS

logger = logging.getLogger(__name__)
settings = get_settings()


class AutomationTask(str, Enum):
    BUILD = "build"
    TEST = "test"
    LINT = "lint"
    DEPLOY = "deploy"
    RELEASE_NOTES = "release_notes"


TASK_PROMPTS: dict[tuple[PlatformTarget, AutomationTask], str] = {
    (PlatformTarget.BACKEND, AutomationTask.TEST): (
        "Run the IntelliTrade NEXUS backend test suite. "
        "Execute: cd backend && pip install -r requirements.txt && "
        "pytest tests/ -x -q. Report pass/fail and any errors."
    ),
    (PlatformTarget.BACKEND, AutomationTask.DEPLOY): (
        "Deploy IntelliTrade NEXUS backend to Fly.io. "
        "Run: cd backend && flyctl deploy --remote-only. "
        "Verify /health returns status ok after deploy."
    ),
    (PlatformTarget.IOS, AutomationTask.BUILD): (
        "Build the IntelliTrade iOS app for release. "
        "Open the Xcode project at ~/Developer/IntelliTrade, "
        "run xcodebuild archive for IntelliTrade iOS scheme. "
        "Report build success or errors."
    ),
    (PlatformTarget.IOS, AutomationTask.TEST): (
        "Run IntelliTrade iOS unit tests via xcodebuild test. "
        "Report pass/fail counts and any failing test names."
    ),
    (PlatformTarget.WEB, AutomationTask.BUILD): (
        "Build the IntelliTrade web PWA. "
        "Run npm install && npm run build in the web project. "
        "Report bundle size and any build errors."
    ),
    (PlatformTarget.MACOS, AutomationTask.BUILD): (
        "Build the IntelliTrade macOS desktop app. "
        "Use xcodebuild for the macOS target. Report success or errors."
    ),
}


@dataclass
class AutomationResult:
    task: AutomationTask
    platform: PlatformTarget
    success: bool
    output: str
    duration_ms: int
    ran_at: str
    skipped: bool = False
    skip_reason: str | None = None


class ClaudeCodeBridge:
    """Headless Claude Code CLI integration for VMEDA Automation layer."""

    def __init__(self) -> None:
        self._cli_path = settings.claude_code_cli_path or shutil.which("claude")
        self._enabled = settings.claude_code_enabled and bool(self._cli_path)

    @property
    def available(self) -> bool:
        return self._enabled

    @property
    def cli_path(self) -> str | None:
        return self._cli_path

    async def run_task(
        self,
        platform: PlatformTarget,
        task: AutomationTask,
        *,
        custom_prompt: str | None = None,
        timeout_seconds: float | None = None,
    ) -> AutomationResult:
        """Execute an automation task via Claude Code CLI."""
        import time
        start = time.monotonic()
        ran_at = datetime.now(timezone.utc).isoformat()

        if not self._enabled:
            return AutomationResult(
                task=task, platform=platform, success=False, output="",
                duration_ms=0, ran_at=ran_at, skipped=True,
                skip_reason="Claude Code CLI disabled or not found",
            )

        prompt = custom_prompt or TASK_PROMPTS.get((platform, task))
        if not prompt:
            return AutomationResult(
                task=task, platform=platform, success=False, output="",
                duration_ms=0, ran_at=ran_at, skipped=True,
                skip_reason=f"No prompt defined for {platform.value}/{task.value}",
            )

        cwd = PLATFORM_PATHS.get(platform, ".")
        timeout = timeout_seconds or settings.claude_code_timeout_seconds

        try:
            proc = await asyncio.create_subprocess_exec(
                self._cli_path, "-p", prompt, "--print",
                cwd=cwd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            output = (stdout.decode() + stderr.decode()).strip()
            success = proc.returncode == 0
            duration_ms = int((time.monotonic() - start) * 1000)

            logger.info(
                "Claude Code task %s/%s: %s (%dms)",
                platform.value, task.value,
                "ok" if success else "failed", duration_ms,
            )
            return AutomationResult(
                task=task, platform=platform, success=success,
                output=output[:8000], duration_ms=duration_ms, ran_at=ran_at,
            )
        except asyncio.TimeoutError:
            return AutomationResult(
                task=task, platform=platform, success=False,
                output=f"Timeout after {timeout}s", duration_ms=int(timeout * 1000),
                ran_at=ran_at,
            )
        except Exception as e:
            return AutomationResult(
                task=task, platform=platform, success=False,
                output=str(e), duration_ms=int((time.monotonic() - start) * 1000),
                ran_at=ran_at,
            )

    async def run_release_pipeline(
        self,
        platforms: list[PlatformTarget] | None = None,
    ) -> dict[str, Any]:
        """
        Run the full VMEDA release pipeline across platforms.
        Order: backend test → backend deploy → ios build → web build → macos build
        """
        targets = platforms or [
            PlatformTarget.BACKEND,
            PlatformTarget.IOS,
            PlatformTarget.WEB,
            PlatformTarget.MACOS,
        ]

        pipeline = [
            (PlatformTarget.BACKEND, AutomationTask.TEST),
            (PlatformTarget.BACKEND, AutomationTask.DEPLOY),
            (PlatformTarget.IOS, AutomationTask.BUILD),
            (PlatformTarget.WEB, AutomationTask.BUILD),
            (PlatformTarget.MACOS, AutomationTask.BUILD),
        ]

        results: list[dict[str, Any]] = []
        all_ok = True

        for platform, task in pipeline:
            if platform not in targets:
                continue
            result = await self.run_task(platform, task)
            results.append({
                "platform": platform.value,
                "task": task.value,
                "success": result.success,
                "skipped": result.skipped,
                "duration_ms": result.duration_ms,
                "output_preview": result.output[:500] if result.output else None,
            })
            if not result.success and not result.skipped:
                all_ok = False
                if task == AutomationTask.TEST:
                    break  # stop pipeline on test failure

        return {
            "pipeline": "vmeda_release",
            "success": all_ok,
            "steps": results,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }


claude_code_bridge = ClaudeCodeBridge()
