from __future__ import annotations

from typing import List, Optional

from fdb.core.models import BuildPlan, PatchOperation, ProjectAnalysis
from fdb.patching.patch_plan import plan_environment_patches, plan_pubspec_version_patch


ENV_TO_ENTRY = {
    "local": ("local", "lib/main_local.dart"),
    "demo": ("demo", "lib/main_demo.dart"),
    "production": ("production", "lib/main_prod.dart"),
    "development": ("development", "lib/main_dev.dart"),
    "staging": ("staging", "lib/main_staging.dart"),
}


def create_build_plan(
    project: ProjectAnalysis,
    environment: str,
    build_type: str,
    local_ip: Optional[str] = None,
    version_name: Optional[str] = None,
    version_code: Optional[int] = None,
) -> BuildPlan:
    environment = _normalize_environment(environment)
    build_type = _normalize_build_type(build_type)
    target_entry = _select_target_entry(project, environment)
    warnings = _warnings(project, environment, build_type, target_entry, local_ip)
    patch_operations: List[PatchOperation] = []
    patch_operations.extend(
        plan_environment_patches(project, environment, target_entry, local_ip)
    )
    version_patch = plan_pubspec_version_patch(
        project, build_type, version_name, version_code
    )
    pubspec_changed = version_patch is not None
    if version_patch:
        patch_operations.append(version_patch)

    command = _build_command(build_type, target_entry)
    signing_required = project.android.signing_mode == "keystore_properties"

    return BuildPlan(
        project_name=project.name,
        environment=environment,
        build_type=build_type,
        target_entry_file=target_entry,
        command=command,
        signing_required=signing_required,
        compatibility_lane=project.android.compatibility_lane,
        pubspec_version_changed=pubspec_changed,
        patch_operations=patch_operations,
        warnings=warnings,
    )


def _select_target_entry(project: ProjectAnalysis, environment: str) -> Optional[str]:
    env_hint, preferred_path = ENV_TO_ENTRY.get(environment, ("default", "lib/main.dart"))
    for entry in project.entry_files:
        if entry.environment_hint == env_hint:
            return entry.path
    if environment == "production":
        for entry in project.entry_files:
            if entry.path == preferred_path:
                return entry.path
    for entry in project.entry_files:
        if entry.path == "lib/main.dart":
            return entry.path
    return project.entry_files[0].path if project.entry_files else None


def _build_command(build_type: str, target_entry: Optional[str]) -> str:
    base = "flutter build apk --release --no-tree-shake-icons" if build_type == "apk" else "flutter build appbundle --release --no-tree-shake-icons"
    if target_entry and target_entry != "lib/main.dart":
        return f"{base} --target {target_entry}"
    return base


def _warnings(
    project: ProjectAnalysis,
    environment: str,
    build_type: str,
    target_entry: Optional[str],
    local_ip: Optional[str],
) -> List[str]:
    warnings = list(project.warnings)
    if environment == "local" and not local_ip:
        warnings.append("Local environment selected but no IP address was provided.")
    if environment == "demo" and project.demo_url_count == 0 and target_entry != "lib/main_demo.dart":
        warnings.append("No demo entry file or demo URLs detected; manual mapping may be required.")
    if build_type == "aab" and project.android.signing_mode == "debug_release":
        warnings.append("AAB selected but project appears debug-signed; configure release signing first.")
    if project.android.signing_mode == "keystore_properties":
        warnings.append("GitHub signing secrets are required for this release build.")
    if project.android.compatibility_lane in {"legacy", "legacy_agp7"}:
        warnings.append("Use legacy CI lane for this Android Gradle Plugin version.")
    return _dedupe(warnings)


def _normalize_environment(environment: str) -> str:
    normalized = environment.strip().lower()
    aliases = {
        "prod": "production",
        "production": "production",
        "local": "local",
        "demo": "demo",
        "dev": "development",
        "development": "development",
        "stage": "staging",
        "staging": "staging",
        "uat": "staging",
        "qa": "staging",
    }
    if normalized not in aliases:
        raise ValueError(f"Unsupported environment: {environment}")
    return aliases[normalized]


def _normalize_build_type(build_type: str) -> str:
    normalized = build_type.strip().lower()
    if normalized not in {"apk", "aab"}:
        raise ValueError(f"Unsupported build type: {build_type}")
    return normalized


def _dedupe(values: List[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
