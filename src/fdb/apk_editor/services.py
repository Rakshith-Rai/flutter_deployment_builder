from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fdb.apk_editor.models import APKMetadata, URLOccurrence


EXCLUDED_URL_PREFIXES = {
    "http://schemas.android.com",
    "http://www.w3.org",
    "http://www.xml.org",
    "http://schemas.xmlsoap.org",
    "https://github.com",
    "http://ns.adobe.com",
    "https://ns.adobe.com",
    "http://purl.org",
    "http://apache.org",
    "http://xml.org",
    "http://xmlpull.org",
    "http://java.sun.com",
    "https://www.googleapis.com/auth",
    "http://www.openexr.com",
}

SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
    ".ttf", ".otf", ".woff", ".woff2",
    ".mp3", ".mp4", ".wav", ".ogg", ".flac", ".m4a",
    ".pdf", ".zip", ".gz", ".tar"
}


def get_config_dir() -> Path:
    from fdb.core.config import CONFIG_DIR
    return CONFIG_DIR


def get_apktool_path() -> Path:
    return get_config_dir() / "bin" / "apktool.jar"


def ensure_apktool(progress_callback=None) -> Path:
    apktool_path = get_apktool_path()
    if apktool_path.exists():
        return apktool_path

    apktool_path.parent.mkdir(parents=True, exist_ok=True)
    url = "https://github.com/iBotPeaches/Apktool/releases/download/v2.10.0/apktool_2.10.0.jar"
    if progress_callback:
        progress_callback("Downloading apktool.jar (v2.10.0) from GitHub...")

    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req) as response, open(apktool_path, "wb") as out_file:
            total_size = int(response.info().get("Content-Length", 0))
            downloaded = 0
            block_size = 8192
            while True:
                buffer = response.read(block_size)
                if not buffer:
                    break
                downloaded += len(buffer)
                out_file.write(buffer)
                if total_size and progress_callback:
                    percent = int(downloaded * 100 / total_size)
                    progress_callback(f"Downloading apktool.jar: {percent}% ({downloaded // 1024} KB / {total_size // 1024} KB)")
        if progress_callback:
            progress_callback("apktool.jar downloaded successfully.")
    except Exception as e:
        if apktool_path.exists():
            try:
                apktool_path.unlink()
            except Exception:
                pass
        raise RuntimeError(f"Failed to download apktool.jar: {e}")

    return apktool_path


def detect_android_tools() -> Dict[str, Optional[str]]:
    # Find Java
    java_path = None
    as_paths = [
        Path(r"C:\Program Files\Android\Android Studio\jbr\bin\java.exe"),
        Path(r"C:\Program Files\Android\Android Studio\jre\bin\java.exe"),
    ]
    for p in as_paths:
        if p.exists():
            java_path = str(p)
            break
    if not java_path:
        java_path = shutil.which("java")

    # Find AAPT2 and apksigner
    aapt2_path = None
    apksigner_path = None

    sdk_home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    sdk_paths = []
    if sdk_home:
        sdk_paths.append(Path(sdk_home))
    sdk_paths.append(Path.home() / "AppData" / "Local" / "Android" / "Sdk")

    for sdk_path in sdk_paths:
        if not sdk_path.exists():
            continue
        build_tools = sdk_path / "build-tools"
        if build_tools.exists():
            versions = []
            for item in build_tools.iterdir():
                # Make sure it's a directory and name is version-like
                if item.is_dir() and re.match(r"^\d+(\.\d+)*", item.name):
                    parts = [int(x) for x in item.name.split(".") if x.isdigit()]
                    versions.append((parts, item))

            # Sort descending
            versions.sort(key=lambda x: x[0], reverse=True)
            for _, v_dir in versions:
                aapt2 = v_dir / "aapt2.exe"
                apksigner = v_dir / "apksigner.bat"
                if aapt2.exists() and apksigner.exists():
                    aapt2_path = str(aapt2)
                    apksigner_path = str(apksigner)
                    break
            if aapt2_path:
                break

    if not aapt2_path:
        aapt2_path = shutil.which("aapt2")
    if not apksigner_path:
        apksigner_path = shutil.which("apksigner")

    return {
        "java": java_path,
        "aapt2": aapt2_path,
        "apksigner": apksigner_path,
    }


def get_subprocess_env(java_path: Optional[str]) -> Dict[str, str]:
    env = os.environ.copy()
    if java_path:
        java_bin_dir = str(Path(java_path).parent)
        java_home_dir = str(Path(java_path).parent.parent)
        env["PATH"] = java_bin_dir + os.pathsep + env.get("PATH", "")
        env["JAVA_HOME"] = java_home_dir
    return env


