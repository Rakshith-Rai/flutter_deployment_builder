from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class BuildMethod(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"


class BuildStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class FlutterInfo:
    """Information about a locally installed Flutter SDK."""
    flutter_version: str
    channel: str
    dart_version: str
    flutter_path: str
    can_build_android: bool

    def summary(self) -> str:
        return (
            f"Flutter {self.flutter_version} ({self.channel}) "
            f"Dart {self.dart_version} at {self.flutter_path}"
        )


@dataclass(frozen=True)
class GitHubConfig:
    """Configuration for GitHub cloud builds."""
    token: str
    owner: str
    repo: str
    branch_prefix: str = "fdb/build"
    flutter_version: str = "3.27.2"
    delete_old_artifacts: bool = True

    @property
    def repo_full_name(self) -> str:
        return f"{self.owner}/{self.repo}"


@dataclass
class BuildResult:
    """Unified result from local or cloud builds."""
    status: BuildStatus
    build_method: BuildMethod
    project_name: str
    environment: str
    build_type: str
    command: str
    artifact_path: Optional[str] = None
    artifact_size_bytes: int = 0
    duration_seconds: float = 0.0
    exit_code: int = -1
    github_run_id: Optional[int] = None
    github_run_url: Optional[str] = None
    log_lines: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error_message: Optional[str] = None

    @property
    def succeeded(self) -> bool:
        return self.status == BuildStatus.SUCCESS

    def summary(self) -> str:
        method = "Local" if self.build_method == BuildMethod.LOCAL else "Cloud"
        if self.succeeded:
            size_mb = self.artifact_size_bytes / (1024 * 1024)
            return (
                f"[{method}] {self.project_name} {self.build_type.upper()} "
                f"SUCCESS ({self.duration_seconds:.1f}s, {size_mb:.1f} MB)"
            )
        return (
            f"[{method}] {self.project_name} {self.build_type.upper()} "
            f"FAILED: {self.error_message or 'unknown error'}"
        )
