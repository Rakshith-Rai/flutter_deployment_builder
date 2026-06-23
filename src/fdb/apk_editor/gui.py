from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QTextEdit, QVBoxLayout, QWidget, QHeaderView
)

from fdb.apk_editor.models import APKMetadata, URLOccurrence
from fdb.apk_editor.workers import APKDecompileWorker, APKRebuildWorker
from fdb.core.config import load_config


class APKEditorTab(QWidget):
    """GUI Tab for decompiling an APK, editing its version/URLs, and rebuilding it."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.temp_dir: Optional[Path] = None
        self.metadata: Optional[APKMetadata] = None
        self.urls: List[URLOccurrence] = []
        self.decompile_worker: Optional[APKDecompileWorker] = None
        self.rebuild_worker: Optional[APKRebuildWorker] = None
        
        # Keep track of table row inputs
        self.url_inputs: List[tuple[URLOccurrence, QLineEdit]] = []

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # 1. File Selector Group
        file_group = QGroupBox("Select APK")
        file_layout = QHBoxLayout(file_group)
        file_layout.setContentsMargins(10, 10, 10, 10)
        file_layout.setSpacing(10)

        self.apk_path_input = QLineEdit()
        self.apk_path_input.setPlaceholderText("Select an Android APK file to edit...")
        self.apk_path_input.setReadOnly(True)
        file_layout.addWidget(self.apk_path_input, 1)

        self.browse_btn = QPushButton("Browse")
        self.browse_btn.setObjectName("SecondaryButton")
        self.browse_btn.clicked.connect(self._browse_apk)
        file_layout.addWidget(self.browse_btn)

        self.decompile_btn = QPushButton("Decompile & Analyze")
        self.decompile_btn.clicked.connect(self._decompile_apk)
        self.decompile_btn.setEnabled(False)
        file_layout.addWidget(self.decompile_btn)

        layout.addWidget(file_group)

        # 2. Main content area (Splitter for Metadata/URLs and Console Log)
        main_splitter = QSplitter(Qt.Vertical)
        
        # Upper half content (Splitter for Metadata Form and URLs Table)
        upper_widget = QWidget()
        upper_layout = QHBoxLayout(upper_widget)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        upper_layout.setSpacing(12)

        upper_splitter = QSplitter(Qt.Horizontal)

        # Left panel: Metadata Form
        meta_group = QGroupBox("APK Information & Versioning")
        meta_layout = QFormLayout(meta_group)
        meta_layout.setContentsMargins(10, 10, 10, 10)
        meta_layout.setSpacing(10)

        self.app_name_label = QLabel("N/A")
        self.app_name_label.setStyleSheet("font-weight: bold;")
        meta_layout.addRow("App Name:", self.app_name_label)

        self.package_name_label = QLabel("N/A")
        self.package_name_label.setStyleSheet("font-weight: bold;")
        meta_layout.addRow("Package Name:", self.package_name_label)

        self.orig_version_label = QLabel("N/A")
        meta_layout.addRow("Original Version:", self.orig_version_label)

        self.version_name_input = QLineEdit()
        self.version_name_input.setPlaceholderText("e.g. 1.0.1")
        self.version_name_input.setEnabled(False)
        meta_layout.addRow("New Version Name:", self.version_name_input)

        self.version_code_input = QLineEdit()
        self.version_code_input.setPlaceholderText("e.g. 2")
        self.version_code_input.setEnabled(False)
        meta_layout.addRow("New Version Code:", self.version_code_input)

        upper_splitter.addWidget(meta_group)

        # Right panel: URLs Table
        urls_group = QGroupBox("Detected base URLs")
        urls_layout = QVBoxLayout(urls_group)
        urls_layout.setContentsMargins(10, 10, 10, 10)
        urls_layout.setSpacing(6)

        self.url_table = QTableWidget(0, 3)
        self.url_table.setHorizontalHeaderLabels(["Current URL", "Replace With", "Occurrences"])
        self.url_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.url_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.url_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.url_table.setAlternatingRowColors(True)
        urls_layout.addWidget(self.url_table)

        upper_splitter.addWidget(urls_group)
        
        # Set initial stretch sizes for metadata and urls
        upper_splitter.setSizes([200, 400])
        upper_layout.addWidget(upper_splitter)
        
        main_splitter.addWidget(upper_widget)

        # Lower half content: Console Logs
        console_group = QGroupBox("APK Editor Console Logs")
        console_layout = QVBoxLayout(console_group)
        console_layout.setContentsMargins(10, 10, 10, 10)
        console_layout.setSpacing(6)

        self.log_console = QTextEdit()
        self.log_console.setReadOnly(True)
        self.log_console.setPlaceholderText("Decompilation and rebuilding console output will appear here...")
        console_layout.addWidget(self.log_console)

        main_splitter.addWidget(console_group)
        
        # Set initial stretch sizes for upper and lower parts of main splitter
        main_splitter.setSizes([350, 150])
        layout.addWidget(main_splitter)

        # 3. Action Buttons
        action_layout = QHBoxLayout()
        action_layout.addStretch(1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("SecondaryButton")
        self.cancel_btn.clicked.connect(self._cancel_operation)
        self.cancel_btn.setEnabled(False)
        action_layout.addWidget(self.cancel_btn)

        self.rebuild_btn = QPushButton("Rebuild & Sign APK")
        self.rebuild_btn.clicked.connect(self._rebuild_apk)
        self.rebuild_btn.setEnabled(False)
        action_layout.addWidget(self.rebuild_btn)

        layout.addLayout(action_layout)

    def _log(self, text: str) -> None:
        self.log_console.append(text)
        # Scroll to bottom
        sb = self.log_console.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _browse_apk(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select APK File",
            "",
            "Android Package Files (*.apk)"
        )
        if path:
            self._cleanup_temp()
            self.apk_path_input.setText(path)
            self.decompile_btn.setEnabled(True)
            self.rebuild_btn.setEnabled(False)
            self.version_name_input.setEnabled(False)
            self.version_code_input.setEnabled(False)
            self.app_name_label.setText("N/A")
            self.package_name_label.setText("N/A")
            self.orig_version_label.setText("N/A")
            self.version_name_input.clear()
            self.version_code_input.clear()
            self.url_table.setRowCount(0)
            self.url_inputs.clear()
            self.log_console.clear()
            self._log(f"Selected APK: {path}")

    def _cleanup_temp(self) -> None:
        if self.temp_dir and self.temp_dir.exists():
            try:
                shutil.rmtree(self.temp_dir)
            except Exception:
                pass
        self.temp_dir = None

    def _decompile_apk(self) -> None:
        apk_path_str = self.apk_path_input.text()
        if not apk_path_str:
            return

        apk_path = Path(apk_path_str)
        # Create a unique temporary directory
        self.temp_dir = Path(tempfile.mkdtemp(prefix="fdb_apk_editor_"))
        self.log_console.clear()
        self._log(f"Starting decompilation of APK: {apk_path.name}")
        self._log(f"Using temporary workspace: {self.temp_dir}")

        self.decompile_worker = APKDecompileWorker(apk_path, self.temp_dir)
        self.decompile_worker.progress_signal.connect(self._log)
        self.decompile_worker.finished_signal.connect(self._on_decompile_finished)
        
        self.browse_btn.setEnabled(False)
        self.decompile_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.rebuild_btn.setEnabled(False)

        self.decompile_worker.start()

    @Slot(object, object, object)
    def _on_decompile_finished(
        self,
        metadata: Optional[APKMetadata],
        urls: Optional[List[URLOccurrence]],
        exc: Optional[Exception]
    ) -> None:
        self.decompile_worker = None
        self.browse_btn.setEnabled(True)
        self.decompile_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)

        if exc:
            self._log(f"\n[ERROR] Decompilation failed: {exc}")
            QMessageBox.critical(self, "Decompilation Failed", f"An error occurred while decompiling the APK:\n{exc}")
            self._cleanup_temp()
            return

        self.metadata = metadata
        self.urls = urls or []

        # Update UI with metadata
        if metadata:
            self.app_name_label.setText(metadata.app_name or "Unknown App")
            self.package_name_label.setText(metadata.package_name or "Unknown Package")
            self.orig_version_label.setText(f"{metadata.version_name} (Code: {metadata.version_code})")
            self.version_name_input.setText(metadata.version_name)
            self.version_code_input.setText(metadata.version_code)
            self.version_name_input.setEnabled(True)
            self.version_code_input.setEnabled(True)

        # Update URL Table
        self.url_table.setRowCount(0)
        self.url_inputs.clear()
        
        for idx, occ in enumerate(self.urls):
            self.url_table.insertRow(idx)
            
            # 1. Current URL
            item_curr = QTableWidgetItem(occ.current_url)
            item_curr.setFlags(item_curr.flags() & ~Qt.ItemIsEditable)
            self.url_table.setItem(idx, 0, item_curr)

            # 2. Replace With Input
            line_edit = QLineEdit(occ.replace_url)
            self.url_table.setCellWidget(idx, 1, line_edit)
            self.url_inputs.append((occ, line_edit))

            # 3. Occurrences count & files tooltip
            files_desc = "\n".join([f"{f}: {c}" for f, c in occ.files.items()])
            total_occurrences = sum(occ.files.values())
            item_occ = QTableWidgetItem(str(total_occurrences))
            item_occ.setToolTip(files_desc)
            item_occ.setTextAlignment(Qt.AlignCenter)
            item_occ.setFlags(item_occ.flags() & ~Qt.ItemIsEditable)
            self.url_table.setItem(idx, 2, item_occ)

        self.rebuild_btn.setEnabled(True)
        self._log("\nDecompilation analysis completed. You can now modify the Version details and Base URLs.")

    def _rebuild_apk(self) -> None:
        if not self.temp_dir or not self.metadata:
            return

        new_version_name = self.version_name_input.text().strip()
        new_version_code = self.version_code_input.text().strip()

        if not new_version_name or not new_version_code:
            QMessageBox.warning(self, "Invalid Inputs", "Version name and version code must not be empty.")
            return

        # Gather URL mappings
        url_mappings: Dict[str, str] = {}
        has_longer_url = False
        for occ, line_edit in self.url_inputs:
            new_val = line_edit.text().strip()
            if new_val != occ.current_url:
                url_mappings[occ.current_url] = new_val
                if len(new_val) > len(occ.current_url):
                    has_longer_url = True

        if has_longer_url:
            reply = QMessageBox.warning(
                self,
                "Warning: Longer URL Detected",
                "One or more replaced URLs are longer than their original strings.\n"
                "Replacing compiled binary strings with longer values can corrupt the APK binary and crash the app.\n\n"
                "Do you want to proceed anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
            if reply == QMessageBox.No:
                return

        # Browse for output location
        orig_name = Path(self.apk_path_input.text()).stem
        default_out = f"{orig_name}_modified.apk"
        output_path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Modified APK",
            default_out,
            "Android Package Files (*.apk)"
        )
        if not output_path_str:
            return

        output_path = Path(output_path_str)

        # Parse key properties if configured in FDB config
        config = load_config()
        keystore_path = None
        keystore_pass = None
        key_alias = None
        key_pass = None

        if config.release_key_properties and Path(config.release_key_properties).exists():
            try:
                props_path = Path(config.release_key_properties)
                content = props_path.read_text(encoding="utf-8", errors="ignore")
                props = {}
                for line in content.splitlines():
                    if "=" in line and not line.strip().startswith("#"):
                        k, v = line.split("=", 1)
                        props[k.strip()] = v.strip()
                
                keystore_path = config.release_keystore or props.get("storeFile")
                # If storeFile in properties is relative, resolve it relative to properties file parent
                if keystore_path and not Path(keystore_path).is_absolute():
                    resolved = props_path.parent / keystore_path
                    if resolved.exists():
                        keystore_path = str(resolved)
                
                keystore_pass = props.get("storePassword")
                key_alias = props.get("keyAlias")
                key_pass = props.get("keyPassword")
            except Exception as e:
                self._log(f"Failed to parse key.properties: {e}")

        self._log(f"\nStarting rebuild of APK to: {output_path.name}")
        self.rebuild_worker = APKRebuildWorker(
            temp_dir=self.temp_dir,
            output_apk_path=output_path,
            metadata=self.metadata,
            new_version_name=new_version_name,
            new_version_code=new_version_code,
            url_mappings=url_mappings,
            keystore_path=keystore_path,
            keystore_pass=keystore_pass,
            key_alias=key_alias,
            key_pass=key_pass
        )
        self.rebuild_worker.progress_signal.connect(self._log)
        self.rebuild_worker.finished_signal.connect(self._on_rebuild_finished)

        self.browse_btn.setEnabled(False)
        self.decompile_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.rebuild_btn.setEnabled(False)
        self.version_name_input.setEnabled(False)
        self.version_code_input.setEnabled(False)

        self.rebuild_worker.start()

    @Slot(bool, list, object)
    def _on_rebuild_finished(self, success: bool, warnings: list, exc: Optional[Exception]) -> None:
        self.rebuild_worker = None
        self.browse_btn.setEnabled(True)
        self.decompile_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.rebuild_btn.setEnabled(True)
        self.version_name_input.setEnabled(True)
        self.version_code_input.setEnabled(True)

        if exc:
            self._log(f"\n[ERROR] Rebuild failed: {exc}")
            QMessageBox.critical(self, "Rebuild Failed", f"An error occurred while rebuilding/signing the APK:\n{exc}")
            return

        if success:
            self._log("\nRebuild and sign process finished successfully!")
            if warnings:
                self._log("\nWarnings during process:")
                for w in warnings:
                    self._log(f"- {w}")
            QMessageBox.information(
                self,
                "Success",
                f"APK was successfully modified, rebuilt, signed, and exported!"
            )

    def _cancel_operation(self) -> None:
        # We cannot easily interrupt Java subprocesses safely, but we can terminate threads
        if self.decompile_worker and self.decompile_worker.isRunning():
            self._log("\n[Cancel Requested] Terminating decompilation process...")
            self.decompile_worker.terminate()
            self.decompile_worker.wait()
            self.decompile_worker = None
            self._log("Decompilation process terminated.")
            self._cleanup_temp()
            self.browse_btn.setEnabled(True)
            self.decompile_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)

        if self.rebuild_worker and self.rebuild_worker.isRunning():
            self._log("\n[Cancel Requested] Terminating rebuild process...")
            self.rebuild_worker.terminate()
            self.rebuild_worker.wait()
            self.rebuild_worker = None
            self._log("Rebuild process terminated.")
            self.browse_btn.setEnabled(True)
            self.decompile_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            self.rebuild_btn.setEnabled(True)
            self.version_name_input.setEnabled(True)
            self.version_code_input.setEnabled(True)

    def closeEvent(self, event) -> None:
        self._cleanup_temp()
        super().closeEvent(event)
