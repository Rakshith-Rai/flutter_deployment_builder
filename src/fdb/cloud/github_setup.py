"""In-app GitHub setup: validate token, create repo, push workflow."""
from __future__ import annotations
import base64, json, time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = 'https://api.github.com'

def validate_token(token: str) -> dict:
    user = _api_call(token, 'GET', '/user')
    return {'login': user['login'], 'name': user.get('name', ''), 'ok': True}

def setup_repo_and_workflow(token: str, owner: str, repo: str) -> dict:
    result = {'repo_created': False, 'workflow_pushed': False, 'repo_url': f'https://github.com/{owner}/{repo}'}
    if not _repo_exists(token, owner, repo):
        try:
            _api_call(token, 'POST', '/user/repos', {'name': repo, 'private': True, 'auto_init': True, 'description': 'FDB cloud builds'})
            result['repo_created'] = True
            time.sleep(3)
        except Exception as exc:
            if "403" in str(exc) or "Resource not accessible" in str(exc):
                raise RuntimeError(
                    f"Your GitHub Token does not have permission to create repositories.\n\n"
                    f"To fix this, either:\n"
                    f"1. Change 'Repository access' in your token settings to 'All repositories' (recommended).\n"
                    f"2. Or, create a private repository named '{repo}' at github.com/new first, "
                    f"then select it under 'Repository access' in your token settings."
                ) from exc
            raise
    wf_path = '.github/workflows/flutter_apk_builder.yml'
    encoded = base64.b64encode(_generic_workflow_yaml().encode()).decode()
    try:
        existing = _api_call(token, 'GET', f'/repos/{owner}/{repo}/contents/{wf_path}')
        _api_call(token, 'PUT', f'/repos/{owner}/{repo}/contents/{wf_path}', {'message': 'Update FDB workflow', 'content': encoded, 'sha': existing['sha']})
    except RuntimeError:
        _api_call(token, 'PUT', f'/repos/{owner}/{repo}/contents/{wf_path}', {'message': 'Add FDB workflow', 'content': encoded})
    result['workflow_pushed'] = True
    return result

def _repo_exists(token, owner, repo):
    try:
        _api_call(token, 'GET', f'/repos/{owner}/{repo}')
        return True
    except RuntimeError:
        return False

def _api_call(token, method, path, body=None):
    url = f'{API}{path}'
    data = json.dumps(body).encode() if body else None
    req = Request(url, data=data, method=method)
    req.add_header('Authorization', f'Bearer {token}')
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('X-GitHub-Api-Version', '2022-11-28')
    if data:
        req.add_header('Content-Type', 'application/json')
    try:
        with urlopen(req, timeout=30) as resp:
            rd = resp.read()
            return json.loads(rd) if rd else None
    except HTTPError as exc:
        eb = exc.read().decode(errors='replace') if exc.fp else ''
        raise RuntimeError(f'GitHub API {method} {path}: {exc.code} {eb[:300]}') from exc

def _generic_workflow_yaml() -> str:
    wf = 'name: Flutter APK Builder\n\n'
    wf += 'on:\n  workflow_dispatch:\n    inputs:\n      build_id:\n        description: Build identifier from FAB.\n        required: true\n        type: string\n'
    wf += '      flutter_version:\n        description: Flutter SDK version to use.\n        required: false\n        type: string\n        default: ""\n\n'
    wf += 'concurrency:\n  group: fdb-$' + '{{ github.event.inputs.build_id }}' + '\n  cancel-in-progress: false\n\n'
    wf += 'jobs:\n  android:\n    runs-on: ubuntu-latest\n    timeout-minutes: 60\n    steps:\n'
    wf += '      - name: Checkout\n        uses: actions/checkout@v4\n\n'
    wf += '      - name: Setup Java\n        uses: actions/setup-java@v4\n        with:\n          distribution: temurin\n          java-version: \'17\'\n\n'
    wf += '      - name: Setup Flutter\n        uses: subosito/flutter-action@v2\n        with:\n          flutter-version: $' + '{{ github.event.inputs.flutter_version }}\n          channel: $' + '{{ github.event.inputs.flutter_version == \'\' && \'stable\' || \'\' }}\n          cache: true\n\n'
    wf += '      - name: Flutter pub get\n        run: flutter pub get\n\n'
    wf += '      - name: Configure Android signing\n'
    wf += '        env:\n'
    wf += '          KEYSTORE_BASE64: ${{ secrets.FDB_KEYSTORE_BASE64 }}\n'
    wf += '          KEYSTORE_PASSWORD: ${{ secrets.FDB_KEYSTORE_PASSWORD }}\n'
    wf += '          KEY_ALIAS: ${{ secrets.FDB_KEY_ALIAS }}\n'
    wf += '          KEY_PASSWORD: ${{ secrets.FDB_KEY_PASSWORD }}\n'
    wf += '        run: |\n'
    wf += '          if [ -n "$KEYSTORE_BASE64" ]; then\n'
    wf += '            echo "Decoding custom signing keystore from secret..."\n'
    wf += '            echo "$KEYSTORE_BASE64" | base64 --decode > android/app/upload-keystore.jks\n'
    wf += '            printf "storePassword=%s\\nkeyPassword=%s\\nkeyAlias=%s\\nstoreFile=upload-keystore.jks\\n" "$KEYSTORE_PASSWORD" "$KEY_PASSWORD" "$KEY_ALIAS" > android/key.properties\n'
    wf += '          else\n'
    wf += '            echo "No custom keystore secrets found. Generating temporary debug signing key..."\n'
    wf += '            keytool -genkey -v -keystore android/app/debug.keystore -storepass android -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 -dname \\\"CN=Android Debug,O=Android,C=US\\\"\n'
    wf += '            printf "storePassword=android\\nkeyPassword=android\\nkeyAlias=androiddebugkey\\nstoreFile=debug.keystore\\n" > android/key.properties\n'
    wf += '          fi\n\n'
    wf += '      - name: Build Android APK\n        run: flutter build apk --release --no-tree-shake-icons\n\n'
    wf += '      - name: Upload APK\n        uses: actions/upload-artifact@v4\n        with:\n          name: $' + '{{ github.event.inputs.build_id }}' + '-apk\n          path: build/app/outputs/flutter-apk/*.apk\n          if-no-files-found: warn\n          retention-days: 1\n\n'
    wf += '      - name: Upload AAB\n        uses: actions/upload-artifact@v4\n        with:\n          name: $' + '{{ github.event.inputs.build_id }}' + '-aab\n          path: build/app/outputs/bundle/release/*.aab\n          if-no-files-found: warn\n          retention-days: 1\n'
    return wf