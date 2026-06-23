"""GitHub REST API client for cloud builds — push, dispatch, poll, download."""
from __future__ import annotations
import io
import json
import os
import subprocess
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from fdb.builds.local_builder import LogCallback, run_cancellable_subprocess, is_build_cancelled
from fdb.builds.models import BuildMethod, BuildResult, BuildStatus, GitHubConfig
from fdb.core.models import BuildPlan

API = "https://api.github.com"
POLL_INTERVAL = 15
MAX_POLL_ATTEMPTS = 120  # 30 minutes max

def build_on_github(
    plan: BuildPlan,
    staged_root: Path,
    config: GitHubConfig,
    on_log: LogCallback = None,
    build_id: Optional[str] = None,
) -> BuildResult:
    """Full cloud build: push source → dispatch workflow → poll → download artifact."""
    if not build_id:
        build_id = uuid.uuid4().hex[:12]
    branch = f"{config.branch_prefix}/{plan.project_name}/{build_id}"
    _log(on_log, f"  Build ID:  {build_id}")
    _log(on_log, f"  Repo:      {config.repo_full_name}")
    _log(on_log, f"  Branch:    {branch}")
    _log(on_log, "")
    start_time = time.time()
    log_lines: List[str] = []
    # 1. Ensure repo exists
    _log(on_log, "▶ Step 1/5: Checking GitHub repository...")
    if not _repo_exists(config):
        _log(on_log, f"  Creating private repo {config.repo_full_name}...")
        _create_repo(config)
        _log(on_log, "  ✓ Repository created")
    else:
        _log(on_log, "  ✓ Repository exists")
        if config.delete_old_artifacts:
            _log(on_log, "  Cleaning up old artifacts to free up storage quota...")
            try:
                _cleanup_old_artifacts(config, on_log)
            except Exception as exc:
                _log(on_log, f"  ⚠ Warning: Could not clean up old artifacts: {exc}")
        
    _log(on_log, "  Ensuring workflow configuration is up to date...")
    try:
        from fdb.cloud.github_setup import setup_repo_and_workflow
        setup_repo_and_workflow(config.token, config.owner, config.repo)
        _log(on_log, "  ✓ Workflow configuration updated")
    except Exception as exc:
        _log(on_log, f"  ⚠ Warning: Could not update workflow: {exc}")
    # 2. Push staged source to branch
    _log(on_log, "▶ Step 2/5: Pushing staged source to GitHub...")
    try:
        _git_push(staged_root, config, branch, on_log, build_id=build_id)
    except Exception as exc:
        return BuildResult(
            status=BuildStatus.FAILED, build_method=BuildMethod.CLOUD,
            project_name=plan.project_name, environment=plan.environment,
            build_type=plan.build_type, command=plan.command,
            error_message=f"Git push failed: {exc}", log_lines=log_lines,
        )
    _log(on_log, "  ✓ Source pushed")
    # 3. Dispatch workflow
    _log(on_log, "▶ Step 3/5: Triggering GitHub Actions workflow...")
    try:
        _dispatch_workflow(config, branch, build_id)
    except Exception as exc:
        return BuildResult(
            status=BuildStatus.FAILED, build_method=BuildMethod.CLOUD,
            project_name=plan.project_name, environment=plan.environment,
            build_type=plan.build_type, command=plan.command,
            error_message=f"Workflow dispatch failed: {exc}", log_lines=log_lines,
        )
    _log(on_log, "  ✓ Workflow dispatched")
    # 4. Poll for completion
    _log(on_log, "▶ Step 4/5: Waiting for build to complete...")
    run_id, run_url, conclusion = _poll_workflow(config, branch, build_id, on_log)
    if not run_id or conclusion != "success":
        error_msg = f"Workflow {conclusion or 'not found'}. Check: {run_url or 'GitHub'}"
        if run_id:
            try:
                _log(on_log, "  Checking workflow run logs for potential storage quota errors...")
                if _check_logs_for_quota_error(config, run_id):
                    error_msg = f"Workflow {conclusion or 'failed'} due to: Artifact storage quota has been hit. Please clean up remote artifacts."
            except Exception:
                pass
        return BuildResult(
            status=BuildStatus.FAILED, build_method=BuildMethod.CLOUD,
            project_name=plan.project_name, environment=plan.environment,
            build_type=plan.build_type, command=plan.command,
            github_run_id=run_id, github_run_url=run_url,
            error_message=error_msg,
            duration_seconds=time.time() - start_time, log_lines=log_lines,
        )
    _log(on_log, f"  ✓ Workflow succeeded: {run_url}")
    # 5. Download artifact
    _log(on_log, "▶ Step 5/5: Downloading build artifact...")
    artifact_path = _download_artifact(config, run_id, build_id, staged_root.parent, on_log)
    if not artifact_path:
        return BuildResult(
            status=BuildStatus.FAILED, build_method=BuildMethod.CLOUD,
            project_name=plan.project_name, environment=plan.environment,
            build_type=plan.build_type, command=plan.command,
            github_run_id=run_id, github_run_url=run_url,
            error_message="Artifact download failed.",
            duration_seconds=time.time() - start_time, log_lines=log_lines,
        )
    duration = time.time() - start_time
    artifact_size = Path(artifact_path).stat().st_size if Path(artifact_path).exists() else 0
    # Cleanup: delete remote branch
    try:
        _delete_branch(config, branch)
        _log(on_log, f"  ✓ Cleaned up branch {branch}")
    except Exception:
        pass
    _log(on_log, f"  ✓ Artifact: {artifact_path} ({artifact_size / (1024*1024):.1f} MB)")
    return BuildResult(
        status=BuildStatus.SUCCESS, build_method=BuildMethod.CLOUD,
        project_name=plan.project_name, environment=plan.environment,
        build_type=plan.build_type, command=plan.command,
        artifact_path=artifact_path, artifact_size_bytes=artifact_size,
        duration_seconds=duration, exit_code=0,
        github_run_id=run_id, github_run_url=run_url, log_lines=log_lines,
    )

