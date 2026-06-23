from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


Environment = str
BuildType = str


@dataclass(frozen=True)
class EntryFile:
    path: str
    name: str
    environment_hint: str
    confidence: float
    has_main_function: bool
    has_run_app: bool
    imports_main: bool


@dataclass(frozen=True)
class UrlRecord:
    file: str
    line: int
    column: int
    value: str
    normalized_host: str
    environment_type: str
    url_kind: str
    active_state: str
    variable_name: Optional[str]
    owner_hint: str
    confidence: float
    context: str


@dataclass(frozen=True)
class AndroidInfo:
    has_android: bool
    gradle_file: Optional[str]
    gradle_version: str
    android_gradle_plugin: str
    compatibility_lane: str
    signing_mode: str
    version_from_flutter: bool
    application_id: Optional[str]


@dataclass(frozen=True)
class ProjectAnalysis:
    name: str
    path: str
    pubspec_path: str
    is_flutter: bool
    version: str
    dart_sdk_constraint: str
    project_family: str
    entry_files: List[EntryFile]
    urls: List[UrlRecord]
    android: AndroidInfo
    config_file_count: int
    confidence: float
    warnings: List[str] = field(default_factory=list)
    institution_name: str = ""

    @property
    def local_url_count(self) -> int:
        return sum(1 for url in self.urls if url.environment_type == "local")

    @property
    def demo_url_count(self) -> int:
        return sum(1 for url in self.urls if url.environment_type == "demo")

    @property
    def stage_dev_url_count(self) -> int:
        return sum(
            1 for url in self.urls if url.environment_type in {"staging", "development"}
        )

    @property
    def production_url_count(self) -> int:
        return sum(1 for url in self.urls if url.environment_type == "production")

    def has_environment_entries(self) -> bool:
        return any(
            entry.environment_hint in {"local", "demo", "production", "development", "staging"}
            for entry in self.entry_files
        )


@dataclass(frozen=True)
class PortfolioAnalysis:
    root: str
    projects: List[ProjectAnalysis]
    ignored_folders: List[Dict[str, Any]]

    def summary(self) -> Dict[str, Any]:
        projects = self.projects
        return {
            "root": self.root,
            "project_count": len(projects),
            "android_ready": sum(1 for project in projects if project.android.has_android),
            "environment_entry_projects": sum(
                1 for project in projects if project.has_environment_entries()
            ),
            "single_main_projects": sum(
                1 for project in projects if len(project.entry_files) == 1
            ),
            "projects_with_local_urls": sum(
                1 for project in projects if project.local_url_count > 0
            ),
            "projects_with_demo_urls": sum(
                1 for project in projects if project.demo_url_count > 0
            ),
            "debug_signed_projects": sum(
                1 for project in projects if project.android.signing_mode == "debug_release"
            ),
            "keystore_projects": sum(
                1
                for project in projects
                if project.android.signing_mode == "keystore_properties"
            ),
            "ignored_folder_count": len(self.ignored_folders),
        }


@dataclass(frozen=True)
class PatchOperation:
    operation: str
    file: str
    line: int
    description: str
    original: Optional[str] = None
    replacement: Optional[str] = None
    confidence: float = 1.0


@dataclass(frozen=True)
class BuildPlan:
    project_name: str
    environment: Environment
    build_type: BuildType
    target_entry_file: Optional[str]
    command: str
    signing_required: bool
    compatibility_lane: str
    pubspec_version_changed: bool
    patch_operations: List[PatchOperation]
    warnings: List[str]


def dataclass_to_dict(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    if isinstance(value, Path):
        return str(value)
    return value

