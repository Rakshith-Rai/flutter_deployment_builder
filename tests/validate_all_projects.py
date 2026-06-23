"""Validate every project in C:\\Flutter_Apps through the FDB pipeline.

For each project:
  1. Verify scan data is valid
  2. Run plan for local+apk
  3. Run plan for production+aab
  4. Run stage for local+apk
  5. Report any errors or warnings
"""
from __future__ import annotations

import json
import shutil
import sys
import traceback
from dataclasses import asdict
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from fdb.scanner.project_scanner import scan_portfolio, find_project
from fdb.rules.build_planner import create_build_plan
from fdb.patching.staging_workspace import stage_project

FLUTTER_APPS = Path(r"C:\Flutter_Apps")
WORKSPACE = Path(__file__).resolve().parent.parent / "validation_workspaces"


def main():
    print("=" * 80)
    print("FDB Portfolio Validation — Scanning C:\\Flutter_Apps")
    print("=" * 80)
    print()

    portfolio = scan_portfolio(FLUTTER_APPS)
    projects = portfolio.projects
    print(f"Found {len(projects)} projects\n")

    results = []

    for idx, project in enumerate(projects, 1):
        print(f"[{idx:2d}/{len(projects)}] {project.name}")
        result = {
            "project": project.name,
            "institution": project.institution_name,
            "scan_ok": True,
            "plan_local_apk_ok": False,
            "plan_prod_aab_ok": False,
            "stage_local_apk_ok": False,
            "scan_warnings": list(project.warnings),
            "plan_local_warnings": [],
            "plan_prod_warnings": [],
            "stage_warnings": [],
            "errors": [],
            "entry_files": [e.name for e in project.entry_files],
            "url_count": len(project.urls),
            "local_urls": project.local_url_count,
            "demo_urls": project.demo_url_count,
            "prod_urls": project.production_url_count,
            "signing_mode": project.android.signing_mode,
            "compatibility_lane": project.android.compatibility_lane,
            "confidence": project.confidence,
            "version": project.version,
            "has_android": project.android.has_android,
            "application_id": project.android.application_id,
        }

        # --- Plan: local apk ---
        try:
            plan_local = create_build_plan(
                project, "local", "apk", local_ip="192.168.1.100"
            )
            result["plan_local_apk_ok"] = True
            result["plan_local_warnings"] = list(plan_local.warnings)
            result["plan_local_target"] = plan_local.target_entry_file
            result["plan_local_command"] = plan_local.command
            result["plan_local_patches"] = len(plan_local.patch_operations)
        except Exception as exc:
            result["errors"].append(f"plan local/apk: {exc}")
            print(f"       [FAIL] Plan local/apk FAILED: {exc}")

        # --- Plan: production aab ---
        try:
            plan_prod = create_build_plan(
                project, "production", "aab",
                version_name="1.0.0", version_code=1,
            )
            result["plan_prod_aab_ok"] = True
            result["plan_prod_warnings"] = list(plan_prod.warnings)
            result["plan_prod_target"] = plan_prod.target_entry_file
            result["plan_prod_command"] = plan_prod.command
            result["plan_prod_patches"] = len(plan_prod.patch_operations)
        except Exception as exc:
            result["errors"].append(f"plan prod/aab: {exc}")
            print(f"       [FAIL] Plan prod/aab FAILED: {exc}")

        # --- Stage: local apk ---
        try:
            plan_for_stage = create_build_plan(
                project, "local", "apk", local_ip="192.168.1.100"
            )
            ws = WORKSPACE / project.name
            if ws.exists():
                shutil.rmtree(ws, ignore_errors=True)
            staging_result = stage_project(project, plan_for_stage, ws)
            result["stage_local_apk_ok"] = True
            result["stage_warnings"] = list(staging_result.warnings)
            result["staged_path"] = staging_result.staged_path
            result["stage_applied_ops"] = staging_result.applied_operations

            # Verify staged files exist
            staged = Path(staging_result.staged_path)
            if not (staged / "pubspec.yaml").exists():
                result["errors"].append("stage: pubspec.yaml missing in staged copy")
            if not (staged / "lib").exists():
                result["errors"].append("stage: lib/ missing in staged copy")
            wf = staged / ".github" / "workflows" / "flutter_apk_builder.yml"
            if not wf.exists():
                result["errors"].append("stage: workflow YAML missing in staged copy")

            # Clean up staged workspace
            shutil.rmtree(ws, ignore_errors=True)
        except Exception as exc:
            result["errors"].append(f"stage local/apk: {exc}")
            tb = traceback.format_exc()
            print(f"       [FAIL] Stage local/apk FAILED: {exc}")

        # --- Also test demo plan if project has demo URLs/entries ---
        has_demo = project.demo_url_count > 0 or any(
            e.environment_hint == "demo" for e in project.entry_files
        )
        if has_demo:
            try:
                plan_demo = create_build_plan(project, "demo", "apk")
                result["plan_demo_ok"] = True
                result["plan_demo_target"] = plan_demo.target_entry_file
            except Exception as exc:
                result["plan_demo_ok"] = False
                result["errors"].append(f"plan demo/apk: {exc}")
                print(f"       [FAIL] Plan demo/apk FAILED: {exc}")

        # Print summary line
        status_parts = []
        status_parts.append("scan:OK" if result["scan_ok"] else "scan:FAIL")
        status_parts.append("plan-local:OK" if result["plan_local_apk_ok"] else "plan-local:FAIL")
        status_parts.append("plan-prod:OK" if result["plan_prod_aab_ok"] else "plan-prod:FAIL")
        status_parts.append("stage:OK" if result["stage_local_apk_ok"] else "stage:FAIL")
        if has_demo:
            status_parts.append("plan-demo:OK" if result.get("plan_demo_ok") else "plan-demo:FAIL")

        errs = len(result["errors"])
        warns = len(result["scan_warnings"]) + len(result["plan_local_warnings"]) + len(result["plan_prod_warnings"]) + len(result["stage_warnings"])
        status_line = "  ".join(status_parts)
        suffix = f"  [{errs} errors, {warns} warnings]" if errs or warns else ""
        print(f"       {status_line}{suffix}")
        print()

        results.append(result)

    # Cleanup workspace root
    if WORKSPACE.exists():
        shutil.rmtree(WORKSPACE, ignore_errors=True)

    # --- Summary ---
    print()
    print("=" * 80)
    print("VALIDATION SUMMARY")
    print("=" * 80)

    total = len(results)
    scan_ok = sum(1 for r in results if r["scan_ok"])
    plan_local_ok = sum(1 for r in results if r["plan_local_apk_ok"])
    plan_prod_ok = sum(1 for r in results if r["plan_prod_aab_ok"])
    stage_ok = sum(1 for r in results if r["stage_local_apk_ok"])
    error_count = sum(len(r["errors"]) for r in results)

    print(f"  Total projects:    {total}")
    print(f"  Scan OK:           {scan_ok}/{total}")
    print(f"  Plan local/apk OK: {plan_local_ok}/{total}")
    print(f"  Plan prod/aab OK:  {plan_prod_ok}/{total}")
    print(f"  Stage local/apk OK:{stage_ok}/{total}")
    print(f"  Total errors:      {error_count}")
    print()

    # Projects with errors
    error_projects = [r for r in results if r["errors"]]
    if error_projects:
        print("PROJECTS WITH ERRORS:")
        for r in error_projects:
            print(f"  {r['project']}:")
            for e in r["errors"]:
                print(f"    [FAIL] {e}")
        print()

    # Projects with warnings (summary)
    warn_projects = [r for r in results if r["scan_warnings"] or r["plan_local_warnings"] or r["plan_prod_warnings"] or r["stage_warnings"]]
    if warn_projects:
        print(f"PROJECTS WITH WARNINGS ({len(warn_projects)}):")
        for r in warn_projects:
            all_warns = r["scan_warnings"] + r["plan_local_warnings"] + r["plan_prod_warnings"] + r["stage_warnings"]
            unique_warns = list(dict.fromkeys(all_warns))
            print(f"  {r['project']} ({len(unique_warns)} unique warnings):")
            for w in unique_warns[:5]:
                print(f"    [WARN] {w}")
            if len(unique_warns) > 5:
                print(f"    ... and {len(unique_warns)-5} more")
        print()

    # Detailed per-project table
    print("DETAILED RESULTS:")
    print(f"{'#':>3} {'Project':<40} {'Inst.':<20} {'Entries':<6} {'URLs':>5} {'Sign':<20} {'Lane':<15} {'Conf':>5}")
    print("-" * 120)
    for idx, r in enumerate(results, 1):
        entries_str = ",".join(r["entry_files"][:3])
        if len(r["entry_files"]) > 3:
            entries_str += f"+{len(r['entry_files'])-3}"
        print(f"{idx:3d} {r['project']:<40} {r['institution'][:20]:<20} {len(r['entry_files']):>4}   {r['url_count']:>5} {r['signing_mode']:<20} {r['compatibility_lane']:<15} {r['confidence']:.3f}")

    # Write results to JSON
    output = Path(__file__).parent.parent / "validation_results.json"
    with open(output, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\nDetailed results written to: {output}")

    return 0 if error_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
