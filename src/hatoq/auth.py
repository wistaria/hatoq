"""Desktop OAuth and per-profile credentials. Only setup initiates consent."""

import json
import webbrowser
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import keyring
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from keyring.errors import KeyringError
from oauthlib.oauth2 import OAuth2Error

from .config import config_dir, validate_name, write_private
from .errors import AuthenticationError, BackendError, ValidationError

SCOPES = (
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/script.scriptapp",
)
REAUTH = (
    "OAuth トークンが無効です。外部アプリの公開ステータスが「テスト」の場合は"
    "7日で失効します。「本番環境」を確認し、hatoq setup で再認証してください。"
)
SCOPE_ERROR = "GAS の OAuth スコープを確認し、hatoq setup ですべての権限を許可してください。"


def read_client_secret(path: Path) -> tuple[bytes, dict]:
    try:
        data = path.expanduser().read_bytes()
        client = json.loads(data)["installed"]
        if not all(
            isinstance(client.get(k), str) and client[k] for k in ("client_id", "client_secret")
        ):
            raise ValueError
        if client["auth_uri"] not in (
            "https://accounts.google.com/o/oauth2/auth",
            "https://accounts.google.com/o/oauth2/v2/auth",
        ) or client["token_uri"] not in (
            "https://oauth2.googleapis.com/token",
            "https://accounts.google.com/o/oauth2/token",
            "https://www.googleapis.com/oauth2/v4/token",
        ):
            raise ValueError
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError):
        raise ValidationError(
            "--client-secret に Google のデスクトップ用 OAuth クライアント JSON を指定してください。"
        ) from None
    return data, {"installed": client}


def _check_access(creds: Credentials) -> None:
    if not creds.refresh_token:
        raise AuthenticationError(REAUTH)
    scopes = creds.granted_scopes if creds.granted_scopes is not None else creds.scopes
    if isinstance(scopes, str):
        scopes = scopes.split()
    if not isinstance(scopes, (list, tuple, set)) or not all(s in scopes for s in SCOPES):
        raise AuthenticationError(SCOPE_ERROR)


def authorize(client: dict) -> Credentials:
    try:
        flow = InstalledAppFlow.from_client_config(client, scopes=SCOPES)
        creds = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            prompt="consent",
            timeout_seconds=300,
            authorization_prompt_message=None,
        )
    except Warning:  # oauthlib reports changed scopes as a raised Warning
        raise AuthenticationError(SCOPE_ERROR) from None
    except (OAuth2Error, GoogleAuthError, OSError, ValueError, AttributeError, webbrowser.Error):
        # Browser and OAuth libraries may include the full callback URL in the error.
        raise AuthenticationError(
            "OAuth 認証に失敗しました。ブラウザと OAuth 同意画面を確認し、hatoq setup を再実行してください。"
        ) from None
    _check_access(creds)
    return creds


def _token_file(name: str) -> Path:
    validate_name(name)
    return config_dir() / f"token.{name}.json"


def _keychain(operation: Callable, name: str, *args: str) -> str | None:
    # Linux backends can raise native SecretStorage or D-Bus errors outside
    # keyring's hierarchy. Isolate that boundary from file and token parsing.
    try:
        return operation("hatoq", name, *args)
    except Exception:  # noqa: BLE001
        raise KeyringError("キーチェーンにアクセスできません。") from None


def save_token(name: str, creds: Credentials) -> None:
    path = _token_file(name)
    data = creds.to_json()
    try:
        _keychain(keyring.set_password, name, data)
        # Some disabled backends silently discard set_password calls.
        stored = _keychain(keyring.get_password, name) == data
    except KeyringError:
        stored = False
    if stored:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            raise BackendError("古いトークンファイルを削除できません。") from None
    else:
        write_private(path, data.encode())


def credentials(name: str) -> Credentials:
    path = _token_file(name)
    # A newer fallback file supersedes any stale entry in an unavailable keychain.
    try:
        data = (
            path.read_text(encoding="utf-8")
            if path.exists()
            else _keychain(keyring.get_password, name)
        )
        creds = Credentials.from_authorized_user_info(json.loads(data))
    except (KeyringError, OSError, ValueError, TypeError, AttributeError):
        raise AuthenticationError(
            "トークンを読み取れません。hatoq setup で再認証してください。"
        ) from None
    _check_access(creds)

    # A scripts.run call can last six minutes. Refresh before the entire window.
    now = datetime.now(UTC)
    if not creds.valid or (
        creds.expiry and creds.expiry.replace(tzinfo=UTC) <= now + timedelta(minutes=6)
    ):
        try:
            creds.refresh(Request())
        except RefreshError:
            raise AuthenticationError(REAUTH) from None
        except GoogleAuthError:
            raise BackendError("Google の認証サーバーに接続できません。") from None
        _check_access(creds)
        save_token(name, creds)
    return creds


def purge_token(name: str) -> None:
    path = _token_file(name)
    try:
        stored = _keychain(keyring.get_password, name)
    except KeyringError:
        if not path.exists():
            raise BackendError(
                "キーチェーンを開けません。ロックを解除して再実行してください。"
            ) from None
        stored = None
    if stored is not None:
        try:
            _keychain(keyring.delete_password, name)
        except KeyringError:
            raise BackendError("キーチェーンのトークンを削除できません。") from None
    try:
        path.unlink(missing_ok=True)
    except OSError:
        raise BackendError("トークンファイルを削除できません。") from None
