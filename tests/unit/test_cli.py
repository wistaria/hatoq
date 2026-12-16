import io
import json
import sys

import pytest
from conftest import FUTURE, draft, job

from hatoq import AuthenticationError, BusyError, ConflictError, VersionMismatchError, cli

AT = FUTURE.isoformat()
STATUS = {
    "triggerCount": 1,
    "timeZone": "Etc/UTC",
    "lastRunAt": None,
    "interval": 5,
    "counts": {
        "pending": 1,
        "sending": 0,
        "notify": 0,
        "duplicate": 0,
        "orphaned": 0,
        "invalid": 0,
    },
    "invalidLabels": [],
}


@pytest.fixture
def run(monkeypatch, scheduler, capsys):
    monkeypatch.setattr(cli, "Scheduler", lambda profile: scheduler)
    monkeypatch.setattr(sys, "stdin", io.StringIO())

    def invoke(*args, stdin=None):
        if stdin is not None:
            stdin.isatty = lambda: True
            monkeypatch.setattr(sys, "stdin", stdin)
        code = cli.main(list(args))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return invoke


@pytest.mark.parametrize(
    "args",
    [
        ["cancel", "--all", "r1"],
        ["cancel", "--all", "--query", "Q"],
        ["schedule", "--all"],
        ["schedule", "--at", "+2h"],
        ["reschedule", "r1"],
        ["setup", "--interval", "2"],
        ["cancel"],
        ["cancel", "r1", "--query", "Q"],
        ["cancel", "--a", "--y"],
    ],
)
def test_parser_rejects_bad_combinations(run, args):
    with pytest.raises(SystemExit) as error:
        run(*args)
    assert error.value.code == 2


def test_non_tty_and_json_guards(run, backend):
    code, out, err = run("schedule", "r1", "--at", "+2h")
    assert code == 2 and "--yes" in err
    assert "alice@example.com" in out and "Meeting" in out
    assert run("--json", "schedule", "r1", "--at", "+2h")[0] == 2
    assert run("cancel", "r1", "--json")[0] == 2
    assert run("cancel", "--all", "--force", "--yes")[0] == 2
    assert run("teardown", "--json")[0] == 2
    assert run("doctor", "--fix", "--json")[0] == 2
    assert {name for name, _ in backend.calls} <= {"listDrafts", "listJobs"}


def test_prefix_selection_exact_first_and_conflict(run, backend):
    backend.results["listDrafts"]["items"] = [draft("r12"), draft("r1234")]
    code, _, err = run("schedule", "r", "--at", "+2h", "--dry-run")
    assert code == 2 and "r12, r1234" in err
    assert run("schedule", "missing", "--at", "+2h", "--dry-run")[0] == 4
    for partial, target in [("r12", "r12"), ("r123", "r1234")]:
        code, out, _ = run("schedule", partial, "--at", "+2h", "--dry-run", "--json")
        assert code == 0 and json.loads(out)["draft"]["draftId"] == target
    backend.results["listDrafts"]["items"] = [draft(job=job())]
    assert run("schedule", "r1", "--at", "+2h", "--dry-run")[0] == 4


def test_empty_recipient_and_display_offset(run, backend):
    backend.results.update(listDrafts={"items": [draft(to=[])]}, schedule=job())
    code, out, err = run(
        "--tz", "America/New_York", "schedule", "r1", "--at", AT, stdin=io.StringIO("y\n")
    )
    assert code == 0 and "宛先がありません" in err and "予約しますか" in err
    assert "送信予定" in out and "後" in out and "Z)" in out
    assert backend.calls[-1][1]["sendAt"][-6:] in ("-05:00", "-04:00")