def extract_apk(apk_path: Path, temp_dir: Path, progress_callback=None) -> None:
    apktool_path = ensure_apktool(progress_callback)
    tools = detect_android_tools()
    java_exe = tools["java"]
    if not java_exe:
        raise FileNotFoundError("Java executable not found. Please make sure Java or Android Studio is installed.")

    cmd = [java_exe, "-jar", str(apktool_path), "d", "-f", "-o", str(temp_dir), str(apk_path)]
    if progress_callback:
        progress_callback(f"Extracting APK using apktool...")
        progress_callback(f"Running command: {' '.join(cmd)}")

    env = get_subprocess_env(java_exe)
    # Hide window on Windows
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        startupinfo=startupinfo
    )

    if process.stdout:
        for line in process.stdout:
            if progress_callback:
                progress_callback(line.strip())

    process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"apktool extraction failed with code {process.returncode}")


def resolve_app_label(temp_dir: Path, label_ref: str) -> str:
    if not label_ref or not label_ref.startswith("@string/"):
        return label_ref

    string_name = label_ref.split("/")[-1]
    # Check default strings file
    strings_xml = temp_dir / "res" / "values" / "strings.xml"
    if not strings_xml.exists():
        return label_ref

    try:
        ET.register_namespace("android", "http://schemas.android.com/apk/res/android")
        tree = ET.parse(strings_xml)
        root = tree.getroot()
        for string_elem in root.findall("string"):
            if string_elem.get("name") == string_name:
                return string_elem.text or label_ref
    except Exception:
        pass
    return label_ref


def parse_apk_metadata(temp_dir: Path) -> APKMetadata:
    manifest_xml = temp_dir / "AndroidManifest.xml"
    if not manifest_xml.exists():
        raise FileNotFoundError("AndroidManifest.xml not found in extracted APK workspace.")

    ET.register_namespace("android", "http://schemas.android.com/apk/res/android")
    tree = ET.parse(manifest_xml)
    root = tree.getroot()

    package_name = root.get("package") or ""
    version_name = root.get("{http://schemas.android.com/apk/res/android}versionName") or ""
    version_code = root.get("{http://schemas.android.com/apk/res/android}versionCode") or ""

    app_label_ref = ""
    application_elem = root.find("application")
    if application_elem is not None:
        app_label_ref = application_elem.get("{http://schemas.android.com/apk/res/android}label") or ""

    app_name = resolve_app_label(temp_dir, app_label_ref)
    
    # Fallback to apktool.yml if version values are missing from manifest
    apktool_yml = temp_dir / "apktool.yml"
    if (not version_name or not version_code) and apktool_yml.exists():
        content = apktool_yml.read_text(encoding="utf-8", errors="ignore")
        vc_match = re.search(r"versionCode:\s*['\"]?(\d+)['\"]?", content)
        vn_match = re.search(r"versionName:\s*['\"]?([^'\"\n]+)['\"]?", content)
        if vc_match and not version_code:
            version_code = vc_match.group(1)
        if vn_match and not version_name:
            version_name = vn_match.group(1)

    return APKMetadata(
        app_name=app_name,
        package_name=package_name,
        version_name=version_name,
        version_code=version_code,
    )


def scan_urls(temp_dir: Path) -> List[URLOccurrence]:
    occurrences: Dict[str, Dict[str, int]] = {}
    
    # Regex to find http/https URLs
    # Pattern matching http/https URLs with standard valid characters
    url_pattern = re.compile(rb"https?://[a-zA-Z0-9.\-_~%]+(?::\d+)?(?:/[a-zA-Z0-9.\-_~%/?:=&%#+]*)*")

    for root, _, files in os.walk(temp_dir):
        for file in files:
            file_path = Path(root) / file
            # Skip media and large binary resource files
            if file_path.suffix.lower() in SKIP_EXTENSIONS:
                continue

            try:
                content_bytes = file_path.read_bytes()
            except Exception:
                continue

            if not content_bytes:
                continue

            matches = url_pattern.findall(content_bytes)
            for m in matches:
                try:
                    url = m.decode("utf-8")
                except UnicodeDecodeError:
                    continue

                # Exclude schemas and common system URLs
                is_excluded = False
                for prefix in EXCLUDED_URL_PREFIXES:
                    if url.startswith(prefix):
                        is_excluded = True
                        break
                if is_excluded:
                    continue

                # Store occurrence
                rel_path = str(file_path.relative_to(temp_dir))
                if url not in occurrences:
                    occurrences[url] = {}
                occurrences[url][rel_path] = occurrences[url].get(rel_path, 0) + 1

    result_list = []
    for url, file_map in occurrences.items():
        result_list.append(URLOccurrence(
            current_url=url,
            replace_url=url,
            files=file_map
        ))

    # Sort alphabetically by URL
    result_list.sort(key=lambda x: x.current_url)
    return result_list


