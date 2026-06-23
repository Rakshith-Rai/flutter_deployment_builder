from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, List, Optional

from fdb.core.models import BuildPlan, PortfolioAnalysis, ProjectAnalysis
from fdb.patching.staging_workspace import stage_project
from fdb.rules.build_planner import create_build_plan
from fdb.scanner.project_scanner import find_project, scan_portfolio


class NullWriter:
    def write(self, text: str) -> None:
        pass
    def flush(self) -> None:
        pass


def main(argv: Optional[List[str]] = None) -> int:
    if sys.stdout is None:
        sys.stdout = NullWriter()
    if sys.stderr is None:
        sys.stderr = NullWriter()

    if argv is None:
        argv = sys.argv[1:]

    if not argv:
        argv = ["ui"]

    parser = argparse.ArgumentParser(prog="fdb", description="Flutter APK Builder")
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser("scan", help="Scan a Flutter projects root.")
    scan_parser.add_argument("root", help="Folder that contains Flutter projects.")
    scan_parser.add_argument("--output", "-o", help="Write metadata JSON to this file.")
    scan_parser.add_argument("--compact", action="store_true", help="Write compact JSON.")

    plan_parser = subparsers.add_parser("plan", help="Create a safe build plan.")
    plan_parser.add_argument("root", help="Folder that contains Flutter projects.")
    plan_parser.add_argument("project", help="Project folder name.")
    plan_parser.add_argument("--environment", "-e", required=True, help="local, demo, dev, staging, production.")
    plan_parser.add_argument("--build-type", "-b", required=True, choices=["apk", "aab"], help="APK or AAB.")
    plan_parser.add_argument("--local-ip", help="Replacement IP for local builds.")
    plan_parser.add_argument("--version-name", help="Build version name.")
    plan_parser.add_argument("--version-code", type=int, help="Build version code.")
    plan_parser.add_argument("--output", "-o", help="Write build plan JSON to this file.")

    stage_parser = subparsers.add_parser(
        "stage", help="Create a staged source copy and apply a build plan."
    )
    stage_parser.add_argument("root", help="Folder that contains Flutter projects.")
    stage_parser.add_argument("project", help="Project folder name.")
    stage_parser.add_argument("--environment", "-e", required=True, help="local, demo, dev, staging, production.")
    stage_parser.add_argument("--build-type", "-b", required=True, choices=["apk", "aab"], help="APK or AAB.")
    stage_parser.add_argument("--local-ip", help="Replacement IP for local builds.")
    stage_parser.add_argument("--version-name", help="Build version name.")
    stage_parser.add_argument("--version-code", type=int, help="Build version code.")
    stage_parser.add_argument(
        "--workspace",
        default="workspaces",
        help="Workspace folder for staged source copies.",
    )
    stage_parser.add_argument("--output", "-o", help="Write staging result JSON to this file.")

    # --- NEW: build command ---
    build_parser = subparsers.add_parser(
        "build", help="Scan, plan, stage, and build a Flutter project (local or cloud)."
    )
    build_parser.add_argument("root", help="Folder that contains Flutter projects.")
    build_parser.add_argument("project", help="Project folder name.")
    build_parser.add_argument("--environment", "-e", required=True, help="local, demo, dev, staging, production.")
    build_parser.add_argument("--build-type", "-b", required=True, choices=["apk", "aab"], help="APK or AAB.")
    build_parser.add_argument("--local-ip", help="Replacement IP for local builds.")
    build_parser.add_argument("--version-name", help="Build version name.")
    build_parser.add_argument("--version-code", type=int, help="Build version code.")
    build_parser.add_argument("--force-local", action="store_true", help="Force local Flutter build.")
    build_parser.add_argument("--force-cloud", action="store_true", help="Force GitHub Actions cloud build.")
    build_parser.add_argument(
        "--workspace", default="workspaces",
        help="Workspace folder for staged source copies.",
    )

    # --- NEW: config command ---
    config_parser = subparsers.add_parser("config", help="View or set configuration.")
    config_parser.add_argument("--show", action="store_true", help="Show current config.")
    config_parser.add_argument("--github-token", help="GitHub Personal Access Token.")
    config_parser.add_argument("--github-owner", help="GitHub username or organization.")
    config_parser.add_argument("--github-repo", help="GitHub repository name for builds.")
    config_parser.add_argument("--artifact-dir", help="Directory for downloaded artifacts.")
    config_parser.add_argument("--build-method", choices=["auto", "local", "cloud"],
                               help="Preferred build method.")
    config_parser.add_argument("--delete-old-artifacts", action="store_true", dest="delete_old_artifacts", default=None, help="Enable automatic artifact cleanup before cloud builds.")
    config_parser.add_argument("--no-delete-old-artifacts", action="store_false", dest="delete_old_artifacts", help="Disable automatic artifact cleanup before cloud builds.")

    # --- NEW: detect command ---
    subparsers.add_parser("detect", help="Detect if Flutter SDK is installed locally.")

    subparsers.add_parser("ui", help="Launch the desktop UI.")

    args = parser.parse_args(argv)
    if args.command == "scan":
        return _scan(args)
    if args.command == "plan":
        return _plan(args)
    if args.command == "stage":
        return _stage(args)
    if args.command == "build":
        return _build(args)
    if args.command == "config":
        return _config(args)
    if args.command == "detect":
        return _detect(args)
    if args.command == "ui":
        return _ui()
    parser.error("Unknown command.")
    return 2