# --- Public setup functions (called from Settings UI) ---
def validate_token(token: str) -> dict:
    """Validate a GitHub token and return user info. Returns dict with 'login', 'name', or raises."""
    from fdb.builds.models import GitHubConfig
    config = GitHubConfig(token=token, owner="", repo="")
    try:
        user = _api(config, "GET", "/user")
        return {"login": user["login"], "name": user.get("name", ""), "ok": True}
    except Exception as exc:
        raise RuntimeError(f"Token validation failed: {exc}") from exc

def setup_repo_and_workflow(token: str, owner: str, repo: str) -> dict:
    """Create repo if needed and push the workflow YAML to the default branch.
    
    Returns dict with 'repo_created', 'workflow_pushed', 'repo_url'.
    """
    import base64
    from fdb.builds.models import GitHubConfig
    from fdb.cloud.github_actions import generate_github_actions_workflow
    from fdb.core.models import BuildPlan
    config = GitHubConfig(token=token, owner=owner, repo=repo)
    result = {"repo_created": False, "workflow_pushed": False, "repo_url": f"https://github.com/{owner}/{repo}"}
    # 1. Create repo if it doesn't exist
    if not _repo_exists(config):
        _create_repo(config)
        result["repo_created"] = True
        # Wait a moment for GitHub to initialize the repo
        import time
        time.sleep(2)
    # 2. Generate a generic workflow YAML (build_type=apk as default template)
    workflow_content = _generic_workflow_yaml()
    # 3. Check if workflow already exists on default branch
    workflow_path = ".github/workflows/flutter_apk_builder.yml"
    try:
        existing = _api(config, "GET",
            f"/repos/{config.owner}/{config.repo}/contents/{workflow_path}")
        # Update existing file
        _api(config, "PUT", f"/repos/{config.owner}/{config.repo}/contents/{workflow_path}", {
            "message": "Update Flutter APK Builder workflow",
            "content": base64.b64encode(workflow_content.encode()).decode(),
            "sha": existing["sha"],
        })
        result["workflow_pushed"] = True
    except RuntimeError:
        # File doesn't exist, create it
        _api(config, "PUT", f"/repos/{config.owner}/{config.repo}/contents/{workflow_path}", {
            "message": "Add Flutter APK Builder workflow",
            "content": base64.b64encode(workflow_content.encode()).decode(),
        })
        result["workflow_pushed"] = True
    return result

