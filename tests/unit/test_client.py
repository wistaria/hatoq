from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import FUTURE, draft, job

from hatoq import (
    BusyError,
    ConflictError,
    Draft,
    Job,
    Label,
    NotFoundError,
    ValidationError,
)


def test_paging_metadata_and_update_order(scheduler, backend):
    def page(query, pageSize, pageToken=None):
        assert query == "to:alice@example.com"
        if pageToken:
            assert pageToken == "next"
            return {"items": [draft("r2", updatedAt="2026-03-04T00:00:00Z")]}
        return {"items": [draft(job=job()), draft("r3", updatedAt=None)], "nextPageToken": "next"}

    backend.results["listDrafts"] = page
    rows = scheduler.list_drafts(query="to:alice@example.com")
    assert [row.draft_id for row in rows] == ["r2", "r1", "r3"]
    assert isinstance(rows[1], Draft)
    assert isinstance(rows[1].job, Job)
    assert rows[1].job.send_at.tzinfo is UTC
    assert len(backend.calls) == 2


def test_offset_preserved_and_expected_label_carried(scheduler, backend):
    backend.results.update(
        getDraft=draft(),
        schedule=job(),
        listJobs={"jobs": [job()]},
        reschedule=job(),
        cancel={"labelId": "Label_r1", "labelName": job()["labelName"]},
    )
    assert scheduler.get_draft("r1").message_id == "message-r1"
    at = FUTURE.astimezone(ZoneInfo("Asia/Tokyo"))
    booked = scheduler.schedule("r1", at)
    assert booked.send_at == FUTURE
    assert backend.calls[-1][1]["sendAt"] == at.isoformat(timespec="minutes")
    scheduler.reschedule("r1", at + timedelta(hours=1))
    assert backend.calls[-1][1]["expectedLabel"] == booked.label.to_dict()
    assert scheduler.cancel("r1", expected_label=booked.label) == booked.label
    assert backend.calls[-1][1]["force"] is False
    assert [name for name, _ in backend.calls].count("listJobs") == 1


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "2030-10-10T00:00:00Z",
        datetime(2030, 1, 1),
        FUTURE.replace(second=1),
        datetime(2020, 1, 1, tzinfo=UTC),
    ],
)
def test_invalid_dates_never_reach_backend(scheduler, backend, value):
    for call in (scheduler.schedule, scheduler.reschedule):
        with pytest.raises(ValidationError):
            call("r1", value)
    with pytest.raises(ValidationError):
        scheduler.schedule_all(value)
    assert not backend.calls


def test_conflicting_or_missing_reservation(scheduler, backend):
    with pytest.raises(NotFoundError):
        scheduler.cancel("r1")
    backend.results["listJobs"]["jobs"] = [job("r1", "notify")]
    with pytest.raises(ConflictError):
        scheduler.cancel("r1")
    backend.results["listJobs"]["jobs"].append(job("r1", "duplicate"))
    with pytest.raises(ConflictError):
        scheduler.cancel("r1", force=True)
    with pytest.raises(ValidationError):
        scheduler.schedule("r_1", FUTURE)


def test_bulk_filtered_reasons_and_chunk_size(scheduler, backend):
    backend.health["invalidLabels"] = [{"labelId": "i", "labelName": "hatoq/wrong_r4"}]
    candidates = [draft(f"valid{i}") for i in range(101)] + [draft("onlybcc", to=[], bcc=["b"])]
    backend.results["listDrafts"]["items"] = [
        draft("r1", job=job()),
        draft("r2", to=[]),
        draft("r3", job=job("r3", "duplicate")),
        draft("r4"),
        draft("bad_id"),
        *candidates,
    ]
    backend.results["scheduleAll"] = lambda draftIds, sendAt: {
        "items": [{"draftId": id, "outcome": "success"} for id in draftIds]
    }
    result = scheduler.schedule_all(FUTURE)
    assert (result.success, result.skipped, result.failed) == (102, 5, 0)
    assert {item.reason for item in result.items if item.reason} == {
        "already-scheduled",
        "missing-recipient",
        "duplicate",
        "invalid-label",
        "invalid-draft-id",
    }
    assert [len(data["draftIds"]) for name, data in backend.calls if name == "scheduleAll"] == [
        50,
        50,
        2,
    ]


def test_cancel_all_restricts_to_pending_snapshot(scheduler, backend):
    backend.results["listJobs"]["jobs"] = [
        job("r1"),
        job("r2", "notify"),
        job("r3", "sending"),
        job("r4", "orphaned"),
    ]
    backend.results["cancelAll"] = {
        "items": [
            {"draftId": "r1", "outcome": "success"},
            {"draftId": "r4", "outcome": "skipped", "reason": "conflict"},
        ]
    }
    result = scheduler.cancel_all()
    assert result.success == 1 and result.skipped == 3
    assert backend.calls[-1][1]["expectedLabels"] == [
        Label.from_dict(job(i)).to_dict() for i in ["r1", "r4"]
    ]
    backend.calls.clear()
    scheduler.cancel_all(expected_labels=[])
    scheduler.schedule_all(FUTURE, draft_ids=[])
    assert not backend.calls


def test_partial_result_on_busy(scheduler, backend):
    ids = [f"r{i}" for i in range(100)]

    def book(draftIds, sendAt):
        if draftIds[0] == "r50":
            raise BusyError("busy")
        return {"items": [{"draftId": id, "outcome": "success"} for id in draftIds]}

    backend.results["scheduleAll"] = book
    with pytest.raises(BusyError) as err:
        scheduler.schedule_all(FUTURE, draft_ids=ids)
    assert err.value.partial_result.success == 50
    assert [name for name, _ in backend.calls] == ["scheduleAll", "scheduleAll"]


def test_cannot_broaden_empty_query(scheduler):
    with pytest.raises(ValidationError):
        scheduler.schedule_all(FUTURE, query="   ")
    with pytest.raises(ValidationError):
        scheduler.cancel_all(query="")


def test_invalid_flags_and_snapshots_never_send_requests(scheduler, backend):
    with pytest.raises(ValidationError):
        scheduler.cancel("r1", expected_label={})
    with pytest.raises(ValidationError):
        scheduler.reschedule("r1", FUTURE, expected_label=False)
    with pytest.raises(ValidationError):
        scheduler.teardown(purge="false")
    with pytest.raises(ValidationError):
        scheduler.doctor(fix="false")
    with pytest.raises(ValidationError):
        scheduler.cancel_all(expected_labels=1)
    assert not backend.calls