def test_cancel_prefix_must_respect_unscheduled_drafts(run, backend):
    backend.results["listJobs"]["jobs"] = [job("r123")]
    backend.results["listDrafts"]["items"] = [draft("r1"), draft("r123")]
    assert run("cancel", "r1", "--yes")[0] == 4
    assert run("cancel", "r", "--yes")[0] == 2
    assert run("cancel", "r123")[0] == 2
    assert not any(name == "cancel" for name, _ in backend.calls)
    backend.results["cancel"] = job("r123")
    assert run("cancel", "r123", stdin=io.StringIO())[0] == 0


def test_warnings_are_on_stderr_even_with_json(run, backend):
    invalid = [{"labelId": "L", "labelName": "hatoq/invalid"}]
    backend.health.update(lastRunAt="2000-01-01T09:00:00Z", invalidLabels=invalid, notifyCount=2)
    backend.results["listJobs"]["jobs"] = [job("r1", "orphaned"), job("r2", "notify")]
    code, out, err = run("drafts", "--scheduled", "--json")
    assert code == 0
    assert all(word in err for word in ("最終実行", "不正なラベル", "通知待ち"))
    assert json.loads(out)["invalidLabels"] == invalid
    assert json.loads(out)["jobs"][0]["sendAt"].endswith("Z")
    assert "send-unknown" in run("drafts", "--scheduled")[1]


def test_cancel_force_only_with_confirmation(run, backend):
    label = job("r1", "sending")
    backend.results.update(listJobs={"jobs": [label]}, cancel=label)
    assert run("cancel", "r1")[0] == 4
    assert run("cancel", "r1", "--force")[0] == 2
    assert run("cancel", "r1", "--force", "--dry-run")[0] == 0
    assert all(name == "listJobs" for name, _ in backend.calls)
    code, _, err = run("cancel", "r1", "--force", "--yes")
    assert code == 0 and "送信済みの可能性" in err
    assert backend.calls[-1][1]["force"] is True


def test_reschedule_uses_original_label_after_confirmation(run, backend):
    original = job()
    backend.results.update(listJobs={"jobs": [original]}, reschedule=job())
    code, out, _ = run("reschedule", "r", "--at", "+2h", stdin=io.StringIO("y\n"))
    assert code == 0 and "現在の予約" in out and "変更後" in out
    assert backend.calls[-1][1]["expectedLabel"] == {
        "labelId": original["labelId"],
        "labelName": original["labelName"],
    }


def test_all_requires_target_count_and_does_not_expand_after_confirmation(run, backend):
    drafts = [draft("r1"), draft("r2", to=[])]
    backend.results.update(
        listDrafts={"items": drafts},
        scheduleAll={"items": [{"outcome": "success", "draftId": "r1"}]},
    )
    code, out, err = run("schedule", "--all", "--at", "+2h", stdin=io.StringIO("y\n"))
    assert code == 0 and "中止" in err and "missing-recipient" in out
    assert not any(name == "scheduleAll" for name, _ in backend.calls)

    class MailboxChanges(io.StringIO):
        def readline(self, *args):
            drafts.append(draft("r3"))
            return "1\n"

    code, out, _ = run("schedule", "--all", "--at", "+2h", stdin=MailboxChanges())
    assert code == 0 and "成功 1 件" in out
    assert backend.calls[-1][1]["draftIds"] == ["r1"]


def test_zero_targets_is_success_and_no_changes_on_dry_run(run, backend):
    backend.results["listDrafts"]["items"] = [draft(to=[])]
    code, out, _ = run("schedule", "--all", "--at", "+2h", "--yes", "--json")
    assert code == 0 and json.loads(out)["skipped"] == 1
    backend.results["listJobs"]["jobs"] = [job()]
    code, out, _ = run("cancel", "--query", "subject:Meeting", "--dry-run", "--json")
    assert code == 0 and json.loads(out)["count"] == 1
    assert all(name in ("listJobs", "listDrafts") for name, _ in backend.calls)


