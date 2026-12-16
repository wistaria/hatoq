"""Value objects populated from the current Gmail drafts and label resources."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from .datetime_utils import as_utc

JobStatus = Literal["pending", "sending", "notify", "orphaned", "duplicate"]


@dataclass(frozen=True, slots=True)
class Label:
    label_id: str
    label_name: str

    @classmethod
    def from_dict(cls, data: dict) -> "Label":
        return cls(data["labelId"], data["labelName"])

    def to_dict(self) -> dict[str, str]:
        return {"labelId": self.label_id, "labelName": self.label_name}


@dataclass(frozen=True, slots=True)
class Job:
    draft_id: str
    label_id: str
    label_name: str
    send_at: datetime
    display_offset: str
    status: JobStatus
    reason: str | None
    subject: str | None
    to: list[str] | None
    cc: list[str] | None = None
    bcc: list[str] | None = None
    updated_at: datetime | None = None

    @property
    def label(self) -> Label:
        return Label(self.label_id, self.label_name)

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        return cls(
            data["draftId"],
            data["labelId"],
            data["labelName"],
            as_utc(data["sendAt"]),
            data["displayOffset"],
            data["status"],
            data.get("reason"),
            data.get("subject"),
            data.get("to"),
            data.get("cc"),
            data.get("bcc"),
            as_utc(data["updatedAt"]) if data.get("updatedAt") else None,
        )


@dataclass(frozen=True, slots=True)
class Draft:
    draft_id: str
    message_id: str
    thread_id: str
    subject: str
    to: list[str]
    cc: list[str]
    bcc: list[str]
    updated_at: datetime | None
    job: Job | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "Draft":
        return cls(
            data["draftId"],
            data["messageId"],
            data["threadId"],
            data["subject"],
            data["to"],
            data["cc"],
            data["bcc"],
            as_utc(data["updatedAt"]) if data.get("updatedAt") else None,
            Job.from_dict(data["job"]) if data.get("job") else None,
        )


@dataclass(frozen=True, slots=True)
class BatchItem:
    draft_id: str
    outcome: Literal["success", "skipped", "failed"]
    reason: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "BatchItem":
        return cls(data["draftId"], data["outcome"], data.get("reason"))


@dataclass(frozen=True, slots=True)
class BatchResult:
    items: list[BatchItem] = field(default_factory=list)

    @property
    def success(self) -> int:
        return sum(i.outcome == "success" for i in self.items)

    @property
    def skipped(self) -> int:
        return sum(i.outcome == "skipped" for i in self.items)

    @property
    def failed(self) -> int:
        return sum(i.outcome == "failed" for i in self.items)


@dataclass(frozen=True, slots=True)
class Health:
    last_run_at: datetime | None = None
    last_run_duration_ms: int | None = None
    interval: int = 5
    trigger_count: int | None = None
    needs_trigger_install: bool = False
    notify_count: int = 0
    invalid_labels: list[Label] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "Health":
        return cls(
            as_utc(data["lastRunAt"]) if data.get("lastRunAt") else None,
            data.get("lastRunDurationMs"),
            data.get("interval", 5),
            data.get("triggerCount"),
            data.get("needsTriggerInstall", False),
            data.get("notifyCount", 0),
            [Label.from_dict(x) for x in data.get("invalidLabels", [])],
        )
