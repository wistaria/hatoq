import json
from unittest.mock import MagicMock, Mock

import pytest
from requests import Timeout

from hatoq import (
    AuthenticationError,
    BackendError,
    BusyError,
    ConflictError,
    NotFoundError,
    ValidationError,
    VersionMismatchError,
    __version__,
    transport,
)


@pytest.fixture
def post(monkeypatch):
    profile = transport.config.Profile("default", "deploy_1-x", "client.json")
    monkeypatch.setattr(transport.config, "load_profile", Mock(return_value=profile))
    monkeypatch.setattr(transport.auth, "credentials", Mock())
    session = MagicMock()
    monkeypatch.setattr(transport, "AuthorizedSession", session)
    post = session.return_value.__enter__.return_value.post
    post.return_value.status_code = 200
    return post


def test_call_uses_deployment_and_passes_one_object(post):
    envelope = {"apiVersion": "0.9.2", "health": {"interval": 5}, "result": {"jobs": []}}
    post.return_value.json.return_value = {"done": True, "response": {"result": envelope}}
    assert transport.Transport().call("getDraft", {"draftId": "r1"}) == envelope
    post.assert_called_once_with(
        "https://script.googleapis.com/v1/scripts/deploy_1-x:run",
        json={"function": "getDraft", "parameters": [{"draftId": "r1", "apiVersion": __version__}]},
        timeout=(10, 390),
        allow_redirects=False,
    )


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("VALIDATION", ValidationError),
        ("NOT_FOUND", NotFoundError),
        ("BUSY", BusyError),
        ("CONFLICT", ConflictError),
        ("INTERNAL", BackendError),
        ("VERSION_MISMATCH", VersionMismatchError),
    ],
)
def test_structured_execution_errors(post, code, error):
    data = {"code": code, "message": "stop", "details": {"id": "r1"}}
    detail = {"errorMessage": "Error: hatoq:" + json.dumps(data)}
    post.return_value.json.return_value = {"error": {"details": [{}, detail]}}
    with pytest.raises(error) as exc:
        transport.Transport().call("schedule", {})
    assert exc.value.details == {"id": "r1"}
    if code == "VERSION_MISMATCH":
        assert "再デプロイ" in str(exc.value)
    else:
        assert str(exc.value) == "stop"


@pytest.mark.parametrize("message", ["secret", "hatoq:{secret", "hatoq:[]"])
def test_unstructured_gas_errors_are_internal_and_not_echoed(post, message):
    post.return_value.json.return_value = {"error": {"details": [{"errorMessage": message}]}}
    with pytest.raises(BackendError) as exc:
        transport.Transport().call("doctor", {})
    assert "secret" not in str(exc.value)


def test_response_version_and_invalid_payload(post):
    post.return_value.json.return_value = {"response": {"result": {"apiVersion": "1.0.0"}}}
    with pytest.raises(VersionMismatchError, match="再デプロイ"):
        transport.Transport().call("status", {})
    post.return_value.json.return_value = {"done": False}
    with pytest.raises(BackendError):
        transport.Transport().call("status", {})


@pytest.mark.parametrize(
    ("status", "message", "error", "match"),
    [
        (401, "", AuthenticationError, "再認証"),
        (403, "SERVICE_DISABLED", AuthenticationError, "Apps Script API"),
        (403, "gmail.googleapis.com disabled", AuthenticationError, "Gmail API"),
        (403, "disabled for this user", AuthenticationError, "usersettings"),
        (403, "caller does not have permission", AuthenticationError, "プロジェクト"),
        (403, "ACCESS_TOKEN_SCOPE_INSUFFICIENT", AuthenticationError, "スコープ"),
        (404, "", BackendError, "deployment-id"),
        (429, "", BusyError, "上限"),
        (500, "", BackendError, "500"),
    ],
)
def test_http_diagnostics(post, status, message, error, match):
    post.return_value.status_code = status
    post.return_value.json.return_value = {"error": {"message": message}}
    with pytest.raises(error, match=match):
        transport.Transport().call("doctor", {})


def test_non_json_http_error(post):
    post.return_value.status_code = 403
    post.return_value.json.side_effect = ValueError("secret")
    with pytest.raises(AuthenticationError):
        transport.Transport().call("status", {})


def test_timeout_does_not_replay_or_expose_credentials(post):
    post.side_effect = Timeout("secret")
    with pytest.raises(BackendError) as exc:
        transport.Transport().call("schedule", {})
    assert "secret" not in str(exc.value)
    post.assert_called_once()
