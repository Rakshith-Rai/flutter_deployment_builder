"""Config management — GitHub token, repo, preferences."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FlutterAPKBuilder"
OLD_CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FlutterDeploymentBuilder"
if not CONFIG_DIR.exists() and OLD_CONFIG_DIR.exists():
    try:
        OLD_CONFIG_DIR.rename(CONFIG_DIR)
    except Exception:
        pass
CONFIG_FILE = CONFIG_DIR / "config.json"
ARTIFACT_DIR = Path.home() / "Desktop" / "Flutter_Builds"


@dataclass
class FDBConfig:
    github_token: str = ""
    github_owner: str = ""
    github_repo: str = "flutter-builds"
    artifact_dir: str = str(ARTIFACT_DIR)
    preferred_build_method: str = "auto"  # auto, local, cloud
    flutter_version: str = ""
    release_key_properties: str = ""
    release_keystore: str = ""
    delete_old_artifacts: bool = True
    last_selected_folder: str = ""
    github_accounts: list[dict] = field(default_factory=list)
    current_account_name: str = ""

    @property
    def has_github(self) -> bool:
        return bool(self.github_token and self.github_owner and self.github_repo)

    def to_github_config(self):
        from fdb.builds.models import GitHubConfig
        if not self.has_github:
            return None
        # Auto-detect local version if not specified in config
        version = self.flutter_version
        if not version:
            try:
                from fdb.builds.local_builder import detect_flutter
                info = detect_flutter()
                version = info.flutter_version if info else "3.27.2"
            except Exception:
                version = "3.27.2"
        return GitHubConfig(
            token=self.github_token,
            owner=self.github_owner,
            repo=self.github_repo,
            flutter_version=version,
            delete_old_artifacts=self.delete_old_artifacts,
        )

    def summary(self) -> str:
        token_display = f"{self.github_token[:4]}...{self.github_token[-4:]}" if len(self.github_token) > 8 else ("(set)" if self.github_token else "(not set)")
        return (
            f"GitHub token:  {token_display}\n"
            f"GitHub owner:  {self.github_owner or '(not set)'}\n"
            f"GitHub repo:   {self.github_repo}\n"
            f"Artifact dir:  {self.artifact_dir}\n"
            f"Build method:  {self.preferred_build_method}\n"
            f"Auto-cleanup:  {self.delete_old_artifacts}"
        )


def load_config() -> FDBConfig:
    if not CONFIG_FILE.exists():
        return FDBConfig()
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        token = data.get("github_token", "")
        if token:
            try:
                token = base64.b64decode(token).decode()
            except Exception:
                pass
        
        # Load multiple accounts
        accounts = []
        raw_accounts = data.get("github_accounts", [])
        for acc in raw_accounts:
            acc_token = acc.get("token", "")
            if acc_token:
                try:
                    acc_token = base64.b64decode(acc_token).decode()
                except Exception:
                    pass
            accounts.append({
                "name": acc.get("name", ""),
                "token": acc_token,
                "owner": acc.get("owner", ""),
                "repo": acc.get("repo", "flutter-builds")
            })
            
        current_acc_name = data.get("current_account_name", "")
        
        # Legacy config migration
        if not accounts and (token or data.get("github_owner")):
            accounts.append({
                "name": "Default",
                "token": token,
                "owner": data.get("github_owner", ""),
                "repo": data.get("github_repo", "flutter-builds")
            })
            current_acc_name = "Default"
            
        return FDBConfig(
            github_token=token,
            github_owner=data.get("github_owner", ""),
            github_repo=data.get("github_repo", "flutter-builds"),
            artifact_dir=data.get("artifact_dir", str(ARTIFACT_DIR)),
            preferred_build_method=data.get("preferred_build_method", "auto"),
            flutter_version=data.get("flutter_version", ""),
            release_key_properties=data.get("release_key_properties", ""),
            release_keystore=data.get("release_keystore", ""),
            delete_old_artifacts=data.get("delete_old_artifacts", True),
            last_selected_folder=data.get("last_selected_folder", ""),
            github_accounts=accounts,
            current_account_name=current_acc_name
        )
    except Exception:
        return FDBConfig()


def save_config(config: FDBConfig) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    
    # Save multiple accounts
    raw_accounts = []
    for acc in config.github_accounts:
        acc_token = acc.get("token", "")
        raw_accounts.append({
            "name": acc.get("name", ""),
            "token": base64.b64encode(acc_token.encode()).decode() if acc_token else "",
            "owner": acc.get("owner", ""),
            "repo": acc.get("repo", "flutter-builds")
        })
        
    data = {
        "github_token": base64.b64encode(config.github_token.encode()).decode() if config.github_token else "",
        "github_owner": config.github_owner,
        "github_repo": config.github_repo,
        "artifact_dir": config.artifact_dir,
        "preferred_build_method": config.preferred_build_method,
        "flutter_version": config.flutter_version,
        "release_key_properties": config.release_key_properties,
        "release_keystore": config.release_keystore,
        "delete_old_artifacts": config.delete_old_artifacts,
        "last_selected_folder": config.last_selected_folder,
        "github_accounts": raw_accounts,
        "current_account_name": config.current_account_name,
    }
    CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
