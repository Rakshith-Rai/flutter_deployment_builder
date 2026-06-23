from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from fdb.analyzer.url_classifier import classify_url
from fdb.core.models import UrlRecord


URL_RE = re.compile(r"\bhttps?://[^\s'\"<>),;]+")
ASSIGNMENT_RE = re.compile(
    r"(?:(?:static|final|const|late|var)\s+)*"
    r"(?:String\s+)?"
    r"(?P<name>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)\s*=\s*['\"]?$",
    re.MULTILINE,
)
DECLARATION_RE = re.compile(
    r"(?:static\s+)?(?:const\s+)?(?:late\s+)?(?:final\s+)?"
    r"(?:String|var)\s+(?P<name>[A-Za-z_]\w*)\s*=\s*['\"]?$",
    re.MULTILINE,
)


CONFIG_NAME_RE = re.compile(
    r"(api_config|constant|constants|environment|config|server|connection|endpoint|network|flavor)",
    re.IGNORECASE,
)


def scan_dart_urls(project_root: Path) -> Tuple[List[UrlRecord], int]:
    lib_dir = project_root / "lib"
    if not lib_dir.exists():
        return [], 0

    urls: List[UrlRecord] = []
    config_file_count = 0
    for path in _iter_dart_files(lib_dir):
        relative = _relative(project_root, path)
        if CONFIG_NAME_RE.search(path.name) or "connection" in relative.lower():
            config_file_count += 1
        text = _read_text(path)
        if not text:
            continue
        line_offsets = _line_offsets(text)
        comment_ranges = _block_comment_ranges(text)
        lines = text.splitlines()

        for match in URL_RE.finditer(text):
            value = match.group(0).rstrip(".,;)")
            line_no, column = _line_column(line_offsets, match.start())
            line_text = lines[line_no - 1] if 0 <= line_no - 1 < len(lines) else ""
            active_state = _active_state(text, match.start(), line_text, comment_ranges)
            variable = _extract_variable(text, match.start(), line_no, lines)
            owner_hint = _owner_hint(relative)
            classification = classify_url(value, variable, relative)
            context = _context(lines, line_no)
            urls.append(
                UrlRecord(
                    file=relative,
                    line=line_no,
                    column=column,
                    value=value,
                    normalized_host=classification.host,
                    environment_type=classification.environment_type,
                    url_kind=classification.url_kind,
                    active_state=active_state,
                    variable_name=variable,
                    owner_hint=owner_hint,
                    confidence=classification.confidence,
                    context=context,
                )
            )
    return urls, config_file_count


def _iter_dart_files(lib_dir: Path) -> Iterable[Path]:
    ignored_names = {
        ".dart_tool",
        "build",
        ".git",
        ".gradle",
    }
    for path in lib_dir.rglob("*.dart"):
        if any(part in ignored_names for part in path.parts):
            continue
        if path.name.endswith((".g.dart", ".freezed.dart", ".gr.dart")):
            continue
        yield path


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


def _line_offsets(text: str) -> List[int]:
    offsets = [0]
    for match in re.finditer(r"\n", text):
        offsets.append(match.end())
    return offsets


def _line_column(offsets: Sequence[int], position: int) -> Tuple[int, int]:
    low = 0
    high = len(offsets) - 1
    while low <= high:
        mid = (low + high) // 2
        if offsets[mid] <= position:
            low = mid + 1
        else:
            high = mid - 1
    line_index = max(0, high)
    return line_index + 1, position - offsets[line_index] + 1


def _block_comment_ranges(text: str) -> List[Tuple[int, int]]:
    ranges: List[Tuple[int, int]] = []
    start = 0
    while True:
        open_at = text.find("/*", start)
        if open_at == -1:
            return ranges
        close_at = text.find("*/", open_at + 2)
        if close_at == -1:
            ranges.append((open_at, len(text)))
            return ranges
        ranges.append((open_at, close_at + 2))
        start = close_at + 2


def _active_state(
    text: str, position: int, line_text: str, comment_ranges: Sequence[Tuple[int, int]]
) -> str:
    stripped_before_url = line_text[: max(0, line_text.find("http"))].strip()
    if stripped_before_url.startswith("//"):
        return "commented"
    if any(start <= position < end for start, end in comment_ranges):
        return "commented"
    return "active"


def _extract_variable(
    text: str, position: int, line_no: int, lines: Sequence[str]
) -> Optional[str]:
    start_line = max(0, line_no - 5)
    snippet = "\n".join(lines[start_line:line_no])
    snippet_before_url = snippet[: max(0, snippet.rfind("http"))]
    snippet_before_url = _strip_line_comment_markers(snippet_before_url)
    for pattern in (DECLARATION_RE, ASSIGNMENT_RE):
        matches = list(pattern.finditer(snippet_before_url))
        if matches:
            return matches[-1].group("name")

    broader_start = max(0, position - 240)
    broader = _strip_line_comment_markers(text[broader_start:position])
    matches = list(re.finditer(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)\s*=\s*['\"]?$", broader))
    if matches:
        return matches[-1].group(1)
    return None


def _strip_line_comment_markers(value: str) -> str:
    return "\n".join(line.lstrip().removeprefix("//").lstrip() for line in value.splitlines())


def _owner_hint(relative_path: str) -> str:
    lowered = relative_path.lower()
    if lowered.startswith("lib/main"):
        return "entry_file"
    if "api_config" in lowered:
        return "api_config"
    if "connection/server.dart" in lowered or lowered.endswith("/server.dart"):
        return "server"
    if "constant" in lowered:
        return "constant"
    if any(token in lowered for token in ("environment", "endpoint", "config", "flavor")):
        return "config"
    return "other"


def _context(lines: Sequence[str], line_no: int) -> str:
    start = max(0, line_no - 3)
    end = min(len(lines), line_no + 2)
    return "\n".join(lines[start:end]).strip()

