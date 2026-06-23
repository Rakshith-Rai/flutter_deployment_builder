"""Detect local Flutter SDK and run builds on the user's machine."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable, List, Optional

from fdb.builds.models import BuildMethod, BuildResult, BuildStatus, FlutterInfo
from fdb.core.models import BuildPlan


LogCallback = Optional[Callable[[str], None]]


def detect_flutter() -> Optional[FlutterInfo]:
    """Check if Flutter SDK is available on this machine.

    Returns FlutterInfo if found, None otherwise.
    """
    flutter_cmd = shutil.which("flutter")
    if not flutter_cmd:
        # Also check common install locations on Windows
        common_paths = [
            Path.home() / "flutter" / "bin" / "flutter",
            Path.home() / "flutter" / "bin" / "flutter.bat",
            Path("C:/flutter/bin/flutter.bat"),
            Path("C:/src/flutter/bin/flutter.bat"),
        ]
        for path in common_paths:
            if path.exists():
                flutter_cmd = str(path)
                break
        if not flutter_cmd:
            return None

    try:
        result = subprocess.run(
            [flutter_cmd, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0:
            return None
        return _parse_flutter_version(result.stdout, flutter_cmd)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


_active_processes = {}
_cancelled_builds = set()

def _kill_process_tree(process: subprocess.Popen) -> None:
    """Terminate a process and all of its child processes recursively on Windows, or kill on other OS."""
    if os.name == "nt":
        try:
            # Force kill the process and all of its descendants recursively
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            print(f"[DEBUG] taskkill successfully invoked for PID={process.pid}")
        except Exception as e:
            print(f"[DEBUG] taskkill failed: {e}")
            try:
                process.kill()
            except Exception:
                pass
    else:
        try:
            process.kill()
        except Exception:
            pass

def register_active_process(build_id: str, process: subprocess.Popen) -> None:
    _active_processes[build_id] = process
    print(f"[DEBUG] registered active process build_id={build_id}, PID={process.pid}")
    if is_build_cancelled(build_id):
        print(f"[DEBUG] build_id={build_id} is already cancelled, terminating immediately...")
        _kill_process_tree(process)

def unregister_active_process(build_id: str) -> None:
    _active_processes.pop(build_id, None)
    print(f"[DEBUG] unregistered active process build_id={build_id}")

def cancel_build(build_id: str) -> None:
    _cancelled_builds.add(build_id)
    print(f"[DEBUG] cancel_build called for build_id={build_id}")
    print(f"[DEBUG] _active_processes keys: {list(_active_processes.keys())}")
    process = _active_processes.get(build_id)
    if process:
        print(f"[DEBUG] process PID found: {process.pid}")
        if process.poll() is None:
            print(f"[DEBUG] process is running, terminating process tree...")
            _kill_process_tree(process)
        else:
            print(f"[DEBUG] process already polled: {process.poll()}")
    else:
        print("[DEBUG] process not found in _active_processes")


def cancel_active_build() -> None:
    cancel_build("default")

def is_build_cancelled(build_id: str = "default") -> bool:
    return build_id in _cancelled_builds

def reset_build_cancel_flag(build_id: str = "default") -> None:
    _cancelled_builds.discard(build_id)
    _active_processes.pop(build_id, None)


def run_cancellable_subprocess(
    args: list[str],
    cwd: Optional[Path] = None,
    build_id: str = "default",
    env: Optional[dict] = None,
    timeout: Optional[int] = None,
) -> subprocess.CompletedProcess:
    """Run a subprocess while allowing it to be cancelled via register/unregister."""
    if is_build_cancelled(build_id):
        raise RuntimeError("Build cancelled by user.")

    process = subprocess.Popen(
        args,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    register_active_process(build_id, process)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        if is_build_cancelled(build_id):
            raise RuntimeError("Build cancelled by user.")
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        _kill_process_tree(process)
        raise
    finally:
        unregister_active_process(build_id)




def build_locally(
    plan: BuildPlan,
    staged_root: Path,
    build_id: str = "default",
    on_log: LogCallback = None,
) -> BuildResult:
    """Run a Flutter build command locally inside the staged workspace.

    This executes the exact build command from the plan (e.g. 'flutter build apk --release')
    inside the staged project source.

    Args:
        plan: The build plan containing the command and metadata.
        staged_root: Path to the staged source copy.
        build_id: Unique build identifier.
        on_log: Optional callback for real-time log streaming.

    Returns:
        BuildResult with artifact path, logs, and status.
    """
    _log(on_log, f"=== Local Build: {plan.project_name} ===")
    _log(on_log, f"Environment: {plan.environment}")
    _log(on_log, f"Build type: {plan.build_type}")
    _log(on_log, f"Command: {plan.command}")
    _log(on_log, f"Working directory: {staged_root}")
    _log(on_log, "")

    flutter_info = detect_flutter()
    if not flutter_info:
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.LOCAL,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command=plan.command,
            error_message="Flutter SDK not found on PATH. Cannot build locally.",
        )

    _log(on_log, f"Using {flutter_info.summary()}")
    _log(on_log, "")

    # Run flutter pub get first
    _log(on_log, "--- flutter pub get ---")
    pub_result = _run_command(
        [flutter_info.flutter_path, "pub", "get"],
        cwd=staged_root,
        build_id=build_id,
        on_log=on_log,
        timeout=120,
    )
    if is_build_cancelled(build_id):
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.LOCAL,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command="flutter pub get",
            error_message="Build cancelled by user.",
        )
    if pub_result.returncode != 0:
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.LOCAL,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command="flutter pub get",
            exit_code=pub_result.returncode,
            log_lines=pub_result.log_lines,
            error_message="flutter pub get failed.",
        )

    # Run the actual build
    _log(on_log, "")
    _log(on_log, f"--- {plan.command} ---")
    start_time = time.time()
    build_args = plan.command.split()
    if build_args and build_args[0] == "flutter":
        build_args[0] = flutter_info.flutter_path
    build_result = _run_command(
        build_args,
        cwd=staged_root,
        build_id=build_id,
        on_log=on_log,
        timeout=600,  # 10 minute timeout
    )
    duration = time.time() - start_time

    if is_build_cancelled(build_id):
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.LOCAL,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command=plan.command,
            error_message="Build cancelled by user.",
        )
    if build_result.returncode != 0:
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.LOCAL,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command=plan.command,
            exit_code=build_result.returncode,
            duration_seconds=duration,
            log_lines=pub_result.log_lines + build_result.log_lines,
            error_message=f"Build command exited with code {build_result.returncode}.",
        )

    # Find the built artifact
    artifact_path = _find_artifact(staged_root, plan.build_type)
    if not artifact_path:
        return BuildResult(
            status=BuildStatus.FAILED,
            build_method=BuildMethod.LOCAL,
            project_name=plan.project_name,
            environment=plan.environment,
            build_type=plan.build_type,
            command=plan.command,
            exit_code=0,
            duration_seconds=duration,
            log_lines=pub_result.log_lines + build_result.log_lines,
            error_message="Build succeeded but artifact file not found.",
        )

    artifact_size = artifact_path.stat().st_size
    _log(on_log, "")
    _log(on_log, f"✓ Build succeeded in {duration:.1f}s")
    _log(on_log, f"✓ Artifact: {artifact_path} ({artifact_size / (1024*1024):.1f} MB)")

    return BuildResult(
        status=BuildStatus.SUCCESS,
        build_method=BuildMethod.LOCAL,
        project_name=plan.project_name,
        environment=plan.environment,
        build_type=plan.build_type,
        command=plan.command,
        artifact_path=str(artifact_path),
        artifact_size_bytes=artifact_size,
        duration_seconds=duration,
        exit_code=0,
        log_lines=pub_result.log_lines + build_result.log_lines,
    )


class _CommandResult:
    """Internal result from running a subprocess command."""
    def __init__(self, returncode: int, log_lines: List[str]):
        self.returncode = returncode
        self.log_lines = log_lines


def _run_command(
    args: List[str],
    cwd: Path,
    build_id: str = "default",
    on_log: LogCallback = None,
    timeout: int = 300,
) -> _CommandResult:
    """Run a command, stream output, return result."""
    log_lines: List[str] = []
    env = os.environ.copy()
    # Ensure Flutter uses non-interactive mode
    env["CI"] = "true"

    try:
        process = subprocess.Popen(
            args,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        register_active_process(build_id, process)
    except FileNotFoundError:
        msg = f"Command not found: {args[0]}"
        _log(on_log, msg)
        return _CommandResult(returncode=127, log_lines=[msg])

    try:
        assert process.stdout is not None
        for line in process.stdout:
            line = line.rstrip("\n\r")
            log_lines.append(line)
            _log(on_log, line)
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(process)
        msg = f"Command timed out after {timeout}s"
        _log(on_log, msg)
        log_lines.append(msg)
        return _CommandResult(returncode=-1, log_lines=log_lines)
    finally:
        unregister_active_process(build_id)


    return _CommandResult(returncode=process.returncode, log_lines=log_lines)


def _find_artifact(staged_root: Path, build_type: str) -> Optional[Path]:
    """Find the built APK or AAB file in the Flutter build output."""
    if build_type == "apk":
        search_dirs = [
            staged_root / "build" / "app" / "outputs" / "flutter-apk",
            staged_root / "build" / "app" / "outputs" / "apk" / "release",
        ]
        glob_pattern = "*.apk"
    else:
        search_dirs = [
            staged_root / "build" / "app" / "outputs" / "bundle" / "release",
        ]
        glob_pattern = "*.aab"

    for search_dir in search_dirs:
        if not search_dir.exists():
            continue
        artifacts = sorted(search_dir.glob(glob_pattern), key=lambda p: p.stat().st_size, reverse=True)
        if artifacts:
            return artifacts[0]

    return None


def _parse_flutter_version(output: str, flutter_path: str) -> Optional[FlutterInfo]:
    """Parse 'flutter --version' output."""
    version_match = re.search(r"Flutter\s+(\S+)", output)
    channel_match = re.search(r"channel\s+(\S+)", output)
    dart_match = re.search(r"Dart\s+(\S+)", output)

    if not version_match:
        return None

    return FlutterInfo(
        flutter_version=version_match.group(1),
        channel=channel_match.group(1) if channel_match else "unknown",
        dart_version=dart_match.group(1) if dart_match else "unknown",
        flutter_path=flutter_path,
        can_build_android=True,  # Assume yes if flutter exists
    )


def _log(callback: LogCallback, message: str) -> None:
    if callback:
        callback(message)
