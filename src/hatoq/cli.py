"""Command line interface. All confirmations occur before any queue changes."""

import argparse
import sys
from datetime import UTC, datetime, timedelta
from typing import TypeVar
from zoneinfo import ZoneInfo

from . import __version__, config, output
from .client import DRAFT_ID, INTERVALS, Scheduler, _associated
from .datetime_utils import format_time, get_zone, parse_datetime
from .errors import ConflictError, HatoqError, NotFoundError, ValidationError
from .models import BatchResult, Draft, Job
from .output import plain, print_json, warn

T = TypeVar("T", Draft, Job)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--profile", help="設定プロファイル名（既定 default）")
    common.add_argument("--json", action="store_true", help="結果を JSON で出力")
    common.add_argument("--tz", help="IANA タイムゾーン（例 Asia/Tokyo）")
    parser = argparse.ArgumentParser(
        prog="hatoq", parents=[common], description="Gmail 下書きの送信予約", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"hatoq {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("setup", "OAuth 認証、親ラベル、トリガーの設定"),
        ("doctor", "設定とラベルの診断"),
        ("drafts", "下書きの一覧"),
        ("schedule", "送信予約"),
        ("reschedule", "予約日時の変更"),
        ("cancel", "予約の取り消し"),
        ("status", "実行状況と予約件数の確認"),
        ("teardown", "トリガーと hatoq ラベルの削除"),
    ):
        sub = commands.add_parser(
            name, parents=[common], help=help_text, description=help_text, allow_abbrev=False
        )
        if name not in ("drafts", "status"):
            sub.add_argument("--yes", action="store_true", help="確認を省略")
            sub.add_argument("--dry-run", action="store_true", help="検証のみで変更しない")
        if name == "setup":
            sub.add_argument("--deployment-id", help="API 実行可能形式のデプロイ ID")
            sub.add_argument(
                "--client-secret", metavar="FILE", help="デスクトップ OAuth クライアント JSON"
            )
            sub.add_argument(
                "--interval", choices=INTERVALS, type=int, default=5, help="実行間隔（分）"
            )
        elif name == "doctor":
            sub.add_argument("--fix", action="store_true", help="不正なラベルを削除")
        elif name == "drafts":
            sub.add_argument("--query", help="Gmail 検索条件")
            sub.add_argument("--scheduled", action="store_true", help="予約のみを表示")
        elif name == "teardown":
            sub.add_argument("--purge", action="store_true", help="ローカルの設定とトークンも削除")
        if name in ("schedule", "reschedule"):
            sub.add_argument("--at", required=True, help="送信日時（例 '2030-01-01 12:00'、+2h）")
        if name in ("schedule", "cancel"):
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument(
                "draft", nargs="?", metavar="DRAFT", help="Draft ID または一意な先頭部分"
            )
            group.add_argument("--query", help="Gmail 検索条件で一括操作")
            group.add_argument("--all", action="store_true", help="全件を対象に一括操作")
        if name == "reschedule":
            sub.add_argument("draft", metavar="DRAFT")
        if name == "cancel":
            sub.add_argument(
                "--force", action="store_true", help="送信中・通知待ちも取り消す（単一のみ）"
            )
    return parser


class _Declined(Exception):
    pass


def _ask(prompt: str) -> str:
    if not sys.stdin.isatty():
        raise ValidationError("非対話実行には --yes または --dry-run を指定してください。")
    print(prompt, file=sys.stderr, end="", flush=True)
    return input().strip()


def _confirm(args, prompt: str, *, count: int | None = None) -> None:
    if args.dry_run or args.yes:
        return
    if count is not None:
        reply = _ask(f"{prompt} 続けるには対象件数 {count} を入力してください: ")
        if reply != str(count):
            raise _Declined
    elif _ask(f"{prompt} [y/N] ").lower() not in ("y", "yes"):
        raise _Declined


