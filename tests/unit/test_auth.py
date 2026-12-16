import json
import stat
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from keyring.errors import NoKeyringError

from hatoq import AuthenticationError, auth, config


def make_creds(**kwargs):
    return Credentials(
        token="access",
        refresh_token="refresh",
        client_id="client",
        client_secret="secret",
        expiry=datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
        scopes=auth.SCOPES,
        **kwargs,
    )


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "user_config_path", lambda name: tmp_path)
    monkeypatch.setattr(auth, "keyring", Mock())
    monkeypatch.setattr(auth, "Request", Mock())
    monkeypatch.setattr(auth, "InstalledAppFlow", Mock())
    return tmp_path / "token.default.json"


def test_authorization_uses_loopback_and_minimal_scopes(capsys):
    create = auth.InstalledAppFlow.from_client_config
    server = create.return_value.run_local_server
    server.return_value = make_creds()
    assert auth.authorize({}) == server.return_value
    create.assert_called_once_with({}, scopes=auth.SCOPES)
    assert set(auth.SCOPES) == {
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/script.scriptapp",
    }
    assert server.call_args.kwargs["host"] == "127.0.0.1"
    assert server.call_args.kwargs["authorization_prompt_message"] is None
    assert not capsys.readouterr().out


def test_missing_permissions_and_oauth_failures():
    server = auth.InstalledAppFlow.from_client_config.return_value.run_local_server
    server.return_value = make_creds(granted_scopes=auth.SCOPES[:1])
    with pytest.raises(AuthenticationError, match="スコープ"):
        auth.authorize({})
    server.side_effect = OSError("secret")
    with pytest.raises(AuthenticationError, match="setup") as err:
        auth.authorize({})
    assert "secret" not in str(err.value)


def test_token_fallback_and_migration_to_keychain(store):
    creds = make_creds()
    auth.keyring.set_password.side_effect = NoKeyringError()
    auth.save_token("default", creds)
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    assert auth.credentials("default").refresh_token == "refresh"
    auth.keyring.set_password.side_effect = None
    auth.keyring.get_password.return_value = creds.to_json()
    auth.save_token("default", creds)
    assert not store.exists()
    auth.keyring.set_password.assert_called_with("hatoq", "default", creds.to_json())
    assert auth.credentials("default").token == "access"


def test_purge_fallback_when_keychain_unavailable(store):
    auth.keyring.get_password.return_value = None
    auth.save_token("default", make_creds())
    assert store.exists()
    auth.keyring.get_password.side_effect = NoKeyringError()
    auth.purge_token("default")
    assert not store.exists()


def test_refresh_before_max_runtime_and_persist(monkeypatch, store):
    old = make_creds()
    old.expiry -= timedelta(minutes=55)
    store.write_text(old.to_json())
    auth.keyring.set_password.side_effect = NoKeyringError()

    def renew(self, request):
        self.token = "renewed"
        self.expiry += timedelta(hours=1)

    monkeypatch.setattr(Credentials, "refresh", renew)
    assert auth.credentials("default").token == "renewed"
    assert json.loads(store.read_text())["token"] == "renewed"


def test_expired_and_malformed_tokens_are_redacted(monkeypatch, store):
    store.write_text("private")
    with pytest.raises(AuthenticationError, match="setup") as malformed:
        auth.credentials("default")
    assert "private" not in str(malformed.value)
    expired = make_creds()
    expired.expiry -= timedelta(hours=2)
    store.write_text(expired.to_json())
    monkeypatch.setattr(Credentials, "refresh", Mock(side_effect=RefreshError("private")))
    with pytest.raises(AuthenticationError, match="7日") as revoked:
        auth.credentials("default")
    assert "private" not in str(revoked.value)
    auth.InstalledAppFlow.from_client_config.assert_not_called()
