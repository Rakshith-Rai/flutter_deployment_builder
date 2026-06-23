from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from fdb.analyzer.dart_url_scanner import scan_dart_urls
from fdb.analyzer.entry_detector import detect_entry_files
from fdb.analyzer.gradle_detector import detect_android
from fdb.core.models import PortfolioAnalysis, ProjectAnalysis


IGNORED_DIRS = {
    ".git",
    ".github",
    ".dart_tool",
    ".gradle",
    ".idea",
    ".vscode",
    "build",
    "release_aabs",
    "node_modules",
    "workspaces",
    ".venv",
    "venv",
}


def scan_portfolio(root: Path) -> PortfolioAnalysis:
    root = root.resolve()
    project_roots = sorted(_find_project_roots(root))
    projects = [_analyze_project(path) for path in project_roots]
    ignored = _find_ignored_flutter_like_folders(root, {path.resolve() for path in project_roots})
    return PortfolioAnalysis(
        root=str(root),
        projects=projects,
        ignored_folders=ignored,
    )


def find_project(portfolio: PortfolioAnalysis, project_name: str) -> ProjectAnalysis:
    lowered = project_name.lower()
    for project in portfolio.projects:
        if project.name.lower() == lowered:
            return project
    available = ", ".join(project.name for project in portfolio.projects[:10])
    raise ValueError(f"Project '{project_name}' not found. First projects: {available}")


def _find_project_roots(root: Path) -> Iterable[Path]:
    for path in root.rglob("pubspec.yaml"):
        if _is_ignored(path, root):
            continue
        project_root = path.parent
        if _looks_like_flutter_project(project_root):
            yield project_root


def _looks_like_flutter_project(project_root: Path) -> bool:
    pubspec = _read_text(project_root / "pubspec.yaml")
    return (
        "flutter:" in pubspec
        and (project_root / "lib").exists()
        and (
            (project_root / "android" / "app" / "build.gradle").exists()
            or (project_root / "android" / "app" / "build.gradle.kts").exists()
        )
    )


def _fetch_institution_name(project_path: Path) -> str:
    # Check common configuration file paths
    paths_to_check = [
        project_path / "lib" / "constant.dart",
        project_path / "lib" / "main.dart",
        project_path / "lib" / "core" / "constant" / "constant.dart",
        project_path / "lib" / "main_local.dart",
    ]
    for p in paths_to_check:
        if p.exists():
            try:
                content = p.read_text(encoding="utf-8", errors="ignore")
                match = re.search(r'schoolName\s*=\s*([\'"])((?:[^\1\\]|\\.)*?)\1', content)
                if not match:
                    match = re.search(r'institutionName\s*=\s*([\'"])((?:[^\1\\]|\\.)*?)\1', content)
                if match:
                    name = match.group(2).replace("\\'", "'").replace('\\"', '"').strip()
                    if name:
                        return name
            except Exception:
                pass

    # Fallback 1: Try reading from AndroidManifest.xml
    manifest_path = project_path / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    if manifest_path.exists():
        try:
            content = manifest_path.read_text(encoding="utf-8", errors="ignore")
            label_match = re.search(r'android:label\s*=\s*"([^"]+)"', content)
            if label_match:
                label = label_match.group(1).strip()
                if label.startswith("@string/"):
                    string_name = label.split("/")[-1]
                    res_dir = project_path / "android" / "app" / "src" / "main" / "res"
                    if res_dir.exists():
                        for values_dir in res_dir.glob("values*"):
                            strings_file = values_dir / "strings.xml"
                            if strings_file.exists():
                                try:
                                    strings_content = strings_file.read_text(encoding="utf-8", errors="ignore")
                                    string_match = re.search(rf'<string\s+name="{re.escape(string_name)}">([^<]+)</string>', strings_content)
                                    if string_match:
                                        resolved_name = string_match.group(1).strip()
                                        if resolved_name:
                                            return resolved_name
                                except Exception:
                                    pass
                elif not label.startswith("@"):
                    return label
        except Exception:
            pass

    # Fallback 2: Title-cased folder name
    return project_path.name.replace("_", " ").replace("-", " ").title()


def _analyze_project(project_root: Path) -> ProjectAnalysis:
    pubspec_path = project_root / "pubspec.yaml"
    pubspec = _read_text(pubspec_path)
    version = _parse_pubspec_value(pubspec, "version")
    package_name = _parse_pubspec_value(pubspec, "name") or project_root.name
    sdk = _parse_sdk_constraint(pubspec)
    entry_files = detect_entry_files(project_root)
    urls, config_file_count = scan_dart_urls(project_root)
    android = detect_android(project_root)
    warnings = _warnings(entry_files, urls, android, config_file_count)
    inst_name = _fetch_institution_name(project_root)

    return ProjectAnalysis(
        name=project_root.name,
        path=str(project_root),
        pubspec_path=_relative(project_root, pubspec_path),
        is_flutter="flutter:" in pubspec,
        version=version,
        dart_sdk_constraint=sdk,
        project_family=_project_family(project_root.name, package_name),
        entry_files=entry_files,
        urls=urls,
        android=android,
        config_file_count=config_file_count,
        confidence=_confidence(entry_files, urls, android, warnings),
        warnings=warnings,
        institution_name=inst_name,
    )