def apply_modifications(
    temp_dir: Path,
    metadata: APKMetadata,
    new_version_name: str,
    new_version_code: str,
    url_mappings: Dict[str, str],
    progress_callback=None
) -> List[str]:
    warnings = []

    # 1. Update Version in AndroidManifest.xml (use regex to preserve XML structure)
    manifest_xml = temp_dir / "AndroidManifest.xml"
    if manifest_xml.exists():
        if progress_callback:
            progress_callback("Updating version in AndroidManifest.xml...")
        try:
            manifest_text = manifest_xml.read_text(encoding="utf-8", errors="ignore")
            manifest_text = re.sub(
                r'android:versionName="[^"]*"',
                f'android:versionName="{new_version_name}"',
                manifest_text
            )
            manifest_text = re.sub(
                r'android:versionCode="[^"]*"',
                f'android:versionCode="{new_version_code}"',
                manifest_text
            )
            manifest_xml.write_text(manifest_text, encoding="utf-8")
        except Exception as e:
            warnings.append(f"Failed to update manifest version attributes: {e}")

    # 2. Update Version in apktool.yml
    apktool_yml = temp_dir / "apktool.yml"
    if apktool_yml.exists():
        if progress_callback:
            progress_callback("Updating version in apktool.yml...")
        try:
            content = apktool_yml.read_text(encoding="utf-8", errors="ignore")
            # Replace versionCode
            content = re.sub(
                r"versionCode:\s*['\"]?\d+['\"]?",
                f"versionCode: '{new_version_code}'",
                content
            )
            # Replace versionName
            content = re.sub(
                r"versionName:\s*['\"]?[^'\"\n]+['\"]?",
                f"versionName: '{new_version_name}'",
                content
            )
            apktool_yml.write_text(content, encoding="utf-8")
        except Exception as e:
            warnings.append(f"Failed to update apktool.yml version attributes: {e}")

    # Filter mappings that actually changed
    active_mappings = {k: v for k, v in url_mappings.items() if k != v}
    if not active_mappings:
        return warnings

    if progress_callback:
        progress_callback(f"Applying {len(active_mappings)} URL replacements across files...")

    # Gather list of files to modify
    files_to_modify: Dict[Path, List[Tuple[str, str]]] = {}
    
    # We scan for occurrences of the old URLs to find exactly which files to edit
    url_pattern = re.compile(rb"https?://[a-zA-Z0-9.\-_~%]+(?::\d+)?(?:/[a-zA-Z0-9.\-_~%/?:=&%#+]*)*")

    for root, _, files in os.walk(temp_dir):
        for file in files:
            file_path = Path(root) / file
            if file_path.suffix.lower() in SKIP_EXTENSIONS:
                continue

            try:
                content_bytes = file_path.read_bytes()
            except Exception:
                continue

            matches = url_pattern.findall(content_bytes)
            file_mappings = []
            for m in matches:
                try:
                    url = m.decode("utf-8")
                except UnicodeDecodeError:
                    continue

                if url in active_mappings:
                    mapping = (url, active_mappings[url])
                    if mapping not in file_mappings:
                        file_mappings.append(mapping)

            if file_mappings:
                files_to_modify[file_path] = file_mappings

    # Write changes
    for file_path, mappings in files_to_modify.items():
        rel_name = str(file_path.relative_to(temp_dir))
        is_binary = file_path.suffix.lower() in {".so", ".dex", ".jar"}
        
        try:
            if is_binary:
                # Binary files require size preservation or padding
                content = file_path.read_bytes()
                for old_url, new_url in mappings:
                    old_bytes = old_url.encode("utf-8")
                    new_bytes = new_url.encode("utf-8")

                    if old_bytes in content:
                        if len(new_bytes) == len(old_bytes):
                            content = content.replace(old_bytes, new_bytes)
                        elif len(new_bytes) < len(old_bytes):
                            padded = new_bytes + b"\x00" * (len(old_bytes) - len(new_bytes))
                            content = content.replace(old_bytes, padded)
                        else:
                            # Longer URL: Warn and do direct replace (might corrupt ELF sections)
                            warn_msg = f"Warning: Replacement URL '{new_url}' is longer than original '{old_url}' in binary '{rel_name}'. This may cause instability."
                            warnings.append(warn_msg)
                            if progress_callback:
                                progress_callback(warn_msg)
                            content = content.replace(old_bytes, new_bytes)
                file_path.write_bytes(content)
            else:
                # Text files can be replaced freely
                content = file_path.read_text(encoding="utf-8", errors="ignore")
                for old_url, new_url in mappings:
                    content = content.replace(old_url, new_url)
                file_path.write_text(content, encoding="utf-8")
                
            if progress_callback:
                progress_callback(f"Patched: {rel_name}")
        except Exception as e:
            warnings.append(f"Failed to patch {rel_name}: {e}")
            if progress_callback:
                progress_callback(f"Error patching {rel_name}: {e}")

    return warnings


