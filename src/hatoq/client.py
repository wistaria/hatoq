"""Non-interactive Python API for a personal hatoq deployment."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Generic, TypeVar

from .datetime_utils import get_zone, validate_send_at
from .errors import BackendError, ConflictError, HatoqError, NotFoundError, ValidationError
from .models import BatchItem, BatchResult, Draft, Health, Job, Label
from .transport import Transport

DRAFT_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
BATCH_SIZE = 50
INTERVALS = (1, 5, 10, 15, 30)
T = TypeVar("T", Draft, Job)


@dataclass(frozen=True)
class BatchPlan(Generic[T]):
    """A preview. Only its targets may be submitted after confirmation."""

    targets: list[T]
    excluded: list[BatchItem]


def _check_query(query: str | None) -> None:
    if query is not None and (not isinstance(query, str) or not query.strip()):
        raise ValidationError("空の検索条件は指定できません。")


def _check_id(draft_id: str) -> None:
    if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id):
        raise ValidationError("Draft ID には 1〜64 文字の英数字とハイフンを使ってください。")


def _check_flag(name: str, value: bool) -> None:
    if not isinstance(value, bool):
        raise ValidationError(f"{name} には bool を指定してください。")


def _associated(draft_id: str, invalid: list[Label]) -> bool:
    return any(draft_id in re.split(r"[/_]", label.label_name)[1:] for label in invalid)


class Scheduler:
    def __init__(self, profile: str = "default", *, transport: Transport | None = None):
        self._transport = transport if transport is not None else Transport(profile)
        self.health = Health()

    @property
    def time_zone(self) -> str | None:
        return self._transport.time_zone

    @property
    def invalid_labels(self) -> list[Label]:
        return self.health.invalid_labels

    def _call(self, function: str, **params) -> dict:
        response = self._transport.call(function, params)
        self.health = Health.from_dict(response["health"])
        return response["result"]

    def setup(
        self,
        deployment_id: str | None = None,
        client_secret: str | None = None,
        *,
        time_zone: str | None = None,
        interval: int = 5,
        dry_run: bool = False,
    ) -> dict:
        _check_flag("dry_run", dry_run)
        if type(interval) is not int or interval not in INTERVALS:
            raise ValidationError(f"実行間隔は {INTERVALS} 分から選んでください。")
        override = time_zone if time_zone is not None else self.time_zone
        zone = get_zone(override)
        self._transport.configure(deployment_id, client_secret, override, dry_run=dry_run)
        if dry_run:
            return {"dryRun": True, "timeZone": zone.key, "interval": interval}
        return self._call("setup", timeZone=zone.key, interval=interval)

    def status(self) -> dict:
        return self._call("status")

    def doctor(self, *, fix: bool = False) -> dict:
        _check_flag("fix", fix)
        return self._call("doctor", fix=fix)

    def teardown(self, *, purge: bool = False) -> dict:
        _check_flag("purge", purge)
        result = self._call("teardown")
        if purge and not result.get("needsTriggerRemoval"):
            self._transport.purge()
            result["purged"] = True
        return result

    def get_draft(self, draft_id: str) -> Draft:
        _check_id(draft_id)
        return Draft.from_dict(self._call("getDraft", draftId=draft_id))

    def list_drafts(self, query: str | None = None) -> list[Draft]:
        _check_query(query)
        drafts: dict[str, Draft] = {}
        seen_tokens: set[str] = set()
        params = {"query": query} if query is not None else {}
        while True:
            page = self._call("listDrafts", pageSize=100, **params)
            for data in page["items"]:
                draft = Draft.from_dict(data)
                drafts[draft.draft_id] = draft
            token = page.get("nextPageToken")
            if not token:
                break
            if token in seen_tokens:
                raise BackendError("GAS が同じページを繰り返し返しました。")
            seen_tokens.add(token)
            params["pageToken"] = token
        earliest = datetime.min.replace(tzinfo=UTC)
        return sorted(drafts.values(), key=lambda draft: draft.updated_at or earliest, reverse=True)

    def list_jobs(self) -> list[Job]:
        page = self._call("listJobs")
        if "invalidLabels" in page:
            self.health = replace(
                self.health, invalid_labels=[Label.from_dict(x) for x in page["invalidLabels"]]
            )
        return [Job.from_dict(data) for data in page["jobs"]]

    def schedule(self, draft_id: str, send_at: datetime) -> Job:
        _check_id(draft_id)
        return Job.from_dict(
            self._call("schedule", draftId=draft_id, sendAt=validate_send_at(send_at))
        )

    def _expected(self, draft_id: str, snapshot: Label | None, force: bool) -> Label:
        if snapshot is not None:
            if not isinstance(snapshot, Label):
                raise ValidationError("expected_label には Label を指定してください。")
            return snapshot
        jobs = [job for job in self.list_jobs() if job.draft_id == draft_id]
        if not jobs:
            raise NotFoundError(f"予約が見つかりません。{draft_id}")
        job = jobs[0]
        if len(jobs) > 1 or job.status == "duplicate":
            raise ConflictError("予約が重複しています。Gmail でラベルを確認してください。")
        if job.status not in ("pending", "orphaned") and not force:
            raise ConflictError("送信待ちの予約ではありません。")
        return job.label

    def reschedule(
        self, draft_id: str, send_at: datetime, *, expected_label: Label | None = None
    ) -> Job:
        _check_id(draft_id)
        value = validate_send_at(send_at)
        label = self._expected(draft_id, expected_label, False)
        return Job.from_dict(
            self._call("reschedule", draftId=draft_id, sendAt=value, expectedLabel=label.to_dict())
        )

    def cancel(
        self, draft_id: str, *, force: bool = False, expected_label: Label | None = None
    ) -> Label:
        _check_id(draft_id)
        _check_flag("force", force)
        label = self._expected(draft_id, expected_label, force)
        return Label.from_dict(
            self._call("cancel", draftId=draft_id, expectedLabel=label.to_dict(), force=force)
        )

    def plan_schedule(self, query: str | None = None) -> BatchPlan[Draft]:
        drafts = self.list_drafts(query)
        plan: BatchPlan[Draft] = BatchPlan([], [])
        for draft in drafts:
            if not DRAFT_ID.fullmatch(draft.draft_id):
                reason = "invalid-draft-id"
            elif _associated(draft.draft_id, self.invalid_labels):
                reason = "invalid-label"
            elif draft.job is not None:
                reason = "duplicate" if draft.job.status == "duplicate" else "already-scheduled"
            elif not (draft.to or draft.cc or draft.bcc):
                reason = "missing-recipient"
            else:
                plan.targets.append(draft)
                continue
            plan.excluded.append(BatchItem(draft.draft_id, "skipped", reason))
        return plan

    def plan_cancel(self, query: str | None = None) -> BatchPlan[Job]:
        ids = {draft.draft_id for draft in self.list_drafts(query)} if query is not None else None
        plan: BatchPlan[Job] = BatchPlan([], [])
        for job in self.list_jobs():
            if ids is not None and job.draft_id not in ids:
                continue
            if job.status in ("pending", "orphaned"):
                plan.targets.append(job)
            else:
                plan.excluded.append(BatchItem(job.draft_id, "skipped", job.status))
        return plan

    def _batch(
        self, function: str, key: str, values: list, excluded: list[BatchItem], **params
    ) -> BatchResult:
        result = BatchResult(list(excluded))
        for start in range(0, len(values), BATCH_SIZE):
            chunk = values[start : start + BATCH_SIZE]
            try:
                data = self._call(function, **{key: chunk}, **params)
                result.items.extend(BatchItem.from_dict(item) for item in data["items"])
            except HatoqError as exc:
                # Return already completed items without retrying an uncertain write.
                exc.partial_result = result
                raise
        return result

    def schedule_all(
        self, send_at: datetime, *, query: str | None = None, draft_ids: Sequence[str] | None = None
    ) -> BatchResult:
        value = validate_send_at(send_at)
        excluded = []
        if draft_ids is None:
            plan = self.plan_schedule(query)
            ids = [draft.draft_id for draft in plan.targets]
            excluded = plan.excluded
        else:
            if not isinstance(draft_ids, Sequence) or isinstance(draft_ids, str):
                raise ValidationError("draft_ids に Draft ID の配列を指定してください。")
            for draft_id in draft_ids:
                _check_id(draft_id)
            ids = list(dict.fromkeys(draft_ids))
            if query is not None:
                matches = {draft.draft_id for draft in self.list_drafts(query)}
                ids = [draft_id for draft_id in ids if draft_id in matches]
        return self._batch("scheduleAll", "draftIds", ids, excluded, sendAt=value)

    def cancel_all(
        self, *, query: str | None = None, expected_labels: Sequence[Label] | None = None
    ) -> BatchResult:
        excluded = []
        if expected_labels is None:
            plan = self.plan_cancel(query)
            labels = [job.label for job in plan.targets]
            excluded = plan.excluded
        else:
            if (
                not isinstance(expected_labels, Sequence)
                or isinstance(expected_labels, str)
                or not all(isinstance(x, Label) for x in expected_labels)
            ):
                raise ValidationError("expected_labels に Label の配列を指定してください。")
            labels = list(dict.fromkeys(expected_labels))
            if query is not None:
                matches = {job.label for job in self.plan_cancel(query).targets}
                labels = [label for label in labels if label in matches]
        return self._batch("cancelAll", "expectedLabels", [x.to_dict() for x in labels], excluded)
