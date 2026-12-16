"""Profile configuration and private files in the platform's config directory."""

import json
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from platformdirs import user_config_path

from .errors import BackendError, ValidationError


def config_dir() -> Path:
    return user_config_path("hatoq")


def write_private(path: Path, data: bytes) -> None:
    """Write with mode 0600 from creation and atomically replace existing files."""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.close()
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    except OSError:
        raise BackendError(
            f"{path.name} を保存できません。設定ディレクトリを確認してください。"
        ) from None


def validate_name(name: str) -> None:
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
        raise ValidationError("プロファイル名は英数字、-、_ の1〜64文字で指定してください。")


@dataclass(frozen=True)
class Profile:
    name: str
    deployment_id: str
    client_secret: str
    time_zone: str | None = None

    def __post_init__(self):
        validate_name(self.name)
        if not isinstance(self.deployment_id, str) or not re.fullmatch(
            r"[a-zA-Z0-9_-]+", self.deployment_id
        ):
            raise ValidationError("API 実行可能形式のデプロイ ID を指定してください。")
        if not isinstance(self.client_secret, str) or not self.client_secret:
            raise ValidationError("OAuth クライアント情報ファイルのパスを指定してください。")
        if self.time_zone is not None:
            try:
                ZoneInfo(self.time_zone)
            except (ZoneInfoNotFoundError, ValueError, TypeError):
                raise ValidationError("IANA タイムゾーンを指定してください。") from None


def _read_profiles() -> dict[str, Profile]:
    try:
        with (config_dir() / "config.toml").open("rb") as f:
            profiles = tomllib.load(f).get("profiles", {})
        return {key: Profile(name=key, **values) for key, values in profiles.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError):
        raise ValidationError(
            "hatoq の config.toml を読み取れません。設定を確認してください。"
        ) from None


def load_profile(name: str) -> Profile | None:
    validate_name(name)
    return _read_profiles().get(name)


def _write_profiles(profiles: dict[str, Profile]) -> None:
    path = config_dir() / "config.toml"
    if not profiles:
        path.unlink(missing_ok=True)
        return
    lines = []
    for p in profiles.values():
        lines.extend(
            [
                f"[profiles.{p.name}]",
                f"deployment_id = {json.dumps(p.deployment_id)}",
                f"client_secret = {json.dumps(p.client_secret, ensure_ascii=False)}",
            ]
        )
        if p.time_zone:
            lines.append(f"time_zone = {json.dumps(p.time_zone)}")
        lines.append("")
    write_private(path, "\n".join(lines).encode())


def save_profile(profile: Profile) -> None:
    profiles = _read_profiles()
    profiles[profile.name] = profile
    _write_profiles(profiles)


def purge_profile(name: str) -> None:
    validate_name(name)
    profiles = _read_profiles()
    profiles.pop(name, None)
    try:
        # Only the copy owned by hatoq may be removed, even if config.toml was edited.
        (config_dir() / f"client.{name}.json").unlink(missing_ok=True)
        _write_profiles(profiles)
    except OSError:
        raise BackendError("ローカルの設定を削除できません。") from None
