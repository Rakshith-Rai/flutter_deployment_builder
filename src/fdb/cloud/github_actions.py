from __future__ import annotations

from pathlib import Path

from fdb.core.models import BuildPlan


WORKFLOW_PATH = ".github/workflows/flutter_apk_builder.yml"


def write_github_actions_workflow(staged_root: Path, plan: BuildPlan) -> str:
    workflow = generate_github_actions_workflow(plan)
    target = staged_root / WORKFLOW_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(workflow, encoding="utf-8")
    return WORKFLOW_PATH


def generate_github_actions_workflow(plan: BuildPlan) -> str:
    artifact_glob = (
        "build/app/outputs/flutter-apk/*.apk"
        if plan.build_type == "apk"
        else "build/app/outputs/bundle/release/*.aab"
    )
    artifact_name = f"${{{{ github.event.inputs.build_id }}}}-{plan.build_type}"
    signing_step = _signing_step(plan)
    return f"""name: Flutter APK Builder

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
  group: flutter-apk-builder-${{{{ github.event.inputs.build_id }}}}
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
          flutter-version: ${{{{ github.event.inputs.flutter_version }}}}
          channel: ${{{{ github.event.inputs.flutter_version == '' && 'stable' || '' }}}}
          cache: true

      - name: Flutter pub get
        run: flutter pub get
{signing_step}
      - name: Build Android artifact
        run: {plan.command}

      - name: Upload artifact
        uses: actions/upload-artifact@v4
        with:
          name: {artifact_name}
          path: {artifact_glob}
          if-no-files-found: error
          retention-days: 1
"""


def _signing_step(plan: BuildPlan) -> str:
    if not plan.signing_required:
        return ""
    return """\n      - name: Configure Android signing
        shell: bash
        run: |
          if [ -n "${{ secrets.FDB_KEYSTORE_BASE64 }}" ]; then
            echo "Decoding custom signing keystore from secret..."
            echo "${{ secrets.FDB_KEYSTORE_BASE64 }}" | base64 --decode > android/app/upload-keystore.jks
            printf "storePassword=%s\\nkeyPassword=%s\\nkeyAlias=%s\\nstoreFile=upload-keystore.jks\\n" "${{ secrets.FDB_KEYSTORE_PASSWORD }}" "${{ secrets.FDB_KEY_PASSWORD }}" "${{ secrets.FDB_KEY_ALIAS }}" > android/key.properties
          else
            echo "No custom keystore secrets found. Generating temporary debug signing key..."
            keytool -genkey -v -keystore android/app/debug.keystore -storepass android -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
            printf "storePassword=android\\nkeyPassword=android\\nkeyAlias=androiddebugkey\\nstoreFile=debug.keystore\\n" > android/key.properties
          fi
"""
