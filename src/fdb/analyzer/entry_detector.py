from __future__ import annotations

import re
from pathlib import Path
from typing import List

from fdb.core.models import EntryFile


ENVIRONMENT_BY_FILE = {
    "main_local.dart": ("local", 0.98),
    "main_demo.dart": ("demo", 0.98),
    "main_dev.dart": ("development", 0.98),
    "main_development.dart": ("development", 0.96),
    "main_prod.dart": ("production", 0.98),
    "main_production.dart": ("production", 0.98),
    "main_stage.dart": ("staging", 0.96),
    "main_staging.dart": ("staging", 0.96),
    "main_qa.dart": ("staging", 0.88),
    "main_uat.dart": ("staging", 0.88),
    "main.dart": ("default", 0.75),
}


def detect_entry_files(project_root: Path) -> List[EntryFile]:
    lib_dir = project_root / "lib"
    if not lib_dir.exists():
        return []

    entries: List[EntryFile] = []
    for path in sorted(lib_dir.glob("main*.dart")):
        if not path.is_file():
            continue
        text = _read_text(path)
        name = path.name
        environment_hint, confidence = ENVIRONMENT_BY_FILE.get(
            name, (_guess_environment_from_name(name), 0.55)
        )
        has_main = bool(re.search(r"\bvoid\s+main\s*\(", text)) or bool(
            re.search(r"\bFuture\s*<\s*void\s*>\s+main\s*\(", text)
        )
        has_run_app = "runApp(" in text
        imports_main = bool(re.search(r"import\s+['\"]main\.dart['\"]", text))
        entries.append(
            EntryFile(
                path=_relative(project_root, path),
                name=name,
                environment_hint=environment_hint,
                confidence=confidence if has_main else min(confidence, 0.4),
                has_main_function=has_main,
                has_run_app=has_run_app,
                imports_main=imports_main,
            )
        )
    return entries


def _guess_environment_from_name(name: str) -> str:
    lowered = name.lower()
    if "local" in lowered:
        return "local"
    if "demo" in lowered:
        return "demo"
    if "prod" in lowered:
        return "production"
    if "dev" in lowered:
        return "development"
    if any(token in lowered for token in ("stage", "staging", "uat", "qa")):
        return "staging"
    return "manual"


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

