from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from fdb.apk_editor.models import APKMetadata, URLOccurrence
from fdb.apk_editor.services import (
    apply_modifications, detect_android_tools, parse_apk_metadata,
    resolve_app_label, scan_urls
)


def test_resolve_app_label(tmp_path):
    # Test literal label
    assert resolve_app_label(tmp_path, "My App") == "My App"
    assert resolve_app_label(tmp_path, "") == ""

    # Test string resource reference when strings.xml is missing
    assert resolve_app_label(tmp_path, "@string/app_name") == "@string/app_name"

    # Create strings.xml
    res_dir = tmp_path / "res" / "values"
    res_dir.mkdir(parents=True)
    strings_xml = res_dir / "strings.xml"
    strings_xml.write_text(
        '<?xml version="1.0" encoding="utf-8"?><resources><string name="app_name">BHU School</string></resources>',
        encoding="utf-8"
    )

    # Test resolution
    assert resolve_app_label(tmp_path, "@string/app_name") == "BHU School"
    assert resolve_app_label(tmp_path, "@string/other_name") == "@string/other_name"


def test_parse_apk_metadata(tmp_path):
    # Setup mock AndroidManifest.xml and apktool.yml
    manifest = tmp_path / "AndroidManifest.xml"
    manifest.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.myapp" '
        'android:versionName="2.3.4" android:versionCode="42">\n'
        '  <application android:label="My Test App" />\n'
        '</manifest>',
        encoding="utf-8"
    )

    metadata = parse_apk_metadata(tmp_path)
    assert metadata.app_name == "My Test App"
    assert metadata.package_name == "com.example.myapp"
    assert metadata.version_name == "2.3.4"
    assert metadata.version_code == "42"


def test_parse_apk_metadata_fallback_apktool_yml(tmp_path):
    manifest = tmp_path / "AndroidManifest.xml"
    manifest.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.myapp">\n'
        '  <application android:label="My Test App" />\n'
        '</manifest>',
        encoding="utf-8"
    )
    apktool_yml = tmp_path / "apktool.yml"
    apktool_yml.write_text(
        "versionInfo:\n"
        "  versionCode: '10'\n"
        "  versionName: '1.2.3'\n",
        encoding="utf-8"
    )

    metadata = parse_apk_metadata(tmp_path)
    assert metadata.app_name == "My Test App"
    assert metadata.package_name == "com.example.myapp"
    assert metadata.version_name == "1.2.3"
    assert metadata.version_code == "10"


def test_scan_urls(tmp_path):
    # Setup workspace with text and binary files
    lib_dir = tmp_path / "lib" / "arm64-v8a"
    lib_dir.mkdir(parents=True)
    libapp_so = lib_dir / "libapp.so"
    # Write raw bytes containing some URLs and some excluded schemas
    libapp_so.write_bytes(
        b"some garbage data http://schemas.android.com/apk/res/android text "
        b"http://10.0.2.2:8000/api/v1/some-endpoint "
        b"https://my-custom-api.com/v2/auth more garbage"
    )

    assets_dir = tmp_path / "assets" / "flutter_assets"
    assets_dir.mkdir(parents=True)
    config_json = assets_dir / "config.json"
    config_json.write_text(
        '{"api_url": "http://10.0.2.2:8000/api/v1/some-endpoint", "web": "https://github.com/profile"}',
        encoding="utf-8"
    )

    # Scans
    urls = scan_urls(tmp_path)

    # We expect:
    # 1. http://10.0.2.2:8000/api/v1/some-endpoint (found in libapp.so and config.json)
    # 2. https://my-custom-api.com/v2/auth (found in libapp.so)
    # Schema and github are excluded.
    assert len(urls) == 2
    
    url_map = {u.current_url: u for u in urls}
    assert "http://10.0.2.2:8000/api/v1/some-endpoint" in url_map
    assert "https://my-custom-api.com/v2/auth" in url_map

    occurrence_1 = url_map["http://10.0.2.2:8000/api/v1/some-endpoint"]
    # Verify file relative paths and counts
    rel_so = str(libapp_so.relative_to(tmp_path))
    rel_json = str(config_json.relative_to(tmp_path))
    assert rel_so in occurrence_1.files
    assert rel_json in occurrence_1.files


