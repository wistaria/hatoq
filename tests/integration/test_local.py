"""Cross-language integration tests. Only Google services and the HTTP link are fake."""

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from email import message_from_string, policy
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from hatoq import ConflictError, Scheduler, __version__, cli
from hatoq.transport import Transport, _decode

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is required")


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    monkeypatch.setattr("hatoq.config.config_dir", lambda: tmp_path)
    with subprocess.Popen(
        ["node", str(Path(__file__).with_name("bridge.js"))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as process:

        def request(name, params):
            print(json.dumps({"name": name, "params": params}), file=process.stdin, flush=True)
            return json.loads(process.stdout.readline())

        def call(self, function, params):
            return _decode(200, request(function, {"apiVersion": __version__, **params}))

        monkeypatch.setattr(Transport, "call", call)
        monkeypatch.setattr(Transport, "configure", lambda *args, **kwargs: None)
        yield request
        process.stdin.close()


def test_cli_to_gas_and_trigger(bridge, capsys):
    def command(*args):
        assert cli.main([*args, "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    assert command("setup", "--yes", "--tz", "Asia/Tokyo")["triggerCount"] == 1
    assert all(command("doctor")["checks"].values())
    assert len(command("drafts")["items"]) == 3
    at = (datetime.now(UTC) + timedelta(hours=2)).replace(second=0, microsecond=0)
    data = command("schedule", "--all", "--at", at.isoformat(), "--tz", "Asia/Tokyo", "--yes")
    assert data["success"] == 2 and data["skipped"] == 1
    jobs = command("drafts", "--scheduled")["jobs"]
    assert all(job["displayOffset"] == "+09:00" for job in jobs)
    command("cancel", "r-sec", "--yes")
    command("reschedule", "r-f", "--at", "+1h", "--yes")
    assert command("status")["counts"]["pending"] == 1
    at = command("drafts", "--scheduled")["jobs"][0]["sendAt"]
    assert bridge("_tick", {"at": at}) == {"sent": ["After"], "notifications": []}
    assert command("status")["counts"]["pending"] == 0
    assert command("teardown", "--yes")["deletedLabels"] == 4
    assert len(command("drafts")["items"]) == 2


def test_python_api_idempotence_conflict_and_failure(bridge):
    scheduler = Scheduler()
    scheduler.setup()
    at = (datetime.now(ZoneInfo("Asia/Tokyo")) + timedelta(hours=1)).replace(
        second=0, microsecond=0
    )
    first = scheduler.schedule("r-empty", at)
    assert scheduler.schedule("r-empty", at.astimezone(UTC)) == first
    with pytest.raises(ConflictError):
        scheduler.schedule("r-empty", at + timedelta(hours=1))
    assert scheduler.schedule_all(at).success == 2
    for job in scheduler.list_jobs():
        if job.draft_id != "r-empty":
            scheduler.cancel(job.draft_id)
    outcome = bridge("_tick", {"at": at.isoformat()})
    assert not outcome["sent"] and len(outcome["notifications"]) == 1
    message = message_from_string(outcome["notifications"][0], policy=policy.default)
    assert message["To"] == "owner@example.com"
    assert "Reason: send-rejected" in message.get_content()
    assert not scheduler.list_jobs()
    assert len(scheduler.list_drafts()) == 3
