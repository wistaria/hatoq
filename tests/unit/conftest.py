"""In-memory responses. Tests never contact a deployment."""

from datetime import UTC, datetime, timedelta

import pytest

from hatoq import Scheduler

FUTURE = (datetime.now(UTC) + timedelta(days=10)).replace(second=0, microsecond=0)


def job(id="r1", state="pending", *, at=FUTURE):
    return {
        "draftId": id,
        "labelId": "Label_" + id,
        "labelName": f"hatoq/pending/{at:%Y%m%dT%H%M}+0000_{id}",
        "sendAt": at.isoformat().replace("+00:00", "Z"),
        "displayOffset": "+00:00",
        "status": state,
        "subject": "Example",
        "to": ["a@example.com"],
        "reason": "send-unknown" if state == "notify" else None,
    }


def draft(id="r1", **kwargs):
    return {
        "draftId": id,
        "threadId": "thread-" + id,
        "messageId": "message-" + id,
        "subject": "Meeting",
        "to": ["alice@example.com"],
        "cc": [],
        "bcc": [],
        "updatedAt": "2026-01-01T00:00:00.000Z",
        "job": None,
        **kwargs,
    }


class FakeTransport:
    time_zone = "Asia/Tokyo"

    def __init__(self):
        self.calls = []
        self.health = {"interval": 5, "triggerCount": 1}
        self.results = {"listJobs": {"jobs": []}, "listDrafts": {"items": [draft()]}}
        self.purged = False

    def call(self, name, params):
        self.calls.append((name, params))
        result = self.results[name]
        if callable(result):
            result = result(**params)
        return {"apiVersion": "0.1.0", "health": self.health, "result": result}

    def purge(self):
        self.purged = True


@pytest.fixture
def backend():
    return FakeTransport()


@pytest.fixture
def scheduler(backend):
    return Scheduler(transport=backend)
