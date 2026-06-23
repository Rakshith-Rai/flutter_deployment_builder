from __future__ import annotations

from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

from fdb.analyzer.url_classifier import replace_url_host
from fdb.core.models import PatchOperation, ProjectAnalysis, UrlRecord


BUILD_CRITICAL_KINDS = {"api", "staff", "material", "socket"}
PRIORITY_OWNERS = {"api_config", "constant", "server", "entry_file", "config"}


def plan_environment_patches(
    project: ProjectAnalysis,
    environment: str,
    target_entry_file: Optional[str],
    local_ip: Optional[str],
) -> List[PatchOperation]:
    operations: List[PatchOperation] = []
    relevant_urls = _relevant_urls(project, target_entry_file)

    if environment == "local":
        operations.extend(_local_ip_replacements(relevant_urls, local_ip))
        operations.extend(_comment_toggle_operations(relevant_urls, "local"))
    elif environment == "production":
        operations.extend(_comment_toggle_operations(relevant_urls, "production"))
    elif environment == "demo":
        operations.extend(_comment_toggle_operations(relevant_urls, "demo"))
    elif environment in {"development", "staging"}:
        operations.extend(_comment_toggle_operations(relevant_urls, environment))

    return _deduplicate_operations(operations)


def plan_pubspec_version_patch(
    project: ProjectAnalysis,
    build_type: str,
    version_name: Optional[str],
    version_code: Optional[int],
) -> Optional[PatchOperation]:
    if build_type not in {"aab"}:
        return None
    if not version_name and version_code is None:
        return None

    current = project.version or ""
    current_name, current_code = _split_version(current)
    next_name = version_name or current_name
    next_code = version_code if version_code is not None else current_code
    if not next_name or next_code is None:
        return None

    replacement = f"version: {next_name}+{next_code}"
    return PatchOperation(
        operation="update_pubspec_version",
        file=project.pubspec_path,
        line=1,
        description=f"Update pubspec.yaml version for {build_type.upper()} build in staging workspace.",
        original=f"version: {current}" if current else None,
        replacement=replacement,
        confidence=1.0,
    )


def _relevant_urls(
    project: ProjectAnalysis, target_entry_file: Optional[str]
) -> List[UrlRecord]:
    if target_entry_file and target_entry_file != "lib/main.dart":
        target_urls = [url for url in project.urls if url.file == target_entry_file]
        if target_urls:
            return target_urls
    ranked = [
        url
        for url in project.urls
        if url.owner_hint in PRIORITY_OWNERS and url.url_kind in BUILD_CRITICAL_KINDS
    ]
    if ranked:
        return ranked
    return [url for url in project.urls if url.url_kind in BUILD_CRITICAL_KINDS] or project.urls


def _local_ip_replacements(
    urls: Iterable[UrlRecord], local_ip: Optional[str]
) -> List[PatchOperation]:
    if not local_ip:
        return []
    operations: List[PatchOperation] = []
    for url in urls:
        if url.environment_type != "local":
            continue
        replacement = replace_url_host(url.value, local_ip)
        if replacement == url.value:
            continue
        operations.append(
            PatchOperation(
                operation="replace_local_url_host",
                file=url.file,
                line=url.line,
                description=(
                    f"Replace local host for {url.variable_name or url.url_kind} "
                    f"with {local_ip}."
                ),
                original=url.value,
                replacement=replacement,
                confidence=url.confidence,
            )
        )
    return operations


def _comment_toggle_operations(
    urls: Iterable[UrlRecord], environment: str
) -> List[PatchOperation]:
    operations: List[PatchOperation] = []
    for group_key, group in _groups(urls).items():
        selected = [url for url in group if url.environment_type == environment]
        if not selected:
            continue
        active_selected = [url for url in selected if url.active_state == "active"]
        commented_selected = [url for url in selected if url.active_state == "commented"]
        competing_active = [
            url
            for url in group
            if url.environment_type != environment and url.active_state == "active"
        ]

        if commented_selected and not active_selected:
            chosen = _best_url(commented_selected)
            operations.append(
                PatchOperation(
                    operation="uncomment_assignment",
                    file=chosen.file,
                    line=chosen.line,
                    description=(
                        f"Activate {environment} URL for "
                        f"{chosen.variable_name or group_key[1] or chosen.url_kind}."
                    ),
                    original=chosen.context,
                    replacement=None,
                    confidence=min(chosen.confidence, 0.9),
                )
            )

        for url in competing_active:
            operations.append(
                PatchOperation(
                    operation="comment_assignment",
                    file=url.file,
                    line=url.line,
                    description=(
                        f"Deactivate {url.environment_type} URL while building "
                        f"{environment}."
                    ),
                    original=url.context,
                    replacement=None,
                    confidence=min(url.confidence, 0.86),
                )
            )
    return operations


def _groups(urls: Iterable[UrlRecord]) -> Dict[Tuple[str, Optional[str], str], List[UrlRecord]]:
    grouped: Dict[Tuple[str, Optional[str], str], List[UrlRecord]] = defaultdict(list)
    for url in urls:
        grouped[(url.file, url.variable_name, url.url_kind)].append(url)
    return grouped


def _best_url(urls: List[UrlRecord]) -> UrlRecord:
    return sorted(urls, key=lambda url: (url.confidence, url.active_state == "active"), reverse=True)[0]


def _split_version(version: str) -> Tuple[Optional[str], Optional[int]]:
    if not version:
        return None, None
    if "+" not in version:
        return version, None
    name, code = version.split("+", 1)
    try:
        return name, int(code)
    except ValueError:
        return name, None


def _deduplicate_operations(operations: List[PatchOperation]) -> List[PatchOperation]:
    seen = set()
    deduped: List[PatchOperation] = []
    for operation in operations:
        key = (
            operation.operation,
            operation.file,
            operation.line,
            operation.original,
            operation.replacement,
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(operation)
    return deduped