def test_apply_modifications_versions(tmp_path):
    manifest = tmp_path / "AndroidManifest.xml"
    manifest.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.myapp" '
        'android:versionName="1.0.0" android:versionCode="1">\n'
        '  <application android:label="App" />\n'
        '</manifest>',
        encoding="utf-8"
    )
    apktool_yml = tmp_path / "apktool.yml"
    apktool_yml.write_text(
        "versionInfo:\n"
        "  versionCode: '1'\n"
        "  versionName: '1.0.0'\n",
        encoding="utf-8"
    )

    metadata = APKMetadata(app_name="App", package_name="com.example.myapp", version_name="1.0.0", version_code="1")
    warnings = apply_modifications(
        tmp_path,
        metadata,
        new_version_name="1.2.0",
        new_version_code="5",
        url_mappings={}
    )

    assert not warnings
    
    # Check Manifest
    tree = ET.parse(manifest)
    root = tree.getroot()
    assert root.get("{http://schemas.android.com/apk/res/android}versionName") == "1.2.0"
    assert root.get("{http://schemas.android.com/apk/res/android}versionCode") == "5"

    # Check apktool.yml
    yml_content = apktool_yml.read_text(encoding="utf-8")
    assert "versionCode: '5'" in yml_content
    assert "versionName: '1.2.0'" in yml_content


def test_apply_modifications_urls_binary_padding(tmp_path):
    # 1. Setup a mock libapp.so
    lib_dir = tmp_path / "lib" / "arm64-v8a"
    lib_dir.mkdir(parents=True)
    libapp_so = lib_dir / "libapp.so"
    
    url_1 = "http://localhost:8000/api"  # length: 25
    url_2 = "https://example.com/v1"     # length: 22

    libapp_so.write_bytes(
        b"data_before " + url_1.encode("utf-8") + b" mid_data " + url_2.encode("utf-8") + b" data_after"
    )

    metadata = APKMetadata(app_name="App", package_name="com.example.myapp", version_name="1.0.0", version_code="1")
    
    # Replaced URLs:
    # - url_1 replaced with same length: "http://127.0.0.1:8000/api" (length 25) -> Direct replace
    # - url_2 replaced with shorter length: "https://foo.com" (length 15) -> Pad with 7 null bytes
    url_mappings = {
        url_1: "http://127.0.0.1:8000/api",
        url_2: "https://foo.com",
    }

    warnings = apply_modifications(
        tmp_path,
        metadata,
        new_version_name="1.0.0",
        new_version_code="1",
        url_mappings=url_mappings
    )

    assert not warnings

    # Read modified bytes
    content = libapp_so.read_bytes()
    
    # url_1 check:
    assert b"http://127.0.0.1:8000/api" in content
    assert b"http://localhost:8000/api" not in content

    # url_2 check:
    expected_padded = b"https://foo.com" + b"\x00" * 7
    assert expected_padded in content
    assert b"https://example.com/v1" not in content
    assert len(content) == len(b"data_before " + url_1.encode("utf-8") + b" mid_data " + url_2.encode("utf-8") + b" data_after")


def test_apply_modifications_urls_binary_longer_warning(tmp_path):
    lib_dir = tmp_path / "lib" / "arm64-v8a"
    lib_dir.mkdir(parents=True)
    libapp_so = lib_dir / "libapp.so"
    url = "http://short.com"  # length: 16
    libapp_so.write_bytes(url.encode("utf-8"))

    metadata = APKMetadata()
    
    # Replaced with longer:
    url_mappings = {
        url: "http://very-very-long-url-replacement.com" # length: 41
    }

    warnings = apply_modifications(
        tmp_path,
        metadata,
        new_version_name="1.0.0",
        new_version_code="1",
        url_mappings=url_mappings
    )

    # Should generate a warning for replacing with longer URL in binary file
    assert len(warnings) == 1
    assert "is longer than original" in warnings[0]
    
    content = libapp_so.read_bytes()
    assert b"http://very-very-long-url-replacement.com" in content


def test_detect_android_tools():
    tools = detect_android_tools()
    assert "java" in tools
    assert "aapt2" in tools
    assert "apksigner" in tools
