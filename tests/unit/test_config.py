import json
import stat
from unittest.mock import Mock

import pytest

from hatoq import AuthenticationError, ValidationError, auth, config
from hatoq.transport import Transport


@pytest.fixture(autouse=True)
def directory(tmp_path, monkeypatch):
    directory = tmp_path / '設定 "hatoq"'
    monkeypatch.setattr(config, "user_config_path", lambda name: directory)
    monkeypatch.setattr(auth, "keyring", Mock())
    monkeypatch.setattr(auth, "authorize", Mock())
    return directory


@pytest.fixture
def secret(tmp_path):
    path = tmp_path / "client_secret.json"
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "test-client",
                    "client_secret": "test-client-secret",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def test_setup_validates_without_writes_or_auth(directory, secret):
    transport = Transport()
    assert transport.time_zone is None
    with pytest.raises(AuthenticationError, match="setup"):
        transport.call("doctor", {})
    with pytest.raises(ValidationError, match="deployment-id"):
        transport.configure(None, None, None)
    transport.configure("deploy", str(secret), "Asia/Tokyo", dry_run=True)
    auth.authorize.assert_not_called()
    assert not directory.exists()


def test_setup_recopies_private_client_and_preserves_other_profile(directory, secret):
    auth.authorize.return_value.to_json.return_value = "test-token"
    auth.keyring.get_password.return_value = "test-token"
    default = Transport()
    default.configure("deploy", str(secret), "Asia/Tokyo")
    config_file = directory / "config.toml"
    copied = directory / "client.default.json"
    assert copied.read_bytes() == secret.read_bytes()
    assert "test-client-secret" not in config_file.read_text()
    assert "test-token" not in config_file.read_text()
    for path in (config_file, copied):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    profile = Transport("secondary")
    profile.configure("other", str(secret), None)
    copied.chmod(0o644)
    default.configure(None, None, None)
    assert stat.S_IMODE(copied.stat().st_mode) == 0o600
    assert default.time_zone == "Asia/Tokyo"
    assert profile.time_zone is None
    default.purge()
    auth.keyring.delete_password.assert_called_once_with("hatoq", "default")
    assert not copied.exists()
    assert config.load_profile("secondary").deployment_id == "other"
    assert config.load_profile("default") is None
    profile.purge()
    assert not config_file.exists()
    assert secret.exists()


def test_purge_never_deletes_user_specified_path(secret):
    config.save_profile(config.Profile("default", "deploy", str(secret)))
    config.purge_profile("default")
    assert secret.exists()


def test_invalid_values_and_broken_config_are_rejected(directory, secret):
    with pytest.raises(ValidationError):
        Transport("../name")
    with pytest.raises(ValidationError):
        Transport().configure("bad/url", str(secret), None)
    with pytest.raises(ValidationError):
        Transport().configure("deployment", str(secret), "Invalid/Zone")
    directory.mkdir()
    (directory / "config.toml").write_text("[malformed")
    with pytest.raises(ValidationError, match="config.toml"):
        config.load_profile("default")
    auth.authorize.assert_not_called()


@pytest.mark.parametrize("text", ["{", "{}", '{"web":{}}', '{"installed":{"client_id":"id"}}'])
def test_only_valid_desktop_secrets_are_accepted(text, secret):
    secret.write_text(text)
    with pytest.raises(ValidationError, match="デスクトップ"):
        Transport().configure("deploy", str(secret), None, dry_run=True)
    auth.authorize.assert_not_called()