def _generic_workflow_yaml() -> str:
    """Generate a generic workflow that works for both APK and AAB builds."""
    return """name: Flutter APK Builder
on:
  workflow_dispatch:
    inputs:
      build_id:
        description: Build identifier from Flutter APK Builder.
        required: true
        type: string
      flutter_version:
        description: Flutter SDK version to use.
        required: false
        type: string
        default: ""
concurrency:
  group: flutter-apk-builder-${{ github.event.inputs.build_id }}
  cancel-in-progress: false
jobs:
  android:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - name: Checkout
        uses: actions/checkout@v4
      - name: Setup Java
        uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '17'
      - name: Setup Flutter
        uses: subosito/flutter-action@v2
        with:
          flutter-version: ${{ github.event.inputs.flutter_version }}
          channel: ${{ github.event.inputs.flutter_version == '' && 'stable' || '' }}
          cache: true
      - name: Flutter pub get
        run: flutter pub get
      - name: Configure Android signing
        env:
          KEYSTORE_BASE64: ${{ secrets.FDB_KEYSTORE_BASE64 }}
          KEYSTORE_PASSWORD: ${{ secrets.FDB_KEYSTORE_PASSWORD }}
          KEY_ALIAS: ${{ secrets.FDB_KEY_ALIAS }}
          KEY_PASSWORD: ${{ secrets.FDB_KEY_PASSWORD }}
        run: |
          if [ -n "$KEYSTORE_BASE64" ]; then
            echo "Decoding custom signing keystore from secret..."
            echo "$KEYSTORE_BASE64" | base64 --decode > android/app/upload-keystore.jks
            printf "storePassword=%s\nkeyPassword=%s\nkeyAlias=%s\nstoreFile=upload-keystore.jks\n" "$KEYSTORE_PASSWORD" "$KEY_PASSWORD" "$KEY_ALIAS" > android/key.properties
          else
            echo "No custom keystore secrets found. Generating temporary debug signing key..."
            keytool -genkey -v -keystore android/app/debug.keystore -storepass android -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 -dname \"CN=Android Debug,O=Android,C=US\"
            printf "storePassword=android\nkeyPassword=android\nkeyAlias=androiddebugkey\nstoreFile=debug.keystore\n" > android/key.properties
          fi
      - name: Build Android APK
        run: flutter build apk --release --no-tree-shake-icons
      - name: Build Android AAB (if APK not the target)
        run: flutter build appbundle --release --no-tree-shake-icons
        continue-on-error: true
      - name: Upload APK artifact
        uses: actions/upload-artifact@v4
        with:
          name: ${{ github.event.inputs.build_id }}-apk
          path: build/app/outputs/flutter-apk/*.apk
          if-no-files-found: warn
          retention-days: 1
      - name: Upload AAB artifact
        uses: actions/upload-artifact@v4
        with:
          name: ${{ github.event.inputs.build_id }}-aab
          path: build/app/outputs/bundle/release/*.aab
          if-no-files-found: warn
          retention-days: 1
"""

# --- GitHub API helpers ---
def _api(config: GitHubConfig, method: str, path: str, body: Any = None) -> Any:
    """Make a GitHub REST API call."""
    url = f"{API}{path}"
    data = json.dumps(body).encode() if body else None
    req = Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {config.token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=30) as resp:
            response_data = resp.read()
            if response_data:
                return json.loads(response_data)
            return None
    except HTTPError as exc:
        error_body = exc.read().decode(errors="replace") if exc.fp else ""
        raise RuntimeError(f"GitHub API {method} {path}: {exc.code} {error_body[:300]}") from exc

def _repo_exists(config: GitHubConfig) -> bool:
    try:
        _api(config, "GET", f"/repos/{config.owner}/{config.repo}")
        return True
    except RuntimeError:
        return False

def _cleanup_old_artifacts(config: GitHubConfig, on_log: LogCallback = None) -> None:
    """Query and delete existing artifacts, workflow runs, and caches in the repository."""
    try:
        _log(on_log, f"  Cleaning up remote resources for repository '{config.owner}/{config.repo}'...")
        _cleanup_repo_resources(config, config.repo, on_log)
        _log(on_log, "  ✓ Repository cleanup completed.")
    except Exception as exc:
        _log(on_log, f"  ⚠ Cleanup failed: {exc}")

def _create_repo(config: GitHubConfig) -> None:
    try:
        _api(config, "POST", "/user/repos", {
            "name": config.repo,
            "private": True,
            "auto_init": True,
            "description": "Flutter APK Builder — automated cloud builds",
        })
    except Exception as exc:
        if "403" in str(exc) or "Resource not accessible" in str(exc):
            raise RuntimeError(
                f"Your GitHub Token does not have permission to create repositories.\n\n"
                f"To fix this, either:\n"
                f"1. Change 'Repository access' in your token settings to 'All repositories' (recommended).\n"
                f"2. Or, create a private repository named '{config.repo}' at github.com/new first, "
                f"then select it under 'Repository access' in your token settings."
            ) from exc
        raise

