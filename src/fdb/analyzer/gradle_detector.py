from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from fdb.core.models import AndroidInfo


def detect_android(project_root: Path) -> AndroidInfo:
    gradle_file = _first_existing(
        project_root / "android" / "app" / "build.gradle",
        project_root / "android" / "app" / "build.gradle.kts",
    )
    has_android = gradle_file is not None
    gradle_text = _read_text(gradle_file) if gradle_file else ""

    gradle_version = _detect_gradle_wrapper(project_root)
    agp = _detect_agp(project_root)
    signing_mode = _detect_signing_mode(gradle_text)
    application_id = _detect_application_id(project_root, gradle_text)

    return AndroidInfo(
        has_android=has_android,
        gradle_file=_relative(project_root, gradle_file) if gradle_file else None,
        gradle_version=gradle_version,
        android_gradle_plugin=agp,
        compatibility_lane=_compatibility_lane(agp),
        signing_mode=signing_mode,
        version_from_flutter=bool(
            re.search(r"flutter\.versionCode|flutterVersionCode", gradle_text)
        ),
        application_id=application_id,
    )


def _first_existing(*paths: Path) -> Optional[Path]:
    for path in paths:
        if path.exists():
            return path
    return None


def _detect_gradle_wrapper(project_root: Path) -> str:
    wrapper = project_root / "android" / "gradle" / "wrapper" / "gradle-wrapper.properties"
    text = _read_text(wrapper)
    match = re.search(r"gradle-([0-9.]+)-", text)
    return match.group(1) if match else "unknown"


def _detect_agp(project_root: Path) -> str:
    files = [
        project_root / "android" / "build.gradle",
        project_root / "android" / "settings.gradle",
        project_root / "android" / "build.gradle.kts",
        project_root / "android" / "settings.gradle.kts",
    ]
    for path in files:
        text = _read_text(path)
        match = re.search(r"com\.android\.tools\.build:gradle:([0-9.]+)", text)
        if match:
            return match.group(1)
        match = re.search(
            r"id\s+[\"']com\.android\.application[\"']\s+version\s+[\"']([0-9.]+)[\"']",
            text,
        )
        if match:
            return match.group(1)
    return "unknown"


def _detect_signing_mode(gradle_text: str) -> str:
    if not gradle_text:
        return "unknown"
    if re.search(r"release\s*\{[^{}]*signingConfig\s*=*\s*signingConfigs\.debug", gradle_text, re.S):
        return "debug_release"
    if "keystoreProperties" in gradle_text:
        return "keystore_properties"
    if "signingConfigs" in gradle_text:
        return "custom_signing"
    return "unknown"


def _detect_application_id(project_root: Path, gradle_text: str) -> Optional[str]:
    for pattern in (
        r"applicationId\s*[=\s]\s*[\"']([^\"']+)[\"']",
        r"namespace\s*[=\s]\s*[\"']([^\"']+)[\"']",
    ):
        match = re.search(pattern, gradle_text)
        if match:
            return match.group(1)
    manifest = project_root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    text = _read_text(manifest)
    match = re.search(r"package=[\"']([^\"']+)[\"']", text)
    return match.group(1) if match else None


def _compatibility_lane(agp: str) -> str:
    try:
        major = int(agp.split(".", 1)[0])
    except (ValueError, IndexError):
        return "unknown"
    if major >= 8:
        return "modern_agp8"
    if major == 7:
        return "legacy_agp7"
    return "legacy"


def _read_text(path: Optional[Path]) -> str:
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _relative(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()