@pytest.mark.parametrize(("outcome", "expected"), [("failed", 1), ("skipped", 4), ("success", 0)])
def test_batch_exit_codes(run, backend, outcome, expected):
    backend.results.update(
        listJobs={"jobs": [job()]},
        cancelAll={"items": [{"draftId": "r1", "outcome": outcome}]},
    )
    code, out, _ = run("cancel", "--all", "--yes", "--json")
    assert code == expected and json.loads(out)[outcome] == 1


def test_interrupt_after_partial_batch(run, backend):
    def book(draftIds, sendAt):
        if len(draftIds) == 1:
            raise BusyError("busy")
        return {"items": [{"draftId": id, "outcome": "success"} for id in draftIds]}

    backend.results.update(
        listDrafts={"items": [draft(f"r{i}") for i in range(51)]},
        scheduleAll=book,
    )
    code, out, err = run("schedule", "--all", "--yes", "--json", "--at", "+1d")
    assert code == 5 and "busy" in err
    assert json.loads(out)["success"] == 50


def test_capacity_and_long_range_warnings(run, backend):
    backend.results["listDrafts"]["items"] = [draft(f"r{i}") for i in range(501)]
    code, out, err = run("schedule", "--all", "--dry-run", "--json", "--at", "+400d")
    assert code == 0 and json.loads(out)["count"] == 501
    assert "1年以上" in err and "60 分" in err and "500" in err


def test_setup_and_doctor_dry_run_then_purge(run, backend, monkeypatch):
    configs = []
    monkeypatch.setattr(
        backend, "configure", lambda *args, **kw: configs.append((args, kw)), raising=False
    )
    code, out, _ = run("setup", "--dry-run", "--json", "--interval", "15", "--tz", "Etc/UTC")
    assert code == 0 and json.loads(out)["interval"] == 15
    assert configs[0][1]["dry_run"] is True and not backend.calls
    backend.results.update(
        status=STATUS,
        doctor={**STATUS, "invalidLabels": [{"labelId": "X", "labelName": "hatoq/X"}]},
        teardown={"deletedTriggers": 1, "deletedLabels": 5},
    )
    assert run("doctor", "--fix", "--dry-run")[0] == 0
    assert backend.calls[-1] == ("doctor", {"fix": False})
    assert run("teardown", "--purge", "--dry-run")[0] == 0
    assert not backend.purged
    assert run("teardown", "--purge", "--yes")[0] == 0
    assert backend.purged


def test_setup_reports_editor_step_without_claiming_success(run, backend, monkeypatch):
    monkeypatch.setattr(backend, "configure", lambda *args, **kw: None, raising=False)
    backend.health.update(triggerCount=0, needsTriggerInstall=True)
    backend.results["setup"] = {
        "timeZone": "Asia/Tokyo",
        "interval": 5,
        "triggerCount": 0,
        "needsTriggerInstall": True,
    }
    code, out, err = run("setup", "--json", "--yes")
    assert code == 1
    assert json.loads(out)["needsTriggerInstall"]
    assert "installTrigger_" in err and "doctor" in err


def test_teardown_retains_config_if_trigger_removal_failed(run, backend):
    backend.results.update(
        status=STATUS,
        teardown={"deletedTriggers": 0, "deletedLabels": 4, "needsTriggerRemoval": True},
    )
    code, out, err = run("teardown", "--purge", "--yes", "--json")
    assert code == 1 and "removeTrigger_" in err
    assert json.loads(out)["needsTriggerRemoval"]
    assert not backend.purged


def test_bad_id_does_not_load_the_mailbox(run, backend):
    assert run("schedule", "bad_ID", "--at", "+2h", "--dry-run")[0] == 2
    assert backend.calls == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AuthenticationError, 3),
        (ConflictError, 4),
        (BusyError, 5),
        (VersionMismatchError, 1),
    ],
)
def test_backend_errors(run, backend, error, expected):
    def fail():
        raise error("診断")

    backend.results["status"] = fail
    code, out, err = run("status", "--json")
    assert code == expected and not out and "診断" in err