def _dispatch_workflow(config: GitHubConfig, branch: str, build_id: str) -> None:
    path = f"/repos/{config.owner}/{config.repo}/actions/workflows/flutter_apk_builder.yml/dispatches"
    _api(config, "POST", path, {
        "ref": branch,
        "inputs": {
            "build_id": build_id,
            "flutter_version": config.flutter_version,
        },
    })

_cancelled_cloud_builds = set()

def cancel_cloud_build(build_id: str = "default") -> None:
    _cancelled_cloud_builds.add(build_id)

def is_cloud_cancelled(build_id: str = "default") -> bool:
    return build_id in _cancelled_cloud_builds

def reset_cloud_cancelled(build_id: str = "default") -> None:
    _cancelled_cloud_builds.discard(build_id)


def _poll_workflow(
    config: GitHubConfig, branch: str, build_id: str, on_log: LogCallback
) -> tuple:
    """Poll until the workflow run completes. Returns (run_id, run_url, conclusion)."""
    # Wait a few seconds for the run to appear in small increments to stay responsive
    for _ in range(5):
        if is_cloud_cancelled(build_id):
            return None, None, "cancelled"
        time.sleep(1)

    run_id = None
    run_url = None
    url_logged = False
    for attempt in range(MAX_POLL_ATTEMPTS):
        if is_cloud_cancelled(build_id):
            if run_id:
                try:
                    _api(config, "POST", f"/repos/{config.owner}/{config.repo}/actions/runs/{run_id}/cancel")
                except Exception:
                    pass
            return run_id, run_url, "cancelled"
        try:
            runs = _api(config, "GET",
                f"/repos/{config.owner}/{config.repo}/actions/runs?branch={branch}&per_page=5")
            if runs and runs.get("workflow_runs"):
                run = runs["workflow_runs"][0]
                run_id = run["id"]
                run_url = run["html_url"]
                status = run["status"]
                conclusion = run.get("conclusion")
                if not url_logged:
                    _log(on_log, f"  GitHub Run URL: {run_url}")
                    url_logged = True
                if status == "completed":
                    return run_id, run_url, conclusion
                _log(on_log, f"  ⏳ Status: {status} (attempt {attempt + 1})...")
        except Exception as exc:
            _log(on_log, f"  ⚠ Poll error: {exc}")

        # Sleep in 1-second intervals so we can respond instantly to cancellation
        for _ in range(POLL_INTERVAL):
            if is_cloud_cancelled(build_id):
                if run_id:
                    try:
                        _api(config, "POST", f"/repos/{config.owner}/{config.repo}/actions/runs/{run_id}/cancel")
                    except Exception:
                        pass
                return run_id, run_url, "cancelled"
            time.sleep(1)
    return None, None, "timeout"

