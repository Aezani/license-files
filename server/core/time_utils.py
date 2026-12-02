"""
🕐 MizPlex — Time Utilities
=============================
وحدة مركزيّة لكل التحويلات الزمنية.

مبدأ:
- DB = UTC دائماً
- Local = توقيت السيرفر (Asia/Aden)
- التحويل بينهما عبر هذه الوحدة
"""

import os
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple


# ═══════════════════════════════════════════════════════════
# 🌍 Timezone
# ═══════════════════════════════════════════════════════════

SERVER_TIMEZONE = os.environ.get("TZ", "Asia/Aden")
DB_FORMAT = "%Y-%m-%d %H:%M:%S"


# ═══════════════════════════════════════════════════════════
# 🕐 الآن
# ═══════════════════════════════════════════════════════════

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_local() -> datetime:
    return datetime.now().astimezone()


def utc_datetime_str() -> str:
    return now_utc().strftime(DB_FORMAT)


def local_datetime_str() -> str:
    return now_local().strftime(DB_FORMAT)


def local_today() -> str:
    return now_local().strftime("%Y-%m-%d")


# ═══════════════════════════════════════════════════════════
# 🔄 التحويلات
# ═══════════════════════════════════════════════════════════

def parse_db_timestamp(ts_str: Optional[str]) -> datetime:
    """قراءة timestamp من DB (UTC) → datetime UTC."""
    if not ts_str:
        return now_utc()

    s = str(ts_str).strip().replace("T", " ")

    if s.endswith("Z"):
        s = s[:-1]
    if s.endswith("+00:00"):
        s = s[:-6]
    if s.endswith("+0000"):
        s = s[:-5]

    if "." in s:
        s = s.split(".")[0]

    try:
        dt = datetime.strptime(s, DB_FORMAT)
        return dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return now_utc()


def to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now_local().tzinfo)
    return dt.astimezone(timezone.utc)


def db_to_local(ts_str: Optional[str]) -> datetime:
    return to_local(parse_db_timestamp(ts_str))


# ═══════════════════════════════════════════════════════════
# 📅 نطاقات التواريخ
# ═══════════════════════════════════════════════════════════

def local_date_to_utc_range(local_date_str: str) -> Tuple[str, str]:
    """تحويل تاريخ محلي (YYYY-MM-DD) → نطاق UTC."""
    try:
        local_dt = datetime.strptime(local_date_str, "%Y-%m-%d")
        local_tz = now_local().tzinfo
        local_dt = local_dt.replace(tzinfo=local_tz)

        local_start = local_dt.replace(hour=0, minute=0, second=0)
        local_end = local_start + timedelta(days=1, seconds=-1)

        utc_start = local_start.astimezone(timezone.utc)
        utc_end = local_end.astimezone(timezone.utc)

        return (
            utc_start.strftime(DB_FORMAT),
            utc_end.strftime(DB_FORMAT),
        )
    except (ValueError, TypeError):
        return (
            f"{local_date_str} 00:00:00",
            f"{local_date_str} 23:59:59",
        )


def local_days_ago_utc(days: int) -> str:
    local_dt = now_local() - timedelta(days=days)
    local_dt = local_dt.replace(hour=0, minute=0, second=0)
    utc_dt = local_dt.astimezone(timezone.utc)
    return utc_dt.strftime(DB_FORMAT)


def local_minutes_ago_utc(minutes: int) -> str:
    utc_dt = now_utc() - timedelta(minutes=minutes)
    return utc_dt.strftime(DB_FORMAT)


def local_hours_ago_utc(hours: int) -> str:
    utc_dt = now_utc() - timedelta(hours=hours)
    return utc_dt.strftime(DB_FORMAT)


# ═══════════════════════════════════════════════════════════
# 🎨 للعرض
# ═══════════════════════════════════════════════════════════

def format_for_display(ts_str: Optional[str]) -> dict:
    """تحويل timestamp DB → dict جاهز للعرض."""
    try:
        utc_dt = parse_db_timestamp(ts_str)
        local_dt = to_local(utc_dt)

        return {
            "date": local_dt.strftime("%Y-%m-%d"),
            "time": local_dt.strftime("%H:%M:%S"),
            "datetime_full": local_dt.strftime(DB_FORMAT),
            "iso_local": local_dt.isoformat(),
            "iso_utc": utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    except Exception:
        return {
            "date": "",
            "time": "",
            "datetime_full": "",
            "iso_local": "",
            "iso_utc": "",
        }


def format_time_only(ts_str: Optional[str]) -> str:
    return format_for_display(ts_str)["time"]


def format_date_only(ts_str: Optional[str]) -> str:
    return format_for_display(ts_str)["date"]


def to_iso_utc(ts_str: Optional[str]) -> str:
    return format_for_display(ts_str)["iso_utc"]


# ═══════════════════════════════════════════════════════════
# ⏱️ الفروقات
# ═══════════════════════════════════════════════════════════

def seconds_since(ts_str: Optional[str]) -> int:
    try:
        dt = parse_db_timestamp(ts_str)
        delta = now_utc() - dt
        return max(0, int(delta.total_seconds()))
    except Exception:
        return 0


def human_ago(seconds: int) -> str:
    if seconds < 5:
        return "الآن"
    if seconds < 60:
        return f"منذ {seconds} ثانية"
    if seconds < 3600:
        return f"منذ {seconds // 60} دقيقة"
    if seconds < 86400:
        return f"منذ {seconds // 3600} ساعة"
    if seconds < 2592000:
        return f"منذ {seconds // 86400} يوم"
    if seconds < 31536000:
        return f"منذ {seconds // 2592000} شهر"
    return f"منذ {seconds // 31536000} سنة"


def human_ago_ar_plural(seconds: int) -> str:
    """نص عربي بالقواعد الصحيحة."""
    if seconds < 5:
        return "الآن"

    def pluralize(n, singular, dual, plural):
        if n == 1: return f"{n} {singular}"
        if n == 2: return dual
        if 3 <= n <= 10: return f"{n} {plural}"
        return f"{n} {singular}"

    if seconds < 60:
        return pluralize(seconds, "ثانية", "ثانيتين", "ثوانٍ")
    if seconds < 3600:
        m = seconds // 60
        return pluralize(m, "دقيقة", "دقيقتين", "دقائق")
    if seconds < 86400:
        h = seconds // 3600
        return pluralize(h, "ساعة", "ساعتين", "ساعات")
    if seconds < 2592000:
        d = seconds // 86400
        return pluralize(d, "يوم", "يومين", "أيام")
    if seconds < 31536000:
        mo = seconds // 2592000
        return pluralize(mo, "شهر", "شهرين", "أشهر")
    y = seconds // 31536000
    return pluralize(y, "سنة", "سنتين", "سنوات")


# ═══════════════════════════════════════════════════════════
# 🧪 اختبار
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print(f"UTC Now:      {utc_datetime_str()}")
    print(f"Local Now:    {local_datetime_str()}")
    print(f"Local Today:  {local_today()}")
    print()
    print("Test: local_date_to_utc_range('2026-09-24')")
    start, end = local_date_to_utc_range("2026-09-24")
    print(f"  UTC start: {start}")
    print(f"  UTC end:   {end}")
    print()
    print("Test: format_for_display('2026-09-23 22:30:00')")
    result = format_for_display("2026-09-23 22:30:00")
    for k, v in result.items():
        print(f"  {k}: {v}")