def _find_ignored_flutter_like_folders(
    root: Path, project_roots: set[Path]
) -> List[Dict[str, object]]:
    ignored: List[Dict[str, object]] = []
    for child in sorted(path for path in root.iterdir() if path.is_dir()):
        resolved = child.resolve()
        if resolved in project_roots or child.name in IGNORED_DIRS:
            continue
        has_lib = (child / "lib").exists()
        has_android = (
            (child / "android" / "app" / "build.gradle").exists()
            or (child / "android" / "app" / "build.gradle.kts").exists()
        )
        has_pubspec = (child / "pubspec.yaml").exists()
        if has_lib or has_android:
            ignored.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "has_pubspec": has_pubspec,
                    "has_lib": has_lib,
                    "has_android_gradle": has_android,
                    "reason": "missing pubspec.yaml" if not has_pubspec else "not buildable",
                }
            )
    return ignored


def _parse_pubspec_value(pubspec: str, key: str) -> str:
    match = re.search(rf"(?m)^\s*{re.escape(key)}\s*:\s*(.+?)\s*$", pubspec)
    if not match:
        return ""
    return match.group(1).strip().strip("\"'")


def _parse_sdk_constraint(pubspec: str) -> str:
    in_environment = False
    for line in pubspec.splitlines():
        if re.match(r"^environment\s*:", line):
            in_environment = True
            continue
        if in_environment and line and not line.startswith((" ", "\t")):
            in_environment = False
        if in_environment:
            match = re.match(r"\s*sdk\s*:\s*(.+?)\s*$", line)
            if match:
                return match.group(1).strip().strip("\"'")
    match = re.search(r"(?m)^\s*sdk\s*:\s*(.+?)\s*$", pubspec)
    return match.group(1).strip().strip("\"'") if match else "unknown"


def _project_family(folder_name: str, package_name: str) -> str:
    name = f"{folder_name} {package_name}".lower()
    if "staff" in name:
        return "staff"
    if "student" in name:
        return "student"
    if "bus" in name:
        return "bus"
    if "web" in name or "portal" in name:
        return "web_portal"
    if "demo" in name:
        return "demo"
    if re.search(r"\b(puc|pu)\b", name) or name.endswith("_puc"):
        return "puc"
    if any(token in name for token in ("school", "cbse", "primary", "high")):
        return "school"
    if any(
        token in name
        for token in (
            "college",
            "degree",
            "nursing",
            "pharmacy",
            "physio",
            "law",
            "allied",
            "ayur",
        )
    ):
        return "college"
    return "other"


def _warnings(entry_files, urls, android, config_file_count: int) -> List[str]:
    warnings: List[str] = []
    if not entry_files:
        warnings.append("No lib/main*.dart entry file detected.")
    elif len(entry_files) > 1 and not any(
        entry.environment_hint in {"local", "demo", "production", "development", "staging"}
        for entry in entry_files
    ):
        warnings.append("Extra main files exist but none map cleanly to environments.")
    if not urls:
        warnings.append("No URLs detected under lib.")
    if config_file_count == 0:
        warnings.append("No common config filename detected; full URL scan is required.")
    if not android.has_android:
        warnings.append("No Android Gradle project detected.")
    if android.signing_mode == "debug_release":
        warnings.append("Release build appears to use debug signing.")
    if android.compatibility_lane in {"legacy", "legacy_agp7"}:
        warnings.append(f"Legacy Android Gradle Plugin lane: {android.android_gradle_plugin}.")
    return warnings


def _confidence(entry_files, urls, android, warnings: List[str]) -> float:
    score = 0.35
    if entry_files:
        score += 0.2
    if urls:
        score += 0.2
    if android.has_android:
        score += 0.15
    if android.signing_mode == "keystore_properties":
        score += 0.05
    if any(url.owner_hint in {"api_config", "constant", "server", "entry_file"} for url in urls):
        score += 0.1
    score -= min(0.25, len(warnings) * 0.04)
    return round(max(0.0, min(score, 1.0)), 3)


def _is_ignored(path: Path, root: Path) -> bool:
    try:
        relative_parts = path.relative_to(root).parts
    except ValueError:
        relative_parts = path.parts
    return any(part in IGNORED_DIRS for part in relative_parts)


def _read_text(path: Path) -> str:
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