def _scan(args: argparse.Namespace) -> int:
    portfolio = scan_portfolio(Path(args.root))
    payload = {
        "summary": portfolio.summary(),
        "projects": [asdict(project) for project in portfolio.projects],
        "ignored_folders": portfolio.ignored_folders,
    }
    _write_or_print(payload, args.output, compact=args.compact)
    summary = portfolio.summary()
    print(
        "Scanned {project_count} projects, {debug_signed_projects} debug-signed, "
        "{ignored_folder_count} ignored folders.".format(**summary)
    )
    return 0


def _plan(args: argparse.Namespace) -> int:
    portfolio = scan_portfolio(Path(args.root))
    project = find_project(portfolio, args.project)
    plan = create_build_plan(
        project=project,
        environment=args.environment,
        build_type=args.build_type,
        local_ip=args.local_ip,
        version_name=args.version_name,
        version_code=args.version_code,
    )
    payload = asdict(plan)
    _write_or_print(payload, args.output, compact=False)
    print(
        f"Build plan for {plan.project_name}: {plan.command} "
        f"({len(plan.patch_operations)} patch operations)"
    )
    return 0


def _stage(args: argparse.Namespace) -> int:
    portfolio = scan_portfolio(Path(args.root))
    project = find_project(portfolio, args.project)
    plan = create_build_plan(
        project=project,
        environment=args.environment,
        build_type=args.build_type,
        local_ip=args.local_ip,
        version_name=args.version_name,
        version_code=args.version_code,
    )
    result = stage_project(project, plan, Path(args.workspace))
    payload = {
        "plan": asdict(plan),
        "staging": asdict(result),
    }
    _write_or_print(payload, args.output, compact=False)
    print(
        f"Staged {project.name} at {result.staged_path} "
        f"({result.applied_operations} operations applied)"
    )
    if result.warnings:
        print("Warnings:")
        for warning in result.warnings:
            print(f"  - {warning}")
    return 0


def _build(args: argparse.Namespace) -> int:
    """Full build: scan → plan → stage → build (local or cloud)."""
    from fdb.builds.build_runner import run_build
    from fdb.builds.models import BuildMethod
    from fdb.core.config import load_config

    config = load_config()

    print("Scanning projects...")
    portfolio = scan_portfolio(Path(args.root))
    project = find_project(portfolio, args.project)

    print(f"Creating build plan for {project.name}...")
    plan = create_build_plan(
        project=project,
        environment=args.environment,
        build_type=args.build_type,
        local_ip=args.local_ip,
        version_name=args.version_name,
        version_code=args.version_code,
    )

    force_method = None
    if args.force_local:
        force_method = BuildMethod.LOCAL
    elif args.force_cloud:
        force_method = BuildMethod.CLOUD

    artifact_dest = Path(config.artifact_dir) / project.name / plan.environment
    github_config = config.to_github_config()

    result = run_build(
        project=project,
        plan=plan,
        workspace_root=Path(args.workspace),
        github_config=github_config,
        force_method=force_method,
        artifact_dest=artifact_dest,
        on_log=lambda msg: print(msg),
    )

    print()
    print("=" * 60)
    print(result.summary())
    if result.artifact_path:
        print(f"Artifact: {result.artifact_path}")
    if result.warnings:
        for w in result.warnings:
            print(f"  ⚠ {w}")
    print("=" * 60)

    return 0 if result.succeeded else 1


def _config(args: argparse.Namespace) -> int:
    """View or update configuration."""
    from fdb.core.config import load_config, save_config

    config = load_config()
    changed = False

    if args.github_token:
        config.github_token = args.github_token
        changed = True
    if args.github_owner:
        config.github_owner = args.github_owner
        changed = True
    if args.github_repo:
        config.github_repo = args.github_repo
        changed = True
    if args.artifact_dir:
        config.artifact_dir = args.artifact_dir
        changed = True
    if args.build_method:
        config.preferred_build_method = args.build_method
        changed = True
    if args.delete_old_artifacts is not None:
        config.delete_old_artifacts = args.delete_old_artifacts
        changed = True

    if changed:
        save_config(config)
        print("Configuration saved.")

    print(config.summary())
    return 0


def _detect(args: argparse.Namespace) -> int:
    """Detect local Flutter SDK."""
    from fdb.builds.local_builder import detect_flutter

    print("Checking for Flutter SDK...")
    info = detect_flutter()
    if info:
        print(f"[OK] {info.summary()}")
        print("Local builds are available.")
        return 0
    else:
        print("[NOT FOUND] Flutter SDK not found on this machine.")
        print("Builds will use GitHub Actions (cloud).")
        print("To install Flutter: https://docs.flutter.dev/get-started/install")
        return 1


def _ui() -> int:
    try:
        from fdb.ui.main_window import run
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            print(
                "PySide6 is not installed. Install project dependencies first:\n"
                "  python -m pip install -e .",
                file=sys.stderr,
            )
            return 1
        raise
    return run()


def _write_or_print(payload: Any, output: Optional[str], compact: bool) -> None:
    indent = None if compact else 2
    try:
        text = json.dumps(payload, indent=indent, ensure_ascii=False)
        if output:
            Path(output).write_text(text, encoding="utf-8")
        else:
            print(text)
    except UnicodeEncodeError:
        text = json.dumps(payload, indent=indent, ensure_ascii=True)
        if output:
            Path(output).write_text(text, encoding="utf-8")
        else:
            print(text)


if __name__ == "__main__":
    raise SystemExit(main())
