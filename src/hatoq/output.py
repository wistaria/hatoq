"""CLI formatting. Keep metadata on stdout and diagnostics on stderr."""

import json
import re
import sys
from collections import Counter
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from .datetime_utils import as_utc, format_time, utc_string
from .models import BatchItem, BatchResult, Draft, Health, Job, Label

INSTALL = "GAS エディタで installTrigger_ を実行し、hatoq doctor で確認してください。"
CONSENT = "OAuth 同意画面が外部ユーザー向けの場合は公開ステータスが「本番環境」か確認してください。"


def plain(value: str) -> str:
    # A draft subject or label may contain terminal escape sequences or newlines.
    return "".join(c if c.isprintable() else " " for c in value)


def warn(message: str) -> None:
    print(f"警告: {plain(message)}", file=sys.stderr)


def health_warnings(health: Health) -> None:
    if health.last_run_at and datetime.now(UTC) - health.last_run_at > timedelta(
        minutes=3 * health.interval
    ):
        warn("最終実行から実行間隔の3倍以上が経過しています。トリガーを確認してください。")
    if health.invalid_labels:
        warn(
            f"不正なラベルが {len(health.invalid_labels)} 件あります。hatoq doctor で確認してください。"
        )
    if health.notify_count:
        warn(
            f"通知待ちが {health.notify_count} 件あります。hatoq drafts --scheduled で確認してください。"
        )
    if health.needs_trigger_install or health.trigger_count not in (None, 1):
        warn(f"トリガーの設定が未完了です。{INSTALL}")


def _json_default(value):
    if isinstance(value, datetime):
        return utc_string(value)
    if is_dataclass(value):
        data = {
            re.sub(r"_([a-z])", lambda m: m[1].upper(), f.name): getattr(value, f.name)
            for f in fields(value)
        }
        if isinstance(value, BatchResult):
            data.update(success=value.success, skipped=value.skipped, failed=value.failed)
        return data
    raise TypeError(f"Cannot serialize {type(value)}")


def print_json(value) -> None:
    print(json.dumps(value, default=_json_default, ensure_ascii=False))


def recipients(item: Draft | Job) -> str:
    return (
        "  ".join(
            f"{field}: {', '.join(map(plain, addresses))}"
            for field, addresses in (("To", item.to), ("Cc", item.cc), ("Bcc", item.bcc))
            if addresses
        )
        or "宛先なし"
    )


def summary(item: Draft | Job) -> str:
    return f"{plain(item.draft_id)}  {recipients(item)}  件名: {plain(item.subject or '(なし)')}"


def show_labels(labels: list[Label]) -> None:
    for label in labels:
        print(f"不正なラベル  {plain(label.label_id)}  {plain(label.label_name)}")


def show_rows(rows: list[Draft] | list[Job], zone: ZoneInfo) -> None:
    for item in rows:
        job = item if isinstance(item, Job) else item.job
        state = "未予約"
        if job:
            state = f"{job.status}  {job.reason or format_time(job.send_at, zone)}"
        updated = format_time(item.updated_at, zone) if item.updated_at else "不明"
        print(f"{summary(item)}\n  {state}  更新: {updated}")
    print(f"合計 {len(rows)} 件")


def show_status(result: dict, zone: ZoneInfo) -> None:
    print(
        f"トリガー {result['triggerCount']} 個  間隔 {result['interval']} 分  "
        f"通知用タイムゾーン {result['timeZone'] or '未設定'}"
    )
    if result.get("needsTriggerInstall"):
        print(f"設定希望間隔 {result.get('desiredInterval', result['interval'])} 分")
    if "counts" not in result:
        return
    last = result.get("lastRunAt")
    print("最終実行", format_time(as_utc(last), zone) if last else "未実行")
    if result.get("lastRunDurationMs") is not None:
        print(
            f"直近 {result['lastRunDurationMs']} ms  推定日計 {result['estimatedDailyMs'] / 60000:.2f} 分"
        )
    counts = result["counts"]
    print(f"送信待ち {counts['pending']}  送信中 {counts['sending']}  通知待ち {counts['notify']}")
    print(f"孤立 {counts['orphaned']}  重複 {counts['duplicate']}  不正 {counts['invalid']}")
    show_labels([Label.from_dict(label) for label in result["invalidLabels"]])
    for name, ok in result.get("checks", {}).items():
        print(f"{name}  {'OK' if ok else '要確認'}")
    if result.get("missingParents"):
        print("親ラベル不足", ", ".join(result["missingParents"]), "（hatoq setup で作成）")
    if result.get("removedLabels"):
        print(f"不正なラベルを {len(result['removedLabels'])} 件削除しました。")


def show_excluded(excluded: list[BatchItem]) -> None:
    if excluded:
        counts = Counter(i.reason for i in excluded)
        print(
            f"除外 {len(excluded)} 件", "  ".join(f"{reason} {n}" for reason, n in counts.items())
        )


def show_batch(result: BatchResult) -> None:
    for item in result.items:
        print(plain(f"{item.draft_id}  {item.outcome}  {item.reason or ''}".rstrip()))
    print(f"成功 {result.success} 件  スキップ {result.skipped} 件  失敗 {result.failed} 件")