class SafeRedirectHandler(HTTPRedirectHandler):
    """Strip authorization headers when redirecting to a different host (e.g. AWS S3)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        import urllib.parse
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        old_host = urllib.parse.urlparse(req.full_url).netloc
        new_host = urllib.parse.urlparse(new_req.full_url).netloc
        if old_host != new_host:
            for key in list(new_req.headers.keys()):
                if key.lower() == "authorization":
                    new_req.remove_header(key)
            for key in list(new_req.unredirected_hdrs.keys()):
                if key.lower() == "authorization":
                    new_req.remove_header(key)
        return new_req

def _download_artifact(
    config: GitHubConfig, run_id: int, build_id: str, dest_dir: Path, on_log: LogCallback
) -> Optional[str]:
    """Download the first artifact from a workflow run."""
    try:
        artifacts = _api(config, "GET",
            f"/repos/{config.owner}/{config.repo}/actions/runs/{run_id}/artifacts")
        if not artifacts or not artifacts.get("artifacts"):
            _log(on_log, "  ✗ No artifacts found in workflow run")
            return None
        artifact = artifacts["artifacts"][0]
        artifact_name = artifact["name"]
        download_url = artifact["archive_download_url"]
        _log(on_log, f"  Downloading: {artifact_name}...")
        # Download the zip
        req = Request(download_url)
        req.add_header("Authorization", f"Bearer {config.token}")
        req.add_header("Accept", "application/vnd.github+json")
        opener = build_opener(SafeRedirectHandler)
        with opener.open(req, timeout=120) as resp:
            zip_data = resp.read()
        # Extract
        dest_dir.mkdir(parents=True, exist_ok=True)
        extracted_path = None
        with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
            for name in zf.namelist():
                if name.endswith((".apk", ".aab")):
                    zf.extract(name, dest_dir)
                    extracted_path = str(dest_dir / name)
                    break
            if not extracted_path and zf.namelist():
                zf.extractall(dest_dir)
                extracted_path = str(dest_dir / zf.namelist()[0])
        return extracted_path
    except Exception as exc:
        _log(on_log, f"  ✗ Download failed: {exc}")
        return None

def _delete_branch(config: GitHubConfig, branch: str) -> None:
    _api(config, "DELETE", f"/repos/{config.owner}/{config.repo}/git/refs/heads/{branch}")

# --- Git operations ---
def _git_push(staged_root: Path, config: GitHubConfig, branch: str, on_log: LogCallback, build_id: str = "default") -> None:
    """Initialize git in staged workspace and push to GitHub."""
# Staged root already contains the custom workflow file generated by staging_workspace.py
    remote_url = f"https://x-access-token:{config.token}@github.com/{config.owner}/{config.repo}.git"
    setup_commands = [
        ["git", "init"],
        ["git", "checkout", "-b", branch],
        ["git", "add", "-A"],
        ["git", "commit", "-m", f"FDB build: {branch}"],
        ["git", "remote", "add", "origin", remote_url],
    ]
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    
    for cmd in setup_commands:
        display_cmd = cmd if "token" not in str(cmd) else cmd[:4] + ["***"]
        _log(on_log, f"  $ {' '.join(display_cmd)}")
        result = run_cancellable_subprocess(
            cmd, cwd=staged_root, env=env, timeout=30, build_id=build_id
        )
        if result.returncode != 0:
            error = result.stderr.strip() or result.stdout.strip()
            # Mask token in error output
            error = error.replace(config.token, "***")
            raise RuntimeError(f"'{' '.join(display_cmd)}' failed: {error}")

    push_cmd = ["git", "-c", "credential.helper=", "push", "--force", "origin", branch]
    display_push_cmd = ["git", "-c", "credential.helper=", "push", "--force", "origin", branch]
    
    max_retries = 3
    retry_delay = 5
    push_success = False
    last_error = ""

    for attempt in range(max_retries):
        if is_build_cancelled(build_id):
            raise RuntimeError("Build cancelled by user.")
        _log(on_log, f"  $ {' '.join(display_push_cmd)} (attempt {attempt + 1}/{max_retries})")
        try:
            result = run_cancellable_subprocess(
                push_cmd, cwd=staged_root, env=env, timeout=120, build_id=build_id
            )
            if result.returncode == 0:
                push_success = True
                break
            else:
                last_error = result.stderr.strip() or result.stdout.strip()
                last_error = last_error.replace(config.token, "***")
                _log(on_log, f"  ⚠ Git push failed (attempt {attempt + 1}/{max_retries}): {last_error}")
        except subprocess.TimeoutExpired:
            last_error = "Command timed out after 120 seconds"
            _log(on_log, f"  ⚠ Git push timed out (attempt {attempt + 1}/{max_retries})")
        except Exception as exc:
            if isinstance(exc, RuntimeError) and "cancelled" in str(exc).lower():
                raise
            last_error = str(exc).replace(config.token, "***")
            _log(on_log, f"  ⚠ Git push failed with exception (attempt {attempt + 1}/{max_retries}): {last_error}")

        if attempt < max_retries - 1:
            time.sleep(retry_delay)

    if not push_success:
        raise RuntimeError(f"'{' '.join(display_push_cmd)}' failed after {max_retries} attempts. Last error: {last_error}")

def _log(callback: LogCallback, message: str) -> None:
    if callback:
        callback(message)

def _check_logs_for_quota_error(config: GitHubConfig, run_id: int) -> bool:
    """Download workflow run logs zip and scan for artifact storage quota errors."""
    try:
        url = f"/repos/{config.owner}/{config.repo}/actions/runs/{run_id}/logs"
        req = Request(f"{API}{url}")
        req.add_header("Authorization", f"Bearer {config.token}")
        req.add_header("Accept", "application/vnd.github+json")
        opener = build_opener(SafeRedirectHandler)
        with opener.open(req, timeout=30) as resp:
            zip_data = resp.read()
        
        with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
            for name in zf.namelist():
                with zf.open(name) as f:
                    content = f.read().decode(errors="ignore")
                    if "Artifact storage quota has been hit" in content or "Failed to CreateArtifact" in content:
                        return True
    except Exception:
        pass
    return False

def _get_owner_repos(config: GitHubConfig) -> List[str]:
    """Fetch repository names owned by the configured owner/organization."""
    repos = []
    try:
        # Check if owner is an organization or user
        owner_info = _api(config, "GET", f"/users/{config.owner}")
        is_org = owner_info.get("type") == "Organization"
        
        if is_org:
            path = f"/orgs/{config.owner}/repos?per_page=100"
        else:
            path = "/user/repos?affiliation=owner&per_page=100"
            
        data = _api(config, "GET", path)
        if isinstance(data, list):
            repos = [repo["name"] for repo in data]
    except Exception:
        # Fallback to simpler list if above fails
        try:
            data = _api(config, "GET", "/user/repos?per_page=100")
            if isinstance(data, list):
                repos = [repo["name"] for repo in data if repo.get("owner", {}).get("login", "").lower() == config.owner.lower()]
        except Exception:
            pass
    return repos

def _cleanup_repo_resources(config: GitHubConfig, repo_name: str, on_log: LogCallback = None) -> None:
    """Delete all artifacts, workflow runs, and caches in a single repository."""
    # 1. Delete Caches
    try:
        cache_path = f"/repos/{config.owner}/{repo_name}/actions/caches"
        cache_data = _api(config, "GET", cache_path)
        if cache_data and cache_data.get("actions_caches"):
            caches = cache_data["actions_caches"]
            _log(on_log, f"    Found {len(caches)} caches in '{repo_name}'. Deleting...")
            for c in caches:
                cid = c["id"]
                try:
                    _api(config, "DELETE", f"/repos/{config.owner}/{repo_name}/actions/caches/{cid}")
                except Exception as e:
                    _log(on_log, f"      ⚠ Failed to delete cache {cid}: {e}")
    except Exception as e:
        _log(on_log, f"    ⚠ Could not check caches in '{repo_name}': {e}")

    # 2. Delete Artifacts
    try:
        art_path = f"/repos/{config.owner}/{repo_name}/actions/artifacts"
        art_data = _api(config, "GET", art_path)
        if art_data and art_data.get("artifacts"):
            artifacts = art_data["artifacts"]
            _log(on_log, f"    Found {len(artifacts)} artifacts in '{repo_name}'. Deleting...")
            for art in artifacts:
                art_id = art["id"]
                name = art["name"]
                try:
                    _api(config, "DELETE", f"/repos/{config.owner}/{repo_name}/actions/artifacts/{art_id}")
                except Exception as e:
                    _log(on_log, f"      ⚠ Failed to delete artifact {name}: {e}")
    except Exception as e:
        _log(on_log, f"    ⚠ Could not check artifacts in '{repo_name}': {e}")

    # 3. Delete Workflow Runs
    try:
        run_path = f"/repos/{config.owner}/{repo_name}/actions/runs?per_page=100"
        run_data = _api(config, "GET", run_path)
        if run_data and run_data.get("workflow_runs"):
            runs = run_data["workflow_runs"]
            _log(on_log, f"    Found {len(runs)} workflow runs in '{repo_name}'. Deleting runs...")
            for run in runs:
                run_id = run["id"]
                try:
                    _api(config, "DELETE", f"/repos/{config.owner}/{repo_name}/actions/runs/{run_id}")
                except Exception as e:
                    _log(on_log, f"      ⚠ Failed to delete workflow run {run_id}: {e}")
    except Exception as e:
        _log(on_log, f"    ⚠ Could not check workflow runs in '{repo_name}': {e}")

def delete_all_account_artifacts(config: GitHubConfig, on_log: LogCallback = None) -> None:
    """Find and delete actions artifacts, runs, and caches across all repositories owned by the user/organization."""
    _log(on_log, "Starting account-wide resource cleanup...")
    try:
        repos = _get_owner_repos(config)
        if not repos:
            _log(on_log, "  No repositories found to clean up.")
            return
        
        _log(on_log, f"  Found {len(repos)} repositories under '{config.owner}'. Scanning for resources...")
        for repo_name in repos:
            _log(on_log, f"  Cleaning up repository '{config.owner}/{repo_name}'...")
            try:
                _cleanup_repo_resources(config, repo_name, on_log)
            except Exception as e:
                _log(on_log, f"    ⚠ Error cleaning up repository '{repo_name}': {e}")
        _log(on_log, "  ✓ Finished account-wide resource cleanup.")
    except Exception as exc:
        _log(on_log, f"  ⚠ Account-wide cleanup failed: {exc}")
