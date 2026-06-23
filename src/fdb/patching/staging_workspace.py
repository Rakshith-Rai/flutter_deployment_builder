from __future__ import annotations

import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

from fdb.cloud.github_actions import write_github_actions_workflow
from fdb.core.models import BuildPlan, PatchOperation, ProjectAnalysis


IGNORE_PATTERNS = {
    ".git",
    ".dart_tool",
    ".gradle",
    ".plugin_symlinks",
    "*.jks",
    "*.keystore",
    "*.p12",
    "*.pem",
    "build",
    "ephemeral",
    "key.properties",
    "local.properties",
    "upload-keystore.jks",
    "workspaces",
    ".idea",
    ".vscode",
    "node_modules",
}


@dataclass(frozen=True)
class StagingResult:
    staged_path: str
    workflow_path: str
    applied_operations: int
    warnings: List[str]


def stage_project(
    project: ProjectAnalysis,
    plan: BuildPlan,
    workspace_root: Path,
    build_id: str = "default",
) -> StagingResult:
    source_root = Path(project.path)
    staged_root = workspace_root / project.name / build_id / "source"
    staged_root.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source_root,
        staged_root,
        ignore=shutil.ignore_patterns(*IGNORE_PATTERNS),
        ignore_dangling_symlinks=True,
    )

    # Explicitly copy key/local properties and keystores if they exist in source
    files_to_copy = [
        "android/key.properties",
        "android/local.properties",
        "android/upload-keystore.jks",
        "android/app/key.properties",
        "android/app/upload-keystore.jks",
    ]
    for rel_path in files_to_copy:
        src_file = source_root / rel_path
        if src_file.exists():
            dest_file = staged_root / rel_path
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dest_file)

    # Fallback to copy custom release signing files if no key.properties exists in source
    staged_key_props = staged_root / "android" / "key.properties"
    staged_app_key_props = staged_root / "android" / "app" / "key.properties"
    if not staged_key_props.exists() and not staged_app_key_props.exists():
        from fdb.core.config import load_config
        config = load_config()

        key_props_path = Path(config.release_key_properties) if config.release_key_properties else None
        keystore_path = Path(config.release_keystore) if config.release_keystore else None

        if key_props_path and key_props_path.exists():
            staged_key_props.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(key_props_path, staged_key_props)
            try:
                content = staged_key_props.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"(?m)^storeFile\s*=.*$", content):
                    new_content = re.sub(r"(?m)^storeFile\s*=.*$", "storeFile=upload-keystore.jks", content)
                else:
                    if content and not content.endswith("\n"):
                        new_content = content + "\nstoreFile=upload-keystore.jks\n"
                    else:
                        new_content = content + "storeFile=upload-keystore.jks\n"
                staged_key_props.write_text(new_content, encoding="utf-8")
            except Exception:
                pass

            if keystore_path and keystore_path.exists():
                dest_keystore = staged_root / "android" / "app" / "upload-keystore.jks"
                dest_keystore.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(keystore_path, dest_keystore)

    # If no key.properties was copied, generate a fallback debug-signed key.properties
    if not staged_key_props.exists() and not staged_app_key_props.exists():
        debug_keystore = Path.home() / ".android" / "debug.keystore"
        if debug_keystore.exists():
            keystore_path_str = str(debug_keystore).replace(chr(92), chr(92) + chr(92))
            properties_content = f"storePassword=android\nkeyPassword=android\nkeyAlias=androiddebugkey\nstoreFile={keystore_path_str}\n"
            staged_key_props.parent.mkdir(parents=True, exist_ok=True)
            staged_key_props.write_text(properties_content, encoding="utf-8")

    warnings = apply_operations(staged_root, plan.patch_operations)
    workflow_path = write_github_actions_workflow(staged_root, plan)
    return StagingResult(
        staged_path=str(staged_root),
        workflow_path=workflow_path,
        applied_operations=len(plan.patch_operations) - len(warnings),
        warnings=warnings,
    )