def rebuild_apk(temp_dir: Path, output_apk_path: Path, progress_callback=None) -> None:
    apktool_path = get_apktool_path()
    tools = detect_android_tools()
    java_exe = tools["java"]
    aapt2_exe = tools["aapt2"]

    if not java_exe:
        raise FileNotFoundError("Java executable not found.")

    cmd = [java_exe, "-jar", str(apktool_path), "b"]
    cmd += ["-o", str(output_apk_path), str(temp_dir)]

    if progress_callback:
        progress_callback("Rebuilding APK using apktool...")
        progress_callback(f"Running command: {' '.join(cmd)}")

    env = get_subprocess_env(java_exe)
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

    output_lines = []
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        startupinfo=startupinfo
    )

    if process.stdout:
        for line in process.stdout:
            stripped = line.strip()
            output_lines.append(stripped)
            if progress_callback:
                progress_callback(stripped)

    process.wait()
    if process.returncode != 0:
        # Show last 10 lines of output for context
        error_context = "\n".join(output_lines[-10:])
        raise RuntimeError(f"apktool build failed with code {process.returncode}\n{error_context}")


def sign_apk(
    apk_path: Path,
    output_apk_path: Path,
    keystore_path: Optional[str] = None,
    keystore_pass: Optional[str] = None,
    key_alias: Optional[str] = None,
    key_pass: Optional[str] = None,
    progress_callback=None
) -> None:
    tools = detect_android_tools()
    java_exe = tools["java"]
    apksigner_bat = tools["apksigner"]

    if not apksigner_bat:
        raise FileNotFoundError("apksigner not found. Please install Android SDK build-tools.")
    if not java_exe:
        raise FileNotFoundError("Java executable not found.")

    env = get_subprocess_env(java_exe)

    temp_keystore = None
    # 1. Fallback to generating a debug key if none is provided
    if not keystore_path or not Path(keystore_path).exists():
        if progress_callback:
            progress_callback("No release keystore provided. Generating a temporary debug signing keystore...")

        temp_keystore_dir = Path(tempfile.gettempdir())
        temp_keystore = temp_keystore_dir / "fdb_temp_debug.keystore"
        if temp_keystore.exists():
            try:
                temp_keystore.unlink()
            except Exception:
                pass

        # Generate keystore
        keytool_exe = str(Path(java_exe).parent / "keytool.exe")
        if not Path(keytool_exe).exists():
            keytool_exe = "keytool"

        gen_cmd = [
            keytool_exe,
            "-genkey", "-v",
            "-keystore", str(temp_keystore),
            "-storepass", "android",
            "-alias", "androiddebugkey",
            "-keypass", "android",
            "-keyalg", "RSA",
            "-keysize", "2048",
            "-validity", "10000",
            "-dname", "CN=Android Debug,O=Android,C=US"
        ]

        if progress_callback:
            progress_callback(f"Running keytool: {' '.join(gen_cmd)}")

        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE

        process = subprocess.run(
            gen_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            startupinfo=startupinfo
        )

        if process.returncode != 0:
            raise RuntimeError(f"keytool keystore generation failed: {process.stdout}")

        ks_path = str(temp_keystore)
        ks_pass = "android"
        k_alias = "androiddebugkey"
        k_pass = "android"
    else:
        ks_path = keystore_path
        ks_pass = keystore_pass or ""
        k_alias = key_alias or ""
        k_pass = key_pass or ""

    # 2. Run apksigner
    # apksigner.bat sign --ks <keystore> --ks-key-alias <alias> --ks-pass pass:<pass> --key-pass pass:<pass> --out <output> <input>
    sign_cmd = [
        "cmd.exe", "/c", apksigner_bat,
        "sign",
        "--ks", ks_path,
        "--ks-pass", f"pass:{ks_pass}",
        "--ks-key-alias", k_alias,
    ]
    if k_pass:
        sign_cmd += ["--key-pass", f"pass:{k_pass}"]
    sign_cmd += ["--out", str(output_apk_path), str(apk_path)]

    if progress_callback:
        progress_callback(f"Signing APK using apksigner...")
        progress_callback(f"Running command: {' '.join(sign_cmd)}")

    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

    process = subprocess.run(
        sign_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        startupinfo=startupinfo
    )

    # Clean up temp keystore if generated
    if temp_keystore and temp_keystore.exists():
        try:
            temp_keystore.unlink()
        except Exception:
            pass

    if process.returncode != 0:
        raise RuntimeError(f"apksigner failed: {process.stdout}")

    if progress_callback:
        progress_callback("APK signed successfully.")
