"""Orchestrate builds: detect Flutter locally, fall back to GitHub Actions cloud."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

from fdb.builds.local_builder import LogCallback, build_locally, detect_flutter, is_build_cancelled, run_cancellable_subprocess
from fdb.builds.models import (
    BuildMethod,
    BuildResult,
    BuildStatus,
    FlutterInfo,
    GitHubConfig,
)
from fdb.core.models import BuildPlan, ProjectAnalysis
from fdb.patching.staging_workspace import stage_project


def run_build(
    project: ProjectAnalysis,
    plan: BuildPlan,
    workspace_root: Path,
    github_config: Optional[GitHubConfig] = None,
    force_method: Optional[BuildMethod] = None,
    artifact_dest: Optional[Path] = None,
    on_log: LogCallback = None,
    build_id: str = "default",
) -> BuildResult:
    """Run a complete build: stage → detect method → build → collect artifact.

    Args:
        project: Analyzed project metadata.
        plan: Build plan with command, patches, etc.
        workspace_root: Where to create the staged source copy.
        github_config: GitHub credentials for cloud builds (required if no local Flutter).
        force_method: Override auto-detection. 'local' or 'cloud'.
        artifact_dest: Where to copy the final artifact. If None, stays in staging.
        on_log: Callback for real-time log streaming.
    """
    try:
        from fdb.builds.local_builder import reset_build_cancel_flag
        from fdb.cloud.github_api import reset_cloud_cancelled
        reset_build_cancel_flag(build_id)
        reset_cloud_cancelled(build_id)

        _log(on_log, f"╔══ Flutter APK Builder ══╗")
        _log(on_log, f"  Project:     {plan.project_name}")
        _log(on_log, f"  Environment: {plan.environment}")
        _log(on_log, f"  Build type:  {plan.build_type.upper()}")
        _log(on_log, f"  Command:     {plan.command}")
        _log(on_log, f"╚═══════════════════════════════╝")
        _log(on_log, "")

        # Check initial cancellation
        if is_build_cancelled(build_id):
            raise RuntimeError("Build cancelled by user.")

        # --- Pull remote updates if Git repository ---
        _log(on_log, "▶ Pulling latest code from remote...")
        try:
            import subprocess
            env = os.environ.copy()
            env["GIT_TERMINAL_PROMPT"] = "0"
            env["GCM_INTERACTIVE"] = "never"
            env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
            # Find the git root — works whether .git is in the project folder or a parent
            git_root_result = run_cancellable_subprocess(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=project.path, env=env, timeout=10, build_id=build_id
            )
            if git_root_result.returncode == 0:
                git_root = git_root_result.stdout.strip()

                pull_success = False

                # --- Phase 1: Try silent pull (works if credentials are already cached) ---
                try:
                    result = run_cancellable_subprocess(
                        ["git", "pull"], cwd=git_root, env=env, timeout=30, build_id=build_id
                    )
                    if result.returncode == 0:
                        pull_output = result.stdout.strip()
                        if "Already up to date" in pull_output:
                            _log(on_log, "  ✓ Already up to date")
                        else:
                            _log(on_log, f"  ✓ Pulled latest changes: {pull_output}")
                        pull_success = True
                    else:
                        error_msg = result.stderr.strip() or result.stdout.strip()
                        _auth_keywords = [
                            "could not read Username",
                            "could not read Password",
                            "terminal prompts disabled",
                            "Authentication failed",
                            "Invalid credentials",
                            "logon failed",
                        ]
                        is_auth_error = any(kw.lower() in error_msg.lower() for kw in _auth_keywords)
                        if not is_auth_error:
                            # Non-auth error (network, merge conflict, etc.) — log and skip
                            _log(on_log, f"  ⚠ Git pull failed: {error_msg}")
                except subprocess.TimeoutExpired:
                    _log(on_log, "  ⚠ Git pull timed out")
                except Exception as exc:
                    _log(on_log, f"  ⚠ Git pull error: {exc}")

                # --- Phase 2: Auth failed — retry with Git Credential Manager GUI allowed ---
                if not pull_success:
                    _log(on_log, "  ℹ No stored Git credentials found.")
                    _log(on_log, "  ℹ Opening login window — please sign in to GitHub (one-time setup)...")
                    try:
                        # Allow GCM to show its browser-based OAuth login GUI
                        interactive_env = os.environ.copy()
                        interactive_env["GIT_TERMINAL_PROMPT"] = "0"  # Still block raw terminal prompts
                        # Do NOT set GCM_INTERACTIVE — let GCM show its GUI
                        interactive_env.pop("GCM_INTERACTIVE", None)
                        interactive_env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"

                        result = run_cancellable_subprocess(
                            ["git", "pull"], cwd=git_root, env=interactive_env, timeout=120, build_id=build_id
                        )
                        if result.returncode == 0:
                            pull_output = result.stdout.strip()
                            if "Already up to date" in pull_output:
                                _log(on_log, "  ✓ Credentials saved! Already up to date")
                            else:
                                _log(on_log, f"  ✓ Credentials saved! Pulled latest changes: {pull_output}")
                            _log(on_log, "  ℹ Future builds will pull automatically without login.")
                            pull_success = True
                        else:
                            error_msg = result.stderr.strip() or result.stdout.strip()
                            _log(on_log, f"  ⚠ Git pull failed after login attempt: {error_msg}")
                    except subprocess.TimeoutExpired:
                        _log(on_log, "  ⚠ Git login timed out (2 min). Skipping pull.")
                    except Exception as exc:
                        _log(on_log, f"  ⚠ Git pull error: {exc}")

                if not pull_success:
                    _log(on_log, "    Proceeding to build with local workspace files.")
            else:
                _log(on_log, "  ℹ Not a git repository, skipping pull.")
        except Exception as exc:
            if isinstance(exc, RuntimeError) and "cancelled" in str(exc).lower():
                raise
            _log(on_log, f"  ⚠ Git pull failed: {exc}")
        _log(on_log, "")

        if is_build_cancelled(build_id):
            raise RuntimeError("Build cancelled by user.")

        # --- Stage the project ---
        _log(on_log, "▶ Staging project source...")
        try:
            staging_result = stage_project(project, plan, workspace_root, build_id=build_id)
        except Exception as exc:
            return BuildResult(
                status=BuildStatus.FAILED,
                build_method=BuildMethod.LOCAL,
                project_name=plan.project_name,
                environment=plan.environment,
                build_type=plan.build_type,
                command=plan.command,
                error_message=f"Staging failed: {exc}",
            )
        staged_root = Path(staging_result.staged_path)
        _log(on_log, f"  Staged at: {staged_root}")
        _log(on_log, f"  Applied {staging_result.applied_operations} patch operations")
        if staging_result.warnings:
            for warning in staging_result.warnings:
                _log(on_log, f"  ⚠ {warning}")
        _log(on_log, "")

        if is_build_cancelled(build_id):
            raise RuntimeError("Build cancelled by user.")

        # --- Decide build method ---
        method = _decide_method(force_method, github_config, on_log)

        # --- Execute build ---
        if method == BuildMethod.LOCAL:
            _log(on_log, "▶ Building locally with Flutter SDK...")
            _log(on_log, "")
            result = build_locally(plan, staged_root, build_id=build_id, on_log=on_log)
        else:
            _log(on_log, "▶ Building via GitHub Actions...")
            _log(on_log, "")
            result = _build_cloud(plan, staged_root, github_config, on_log, build_id=build_id)

        # --- Copy artifact to destination ---
        if result.succeeded and result.artifact_path and artifact_dest:
            result = _copy_artifact(result, artifact_dest, build_id, on_log)

        _log(on_log, "")
        _log(on_log, result.summary())
        return result

    except RuntimeError as exc:
        if "cancelled" in str(exc).lower():
            _log(on_log, "\n=== Build Cancelled by User ===")
            return BuildResult(
                status=BuildStatus.FAILED,
                build_method=force_method or BuildMethod.LOCAL,
                project_name=plan.project_name,
                environment=plan.environment,
                build_type=plan.build_type,
                command=plan.command,
                error_message="Build cancelled by user.",
            )
        raise



def _decide_method(
    force_method: Optional[BuildMethod],
    github_config: Optional[GitHubConfig],
    on_log: LogCallback,
) -> BuildMethod:
    """Decide whether to build locally or in the cloud."""
    if force_method == BuildMethod.LOCAL:
        _log(on_log, "  Build method: LOCAL (forced)")
        return BuildMethod.LOCAL
    if force_method == BuildMethod.CLOUD:
        _log(on_log, "  Build method: CLOUD (forced)")
        return BuildMethod.CLOUD

    # Auto-detect
    _log(on_log, "  Detecting Flutter SDK...")
    flutter_info = detect_flutter()
    if flutter_info:
        _log(on_log, f"  ✓ Found {flutter_info.summary()}")
        _log(on_log, f"  Build method: LOCAL (Flutter detected)")
        return BuildMethod.LOCAL

    _log(on_log, "  ✗ Flutter SDK not found on this machine")
    if github_config:
        _log(on_log, f"  Build method: CLOUD (GitHub → {github_config.repo_full_name})")
        return BuildMethod.CLOUD

    _log(on_log, "  ✗ No GitHub config either — will attempt local build (will fail)")
    return BuildMethod.LOCAL


def _build_cloud(
    plan: BuildPlan,
    staged_root: Path,
    github_config: Optional[GitHubConfig],
    on_log: LogCallback,
    build_id: str = "default",
) -> BuildResult:
    """Build via GitHub Actions."""
    if not github_config:
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.CLOUD,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command=plan.command,
            error_message=(
                "GitHub config not set. Run:\n"
                "  fdb config --github-token YOUR_TOKEN "
                "--github-owner YOUR_USERNAME --github-repo flutter-builds"
            ),
        )

    try:
        from fdb.cloud.github_api import build_on_github
        return build_on_github(plan, staged_root, github_config, on_log, build_id=build_id)
    except Exception as exc:
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.CLOUD,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command=plan.command,
            error_message=f"Cloud build failed: {exc}",
        )


def _copy_artifact(
    result: BuildResult, artifact_dest: Path, build_id: str, on_log: LogCallback
) -> BuildResult:
    """Copy the built artifact to the final destination directory."""
    if not result.artifact_path:
        return result
    try:
        artifact_dest.mkdir(parents=True, exist_ok=True)
        src = Path(result.artifact_path)
        if build_id and build_id != "default":
            dst_name = f"{src.stem}-{build_id}{src.suffix}"
        else:
            dst_name = src.name
        dst = artifact_dest / dst_name
        shutil.copy2(src, dst)
        _log(on_log, f"  Artifact copied to: {dst}")
        return BuildResult(
            status=result.status,
            build_method=result.build_method,
            project_name=result.project_name,
            environment=result.environment,
            build_type=result.build_type,
            command=result.command,
            artifact_path=str(dst),
            artifact_size_bytes=result.artifact_size_bytes,
            duration_seconds=result.duration_seconds,
            exit_code=result.exit_code,
            github_run_id=result.github_run_id,
            github_run_url=result.github_run_url,
            log_lines=result.log_lines,
            warnings=result.warnings,
        )
    except Exception as exc:
        _log(on_log, f"  ⚠ Failed to copy artifact: {exc}")
        result.warnings.append(f"Artifact copy failed: {exc}")
        return result


def _log(callback: LogCallback, message: str) -> None:
    if callback:
        callback(message)
