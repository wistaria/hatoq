"""Time handling shared by the CLI and API. Compare instants in UTC."""

import os
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tzlocal import get_localzone

from .errors import BackendError, ValidationError

_ABSOLUTE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?: [0-9]{2}:[0-9]{2}|T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-5][0-9])?)"
)
_RELATIVE = re.compile(r"\+([0-9]+)([mhd])")


def get_zone(name: str | None = None) -> ZoneInfo:
    if name is None:
        name = os.environ.get("TZ") or None
        if name:
            name = name.removeprefix(":").removeprefix("/usr/share/zoneinfo/")
    try:
        return ZoneInfo(name) if name is not None else get_localzone()
    except (ZoneInfoNotFoundError, ValueError, OSError, TypeError) as exc:
        raise ValidationError(
            "タイムゾーンを取得できません。--tz に IANA 名を指定してください。"
        ) from exc


def as_utc(value: str) -> datetime:
    """Parse a timestamp returned by GAS, including millisecond precision."""
    try:
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() is None:
            raise ValueError
        return dt.astimezone(UTC)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BackendError("GAS の応答に不正な日時があります。") from exc


def utc_string(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _validate_offset(dt: datetime) -> None:
    offset = dt.utcoffset()
    if offset is None:
        raise ValidationError("タイムゾーン付きの datetime を指定してください。")
    if not -timedelta(hours=12) <= offset <= timedelta(hours=14) or offset % timedelta(minutes=1):
        raise ValidationError("UTC オフセットは -12:00〜+14:00 の分単位で指定してください。")


def validate_send_at(dt: datetime, *, now: datetime | None = None) -> str:
    """Return the wire representation, preserving the caller's display offset."""
    if not isinstance(dt, datetime):
        raise ValidationError("タイムゾーン付きの datetime を指定してください。")
    _validate_offset(dt)
    if dt.second or dt.microsecond:
        raise ValidationError("送信日時は分単位です。秒は 0 にしてください。")
    try:
        instant = dt.astimezone(UTC)
        if instant.astimezone(dt.tzinfo) != dt:
            raise ValidationError("存在しない時刻です。UTC オフセットを明示してください。")
    except OverflowError as exc:
        raise ValidationError("日時が範囲外です。") from exc
    if instant <= (now or datetime.now(UTC)).astimezone(UTC):
        raise ValidationError("未来の送信日時を指定してください。")
    return dt.isoformat(timespec="minutes")


def parse_datetime(text: str, zone: ZoneInfo, *, now: datetime | None = None) -> datetime:
    """Parse --at. A relative day represents 24 elapsed hours across DST."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        if match := _RELATIVE.fullmatch(text):
            amount, unit = match.groups()
            seconds = int(amount) * {"m": 60, "h": 3600, "d": 86400}[unit]
            if not seconds:
                raise ValidationError("相対指定には正の値を使ってください。")
            dt = now + timedelta(seconds=seconds)
            if dt.second or dt.microsecond:
                dt = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        elif _ABSOLUTE.fullmatch(text):
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=zone)
                if dt.utcoffset() != dt.replace(fold=1).utcoffset():
                    raise ValidationError(
                        "曖昧または存在しない時刻です。UTC オフセットを明示してください。"
                    )
            _validate_offset(dt)
        else:
            raise ValueError
        dt = dt.astimezone(zone)
    except (ValueError, OverflowError) as exc:
        raise ValidationError(
            "日時には YYYY-MM-DD HH:MM、ISO 8601 または +30m、+2h、+1d を指定してください。"
        ) from exc
    validate_send_at(dt, now=now)
    return dt


def format_time(dt: datetime, zone: ZoneInfo, *, now: datetime | None = None) -> str:
    local = dt.astimezone(zone)
    delta = dt.astimezone(UTC) - (now or datetime.now(UTC)).astimezone(UTC)
    days, rem = divmod(int(abs(delta.total_seconds())) // 60, 1440)
    hours, minutes = divmod(rem, 60)
    relative = "".join(
        f"{n}{unit}" for n, unit in [(days, "日"), (hours, "時間"), (minutes, "分")] if n
    )
    weekday = "月火水木金土日"[local.weekday()]
    offset = local.isoformat()[-6:]
    suffix = "後" if delta >= timedelta() else "前"
    return f"{local:%Y-%m-%d} ({weekday}) {local:%H:%M} {offset} — {relative or '1分未満'}{suffix} ({utc_string(dt)})"