def apply_operations(staged_root: Path, operations: Iterable[PatchOperation]) -> List[str]:
    warnings: List[str] = []
    for operation in operations:
        try:
            _apply_operation(staged_root, operation)
        except Exception as exc:
            warnings.append(f"{operation.operation} {operation.file}:{operation.line}: {exc}")
    return warnings


def _apply_operation(staged_root: Path, operation: PatchOperation) -> None:
    target = (staged_root / operation.file).resolve()
    if not _is_inside(staged_root.resolve(), target):
        raise ValueError("Patch target escapes staged workspace.")
    if not target.exists():
        raise FileNotFoundError(operation.file)

    text = _read_text(target)
    if operation.operation == "replace_local_url_host":
        if not operation.original or operation.replacement is None:
            raise ValueError("URL replacement operation missing original/replacement.")
        updated = text.replace(operation.original, operation.replacement, 1)
        if updated == text:
            raise ValueError("Original URL not found.")
        _write_text(target, updated)
        return

    if operation.operation == "update_pubspec_version":
        if not operation.replacement:
            raise ValueError("Version replacement missing.")
        updated, count = re.subn(
            r"(?m)^version\s*:\s*.+$",
            operation.replacement,
            text,
            count=1,
        )
        if count == 0:
            raise ValueError("No version line found in pubspec.yaml.")
        _write_text(target, updated)
        return

    if operation.operation == "comment_assignment":
        lines = text.splitlines(keepends=True)
        start, end = _assignment_range(lines, operation.line)
        for index in range(start, end + 1):
            if lines[index].lstrip().startswith("//") or not lines[index].strip():
                continue
            indent = lines[index][: len(lines[index]) - len(lines[index].lstrip())]
            lines[index] = f"{indent}// {lines[index].lstrip()}"
        _write_text(target, "".join(lines))
        return

    if operation.operation == "uncomment_assignment":
        lines = text.splitlines(keepends=True)
        start, end = _commented_assignment_range(lines, operation.line)
        has_assignment = False
        for idx in range(start, end + 1):
            uncommented_line = _uncomment_line(lines[idx])
            if "=" in uncommented_line:
                has_assignment = True
                break
        if not has_assignment:
            raise ValueError("Commented block does not contain an assignment '='.")
        for index in range(start, end + 1):
            lines[index] = _uncomment_line(lines[index])
        _write_text(target, "".join(lines))
        return

    raise ValueError(f"Unsupported patch operation: {operation.operation}")


def _assignment_range(lines: List[str], one_based_line: int) -> tuple[int, int]:
    index = max(0, min(len(lines) - 1, one_based_line - 1))
    start = index
    for candidate in range(index, max(-1, index - 5), -1):
        stripped = lines[candidate].strip()
        if not stripped or stripped.startswith("//"):
            continue
        start = candidate
        if "=" in stripped or stripped.endswith("{"):
            break
    end = index
    for candidate in range(index, min(len(lines), index + 5)):
        end = candidate
        stripped = lines[candidate].strip()
        if ";" in stripped:
            break
        if candidate > index and "=" in stripped:
            end = candidate - 1
            break
    return start, end


def _commented_assignment_range(lines: List[str], one_based_line: int) -> tuple[int, int]:
    index = max(0, min(len(lines) - 1, one_based_line - 1))
    start = index
    for candidate in range(index, max(-1, index - 5), -1):
        stripped = lines[candidate].lstrip()
        if not stripped.startswith("//"):
            break
        start = candidate
        uncommented = stripped[2:].strip()
        if "=" in uncommented:
            break
    end = index
    for candidate in range(index, min(len(lines), index + 5)):
        stripped = lines[candidate].lstrip()
        if not stripped.startswith("//"):
            break
        end = candidate
        uncommented = stripped[2:].strip()
        if ";" in uncommented:
            break
    return start, end


def _uncomment_line(line: str) -> str:
    indent = line[: len(line) - len(line.lstrip())]
    stripped = line.lstrip()
    if not stripped.startswith("//"):
        return line
    uncommented = stripped[2:]
    if uncommented.startswith(" "):
        uncommented = uncommented[1:]
    return indent + uncommented


def _is_inside(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="ignore")


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
