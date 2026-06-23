from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal, Slot, QSortFilterProxyModel, QStringListModel
from PySide6.QtGui import QIcon, QColor
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QComboBox,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QDialog,
    QFormLayout,
    QDialogButtonBox,
    QProgressDialog,
    QProgressBar,
    QCompleter,
    QListWidget,
    QListWidgetItem,
    QCheckBox,
)

from fdb.core.models import PortfolioAnalysis, ProjectAnalysis
from fdb.rules.build_planner import create_build_plan
from fdb.scanner.project_scanner import scan_portfolio
from fdb.apk_editor.gui import APKEditorTab
from fdb.ui.theme import APP_STYLESHEET

import os
import signal

if os.name == "nt":
    try:
        # Ignore SIGBREAK (CTRL_BREAK_EVENT) so the parent GUI application doesn't close
        # when we terminate child build process groups with CTRL_BREAK_EVENT.
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    except Exception:
        pass



class SettingsDialog(QDialog):
    """Dialog to configure GitHub API credentials and build preferences with in-app setup wizard."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("GitHub & Build Settings")
        self.resize(580, 590)
        self._build_ui()
        self._load_settings()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        # --- Setup wizard section ---
        wizard_label = QLabel("Quick Setup (3 steps)")
        wizard_label.setStyleSheet("font-size: 14px; font-weight: bold; color: #2357d8;")
        layout.addWidget(wizard_label)

        step1_layout = QHBoxLayout()
        step1_label = QLabel("Step 1: Get a GitHub token")
        step1_label.setStyleSheet("font-weight: bold;")
        self.open_github_btn = QPushButton("Open GitHub Token Page")
        self.open_github_btn.setStyleSheet("background: #2357d8; color: white; font-weight: bold; border-radius: 6px; padding: 6px 12px;")
        self.open_github_btn.clicked.connect(self._open_token_page)
        step1_layout.addWidget(step1_label)
        step1_layout.addStretch(1)
        step1_layout.addWidget(self.open_github_btn)
        layout.addLayout(step1_layout)

        # --- Form fields ---
        form = QFormLayout()
        form.setSpacing(10)

        # Profile selector layout
        profile_layout = QHBoxLayout()
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(180)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        
        self.add_profile_btn = QPushButton("Add Profile")
        self.add_profile_btn.setObjectName("SecondaryButton")
        self.add_profile_btn.clicked.connect(self._add_profile)
        
        self.delete_profile_btn = QPushButton("Delete Profile")
        self.delete_profile_btn.setObjectName("SecondaryButton")
        self.delete_profile_btn.clicked.connect(self._delete_profile)
        
        profile_layout.addWidget(self.profile_combo)
        profile_layout.addWidget(self.add_profile_btn)
        profile_layout.addWidget(self.delete_profile_btn)

        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText("Paste your token here (github_pat_... or ghp_...)")

        self.owner_input = QLineEdit()
        self.owner_input.setPlaceholderText("GitHub Username or Organization")

        self.repo_input = QLineEdit()
        self.repo_input.setPlaceholderText("flutter-builds")

        self.artifact_dir_input = QLineEdit()
        self.artifact_dir_input.setPlaceholderText("Path to download artifacts to")

        self.browse_btn = QPushButton("Browse")
        self.browse_btn.setObjectName("SecondaryButton")
        self.browse_btn.clicked.connect(self._browse_artifact_dir)

        artifact_layout = QHBoxLayout()
        artifact_layout.addWidget(self.artifact_dir_input)
        artifact_layout.addWidget(self.browse_btn)

        self.method_combo = QComboBox()
        self.method_combo.addItems(["auto", "local", "cloud"])

        self.key_properties_input = QLineEdit()
        self.key_properties_input.setPlaceholderText("Path to release key.properties")
        self.browse_key_props_btn = QPushButton("Browse")
        self.browse_key_props_btn.setObjectName("SecondaryButton")
        self.browse_key_props_btn.clicked.connect(self._browse_key_properties)
        key_props_layout = QHBoxLayout()
        key_props_layout.addWidget(self.key_properties_input)
        key_props_layout.addWidget(self.browse_key_props_btn)

        self.keystore_input = QLineEdit()
        self.keystore_input.setPlaceholderText("Path to release upload-keystore.jks")
        self.browse_keystore_btn = QPushButton("Browse")
        self.browse_keystore_btn.setObjectName("SecondaryButton")
        self.browse_keystore_btn.clicked.connect(self._browse_keystore)
        keystore_layout = QHBoxLayout()
        keystore_layout.addWidget(self.keystore_input)
        keystore_layout.addWidget(self.browse_keystore_btn)

        self.delete_old_artifacts_cb = QCheckBox()
        self.delete_old_artifacts_cb.setText("Delete old artifacts automatically before cloud builds")

        form.addRow("Account Profile:", profile_layout)
        form.addRow("Step 2 - Token:", self.token_input)
        form.addRow("GitHub Owner:", self.owner_input)
        form.addRow("GitHub Repo:", self.repo_input)
        form.addRow("Artifact Dir:", artifact_layout)
        form.addRow("Build Method:", self.method_combo)
        form.addRow("Release Key Properties:", key_props_layout)
        form.addRow("Release Keystore (.jks):", keystore_layout)
        form.addRow("Clean Up Remote:", self.delete_old_artifacts_cb)
        layout.addLayout(form)

        # --- Validate & Auto-Setup button ---
        setup_layout = QHBoxLayout()
        self.validate_btn = QPushButton("Step 3: Validate & Auto-Setup Repository")
        self.validate_btn.setStyleSheet("background: #16a34a; color: white; font-weight: bold; border-radius: 6px; padding: 8px 16px; font-size: 13px;")
        self.validate_btn.clicked.connect(self._validate_and_setup)
        setup_layout.addWidget(self.validate_btn)

        self.clear_artifacts_btn = QPushButton("Delete All Remote Artifacts Now")
        self.clear_artifacts_btn.setStyleSheet("background: #dc2626; color: white; font-weight: bold; border-radius: 6px; padding: 8px 16px; font-size: 13px;")
        self.clear_artifacts_btn.clicked.connect(self._delete_all_remote_artifacts)
        setup_layout.addWidget(self.clear_artifacts_btn)
        
        layout.addLayout(setup_layout)

        # Status label
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #555; font-size: 12px;")
        layout.addWidget(self.status_label)

        # Save / Cancel
        self.button_box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        save_btn = self.button_box.button(QDialogButtonBox.Save)
        if save_btn:
            save_btn.setStyleSheet("background: #2357d8; color: white; font-weight: bold; border-radius: 6px; padding: 6px 12px;")
        cancel_btn = self.button_box.button(QDialogButtonBox.Cancel)
        if cancel_btn:
            cancel_btn.setObjectName("SecondaryButton")
            cancel_btn.setStyleSheet("background: #e8ecf5; color: #182235; border-radius: 6px; padding: 6px 12px; font-weight: bold;")
        layout.addWidget(self.button_box)

    def _open_token_page(self):
        import webbrowser
        webbrowser.open("https://github.com/settings/tokens?type=beta")
        self.status_label.setText("Browser opened. Create a Fine-Grained Token with Contents + Actions permissions, then paste it above.")
        self.status_label.setStyleSheet("color: #2357d8; font-size: 12px; font-weight: bold;")

    def _validate_and_setup(self):
        token = self.token_input.text().strip()
        if not token:
            self.status_label.setText("Please paste your GitHub token first.")
            self.status_label.setStyleSheet("color: red; font-size: 12px;")
            return
        self.status_label.setText("Validating token...")
        self.status_label.setStyleSheet("color: #555; font-size: 12px;")
        self.validate_btn.setEnabled(False)
        QApplication.processEvents()
        try:
            from fdb.cloud.github_setup import validate_token
            user_info = validate_token(token)
            username = user_info["login"]
            self.owner_input.setText(username)
            self.status_label.setText(f"Token valid! Logged in as: {username}. Setting up repo...")
            self.status_label.setStyleSheet("color: #16a34a; font-size: 12px; font-weight: bold;")
            QApplication.processEvents()
            repo = self.repo_input.text().strip() or "flutter-builds"
            self.repo_input.setText(repo)
            from fdb.cloud.github_setup import setup_repo_and_workflow
            result = setup_repo_and_workflow(token, username, repo)
            msgs = []
            if result["repo_created"]:
                msgs.append(f"Created private repo: {username}/{repo}")
            else:
                msgs.append(f"Repo exists: {username}/{repo}")
            if result["workflow_pushed"]:
                msgs.append("Workflow YAML pushed to repo")
            msgs.append("Ready for cloud builds! Click Save.")
            self.status_label.setText(" | ".join(msgs))
        except Exception as exc:
            self.status_label.setText(f"Error: {exc}")
            self.status_label.setStyleSheet("color: red; font-size: 12px;")
        finally:
            self.validate_btn.setEnabled(True)

    def _delete_all_remote_artifacts(self):
        token = self.token_input.text().strip()
        owner = self.owner_input.text().strip()
        repo = self.repo_input.text().strip() or "flutter-builds"
        if not token or not owner or not repo:
            self.status_label.setText("Please configure your GitHub token, owner, and repo first.")
            self.status_label.setStyleSheet("color: red; font-size: 12px;")
            return
        
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle("Confirm Remote Cleanup")
        msg_box.setText(
            "Do you want to delete build artifacts, workflow runs (history/logs), and build caches from just the current repository, "
            "or scan and clean up resources across ALL repositories in your account/organization to free up your global Actions storage quota?"
        )
        msg_box.setIcon(QMessageBox.Question)
        
        current_repo_btn = msg_box.addButton("Current Repo Only", QMessageBox.AcceptRole)
        all_repos_btn = msg_box.addButton("All Account Repositories (Free Quota)", QMessageBox.AcceptRole)
        cancel_btn = msg_box.addButton("Cancel", QMessageBox.RejectRole)
        
        msg_box.setDefaultButton(current_repo_btn)
        msg_box.exec()
        
        clicked = msg_box.clickedButton()
        if clicked == cancel_btn:
            return
            
        delete_all = (clicked == all_repos_btn)
            
        self.status_label.setText("Cleaning up remote resources (artifacts, runs, caches)...")
        self.status_label.setStyleSheet("color: #555; font-size: 12px;")
        self.clear_artifacts_btn.setEnabled(False)
        QApplication.processEvents()
        try:
            from fdb.builds.models import GitHubConfig
            config = GitHubConfig(token=token, owner=owner, repo=repo)
            if delete_all:
                from fdb.cloud.github_api import delete_all_account_artifacts
                delete_all_account_artifacts(config, lambda msg: self.status_label.setText(msg))
            else:
                from fdb.cloud.github_api import _cleanup_old_artifacts
                _cleanup_old_artifacts(config, lambda msg: self.status_label.setText(msg))
            self.status_label.setStyleSheet("color: #16a34a; font-size: 12px; font-weight: bold;")
        except Exception as exc:
            self.status_label.setText(f"Error during cleanup: {exc}")
            self.status_label.setStyleSheet("color: red; font-size: 12px;")
        finally:
            self.clear_artifacts_btn.setEnabled(True)

    def _on_profile_changed(self, index: int):
        if index < 0 or index >= len(self.github_accounts):
            return
            
        # 1. Save inputs of the previous profile if valid
        if hasattr(self, 'last_profile_index') and self.last_profile_index >= 0 and self.last_profile_index < len(self.github_accounts):
            prev_profile = self.github_accounts[self.last_profile_index]
            prev_profile["token"] = self.token_input.text().strip()
            prev_profile["owner"] = self.owner_input.text().strip()
            prev_profile["repo"] = self.repo_input.text().strip() or "flutter-builds"
            
        # 2. Load the current profile
        profile = self.github_accounts[index]
        self.token_input.setText(profile.get("token", ""))
        self.owner_input.setText(profile.get("owner", ""))
        self.repo_input.setText(profile.get("repo", "flutter-builds"))
        
        self.last_profile_index = index

    def _add_profile(self):
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Add Profile", "Enter a name for the new profile:")
        if not ok or not name.strip():
            return
            
        name = name.strip()
        # Check if already exists
        for acc in self.github_accounts:
            if acc["name"].lower() == name.lower():
                QMessageBox.warning(self, "Profile Exists", f"A profile with the name '{name}' already exists.")
                return
                
        # Save active inputs to current profile
        curr_idx = self.profile_combo.currentIndex()
        if curr_idx >= 0 and curr_idx < len(self.github_accounts):
            curr_profile = self.github_accounts[curr_idx]
            curr_profile["token"] = self.token_input.text().strip()
            curr_profile["owner"] = self.owner_input.text().strip()
            curr_profile["repo"] = self.repo_input.text().strip() or "flutter-builds"

        # Create new profile (copying current values as a default baseline)
        new_profile = {
            "name": name,
            "token": self.token_input.text().strip(),
            "owner": self.owner_input.text().strip(),
            "repo": self.repo_input.text().strip() or "flutter-builds"
        }
        self.github_accounts.append(new_profile)
        
        # Reload combo
        self.profile_combo.blockSignals(True)
        self.profile_combo.addItem(name)
        self.profile_combo.blockSignals(False)
        
        self.profile_combo.setCurrentIndex(len(self.github_accounts) - 1)

    def _delete_profile(self):
        curr_idx = self.profile_combo.currentIndex()
        if curr_idx < 0 or curr_idx >= len(self.github_accounts):
            return
            
        name = self.github_accounts[curr_idx]["name"]
        if len(self.github_accounts) <= 1:
            QMessageBox.warning(self, "Cannot Delete", "You must keep at least one profile.")
            return
            
        reply = QMessageBox.question(
            self,
            "Delete Profile",
            f"Are you sure you want to delete the profile '{name}'?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
            
        self.profile_combo.blockSignals(True)
        self.github_accounts.pop(curr_idx)
        self.profile_combo.removeItem(curr_idx)
        self.profile_combo.blockSignals(False)
        
        # Select first profile
        self.last_profile_index = -1
        self.profile_combo.setCurrentIndex(0)

    def _browse_artifact_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Artifact Directory", self.artifact_dir_input.text())
        if folder:
            self.artifact_dir_input.setText(folder)

    def _browse_key_properties(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Select key.properties File", "", "Properties Files (*.properties);;All Files (*)")
        if file_path:
            self.key_properties_input.setText(file_path)

    def _browse_keystore(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Select Keystore File", "", "Keystore Files (*.jks *.keystore);;All Files (*)")
        if file_path:
            self.keystore_input.setText(file_path)

    def _load_settings(self):
        from fdb.core.config import load_config
        config = load_config()
        
        self.github_accounts = list(config.github_accounts)
        self.current_account_name = config.current_account_name
        
        # If empty, initialize to Default
        if not self.github_accounts:
            self.github_accounts = [{
                "name": "Default",
                "token": config.github_token,
                "owner": config.github_owner,
                "repo": config.github_repo
            }]
            self.current_account_name = "Default"
            
        # Populate combo box
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        selected_idx = 0
        for idx, acc in enumerate(self.github_accounts):
            self.profile_combo.addItem(acc["name"])
            if acc["name"].lower() == self.current_account_name.lower():
                selected_idx = idx
        self.profile_combo.blockSignals(False)
        
        # Load the selected profile
        self.last_profile_index = -1
        self.profile_combo.setCurrentIndex(selected_idx)
        
        self.artifact_dir_input.setText(config.artifact_dir)
        index = self.method_combo.findText(config.preferred_build_method)
        if index >= 0:
            self.method_combo.setCurrentIndex(index)
        self.key_properties_input.setText(config.release_key_properties)
        self.keystore_input.setText(config.release_keystore)
        self.delete_old_artifacts_cb.setChecked(config.delete_old_artifacts)

    def save_settings(self):
        from fdb.core.config import FDBConfig, save_config, load_config
        config = load_config()
        
        # Save active inputs to current profile
        curr_idx = self.profile_combo.currentIndex()
        if curr_idx >= 0 and curr_idx < len(self.github_accounts):
            curr_profile = self.github_accounts[curr_idx]
            curr_profile["token"] = self.token_input.text().strip()
            curr_profile["owner"] = self.owner_input.text().strip()
            curr_profile["repo"] = self.repo_input.text().strip() or "flutter-builds"
            
        active_profile = self.github_accounts[curr_idx] if curr_idx >= 0 else {
            "token": self.token_input.text().strip(),
            "owner": self.owner_input.text().strip(),
            "repo": self.repo_input.text().strip() or "flutter-builds"
        }
        
        config.github_token = active_profile.get("token", "")
        config.github_owner = active_profile.get("owner", "")
        config.github_repo = active_profile.get("repo", "flutter-builds")
        config.artifact_dir = self.artifact_dir_input.text().strip()
        config.preferred_build_method = self.method_combo.currentText()
        config.release_key_properties = self.key_properties_input.text().strip()
        config.release_keystore = self.keystore_input.text().strip()
        config.delete_old_artifacts = self.delete_old_artifacts_cb.isChecked()
        config.github_accounts = self.github_accounts
        config.current_account_name = self.profile_combo.currentText()
        
        save_config(config)


class ScanWorker(QThread):
    """Background worker to scan projects without freezing the GUI."""

    progress_signal = Signal(str)
    finished_signal = Signal(object)  # PortfolioAnalysis or Exception

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            portfolio = scan_portfolio(self.root)
            if self._cancelled:
                self.finished_signal.emit(None)
            else:
                self.finished_signal.emit(portfolio)
        except Exception as exc:
            self.finished_signal.emit(exc)


class BuildWorker(QThread):
    """Background worker to run builds asynchronously without freezing the GUI."""

    log_signal = Signal(str, str)
    finished_signal = Signal(str, object)

    def __init__(
        self,
        project: ProjectAnalysis,
        plan: any,
        workspace_root: Path,
        github_config: Optional[any],
        force_method: Optional[any],
        artifact_dest: Path,
        build_id: str,
    ) -> None:
        super().__init__()
        self.project = project
        self.plan = plan
        self.workspace_root = workspace_root
        self.github_config = github_config
        self.force_method = force_method
        self.artifact_dest = artifact_dest
        self.build_id = build_id

    def cancel(self) -> None:
        from fdb.builds.local_builder import cancel_build
        from fdb.cloud.github_api import cancel_cloud_build
        cancel_build(self.build_id)
        cancel_cloud_build(self.build_id)

    def run(self) -> None:
        try:
            from fdb.builds.build_runner import run_build

            result = run_build(
                project=self.project,
                plan=self.plan,
                workspace_root=self.workspace_root,
                github_config=self.github_config,
                force_method=self.force_method,
                artifact_dest=self.artifact_dest,
                on_log=lambda msg: self.log_signal.emit(self.build_id, msg),
                build_id=self.build_id,
            )
            self.finished_signal.emit(self.build_id, result)
        except Exception as exc:
            from fdb.builds.models import BuildMethod, BuildResult, BuildStatus

            result = BuildResult(
                status=BuildStatus.FAILED,
                build_method=self.force_method or BuildMethod.LOCAL,
                project_name=self.plan.project_name,
                environment=self.plan.environment,
                build_type=self.plan.build_type,
                command=self.plan.command,
                error_message=str(exc),
            )
            self.finished_signal.emit(self.build_id, result)


class SearchLineEdit(QLineEdit):
    def __init__(self, list_widget, on_select, parent=None):
        super().__init__(parent)
        self.list_widget = list_widget
        self.on_select = on_select

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key_Down:
            self._move_selection(1)
            event.accept()
        elif key == Qt.Key_Up:
            self._move_selection(-1)
            event.accept()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            current_item = self.list_widget.currentItem()
            if current_item and not current_item.isHidden():
                self.on_select(current_item)
            event.accept()
        else:
            super().keyPressEvent(event)

    def _move_selection(self, delta: int) -> None:
        count = self.list_widget.count()
        if count == 0:
            return
        curr_row = self.list_widget.currentRow()
        new_row = curr_row if curr_row >= 0 else 0
        for _ in range(count):
            new_row = (new_row + delta) % count
            if not self.list_widget.item(new_row).isHidden():
                self.list_widget.setCurrentRow(new_row)
                break


class SearchableComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.popup_frame = None

    def showPopup(self) -> None:
        if self.popup_frame and self.popup_frame.isVisible():
            return

        if not self.popup_frame:
            self.popup_frame = QFrame(None, Qt.Popup)
            self.popup_frame.setFrameShape(QFrame.StyledPanel)
            self.popup_frame.setStyleSheet("""
                QFrame {
                    background-color: #ffffff;
                    border: 1px solid #d8deea;
                    border-radius: 6px;
                }
            """)
            
            layout = QVBoxLayout(self.popup_frame)
            layout.setContentsMargins(6, 6, 6, 6)
            layout.setSpacing(6)
            
            # List of items at the top
            self.list_widget = QListWidget()
            self.list_widget.setStyleSheet("""
                QListWidget {
                    border: none;
                    background: #ffffff;
                    color: #172033;
                }
                QListWidget::item {
                    padding: 8px 12px;
                    border-radius: 4px;
                }
                QListWidget::item:hover {
                    background-color: #f0f4f8;
                }
                QListWidget::item:selected {
                    background-color: #2357d8;
                    color: #ffffff;
                }
            """)
            self.list_widget.itemClicked.connect(self._on_item_clicked)
            layout.addWidget(self.list_widget)
            
            # Search Input at the bottom (below the dropdown list)
            self.search_input = SearchLineEdit(self.list_widget, self._on_item_clicked)
            self.search_input.setPlaceholderText("🔍 Search Projects...")
            self.search_input.setStyleSheet("""
                QLineEdit {
                    background: #ffffff;
                    border: 1px solid #d8deea;
                    border-radius: 6px;
                    padding: 6px 10px;
                    color: #172033;
                }
            """)
            self.search_input.textChanged.connect(self._filter_list_items)
            layout.addWidget(self.search_input)
            
            self.popup_frame.setMinimumWidth(320)
            self.popup_frame.setFixedHeight(280)

        # Populate the list widget from combobox items
        self.list_widget.clear()
        for i in range(self.count()):
            text = self.itemText(i)
            data = self.itemData(i)
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, (data, i))
            self.list_widget.addItem(item)
            if i == self.currentIndex():
                self.list_widget.setCurrentItem(item)

        # Reset search input
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)

        # Position popup below the combobox
        pos = self.mapToGlobal(self.rect().bottomLeft())
        width = max(self.width(), 320)
        self.popup_frame.setGeometry(pos.x(), pos.y(), width, 280)
        
        self.popup_frame.show()
        self.search_input.setFocus()

    def _filter_list_items(self, text: str) -> None:
        query = text.strip().lower()
        first_visible_idx = -1
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            visible = not query or query in item.text().lower()
            item.setHidden(not visible)
            if visible and first_visible_idx == -1:
                first_visible_idx = i

        if first_visible_idx != -1:
            self.list_widget.setCurrentRow(first_visible_idx)
        else:
            self.list_widget.setCurrentItem(None)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        data, original_index = item.data(Qt.UserRole)
        self.setCurrentIndex(original_index)
        self.popup_frame.hide()

    def hidePopup(self) -> None:
        if self.popup_frame:
            self.popup_frame.hide()
        super().hidePopup()



class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Flutter APK Builder")
        self.resize(1440, 880)
        
        # Load app icon
        icon_path = Path(__file__).parent / "app_icon.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
            
        self.portfolio: Optional[PortfolioAnalysis] = None
        self.projects: List[ProjectAnalysis] = []
        self.selected_project: Optional[ProjectAnalysis] = None
        self.scan_worker: Optional[ScanWorker] = None
        self.active_workers: Dict[str, BuildWorker] = {}
        self.builds_history: List[Dict] = []
        self.latest_artifact_path = None
        self._build_ui()
        self._check_local_flutter()

    def _build_ui(self) -> None:
        central_widget = QWidget()
        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # 1. Top Bar
        layout.addWidget(self._top_bar())

        # 2. Main content area (with stretch)
        layout.addWidget(self._main_area(), 1)

        # 3. Status Bar
        layout.addWidget(self._status_bar())

        self.setCentralWidget(central_widget)

        # Auto-populate project list on startup
        self._quick_list_projects()

    def _top_bar(self) -> QWidget:
        frame = QFrame()
        frame.setObjectName("TopBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(12)

        # Title
        title = QLabel("Flutter APK Builder")
        title.setObjectName("AppTitle")
        layout.addWidget(title)

        # Spacing
        layout.addSpacing(10)

        # Folder Input Section
        from fdb.core.config import load_config
        config = load_config()
        last_folder = config.last_selected_folder

        layout.addWidget(QLabel("Folder:"))
        self.root_input = QLineEdit(last_folder)
        self.root_input.setMinimumWidth(180)
        self.root_input.editingFinished.connect(self._quick_list_projects)
        layout.addWidget(self.root_input)

        self.sidebar_browse_btn = QPushButton("Browse")
        self.sidebar_browse_btn.setObjectName("SecondaryButton")
        self.sidebar_browse_btn.clicked.connect(self._browse)
        layout.addWidget(self.sidebar_browse_btn)

        layout.addSpacing(10)

        # Project Selector Dropdown
        self.sidebar_project_combo = SearchableComboBox()
        self.sidebar_project_combo.setStyleSheet("color: #172033;")
        self.sidebar_project_combo.setMinimumWidth(320)
        layout.addWidget(self.sidebar_project_combo)

        # Action Buttons
        self.scan_btn = QPushButton("Select")
        self.scan_btn.clicked.connect(self._scan)
        layout.addWidget(self.scan_btn)

        self.cancel_scan_btn = QPushButton("Cancel Scan")
        self.cancel_scan_btn.setObjectName("SecondaryButton")
        self.cancel_scan_btn.setVisible(False)
        self.cancel_scan_btn.clicked.connect(self._cancel_scan)
        layout.addWidget(self.cancel_scan_btn)

        self.settings_btn = QPushButton("Settings")
        self.settings_btn.setObjectName("SecondaryButton")
        self.settings_btn.clicked.connect(self._open_settings)
        layout.addWidget(self.settings_btn)

        return frame

    def _status_bar(self) -> QWidget:
        frame = QFrame()
        frame.setObjectName("StatusBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(12, 6, 12, 6)

        self.flutter_detect_label = QLabel("Detecting local Flutter...")
        self.flutter_detect_label.setStyleSheet("color: #526074;")
        layout.addWidget(self.flutter_detect_label)

        layout.addStretch(1)

        self.summary_label = QLabel("")
        self.summary_label.setStyleSheet("color: #526074;")
        layout.addWidget(self.summary_label)

        return frame

    def _main_area(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(12)

        content = QSplitter(Qt.Vertical)
        self.project_table = self._project_table()
        content.addWidget(self.project_table)

        self.tabs = QTabWidget()
        self.overview_text = QTextEdit()
        self.overview_text.setReadOnly(True)
        self.url_table = self._url_table()
        self.build_tab = self._build_tab()
        self.apk_editor_tab = APKEditorTab(self)

        self.log_tab = QWidget()
        log_layout = QVBoxLayout(self.log_tab)
        log_layout.setContentsMargins(12, 12, 12, 12)
        log_layout.setSpacing(10)

        # Master-Detail view
        log_splitter = QSplitter(Qt.Horizontal)
        
        # Left pane (Master): Table list of builds
        left_pane = QWidget()
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        
        self.builds_table = QTableWidget(0, 5)
        self.builds_table.setHorizontalHeaderLabels(["ID", "Project", "Env", "Type", "Status"])
        self.builds_table.setAlternatingRowColors(True)
        self.builds_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.builds_table.setSelectionMode(QTableWidget.SingleSelection)
        self.builds_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.builds_table.verticalHeader().setVisible(False)
        self.builds_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.builds_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.builds_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Interactive)
        self.builds_table.setColumnWidth(4, 120)
        self.builds_table.itemSelectionChanged.connect(self._build_selected)
        
        left_layout.addWidget(QLabel("Builds History"))
        left_layout.addWidget(self.builds_table, 1)
        
        # Right pane (Detail): Logs & controls
        right_pane = QWidget()
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)
        
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setText("Select a build from the history to view its logs.")
        
        log_buttons = QHBoxLayout()
        self.log_stop_btn = QPushButton("Cancel Selected Build")
        self.log_stop_btn.setStyleSheet("background: #dc2626; color: white; font-weight: bold; padding: 8px 16px; border-radius: 6px;")
        self.log_stop_btn.clicked.connect(self._stop_build_clicked)
        self.log_stop_btn.setEnabled(False)
        
        self.detail_open_artifact_btn = QPushButton("Open Built File")
        self.detail_open_artifact_btn.setObjectName("SecondaryButton")
        self.detail_open_artifact_btn.setStyleSheet("font-weight: bold;")
        self.detail_open_artifact_btn.setEnabled(False)
        self.detail_open_artifact_btn.clicked.connect(self._open_selected_artifact)

        self.view_run_btn = QPushButton("View GitHub Workflow")
        self.view_run_btn.setObjectName("SecondaryButton")
        self.view_run_btn.setStyleSheet("font-weight: bold; color: #2357d8;")
        self.view_run_btn.setEnabled(False)
        self.view_run_btn.clicked.connect(self._view_github_run_clicked)

        self.remove_build_btn = QPushButton("Remove From List")
        self.remove_build_btn.setObjectName("SecondaryButton")
        self.remove_build_btn.setStyleSheet("font-weight: bold;")
        self.remove_build_btn.setEnabled(False)
        self.remove_build_btn.clicked.connect(self._remove_selected_build_clicked)
        
        log_buttons.addWidget(self.log_stop_btn)
        log_buttons.addWidget(self.detail_open_artifact_btn)
        log_buttons.addWidget(self.view_run_btn)
        log_buttons.addWidget(self.remove_build_btn)
        log_buttons.addStretch(1)
        
        right_layout.addWidget(QLabel("Logs & Details"))
        right_layout.addWidget(self.log_text, 1)
        right_layout.addLayout(log_buttons)
        
        log_splitter.addWidget(left_pane)
        log_splitter.addWidget(right_pane)
        log_splitter.setSizes([400, 800])
        
        log_layout.addWidget(log_splitter)

        self.tabs.addTab(self.build_tab, "Build Plan")
        self.tabs.addTab(self.overview_text, "Overview")
        self.tabs.addTab(self.url_table, "URLs")
        self.tabs.addTab(self.log_tab, "Build Logs")
        self.tabs.addTab(self.apk_editor_tab, "APK Editor")

        content.addWidget(self.tabs)
        content.setSizes([200, 630])
        layout.addWidget(content)

        return widget

    def _project_table(self) -> QTableWidget:
        table = QTableWidget(0, 11)
        table.setHorizontalHeaderLabels(
            [
                "Project",
                "Institution",
                "Family",
                "Version",
                "Entry",
                "URLs",
                "Local",
                "Demo",
                "Signing",
                "Lane",
                "Confidence",
            ]
        )
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for column in range(2, 11):
            table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        table.itemSelectionChanged.connect(self._project_selected)
        return table

    def _url_table(self) -> QTableWidget:
        table = QTableWidget(0, 8)
        table.setHorizontalHeaderLabels(
            ["File", "Line", "State", "Env", "Kind", "Variable", "Owner", "URL"]
        )
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        return table

    def _build_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)



        controls = QHBoxLayout()
        self.environment_combo = QComboBox()
        self.environment_combo.addItems(["local", "demo", "production"])
        self.build_type_combo = QComboBox()
        self.build_type_combo.addItems(["apk", "aab"])
        self.local_ip_input = QLineEdit()
        self.local_ip_input.setPlaceholderText("Local IP, for example 192.168.1.150")
        self.ip_label = QLabel("IP")
        self.version_name_input = QLineEdit()
        self.version_name_input.setPlaceholderText("Build version name")
        self.version_name_label = QLabel("Version")
        self.version_code_input = QSpinBox()
        self.version_code_input.setRange(0, 9999999)
        self.version_code_input.setSpecialValueText("Build version code")
        self.version_code_label = QLabel("Code")

        controls.addWidget(QLabel("Environment"))
        controls.addWidget(self.environment_combo)
        controls.addWidget(QLabel("Build"))
        controls.addWidget(self.build_type_combo)
        controls.addWidget(self.ip_label)
        controls.addWidget(self.local_ip_input)
        controls.addWidget(self.version_name_label)
        controls.addWidget(self.version_name_input)
        controls.addWidget(self.version_code_label)
        controls.addWidget(self.version_code_input)
        layout.addLayout(controls)

        # Connect signals to toggle field visibility
        self.environment_combo.currentTextChanged.connect(self._on_environment_changed)
        self.build_type_combo.currentTextChanged.connect(self._on_build_type_changed)

        # Set initial visibility
        self._on_environment_changed(self.environment_combo.currentText())
        self._on_build_type_changed(self.build_type_combo.currentText())

        buttons = QHBoxLayout()
        preview = QPushButton("Preview Plan")
        preview.clicked.connect(self._preview_plan)

        self.build_button = QPushButton("Run Build")
        self.build_button.clicked.connect(self._run_build_clicked)

        self.clear_builds_btn = QPushButton("Clear All Builds")
        self.clear_builds_btn.setObjectName("SecondaryButton")
        self.clear_builds_btn.clicked.connect(self._clear_all_builds_clicked)

        self.open_artifact_btn = QPushButton("Open Built File")
        self.open_artifact_btn.setObjectName("SecondaryButton")
        self.open_artifact_btn.setEnabled(False)
        self.open_artifact_btn.clicked.connect(self._open_latest_artifact)

        buttons.addWidget(preview)
        buttons.addWidget(self.build_button)
        buttons.addWidget(self.open_artifact_btn)
        buttons.addWidget(self.clear_builds_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.plan_text = QTextEdit()
        self.plan_text.setReadOnly(True)
        layout.addWidget(self.plan_text)
        return widget

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Flutter projects root", self.root_input.text())
        if folder:
            self.root_input.setText(folder)
            self._quick_list_projects()

    def _fetch_institution_name(self, project_path: Path) -> str:
        # Check common configuration file paths
        import re
        paths_to_check = [
            project_path / "lib" / "constant.dart",
            project_path / "lib" / "main.dart",
            project_path / "lib" / "core" / "constant" / "constant.dart",
            project_path / "lib" / "main_local.dart",
        ]
        for p in paths_to_check:
            if p.exists():
                try:
                    content = p.read_text(encoding="utf-8", errors="ignore")
                    match = re.search(r'schoolName\s*=\s*([\'"])((?:[^\1\\]|\\.)*?)\1', content)
                    if not match:
                        match = re.search(r'institutionName\s*=\s*([\'"])((?:[^\1\\]|\\.)*?)\1', content)
                    if match:
                        name = match.group(2).replace("\\'", "'").replace('\\"', '"').strip()
                        if name:
                            return name
                except Exception:
                    pass

        # Fallback 1: Try reading from AndroidManifest.xml
        manifest_path = project_path / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
        if manifest_path.exists():
            try:
                content = manifest_path.read_text(encoding="utf-8", errors="ignore")
                label_match = re.search(r'android:label\s*=\s*"([^"]+)"', content)
                if label_match:
                    label = label_match.group(1).strip()
                    if label.startswith("@string/"):
                        string_name = label.split("/")[-1]
                        res_dir = project_path / "android" / "app" / "src" / "main" / "res"
                        if res_dir.exists():
                            for values_dir in res_dir.glob("values*"):
                                strings_file = values_dir / "strings.xml"
                                if strings_file.exists():
                                    try:
                                        strings_content = strings_file.read_text(encoding="utf-8", errors="ignore")
                                        string_match = re.search(rf'<string\s+name="{re.escape(string_name)}">([^<]+)</string>', strings_content)
                                        if string_match:
                                            resolved_name = string_match.group(1).strip()
                                            if resolved_name:
                                                return resolved_name
                                    except Exception:
                                        pass
                    elif not label.startswith("@"):
                        return label
            except Exception:
                pass

        # Fallback 2: Title-cased folder name
        return project_path.name.replace("_", " ").replace("-", " ").title()

    def _quick_list_projects(self) -> None:
        """Instantly list subfolders that have pubspec.yaml — no deep scan needed."""
        folder_text = self.root_input.text().strip()
        root = Path(folder_text)
        if not root.exists():
            return

        try:
            from fdb.core.config import load_config, save_config
            config = load_config()
            if config.last_selected_folder != folder_text:
                config.last_selected_folder = folder_text
                save_config(config)
        except Exception:
            pass
        project_items = []
        for child in root.iterdir():
            if child.is_dir() and (child / "pubspec.yaml").exists() and (child / "lib").exists():
                inst_name = self._fetch_institution_name(child)
                project_items.append((child.name, inst_name))
        
        project_items.sort(key=lambda x: x[0].lower())
        
        # Build display names and store full list
        self._all_project_items = []
        for folder_name, inst_name in project_items:
            if inst_name and inst_name.lower() != folder_name.replace("_", " ").replace("-", " ").lower():
                display_name = f"{folder_name} ({inst_name})"
            else:
                display_name = folder_name
            self._all_project_items.append((display_name, folder_name))

        self._populate_combo(self._all_project_items)
        if project_items:
            self.summary_label.setText(f"{len(project_items)} projects found. Pick one and scan.")
        else:
            self.summary_label.setText("No Flutter projects found in this folder.")

    def _populate_combo(self, items: list) -> None:
        """Fill the project combo box with the given (display_name, folder_name) items."""
        self.sidebar_project_combo.blockSignals(True)
        self.sidebar_project_combo.clear()
        for display_name, folder_name in items:
            self.sidebar_project_combo.addItem(display_name, folder_name)
        self.sidebar_project_combo.blockSignals(False)

    def _scan(self) -> None:
        selected_name = self.sidebar_project_combo.currentData()
        if not selected_name:
            # If no project in combo, try scanning the root directly (single project folder)
            scan_path = Path(self.root_input.text())
        else:
            scan_path = Path(self.root_input.text()) / selected_name
        if not scan_path.exists():
            QMessageBox.warning(self, "Folder not found", f"{scan_path} does not exist.")
            return
        if self.scan_worker and self.scan_worker.isRunning():
            return
        self.summary_label.setText(f"Scanning {selected_name or scan_path.name}...")
        self.scan_btn.setEnabled(False)
        self.cancel_scan_btn.setVisible(True)
        self.sidebar_browse_btn.setEnabled(False)

        self.scan_worker = ScanWorker(scan_path)
        self.scan_worker.finished_signal.connect(self._on_scan_finished)
        self.scan_worker.start()

    def _cancel_scan(self) -> None:
        if self.scan_worker and self.scan_worker.isRunning():
            self.scan_worker.cancel()
            self.summary_label.setText("Scan cancelled.")
        self.scan_btn.setEnabled(True)
        self.cancel_scan_btn.setVisible(False)
        self.sidebar_browse_btn.setEnabled(True)

    def _on_scan_finished(self, result: object) -> None:
        self.scan_btn.setEnabled(True)
        self.cancel_scan_btn.setVisible(False)
        self.sidebar_browse_btn.setEnabled(True)
        self.scan_worker = None

        if result is None:
            # Cancelled
            return
        if isinstance(result, Exception):
            QMessageBox.critical(self, "Scan failed", str(result))
            self.summary_label.setText("Scan failed.")
            return

        self.portfolio = result
        self.projects = self.portfolio.projects
        self._populate_projects()
        summary = self.portfolio.summary()
        self.summary_label.setText(
            f"{summary['project_count']} projects\n"
            f"{summary['debug_signed_projects']} debug-signed\n"
            f"{summary['ignored_folder_count']} ignored folders"
        )

    def _populate_projects(self) -> None:
        # Batch mode: disable updates and sorting while filling table
        self.project_table.clearSelection()
        self.selected_project = None
        self.project_table.setUpdatesEnabled(False)
        self.project_table.setSortingEnabled(False)
        self.project_table.blockSignals(True)
        self.project_table.setRowCount(len(self.projects))
        right_align_cols = {5, 6, 7, 10}
        for row, project in enumerate(self.projects):
            values = [
                project.name,
                project.institution_name,
                project.project_family,
                project.version,
                ",".join(entry.name for entry in project.entry_files),
                str(len(project.urls)),
                str(project.local_url_count),
                str(project.demo_url_count),
                project.android.signing_mode,
                project.android.compatibility_lane,
                f"{project.confidence:.2f}",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column in right_align_cols:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.project_table.setItem(row, column, item)
        self.project_table.blockSignals(False)
        self.project_table.setSortingEnabled(True)
        self.project_table.setUpdatesEnabled(True)

        if self.projects:
            self.project_table.selectRow(0)
            # Force update in case selection signal didn't fire (row 0 was already selected)
            self._project_selected()

    def _project_selected(self) -> None:
        selected = self.project_table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        # Read project name from column 0 — works correctly even when the table is sorted
        name_item = self.project_table.item(row, 0)
        if not name_item:
            return
        project_name = name_item.text()
        project = next((p for p in self.projects if p.name == project_name), None)
        if not project:
            return
        self.selected_project = project

        self._update_environment_options(project)
        self._show_project(self.selected_project)

    def _update_environment_options(self, project: ProjectAnalysis) -> None:
        """Rebuild environment dropdown: only show 'demo' if the project supports it."""
        has_demo = project.demo_url_count > 0 or any(
            e.environment_hint == "demo" for e in project.entry_files
        )
        previous = self.environment_combo.currentText()
        self.environment_combo.blockSignals(True)
        self.environment_combo.clear()
        envs = ["local"]
        if has_demo:
            envs.append("demo")
        envs.append("production")
        self.environment_combo.addItems(envs)
        # Restore previous selection if still available, otherwise default to local
        idx = self.environment_combo.findText(previous)
        self.environment_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.environment_combo.blockSignals(False)
        self._on_environment_changed(self.environment_combo.currentText())

    def _show_project(self, project: ProjectAnalysis) -> None:
        # Build a lightweight summary instead of serializing the full dataclass
        overview_lines = [
            f"Project: {project.name}",
            f"Institution: {project.institution_name}",
            f"Family: {project.project_family}",
            f"Version: {project.version}",
            f"Path: {project.path}",
            f"Confidence: {project.confidence:.2f}",
            f"Entry Files: {', '.join(e.name for e in project.entry_files)}",
            f"Total URLs: {len(project.urls)}",
            f"Local URLs: {project.local_url_count}",
            f"Demo URLs: {project.demo_url_count}",
            f"Signing: {project.android.signing_mode}",
            f"Lane: {project.android.compatibility_lane}",
        ]
        if project.warnings:
            overview_lines.append(f"\nWarnings ({len(project.warnings)}):")
            for w in project.warnings:
                overview_lines.append(f"  ⚠ {w}")
        overview_lines.append(f"\nAndroid Details:")
        overview_lines.append(f"  Gradle: {project.android.gradle_version}")
        overview_lines.append(f"  AGP: {project.android.android_gradle_plugin}")
        if project.android.application_id:
            overview_lines.append(f"  Package: {project.android.application_id}")
        self.overview_text.setText("\n".join(overview_lines))

        # Batch-fill URL table
        self.url_table.setUpdatesEnabled(False)
        self.url_table.setSortingEnabled(False)
        self.url_table.setRowCount(len(project.urls))
        for row, url in enumerate(project.urls):
            values = [
                url.file,
                str(url.line),
                url.active_state,
                url.environment_type,
                url.url_kind,
                url.variable_name or "",
                url.owner_hint,
                url.value,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.url_table.setItem(row, column, item)
        self.url_table.setSortingEnabled(True)
        self.url_table.setUpdatesEnabled(True)
        self.plan_text.clear()

    def _preview_plan(self) -> None:
        if not self.selected_project:
            return
        version_code = self.version_code_input.value()
        plan = create_build_plan(
            project=self.selected_project,
            environment=self.environment_combo.currentText(),
            build_type=self.build_type_combo.currentText(),
            local_ip=self.local_ip_input.text().strip() or None,
            version_name=self.version_name_input.text().strip() or None,
            version_code=version_code if version_code > 0 else None,
        )
        self.plan_text.setText(json.dumps(asdict(plan), indent=2))
        self.tabs.setCurrentWidget(self.build_tab)



    def _check_local_flutter(self) -> None:
        from fdb.builds.local_builder import detect_flutter

        info = detect_flutter()
        if info:
            self.flutter_detect_label.setText(f"Local Flutter: ✓ {info.flutter_version} ({info.channel})")
        else:
            self.flutter_detect_label.setText("Local Flutter: ✗ Not found")

    def _on_environment_changed(self, env: str) -> None:
        """Show IP field only for local environment."""
        show_ip = env == "local"
        self.ip_label.setVisible(show_ip)
        self.local_ip_input.setVisible(show_ip)

    def _on_build_type_changed(self, build_type: str) -> None:
        """Show version fields for both APK and AAB build types."""
        show_version = build_type in {"aab", "apk"}
        self.version_name_label.setVisible(show_version)
        self.version_name_input.setVisible(show_version)
        self.version_code_label.setVisible(show_version)
        self.version_code_input.setVisible(show_version)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self)
        if dialog.exec() == QDialog.Accepted:
            dialog.save_settings()
            self._check_local_flutter()
            QMessageBox.information(self, "Settings Saved", "Configuration saved successfully!")

    def _build_selected(self) -> None:
        selected = self.builds_table.selectedItems()
        if not selected:
            self.log_text.setText("Select a build from the history to view its logs.")
            self.log_stop_btn.setEnabled(False)
            self.detail_open_artifact_btn.setEnabled(False)
            self.view_run_btn.setEnabled(False)
            self.remove_build_btn.setEnabled(False)
            return
        
        row = selected[0].row()
        build_id_item = self.builds_table.item(row, 0)
        if not build_id_item:
            return
        build_id = build_id_item.text()
        
        # Find build info in self.builds_history
        build_info = next((b for b in self.builds_history if b["build_id"] == build_id), None)
        if not build_info:
            return
        
        # Update logs view
        self.log_text.setPlainText(build_info["logs"])
        self._scroll_log_to_bottom()
        
        # Update Stop/Cancel button state
        is_running = build_id in self.active_workers
        self.log_stop_btn.setEnabled(is_running)
        
        # Update Open Artifact button state
        artifact_path = build_info.get("artifact_path")
        self.detail_open_artifact_btn.setEnabled(bool(artifact_path))
        
        # Update View Run button state
        run_url = build_info.get("github_run_url")
        self.view_run_btn.setEnabled(bool(run_url))
        
        # Enable remove only if build is not running
        self.remove_build_btn.setEnabled(not is_running)

    def _scroll_log_to_bottom(self) -> None:
        from PySide6.QtGui import QTextCursor
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    def _remove_selected_build_clicked(self) -> None:
        selected = self.builds_table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        build_id = self.builds_table.item(row, 0).text()
        
        if build_id in self.active_workers:
            QMessageBox.warning(self, "Build Running", "Cannot remove a build that is currently running. Please cancel or wait for it to complete.")
            return

        self.builds_history = [b for b in self.builds_history if b["build_id"] != build_id]
        self.builds_table.removeRow(row)
        self._build_selected()

    def _open_selected_artifact(self) -> None:
        selected = self.builds_table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        build_id = self.builds_table.item(row, 0).text()
        build_info = next((b for b in self.builds_history if b["build_id"] == build_id), None)
        if build_info and build_info.get("artifact_path"):
            import subprocess
            artifact_path = Path(build_info["artifact_path"])
            if artifact_path.exists():
                subprocess.Popen(f'explorer.exe /select,"{artifact_path}"')
            else:
                subprocess.Popen(f'explorer.exe "{artifact_path.parent}"')

    def _view_github_run_clicked(self) -> None:
        build_id = self._get_selected_build_id()
        if not build_id:
            return
        build_info = next((b for b in self.builds_history if b["build_id"] == build_id), None)
        if build_info and build_info.get("github_run_url"):
            import webbrowser
            webbrowser.open(build_info["github_run_url"])

    def _get_selected_build_id(self) -> Optional[str]:
        selected = self.builds_table.selectedItems()
        if selected:
            row = selected[0].row()
            return self.builds_table.item(row, 0).text()
        return None

    def _stop_build_clicked(self) -> None:
        selected_build_id = self._get_selected_build_id()
        if not selected_build_id:
            return
            
        worker = self.active_workers.get(selected_build_id)
        if worker and worker.isRunning():
            reply = QMessageBox.question(
                self,
                "Cancel Build",
                f"Are you sure you want to terminate the active build '{selected_build_id}'?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.Yes:
                cancel_msg = "\n=== Terminating Build Process by User Request ==="
                build_info = next((b for b in self.builds_history if b["build_id"] == selected_build_id), None)
                if build_info:
                    build_info["logs"] += cancel_msg + "\n"
                self.log_text.append(cancel_msg)
                worker.cancel()

    def _run_build_clicked(self) -> None:
        if not self.selected_project:
            QMessageBox.warning(self, "No project selected", "Please select a project to build.")
            return

        from fdb.core.config import load_config
        config = load_config()
        pref_method = config.preferred_build_method  # auto, local, cloud

        from fdb.builds.models import BuildMethod

        force_method = None
        if pref_method == "local":
            force_method = BuildMethod.LOCAL
        elif pref_method == "cloud":
            force_method = BuildMethod.CLOUD

        from fdb.builds.local_builder import detect_flutter
        local_flutter = detect_flutter()

        needs_cloud = False
        if force_method == BuildMethod.CLOUD:
            needs_cloud = True
        elif force_method is None and not local_flutter:
            needs_cloud = True

        if needs_cloud and not config.has_github:
            reply = QMessageBox.question(
                self,
                "GitHub Config Required",
                "Cloud build requires GitHub Actions API configuration, but credentials are not set.\n\n"
                "Would you like to configure GitHub credentials now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Yes:
                self._open_settings()
                config = load_config()
                if not config.has_github:
                    return
            else:
                return

        version_code = self.version_code_input.value()
        plan = create_build_plan(
            project=self.selected_project,
            environment=self.environment_combo.currentText(),
            build_type=self.build_type_combo.currentText(),
            local_ip=self.local_ip_input.text().strip() or None,
            version_name=self.version_name_input.text().strip() or None,
            version_code=version_code if version_code > 0 else None,
        )

        workspace_root = Path.home() / "Desktop" / "Flutter_Builds" / "workspaces"
        artifact_dest = Path(config.artifact_dir) / self.selected_project.name / plan.environment
        github_config = config.to_github_config()

        import uuid
        build_id = uuid.uuid4().hex[:8]

        # Add to builds_history
        build_info = {
            "build_id": build_id,
            "project_name": self.selected_project.name,
            "environment": plan.environment,
            "build_type": plan.build_type,
            "status": "Running",
            "artifact_path": None,
            "github_run_url": None,
            "logs": "=== Initiating Build Process ===\n",
        }
        self.builds_history.append(build_info)

        # Add to builds_table
        row = self.builds_table.rowCount()
        self.builds_table.insertRow(row)
        self.builds_table.setItem(row, 0, QTableWidgetItem(build_id))
        self.builds_table.setItem(row, 1, QTableWidgetItem(self.selected_project.name))
        self.builds_table.setItem(row, 2, QTableWidgetItem(plan.environment))
        self.builds_table.setItem(row, 3, QTableWidgetItem(plan.build_type.upper()))
        
        # Add QProgressBar for running status
        progress_bar = QProgressBar()
        progress_bar.setMinimum(0)
        progress_bar.setMaximum(0)
        progress_bar.setTextVisible(False)
        progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #cbd5e1;
                border-radius: 4px;
                background-color: #f8fafc;
            }
            QProgressBar::chunk {
                background-color: #3b82f6;
                border-radius: 4px;
            }
        """)
        self.builds_table.setCellWidget(row, 4, progress_bar)

        worker = BuildWorker(
            project=self.selected_project,
            plan=plan,
            workspace_root=workspace_root,
            github_config=github_config,
            force_method=force_method,
            artifact_dest=artifact_dest,
            build_id=build_id,
        )
        worker.log_signal.connect(self._on_build_worker_log)
        worker.finished_signal.connect(self._on_build_worker_finished)
        self.active_workers[build_id] = worker

        # Select the newly added row and switch tab to logs
        self.builds_table.selectRow(row)
        self.tabs.setCurrentWidget(self.log_tab)
        worker.start()

    def _on_build_worker_log(self, build_id: str, text: str) -> None:
        build_info = next((b for b in self.builds_history if b["build_id"] == build_id), None)
        if build_info:
            build_info["logs"] += text + "\n"
            if "GitHub Run URL:" in text:
                url = text.split("GitHub Run URL:", 1)[1].strip()
                build_info["github_run_url"] = url
                if self._get_selected_build_id() == build_id:
                    self.view_run_btn.setEnabled(True)
            if self._get_selected_build_id() == build_id:
                self.log_text.append(text)
                self._scroll_log_to_bottom()

    def _on_build_worker_finished(self, build_id: str, result: any) -> None:
        worker = self.active_workers.pop(build_id, None)
        if worker:
            if not hasattr(self, "_finished_workers"):
                self._finished_workers = []
            self._finished_workers.append(worker)
            worker.deleteLater()
            
        build_info = next((b for b in self.builds_history if b["build_id"] == build_id), None)
        if not build_info:
            return

        status_str = "Succeeded" if result.succeeded else "Failed"
        build_info["status"] = status_str
        if result.github_run_url:
            build_info["github_run_url"] = result.github_run_url

        if result.succeeded:
            build_info["artifact_path"] = result.artifact_path
            self.latest_artifact_path = result.artifact_path
            self.open_artifact_btn.setEnabled(True)
            log_suffix = f"\n[OK] Build succeeded! Click 'Open Built File' or open the direct link to the APK/AAB at:\n{result.artifact_path}"
        else:
            log_suffix = f"\n[ERROR] Build failed.\nError: {result.error_message}"

        build_info["logs"] += log_suffix + "\n"

        for row in range(self.builds_table.rowCount()):
            id_item = self.builds_table.item(row, 0)
            if id_item and id_item.text() == build_id:
                self.builds_table.removeCellWidget(row, 4)
                status_item = QTableWidgetItem(status_str)
                if status_str == "Succeeded":
                    status_item.setForeground(QColor("#16a34a"))
                else:
                    status_item.setForeground(QColor("#dc2626"))
                self.builds_table.setItem(row, 4, status_item)
                break

        if self._get_selected_build_id() == build_id:
            self.log_text.append(log_suffix)
            self._scroll_log_to_bottom()
            self.log_stop_btn.setEnabled(False)
            self.detail_open_artifact_btn.setEnabled(result.succeeded)
            if result.github_run_url:
                self.view_run_btn.setEnabled(True)
            self.remove_build_btn.setEnabled(True)

        if result.succeeded:
            msg_box = QMessageBox(self)
            msg_box.setWindowTitle("Build Successful")
            msg_box.setText(
                f"Build '{build_id}' for '{result.project_name}' succeeded using {result.build_method.value.upper()} method!\n\n"
                f"Artifact saved to:\n{result.artifact_path}"
            )
            msg_box.setIcon(QMessageBox.Information)
            open_btn = msg_box.addButton("Open Folder", QMessageBox.AcceptRole)
            ok_btn = msg_box.addButton(QMessageBox.Ok)
            msg_box.exec()

            if msg_box.clickedButton() == open_btn:
                import subprocess
                artifact_path = Path(result.artifact_path)
                if artifact_path.exists():
                    subprocess.Popen(f'explorer.exe /select,"{artifact_path}"')
                else:
                    subprocess.Popen(f'explorer.exe "{artifact_path.parent}"')
        else:
            friendly_err = self._get_friendly_error(result.error_message)
            QMessageBox.critical(
                self,
                "Build Failed",
                f"Build '{build_id}' for '{result.project_name}' failed using {result.build_method.value.upper()} method.\n\n"
                f"{friendly_err}",
            )

    def _get_friendly_error(self, raw_error: str) -> str:
        if not raw_error:
            return "An unknown error occurred during the build."
            
        raw_error_lower = raw_error.lower()

        # Actions storage quota
        if "artifact storage quota" in raw_error_lower or "failed to createartifact" in raw_error_lower:
            return (
                "GitHub Actions Storage Quota Full\n\n"
                "Your build failed because your GitHub account has run out of Actions storage quota (the 500 MB limit for free accounts is shared across all repositories in your account).\n\n"
                "What you can do:\n"
                "1. Go to Settings in this app and click 'Delete All Remote Artifacts Now'.\n"
                "2. Choose the option to scan and delete artifacts, workflow runs, and caches across ALL repositories to free up your global account storage.\n"
                "3. Alternatively, inspect your storage usage at the GitHub Billing settings page: https://github.com/settings/billing\n"
                "4. Note: GitHub may take up to 6-12 hours to recalculate your storage after deletion. If you need to build immediately, open Settings in this app and change the 'GitHub Repo' name to a new repository (e.g. 'flutter-builds-2') and click 'Validate & Auto-Setup'."
            )
        
        # DNS / Connection Offline / SSL Certs
        if "no such file or directory" in raw_error_lower and ("urlopen" in raw_error_lower or "ssl" in raw_error_lower or "socket" in raw_error_lower or "poll" in raw_error_lower):
            return (
                "Connection / Offline Error\n\n"
                "The application was unable to establish a secure connection to GitHub.\n\n"
                "What you can do:\n"
                "1. Verify that your computer has an active internet connection.\n"
                "2. Check if a local firewall, antivirus, or VPN is blocking the application from reaching api.github.com.\n"
                "3. If you are using a virtual environment or custom Python installation, ensure your Python SSL certificate authorities are configured correctly."
            )

        # Git Push Timeouts
        if "http 408" in raw_error_lower or "remote end hung up" in raw_error_lower or "unexpected disconnect" in raw_error_lower:
            return (
                "Connection Timeout / Upload Interrupted\n\n"
                "The code upload to GitHub took too long or was disconnected.\n\n"
                "What you can do:\n"
                "1. Check your internet connection speed and stability.\n"
                "2. Try the build again (it might have been a temporary network glitch).\n"
                "3. Alternatively, switch to a 'Local' build in Settings so you don't have to upload your files to the internet."
            )
            
        # Authentication / Permission
        if "authentication failed" in raw_error_lower or "403" in raw_error_lower or "permission denied" in raw_error_lower:
            return (
                "GitHub Access Denied\n\n"
                "The tool is not allowed to access your GitHub account or repository.\n\n"
                "What you can do:\n"
                "1. Go to 'Settings' in this app and check if your security token is valid.\n"
                "2. Ensure the token has the correct checkboxes enabled on GitHub (specifically 'Contents' and 'Actions' permissions)."
            )
            
        # Repository not found
        if "repository not found" in raw_error_lower or "404" in raw_error_lower:
            return (
                "GitHub Repository Not Found\n\n"
                "We could not locate the GitHub repository configured for your builds.\n\n"
                "What you can do:\n"
                "1. Open Settings and verify that the GitHub Owner (username) and Repository name are correct.\n"
                "2. Click the 'Validate & Auto-Setup' button in Settings to automatically create the repository for you."
            )
            
        # Flutter SDK missing
        if "flutter sdk not found" in raw_error_lower or "command not found" in raw_error_lower:
            return (
                "Flutter SDK Not Found\n\n"
                "The Flutter SDK compiler could not be located on this computer, so we cannot run local builds.\n\n"
                "What you can do:\n"
                "1. Make sure Flutter is correctly installed on your computer.\n"
                "2. Go to 'Settings' and change the Preferred Build Method to 'cloud' (this runs the compilation on GitHub servers so you don't need Flutter installed locally)."
            )
            
        # Disk Space
        if "no space left" in raw_error_lower or ("space" in raw_error_lower and "disk" in raw_error_lower):
            return (
                "Storage Space Full\n\n"
                "Your computer has run out of storage space to compile or stage the build.\n\n"
                "What you can do:\n"
                "1. Free up space on your hard drive (C: drive).\n"
                "2. Click 'Clear All Builds' to delete old build workspaces and free up cached space."
            )
            
        # Code errors / Build command failed
        if "exited with code" in raw_error_lower or ("failed" in raw_error_lower and "command" in raw_error_lower):
            return (
                "Code Compilation Failed\n\n"
                "The code compilation failed because there are errors in your Flutter/Dart code itself.\n\n"
                "What you can do:\n"
                "1. Open the 'Build Logs' tab in this app to see the error details output by the compiler.\n"
                "2. Fix the programming errors in your code editor (like VS Code or Android Studio) and try again."
            )

        # Actions disabled or dispatch error
        if "workflow dispatch" in raw_error_lower or "dispatch failed" in raw_error_lower:
            return (
                "GitHub Actions Trigger Failed\n\n"
                "We could not trigger the build workflow on GitHub Actions.\n\n"
                "What you can do:\n"
                "1. Go to your repository settings page on github.com.\n"
                "2. Under the 'Actions' settings, ensure that Actions are enabled for your repository."
            )
            
        return f"Build Error:\n{raw_error}\n\nPlease check the build logs tab for details."

    def _open_latest_artifact(self) -> None:
        if hasattr(self, 'latest_artifact_path') and self.latest_artifact_path:
            import subprocess
            artifact_path = Path(self.latest_artifact_path)
            if artifact_path.exists():
                subprocess.Popen(f'explorer.exe /select,"{artifact_path}"')
            else:
                subprocess.Popen(f'explorer.exe "{artifact_path.parent}"')

    def _clear_all_builds_clicked(self) -> None:
        if self.active_workers:
            QMessageBox.warning(
                self,
                "Builds Running",
                "Cannot clear builds while build processes are actively running. Please cancel or wait for them to finish first."
            )
            return

        reply = QMessageBox.question(
            self,
            "Clear All Builds",
            "Are you sure you want to delete all temporary workspaces and built artifacts inside your Desktop/Flutter_Builds folder?\n\nThis will free up disk space.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        builds_dir = Path.home() / "Desktop" / "Flutter_Builds"
        if not builds_dir.exists():
            QMessageBox.information(self, "No Builds Found", "There are no previous builds to clear.")
            return

        self._set_ui_enabled(False)
        self.clear_builds_btn.setEnabled(False)
        QApplication.processEvents()

        # Initialize progress dialog
        progress = QProgressDialog("Scanning files to clear...", "Cancel", 0, 100, self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setWindowTitle("Clearing Builds")
        progress.setMinimumDuration(0)
        progress.setValue(0)
        QApplication.processEvents()

        # Gather files and folders to delete
        items_to_delete = []
        total_bytes = 0
        try:
            for p in builds_dir.rglob('*'):
                if progress.wasCanceled():
                    break
                items_to_delete.append(p)
                if p.is_file() and not p.is_symlink():
                    total_bytes += p.stat().st_size
        except Exception:
            pass

        if progress.wasCanceled():
            self._set_ui_enabled(True)
            self.clear_builds_btn.setEnabled(True)
            return

        # Sort items by part count reverse so child is deleted before parent
        items_to_delete.sort(key=lambda p: len(p.parts), reverse=True)
        total_items = len(items_to_delete)

        progress.setLabelText("Deleting build files...")
        progress.setMaximum(total_items)
        progress.setValue(0)
        QApplication.processEvents()

        deleted_count = 0
        error_occurred = False
        last_error = None

        for p in items_to_delete:
            if progress.wasCanceled():
                break
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
                elif p.is_dir():
                    p.rmdir()
            except Exception as exc:
                error_occurred = True
                last_error = exc
            deleted_count += 1
            progress.setValue(deleted_count)
            QApplication.processEvents()

        # Make sure builds_dir exists after cleaning
        try:
            builds_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        # Update UI artifact states
        self.open_artifact_btn.setEnabled(False)
        if hasattr(self, 'latest_artifact_path'):
            self.latest_artifact_path = None

        # Clear builds history from memory and UI table
        self.builds_history.clear()
        self.builds_table.setRowCount(0)
        self.log_text.setText("Select a build from the history to view its logs.")
        self.log_stop_btn.setEnabled(False)
        self.detail_open_artifact_btn.setEnabled(False)
        self.remove_build_btn.setEnabled(False)

        self._set_ui_enabled(True)
        self.clear_builds_btn.setEnabled(True)

        if progress.wasCanceled():
            QMessageBox.information(
                self,
                "Action Cancelled",
                "Clear operation was cancelled. Some files may have been deleted."
            )
            return

        if error_occurred and last_error:
            # Fallback attempt to clear remaining files using shutil
            try:
                import shutil
                shutil.rmtree(builds_dir, ignore_errors=True)
                builds_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
            
            QMessageBox.warning(
                self,
                "Clear Completed with Warnings",
                "Some workspace files could not be deleted.\n\n"
                "This usually happens because background development processes (like the Gradle compiler or Dart analyzer) are still running and locking those files.\n\n"
                "They will automatically unlock and clear out next time you restart your computer or when the processes close on their own."
            )
        else:
            mb_freed = total_bytes / (1024 * 1024)
            QMessageBox.information(
                self,
                "Builds Cleared",
                f"Successfully deleted all previous builds!\n\nFreed up {mb_freed:.1f} MB of disk space."
            )

    def _set_ui_enabled(self, enabled: bool) -> None:
        self.settings_btn.setEnabled(enabled)
        self.scan_btn.setEnabled(enabled)
        self.sidebar_browse_btn.setEnabled(enabled)

    def closeEvent(self, event) -> None:
        """Cleanly stop background threads before closing."""
        for worker in list(self.active_workers.values()):
            if worker.isRunning():
                worker.cancel()
                worker.terminate()
                worker.wait(1000)
        if self.scan_worker and self.scan_worker.isRunning():
            self.scan_worker.cancel()
            self.scan_worker.wait(2000)
        if hasattr(self, "apk_editor_tab") and self.apk_editor_tab:
            self.apk_editor_tab._cleanup_temp()
            if self.apk_editor_tab.decompile_worker and self.apk_editor_tab.decompile_worker.isRunning():
                self.apk_editor_tab.decompile_worker.terminate()
                self.apk_editor_tab.decompile_worker.wait(1000)
            if self.apk_editor_tab.rebuild_worker and self.apk_editor_tab.rebuild_worker.isRunning():
                self.apk_editor_tab.rebuild_worker.terminate()
                self.apk_editor_tab.rebuild_worker.wait(1000)
        super().closeEvent(event)


def run() -> int:
    # Set AppUserModelID so Windows uses our custom window icon on the taskbar
    import ctypes
    try:
        myappid = "supportparrophins.flutter_apk_builder.1.0"
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass

    app = QApplication([])
    app.setStyleSheet(APP_STYLESHEET)
    
    # Load and set global application icon
    icon_path = Path(__file__).parent / "app_icon.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
        
    window = MainWindow()
    window.show()
    return app.exec()
