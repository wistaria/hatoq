"""Google Apps Script scripts.run transport and hatoq protocol errors."""

import json
from pathlib import Path

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from requests import RequestException

from . import __version__, auth, config
from .errors import (
    AuthenticationError,
    BackendError,
    BusyError,
    ConflictError,
    HatoqError,
    NotFoundError,
    ValidationError,
    VersionMismatchError,
)

_REDEPLOY = "API バージョンが一致しません。対応する GAS を再デプロイしてください。"
_SETUP = "初回は hatoq setup --deployment-id ID --client-secret FILE を実行してください。"
_USER_SETTINGS = (
    "https://script.google.com/home/usersettings で Google Apps Script API をオンにしてください。"
)
_CLOUD_PROJECT = "GAS と OAuth クライアントを同じ標準 Google Cloud プロジェクトに紐付けてください。"
_DEPLOYMENT = "API 実行可能形式で本人向けにデプロイし、--deployment-id を確認してください。"


def _http_error(status: int, body: dict) -> HatoqError:
    # Never echo unstructured Google responses or the OAuth request itself.
    info = str(body.get("error", "")).lower()
    if status == 401:
        return AuthenticationError(auth.REAUTH)
    if status == 403:
        if any(s in info for s in ("usersettings", "user setting", "disabled for this user")):
            return AuthenticationError(_USER_SETTINGS, {"stage": "user-settings"})
        if any(
            s in info
            for s in ("service_disabled", "accessnotconfigured", "has not been used", "disabled")
        ):
            api = "Gmail API" if "gmail" in info else "Apps Script API"
            return AuthenticationError(
                f"Google Cloud で {api} を有効にしてください。", {"stage": "api"}
            )
        if "scope" in info or "insufficientpermissions" in info:
            return AuthenticationError(auth.SCOPE_ERROR, {"stage": "scopes"})
        if "caller does not have permission" in info:
            return AuthenticationError(_CLOUD_PROJECT + _DEPLOYMENT, {"stage": "cloud-project"})
        return AuthenticationError(_USER_SETTINGS + _CLOUD_PROJECT + _DEPLOYMENT)
    if status == 404:
        return BackendError(_DEPLOYMENT, {"stage": "deployment"})
    if status == 429:
        return BusyError("Apps Script API の呼び出し上限です。時間をおいて再試行してください。")
    return BackendError(f"Apps Script API の呼び出しに失敗しました（HTTP {status}）。")


def _execution_error(error: dict) -> HatoqError:
    classes = {
        "VALIDATION": ValidationError,
        "NOT_FOUND": NotFoundError,
        "CONFLICT": ConflictError,
        "BUSY": BusyError,
        "INTERNAL": BackendError,
    }
    details = error.get("details")
    for detail in details if isinstance(details, list) else []:
        if not isinstance(detail, dict):
            continue
        text = str(detail.get("errorMessage", "")).removeprefix("Error: ").strip()
        if not text.startswith("hatoq:"):
            continue
        try:
            data = json.loads(text.removeprefix("hatoq:"))
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        code = str(data.get("code"))
        context = data.get("details") if isinstance(data.get("details"), dict) else {}
        if code == "VERSION_MISMATCH":
            return VersionMismatchError(_REDEPLOY, context)
        if code == "INTERNAL" and context.get("stage") == "scopes":
            return AuthenticationError(auth.SCOPE_ERROR, context)
        if code in classes and isinstance(data.get("message"), str):
            return classes[code](data["message"], context)
    return BackendError("GAS の実行に失敗しました。デプロイ、権限、実行履歴を確認してください。")


def _decode(status: int, body: object) -> dict:
    body = body if isinstance(body, dict) else {}
    if status != 200:
        raise _http_error(status, body)
    if isinstance(body.get("error"), dict):
        raise _execution_error(body["error"])
    response = body.get("response")
    envelope = response.get("result") if isinstance(response, dict) else None
    if not isinstance(envelope, dict) or body.get("done") is False:
        raise BackendError("GAS から処理結果を取得できません。予約状況を確認してください。")
    if str(envelope.get("apiVersion")).split(".")[0] != __version__.split(".")[0]:
        raise VersionMismatchError(_REDEPLOY)
    if not isinstance(envelope.get("health"), dict) or not isinstance(envelope.get("result"), dict):
        raise BackendError("GAS の応答形式が不正です。")
    return envelope


class Transport:
    def __init__(self, profile: str = "default"):
        config.validate_name(profile)
        self.profile = profile

    @property
    def time_zone(self) -> str | None:
        profile = config.load_profile(self.profile)
        return profile.time_zone if profile else None

    def configure(
        self,
        deployment_id: str | None,
        client_secret: str | None,
        time_zone: str | None,
        *,
        dry_run: bool = False,
    ) -> None:
        previous = config.load_profile(self.profile)
        if previous:
            if deployment_id is None:
                deployment_id = previous.deployment_id
            if client_secret is None:
                client_secret = previous.client_secret
            if time_zone is None:
                time_zone = previous.time_zone
        if not deployment_id or not client_secret:
            raise ValidationError(_SETUP)
        path = config.config_dir() / f"client.{self.profile}.json"
        profile = config.Profile(self.profile, deployment_id, str(path), time_zone)
        data, client = auth.read_client_secret(Path(client_secret))
        if dry_run:
            return
        creds = auth.authorize(client)
        config.write_private(path, data)
        auth.save_token(self.profile, creds)
        config.save_profile(profile)

    def purge(self) -> None:
        auth.purge_token(self.profile)
        config.purge_profile(self.profile)

    def call(self, function: str, params: dict) -> dict:
        profile = config.load_profile(self.profile)
        if profile is None:
            raise AuthenticationError(_SETUP)
        url = f"https://script.googleapis.com/v1/scripts/{profile.deployment_id}:run"
        payload = {"function": function, "parameters": [{**params, "apiVersion": __version__}]}
        try:
            # Do not replay a POST after a failed or uncertain execution.
            with AuthorizedSession(
                auth.credentials(self.profile), max_refresh_attempts=0
            ) as session:
                response = session.post(url, json=payload, timeout=(10, 390), allow_redirects=False)
        except GoogleAuthError:
            raise AuthenticationError(auth.REAUTH) from None
        except RequestException:
            raise BackendError(
                "GAS と通信できません。再試行前に予約状況を確認してください。"
            ) from None
        try:
            body = response.json()
        except ValueError:
            body = None
        return _decode(response.status_code, body)
