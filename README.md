# Flutter Deployment Builder (FDB)

Flutter Deployment Builder (FDB) is a desktop and CLI tool designed to simplify, automate, and orchestrate Flutter Android builds (APKs and AABs) for developers, QA testers, and product managers. 

By leveraging a **hybrid local/cloud compilation architecture**, FDB allows non-technical teammates to generate custom-signed, environment-specific builds **without requiring Flutter, Android Studio, Java, Gradle, or Git installed on their local machines.**

---

## 🌟 Key Features

*   **Portfolio Scanner:** Automatically scans directories containing Flutter Android projects, detecting application packages, entry points, and configurations.
*   **Intelligent Code Patching:** Clones project source code into isolated staging workspaces to prevent dirtying active development trees. Automatically patches API base URLs/endpoints, toggles environment files, and updates version names/codes in `pubspec.yaml` prior to compilation.
*   **Fallback Signing Logic:** Automatically copies custom keystore configurations or falls back to generating a debug-signing profile so compilation never fails due to missing keys.
*   **Hybrid Compilation Engine:** Probes the host system for local Flutter SDK installations. If present, it compiles locally; otherwise, it delegates 100% of the build to cloud runners.
*   **Cloud Build Delegation:** Programmatically branches, commits, pushes, and dispatches compiler jobs via the GitHub REST API. It polls execution progress, streams compilation console logs, downloads the final ZIP artifact, and automatically tears down the temporary remote branch.
*   **GitHub Free Tier Optimized:** Automatic cleanups keep the target repository under GitHub's 500MB free artifact storage limit.
*   **Desktop UI & CLI:** Built with PySide6 (Qt) in a modern dark theme and packaged into a single-file executable using PyInstaller.

---

## ⚙️ Installation & Setup

FDB requires **Python 3.9 or higher**.

### 1. Clone the Codebase
Navigate to the directory where you want to keep the application and download the repository.

### 2. Create and Activate a Virtual Environment
```bash
# Windows
python -m venv .venv
.\.venv\Scripts\activate

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies
Install the package in editable mode along with its dependencies (such as PySide6):
```bash
pip install -e .
```

---

## ☁️ GitHub Actions Cloud Build Setup

To enable cloud builds for users who do not have the Flutter SDK installed locally:

### 1. Create a Private GitHub Repository
1. Log in to GitHub and create a new **Private** repository (e.g., `flutter-builds`).
2. Initialize it with a **README** file.

### 2. Generate a Personal Access Token (PAT)
1. Go to your GitHub account **Settings** ➔ **Developer Settings** ➔ **Personal Access Tokens** ➔ **Fine-grained tokens**.
2. Click **Generate new token**.
3. Under **Repository access**, select **Only select repositories** and pick your `flutter-builds` repository.
4. Grant the following **Repository Permissions**:
    *   **Contents**: `Read and write` (to push staged code branches)
    *   **Actions**: `Read and write` (to trigger and monitor workflows)
    *   **Workflows**: `Read and write` (to manage the build workflow files)
5. Generate and copy the token.

### 3. Configure FDB with Your Token
Run the configuration command with your details:
```bash
python -m fdb config --github-token YOUR_PAT_TOKEN --github-owner YOUR_USERNAME --github-repo flutter-builds
```

### 4. (Optional) Configure Android App Signing (AAB / Play Store)
If you require release-signed builds via the cloud:
1. In your GitHub repository, go to **Settings** ➔ **Secrets and variables** ➔ **Actions**.
2. Add the following repository secrets:
    *   `FDB_KEYSTORE_BASE64`: The base64-encoded string of your `.jks` or `.keystore` file (e.g., run `base64 upload-keystore.jks` to get this).
    *   `FDB_KEYSTORE_PASSWORD`: The password for your keystore.
    *   `FDB_KEY_ALIAS`: The key alias.
    *   `FDB_KEY_PASSWORD`: The password for the key alias.

---

## 🚀 How to Use FDB

### Running the Desktop UI
To open the graphical interface, run:
```bash
python -m fdb ui
```
*   **Step 1:** Select the folder containing your Flutter projects.
*   **Step 2:** Select the target environment (e.g., local, demo, production) and output format (APK or AAB).
*   **Step 3:** Click **Run Build**. The client will automatically handle staging, patching, cloud orchestration, log streaming, and download!

---

### Command Line Interface (CLI)
You can also run FDB headlessly.

#### 1. Scan Projects
Detect and analyze projects in a directory:
```bash
python -m fdb scan <projects_root_directory> --output portfolio.json
```

#### 2. Generate a Staging Build Plan
Preview what changes will be applied to the files without building:
```bash
python -m fdb plan <projects_root_directory> <project_folder_name> --environment local --build-type apk --local-ip 192.168.1.150
```

#### 3. Run a Complete Build
Automatically scan, stage, patch, compile (locally or in the cloud), and download the artifact:
```bash
python -m fdb build <projects_root_directory> <project_folder_name> --environment production --build-type apk
```
*   *Force local compilation:* Add the `--force-local` flag.
*   *Force cloud delegation:* Add the `--force-cloud` flag.

#### 4. Environment Check
Check if the local machine has the Flutter SDK installed:
```bash
python -m fdb detect
```

---

## 📦 Standalone Packaging (Distribution)

To distribute FDB to QA testers or non-technical teammates as a standalone executable (no Python installation required):

```bash
# Install PyInstaller
pip install pyinstaller

# Build the executable
pyinstaller --onefile --windowed --name="Flutter Deployment Builder" --icon="src/fdb/ui/app_icon.ico" --add-data "src/fdb/ui/app_icon.png;fdb/ui" src/fdb/__main__.py
```

The compiled standalone executable will be placed in the **`dist/`** folder. Simply copy `Flutter Deployment Builder.exe` and distribute it to your team!

---

## 🛠️ Troubleshooting & Technical Notes

### Artifact Storage Exceeded
*   **Problem:** GitHub Actions logs or popups show quota exhaustion.
*   **Details:** GitHub Free tier private repositories are limited to **500MB of artifact storage** and **2000 Action runner minutes** per month.
*   **Solution:** Enable automatic artifact cleanup in FDB configuration. This forces FDB to query and delete older builds via API before starting new runs:
    ```bash
    python -m fdb config --delete-old-artifacts
    ```

### Directory Locked (Gradle / Dart Daemons)
*   **Problem:** Client errors state that temporary workspace folders cannot be cleared or deleted.
*   **Solution:** Run `gradlew --stop` in a terminal or wait a few moments for background compilation processes to terminate before retrying.