def _resolve(prefix: str, items: list[T], other_ids: set[str]) -> T:
    ids = {item.draft_id for item in items} | other_ids
    candidates = sorted(x for x in ids if x.startswith(prefix))
    if prefix not in ids and len(candidates) > 1:
        raise ValidationError(f"Draft ID が一意に定まりません。候補 {', '.join(candidates)}")
    target = candidates[0] if candidates else prefix
    matches = [item for item in items if item.draft_id == target]
    if not matches:
        raise NotFoundError(f"一致する対象がありません。{prefix}")
    if len(matches) != 1:
        raise ConflictError("予約が重複しています。Gmail でラベルを確認してください。")
    return matches[0]


def _capacity(
    jobs: list[Job], interval: int, at: datetime, count: int, *, replacing: str | None = None
) -> None:
    """Include already reserved slots when estimating the worker's capacity."""
    pending = [job.send_at for job in jobs if job.status == "pending" and job.draft_id != replacing]
    capacity = 20 * (60 // interval)
    same = count + pending.count(at.astimezone(UTC))
    if same > capacity:
        warn(f"同時刻の予約が {same} 件です。60 分以内に処理できる目安 {capacity} 件を超えます。")
    day = count + sum(dt.astimezone(at.tzinfo).date() == at.date() for dt in pending)
    if day > 500:
        warn(f"同日の予約が {day} 件です。一般アカウントの送信上限の目安（500 通/日）を超えます。")


def _drafts(args, scheduler: Scheduler, zone: ZoneInfo) -> None:
    if args.scheduled:
        jobs = scheduler.list_jobs()
        invalid = scheduler.invalid_labels
        if args.query is not None:
            ids = {d.draft_id for d in scheduler.list_drafts(args.query)}
            jobs = [j for j in jobs if j.draft_id in ids]
        earliest = datetime.min.replace(tzinfo=UTC)
        jobs.sort(key=lambda job: job.updated_at or earliest, reverse=True)
        if args.json:
            print_json({"jobs": jobs, "invalidLabels": invalid})
        else:
            output.show_rows(jobs, zone)
            output.show_labels(invalid)
    else:
        drafts = scheduler.list_drafts(args.query)
        if args.json:
            print_json({"items": drafts})
        else:
            output.show_rows(drafts, zone)


def _single(args, scheduler: Scheduler, zone: ZoneInfo, at: datetime | None) -> None:
    if not DRAFT_ID.fullmatch(args.draft):
        raise ValidationError("Draft ID の形式が不正です。")
    jobs = scheduler.list_jobs()
    if args.command == "schedule":
        draft = _resolve(args.draft, scheduler.list_drafts(), {job.draft_id for job in jobs})
        if draft.job:
            if draft.job.status != "pending" or draft.job.send_at != at.astimezone(UTC):
                raise ConflictError(
                    "既に予約があります。日時の変更には reschedule を使ってください。"
                )
        elif _associated(draft.draft_id, scheduler.invalid_labels):
            raise ConflictError("関連する不正ラベルがあります。hatoq doctor で確認してください。")
        if not (draft.to or draft.cc or draft.bcc):
            warn("宛先がありません。送信時までに To、Cc、Bcc のいずれかを入力してください。")
        _capacity(jobs, scheduler.health.interval, at, 1, replacing=draft.draft_id)
        if not args.json:
            print(output.summary(draft))
            print("送信予定", format_time(at, zone))
        _confirm(args, "予約しますか？")
        preview = {"draft": draft, "sendAt": at}
        if not args.dry_run:
            result = scheduler.schedule(draft.draft_id, at)
    else:
        # An exact match on a reservation cannot be ambiguous. For shorter
        # prefixes, unscheduled drafts must participate in the lookup as well.
        other_ids = set()
        if not any(job.draft_id == args.draft for job in jobs):
            other_ids = {draft.draft_id for draft in scheduler.list_drafts()}
        job = _resolve(args.draft, jobs, other_ids)
        if job.status == "duplicate":
            raise ConflictError("予約が重複しています。Gmail でラベルを確認してください。")
        if not args.json:
            print(output.summary(job))
            print("現在の予約", job.status, format_time(job.send_at, zone))
        preview = {"job": job}
        if args.command == "reschedule":
            if job.status == "orphaned":
                raise NotFoundError("下書きがありません。")
            if job.status != "pending":
                raise ConflictError("送信待ちの予約のみ変更できます。")
            _capacity(jobs, scheduler.health.interval, at, 1, replacing=job.draft_id)
            if not args.json:
                print("変更後", format_time(at, zone))
            _confirm(args, "予約を変更しますか？")
            preview["sendAt"] = at
            if not args.dry_run:
                result = scheduler.reschedule(job.draft_id, at, expected_label=job.label)
        else:
            if args.force:
                warn("送信済みの可能性があります。Gmail の送信済みメールを確認してください。")
                _confirm(args, "ラベルを削除しますか？")
            elif job.status not in ("pending", "orphaned"):
                raise ConflictError("送信中・通知待ちの取り消しには --force が必要です。")
            elif not (args.dry_run or args.yes or sys.stdin.isatty()):
                raise ValidationError("非対話実行には --yes または --dry-run を指定してください。")
            if not args.dry_run:
                result = scheduler.cancel(job.draft_id, force=args.force, expected_label=job.label)
    if args.dry_run:
        if args.json:
            print_json({"dryRun": True, **preview})
        else:
            print("確認のみ。変更はありません。")
    elif args.json:
        print_json(result)
    elif args.command == "cancel":
        print("予約を取り消しました。下書きは削除していません。")
    else:
        print(f"予約済み  {result.draft_id}  {format_time(result.send_at, zone)}")


def _batch(args, scheduler: Scheduler, zone: ZoneInfo, at: datetime | None) -> int:
    booking = args.command == "schedule"
    plan = scheduler.plan_schedule(args.query) if booking else scheduler.plan_cancel(args.query)
    count = len(plan.targets)
    if booking and count:
        jobs = scheduler.list_jobs()
        _capacity(jobs, scheduler.health.interval, at, count)
    if not args.json:
        for item in plan.targets:
            print(output.summary(item))
        print(f"対象 {count} 件")
        output.show_excluded(plan.excluded)
        if booking:
            print("送信予定", format_time(at, zone))
    if args.dry_run:
        if args.json:
            data = {
                "dryRun": True,
                "targets": plan.targets,
                "excluded": plan.excluded,
                "count": count,
            }
            if booking:
                data["sendAt"] = at
            print_json(data)
        else:
            print("確認のみ。変更はありません。")
        return 0
    if count:
        prompt = "一括予約しますか？" if booking else "予約を一括で取り消しますか？"
        _confirm(args, prompt, count=count if args.all else None)
    try:
        if booking:
            result = scheduler.schedule_all(at, draft_ids=[d.draft_id for d in plan.targets])
        else:
            result = scheduler.cancel_all(expected_labels=[j.label for j in plan.targets])
    except HatoqError as exc:
        if exc.partial_result is not None:
            exc.partial_result.items[:0] = plan.excluded
        raise
    if args.json:
        print_json(BatchResult(plan.excluded + result.items))
    else:
        output.show_batch(result)
    return 1 if result.failed else 4 if result.skipped else 0


def _setup(args, scheduler: Scheduler) -> int:
    if not args.dry_run and not args.yes and config.load_profile(args.profile) is None:
        args.deployment_id = args.deployment_id or _ask("GAS のデプロイ ID: ")
        args.client_secret = args.client_secret or _ask(
            "デスクトップ OAuth クライアント JSON のパス: "
        )
    _confirm(args, "ブラウザで認証し、親ラベルとトリガーを設定しますか？")
    if not args.dry_run:
        print("ブラウザで認証してください。" + output.CONSENT, file=sys.stderr)
    result = scheduler.setup(
        args.deployment_id,
        args.client_secret,
        time_zone=args.tz,
        interval=args.interval,
        dry_run=args.dry_run,
    )
    if args.json:
        print_json(result)
    elif args.dry_run:
        print(f"ローカル設定の検証のみ。{result['timeZone']}  間隔 {args.interval} 分")
    else:
        output.show_status(result, get_zone(result["timeZone"]))
    return int(bool(result.get("needsTriggerInstall")))


def _diagnose(args, scheduler: Scheduler, zone: ZoneInfo) -> int:
    if args.command == "status":
        result = scheduler.status()
    else:
        result = scheduler.doctor()
        print(output.CONSENT, file=sys.stderr)
        if args.fix and result["invalidLabels"] and not args.dry_run:
            if not args.json:
                output.show_labels(scheduler.invalid_labels)
            _confirm(args, "不正なラベルを削除しますか？")
            result = scheduler.doctor(fix=True)
        if args.dry_run:
            result["dryRun"] = True
    if args.json:
        print_json(result)
    else:
        output.show_status(result, zone)
    return int(not all(result.get("checks", {}).values()))


def _teardown(args, scheduler: Scheduler) -> int:
    status = scheduler.status()
    output.health_warnings(scheduler.health)
    if not args.json:
        print(
            f"送信待ち {status['counts']['pending']} 件を含む全 hatoq ラベルとトリガーを削除します。"
        )
        if args.purge:
            print("ローカルの設定・トークンも削除します。")
    _confirm(args, "削除しますか？")
    if args.dry_run:
        if args.json:
            print_json({"dryRun": True, "purge": args.purge, "status": status})
        else:
            print("確認のみ。変更はありません。")
        return 0
    result = scheduler.teardown(purge=args.purge)
    if args.json:
        print_json(result)
    else:
        print(
            f"ラベル {result['deletedLabels']} 件、トリガー {result['deletedTriggers']} 個を削除しました。"
        )
    if result.get("needsTriggerRemoval"):
        warn("GAS エディタで removeTrigger_ を実行し、teardown を再実行してください。")
        return 1
    return 0


def _run(args, scheduler: Scheduler) -> int:
    if args.command == "setup":
        return _setup(args, scheduler)
    if args.command == "teardown":
        return _teardown(args, scheduler)
    zone = get_zone(args.tz if args.tz is not None else scheduler.time_zone)
    if args.command == "drafts":
        _drafts(args, scheduler, zone)
        return 0
    if args.command in ("status", "doctor"):
        return _diagnose(args, scheduler, zone)
    at = parse_datetime(args.at, zone) if hasattr(args, "at") else None
    if at and at.astimezone(UTC) >= datetime.now(UTC) + timedelta(days=365):
        warn("送信日時が1年以上先です。")
    if args.draft is None:
        return _batch(args, scheduler, zone, at)
    _single(args, scheduler, zone, at)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(
        argv, namespace=argparse.Namespace(json=False, profile="default", tz=None)
    )
    scheduler = None
    try:
        mutating = args.command not in ("drafts", "status") and (
            args.command != "doctor" or args.fix
        )
        if mutating and args.json and not (args.yes or args.dry_run):
            raise ValidationError("変更時の --json には --yes または --dry-run が必要です。")
        if args.command == "cancel" and args.force and args.draft is None:
            raise ValidationError("--force は単一の Draft ID のみ指定できます。")
        scheduler = Scheduler(profile=args.profile)
        return _run(args, scheduler)
    except _Declined:
        print("操作を中止しました。", file=sys.stderr)
        return 0
    except (KeyboardInterrupt, EOFError):
        print("操作を中断しました。", file=sys.stderr)
        return 1
    except HatoqError as exc:
        if exc.partial_result is not None:
            (print_json if args.json else output.show_batch)(exc.partial_result)
        print(f"エラー: {plain(str(exc))}", file=sys.stderr)
        return exc.exit_code
    finally:
        if scheduler and args.command != "teardown":
            output.health_warnings(scheduler.health)


if __name__ == "__main__":
    sys.exit(main())
