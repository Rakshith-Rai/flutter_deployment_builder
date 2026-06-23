from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QThread, Signal

from fdb.apk_editor.models import APKMetadata
from fdb.apk_editor.services import (
    apply_modifications, extract_apk, parse_apk_metadata, rebuild_apk, scan_urls, sign_apk
)


class APKDecompileWorker(QThread):
    """Background worker to extract an APK, parse its metadata, and scan URLs."""

    progress_signal = Signal(str)
    finished_signal = Signal(object, object, object)  # (APKMetadata, List[URLOccurrence], Exception)

    def __init__(self, apk_path: Path, temp_dir: Path) -> None:
        super().__init__()
        self.apk_path = apk_path
        self.temp_dir = temp_dir

    def run(self) -> None:
        try:
            # 1. Extract APK
            extract_apk(self.apk_path, self.temp_dir, self.progress_signal.emit)

            # 2. Parse Metadata
            self.progress_signal.emit("Parsing AndroidManifest.xml and apktool.yml metadata...")
            metadata = parse_apk_metadata(self.temp_dir)
            metadata.apk_path = str(self.apk_path)
            self.progress_signal.emit(f"Parsed metadata: App Name='{metadata.app_name}', Package='{metadata.package_name}', Version={metadata.version_name} ({metadata.version_code})")

            # 3. Scan for URLs
            self.progress_signal.emit("Scanning workspace for URLs...")
            urls = scan_urls(self.temp_dir)
            self.progress_signal.emit(f"Scan complete. Found {len(urls)} unique HTTP/HTTPS URLs.")

            self.finished_signal.emit(metadata, urls, None)
        except Exception as exc:
            self.finished_signal.emit(None, None, exc)


class APKRebuildWorker(QThread):
    """Background worker to apply URL/version changes, rebuild, and sign the APK."""

    progress_signal = Signal(str)
    # Emits (success_bool, warnings_list, Exception)
    finished_signal = Signal(bool, list, object)

    def __init__(
        self,
        temp_dir: Path,
        output_apk_path: Path,
        metadata: APKMetadata,
        new_version_name: str,
        new_version_code: str,
        url_mappings: Dict[str, str],
        keystore_path: Optional[str] = None,
        keystore_pass: Optional[str] = None,
        key_alias: Optional[str] = None,
        key_pass: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.temp_dir = temp_dir
        self.output_apk_path = output_apk_path
        self.metadata = metadata
        self.new_version_name = new_version_name
        self.new_version_code = new_version_code
        self.url_mappings = url_mappings
        self.keystore_path = keystore_path
        self.keystore_pass = keystore_pass
        self.key_alias = key_alias
        self.key_pass = key_pass

    def run(self) -> None:
        try:
            # 1. Apply changes
            warnings = apply_modifications(
                self.temp_dir,
                self.metadata,
                self.new_version_name,
                self.new_version_code,
                self.url_mappings,
                self.progress_signal.emit
            )

            # 2. Rebuild APK
            # We build to a temporary unsigned APK first, then sign it to the final output
            unsigned_apk = self.temp_dir.parent / f"{self.temp_dir.name}_unsigned.apk"
            if unsigned_apk.exists():
                try:
                    unsigned_apk.unlink()
                except Exception:
                    pass

            rebuild_apk(self.temp_dir, unsigned_apk, self.progress_signal.emit)

            # 3. Sign APK
            self.output_apk_path.parent.mkdir(parents=True, exist_ok=True)
            if self.output_apk_path.exists():
                try:
                    self.output_apk_path.unlink()
                except Exception:
                    pass

            sign_apk(
                unsigned_apk,
                self.output_apk_path,
                self.keystore_path,
                self.keystore_pass,
                self.key_alias,
                self.key_pass,
                self.progress_signal.emit
            )

            # Clean up unsigned apk
            if unsigned_apk.exists():
                try:
                    unsigned_apk.unlink()
                except Exception:
                    pass

            self.finished_signal.emit(True, warnings, None)
        except Exception as exc:
            self.finished_signal.emit(False, [], exc)
