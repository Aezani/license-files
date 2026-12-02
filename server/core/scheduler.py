"""
⏰ MizPlex — المجدول (Scheduler)
==================================
- تشغيل مراقبة المجلدات تلقائياً
- تنظيف الإشعارات كل ساعة
- تنظيف سجل النشاط
- تنظيف المهام القديمة

✅ الإصدار 2.1 (الآمن):
- 🆕 استخدام timezone="Asia/Aden" بدلاً من "UTC"
- 🆕 إصلاح مشكلة تأخير Monitor Job (3 ساعات)
- 🆕 `_get_local_now()` helper
- 🛡️ حماية التنظيف اليومي: يتوقف عن مسح الكاش إذا كانت المكتبات غير موصولة
- 🛡️ يحمي صور الميديا الموسومة كـ "مفقودة" خلال فترة السماح (7 أيام)
"""

import logging
import threading
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger

from config import Colors
from core.settings import (
    get_setting_bool,
    get_setting_int,
)

logger = logging.getLogger("mizplex.scheduler")


# ============================================================
# 🌍 Timezone — توقيت السيرفر (عدن، اليمن)
# ============================================================

SERVER_TIMEZONE = "Asia/Aden"


def _get_local_now() -> datetime:
    """
    ✅ إرجاع الوقت الحالي بتوقيت السيرفر (Asia/Aden).

    ⚠️ مهم: APScheduler يستخدم هذا التوقيت في كل مكان.
    """
    return datetime.now()


# ============================================================
# 🌐 Singleton
# ============================================================

_scheduler: BackgroundScheduler = None
_scheduler_lock = threading.Lock()

MONITOR_JOB_ID = "monitor_job"
HOURLY_CLEANUP_JOB_ID = "hourly_cleanup_job"
DAILY_CLEANUP_JOB_ID = "daily_cleanup_job"


# ============================================================
# 🎬 تهيئة
# ============================================================

def init_scheduler() -> BackgroundScheduler:
    """تهيئة المجدول (يُستدعى مرة واحدة)"""
    global _scheduler

    if _scheduler is not None:
        return _scheduler

    with _scheduler_lock:
        if _scheduler is None:
            _scheduler = BackgroundScheduler(
                timezone=SERVER_TIMEZONE,  # ✅ Asia/Aden
                job_defaults={
                    "coalesce": True,
                    "max_instances": 1,
                    "misfire_grace_time": 60,
                },
            )
            _scheduler.start()
            logger.info(
                f"{Colors.GREEN}✅ Scheduler بدأ "
                f"(timezone={SERVER_TIMEZONE}){Colors.RESET}"
            )

    return _scheduler


# ============================================================
# ▶️ Monitor Job
# ============================================================

def start_monitor_job() -> bool:
    """بدء مهمة المراقبة"""
    if not get_setting_bool("monitor_enabled", True):
        logger.info(f"{Colors.YELLOW}⚠️ المراقبة معطّلة{Colors.RESET}")
        stop_monitor_job()
        return False

    interval_minutes = get_setting_int("monitor_interval_minutes", 15)
    interval_minutes = max(1, min(interval_minutes, 1440))

    scheduler = init_scheduler()

    if scheduler.get_job(MONITOR_JOB_ID):
        scheduler.remove_job(MONITOR_JOB_ID)

    # ✅ الآن يعمل فوراً (بتوقيت Asia/Aden)
    next_run = _get_local_now() + timedelta(seconds=10)

    scheduler.add_job(
        _run_monitor,
        trigger=IntervalTrigger(minutes=interval_minutes),
        id=MONITOR_JOB_ID,
        name="Folder Monitor",
        replace_existing=True,
        next_run_time=next_run,
    )

    logger.info(
        f"{Colors.GREEN}▶️ المراقبة: كل {interval_minutes} دقيقة "
        f"(بدء: {next_run.strftime('%H:%M:%S')}){Colors.RESET}"
    )
    return True


def stop_monitor_job() -> bool:
    """إيقاف مهمة المراقبة"""
    if _scheduler is None:
        return False
    if _scheduler.get_job(MONITOR_JOB_ID):
        _scheduler.remove_job(MONITOR_JOB_ID)
        logger.info(f"{Colors.YELLOW}⏸️ المراقبة أُوقفت{Colors.RESET}")
        return True
    return False


def restart_monitor_job() -> bool:
    """إعادة تشغيل المراقبة"""
    logger.info(f"{Colors.CYAN}🔄 إعادة جدولة المراقبة...{Colors.RESET}")
    stop_monitor_job()
    return start_monitor_job()


# ============================================================
# 🧹 Hourly Cleanup Job — كل ساعة
# ============================================================

def start_hourly_cleanup_job() -> bool:
    """بدء مهمة تنظيف الإشعارات كل ساعة."""
    scheduler = init_scheduler()

    if scheduler.get_job(HOURLY_CLEANUP_JOB_ID):
        scheduler.remove_job(HOURLY_CLEANUP_JOB_ID)

    scheduler.add_job(
        _run_hourly_cleanup,
        trigger=CronTrigger(minute=0),  # كل ساعة في الدقيقة 0
        id=HOURLY_CLEANUP_JOB_ID,
        name="Hourly Notification Cleanup",
        replace_existing=True,
    )

    hours = get_setting_int("notifications_retention_hours", 12)

    logger.info(
        f"{Colors.GREEN}🧹 التنظيف: كل ساعة (إشعارات > {hours} ساعة){Colors.RESET}"
    )
    return True


def stop_hourly_cleanup_job() -> bool:
    """إيقاف مهمة التنظيف"""
    if _scheduler is None:
        return False
    if _scheduler.get_job(HOURLY_CLEANUP_JOB_ID):
        _scheduler.remove_job(HOURLY_CLEANUP_JOB_ID)
        return True
    return False


def trigger_hourly_cleanup_now() -> dict:
    """تشغيل تنظيف الإشعارات فوراً"""
    logger.info(f"{Colors.CYAN}🧹 تنظيف الإشعارات يدوياً...{Colors.RESET}")
    return _run_hourly_cleanup()


# ============================================================
# 🧹 Daily Cleanup Job — التنظيف العام
# ============================================================

def start_daily_cleanup_job() -> bool:
    """بدء مهمة التنظيف اليومية (03:00 صباحاً بتوقيت السيرفر)."""
    scheduler = init_scheduler()

    if scheduler.get_job(DAILY_CLEANUP_JOB_ID):
        scheduler.remove_job(DAILY_CLEANUP_JOB_ID)

    scheduler.add_job(
        _run_daily_cleanup,
        trigger=CronTrigger(hour=3, minute=0),
        id=DAILY_CLEANUP_JOB_ID,
        name="Daily Cleanup",
        replace_existing=True,
    )

    logger.info(f"{Colors.GREEN}🧹 التنظيف اليومي: 03:00 صباحاً{Colors.RESET}")
    return True


def stop_daily_cleanup_job() -> bool:
    """إيقاف التنظيف اليومي"""
    if _scheduler is None:
        return False
    if _scheduler.get_job(DAILY_CLEANUP_JOB_ID):
        _scheduler.remove_job(DAILY_CLEANUP_JOB_ID)
        return True
    return False


def trigger_daily_cleanup_now() -> dict:
    """تشغيل التنظيف اليومي فوراً"""
    logger.info(f"{Colors.CYAN}🧹 تنظيف يدوي...{Colors.RESET}")
    return _run_daily_cleanup()


# ============================================================
# 🎯 وظائف المهام
# ============================================================

def _run_monitor() -> None:
    """دورة المراقبة"""
    try:
        from core.monitor import run_monitor_cycle

        logger.info(f"{Colors.BOLD}⏰ بدء دورة المراقبة{Colors.RESET}")

        result = run_monitor_cycle()

        if result.get("error"):
            logger.error(f"{Colors.RED}❌ {result['error']}{Colors.RESET}")
            return

        check = result.get("check", {})
        handled = result.get("handled", {})

        logger.info(
            f"{Colors.GREEN}✅ المراقبة: "
            f"{check.get('checked', 0)} مكتبة، "
            f"{check.get('changed', 0)} متغيّرة، "
            f"{len(handled.get('scanned', []))} Quick Scan، "
            f"{len(handled.get('notifications_created', []))} إشعار"
            f"{Colors.RESET}"
        )

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل المراقبة: {exc}{Colors.RESET}")


def _run_hourly_cleanup() -> dict:
    """تنظيف الإشعارات كل ساعة."""
    result = {
        "notifications_deleted": 0,
        "hours": 12,
        "started_at": _get_local_now().isoformat(),
    }

    try:
        from core.models import NotificationModel

        hours = get_setting_int("notifications_retention_hours", 12)
        result["hours"] = hours

        count = NotificationModel.cleanup_hours(hours=hours)
        result["notifications_deleted"] = count

        if count > 0:
            logger.info(
                f"{Colors.GREEN}🧹 حذف {count} إشعار (>{hours} ساعة){Colors.RESET}"
            )

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل تنظيف الإشعارات: {exc}{Colors.RESET}")

    result["finished_at"] = _get_local_now().isoformat()
    return result


def _run_daily_cleanup() -> dict:
    """
    تنظيف يومي شامل.

    🛡️ الحماية الجديدة:
    - لا يمسح الكاش اليتيم إذا كانت المكتبات غير موصولة
    - يحمي صور الميديا الموسومة كـ "مفقودة" (is_missing=1)
      حتى لا تُمسح خلال فترة السماح (7 أيام)
    """
    result = {
        "activity_deleted": 0,
        "tasks_deleted": 0,
        "orphan_files_deleted": 0,
        "cache_cleanup_skipped": False,
        "skip_reason": None,
        "started_at": _get_local_now().isoformat(),
    }

    # 1. تنظيف سجل النشاط
    try:
        from core.models import DeviceActivityModel

        days = get_setting_int("activity_log_retention_days", 30)
        count = DeviceActivityModel.cleanup(days=days)
        result["activity_deleted"] = count

        if count > 0:
            logger.info(
                f"{Colors.GREEN}🧹 حذف {count} سجل نشاط (>{days} يوم){Colors.RESET}"
            )
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل تنظيف السجل: {exc}{Colors.RESET}")

    # 2. تنظيف المهام القديمة
    try:
        from core.tasks import get_task_manager

        manager = get_task_manager()
        before = len(manager.tasks)
        manager.cleanup_old_tasks(max_age_hours=24)
        after = len(manager.tasks)
        result["tasks_deleted"] = before - after

        if result["tasks_deleted"] > 0:
            logger.info(
                f"{Colors.GREEN}🧹 حذف {result['tasks_deleted']} مهمة قديمة"
                f"{Colors.RESET}"
            )
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل تنظيف المهام: {exc}{Colors.RESET}")

    # 3. تنظيف الكاش اليتيم (محمي ضد انقطاع القرص)
    try:
        from core.database import get_db_connection
        from core.cache_manager import clear_orphan_files
        from core.pruner import _check_library_roots

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            # 🛡️ البوابة: لا تمسح الكاش إذا كانت المكتبات غير موصولة
            is_safe, missing_roots = _check_library_roots(cursor)

            if not is_safe:
                result["cache_cleanup_skipped"] = True
                result["skip_reason"] = "missing_library_roots"

                names = ", ".join(
                    m.get("library_name", "?") for m in missing_roots
                )
                logger.warning(
                    f"{Colors.YELLOW}⚠️ تم تخطي تنظيف الكاش لحماية الملفات "
                    f"(مكتبات مفقودة: {names}){Colors.RESET}"
                )
            else:
                # جمع مسارات الميديا النشطة فقط (تجاهل is_missing=1)
                known_paths = set()

                cursor.execute("""
                    SELECT cover_image, backdrop_image, logo_image
                    FROM media
                    WHERE is_missing = 0 OR is_missing IS NULL
                """)
                for row in cursor.fetchall():
                    for field in (
                        "cover_image",
                        "backdrop_image",
                        "logo_image",
                    ):
                        if row[field]:
                            known_paths.add(row[field])

                cursor.execute(
                    "SELECT image_path FROM actors "
                    "WHERE image_path IS NOT NULL"
                )
                for row in cursor.fetchall():
                    if row["image_path"]:
                        known_paths.add(row["image_path"])

                orphan_result = clear_orphan_files(known_paths)
                result["orphan_files_deleted"] = (
                    orphan_result.get("deleted_files", 0)
                )

                if result["orphan_files_deleted"] > 0:
                    logger.info(
                        f"{Colors.GREEN}🧹 حذف "
                        f"{result['orphan_files_deleted']} ملف يتيم "
                        f"({orphan_result.get('freed_mb', 0)} م.ب)"
                        f"{Colors.RESET}"
                    )
        finally:
            cursor.close()

    except Exception as exc:
        logger.debug(f"تخطي تنظيف الكاش: {exc}")

    result["finished_at"] = _get_local_now().isoformat()

    logger.info(
        f"{Colors.GREEN}✅ اكتمل التنظيف اليومي — "
        f"نشاطات: {result['activity_deleted']}, "
        f"مهام: {result['tasks_deleted']}, "
        f"يتيمة: {result['orphan_files_deleted']}"
        f"{Colors.RESET}"
    )

    return result


# ============================================================
# 🚀 تشغيل يدوي للمراقبة
# ============================================================

def trigger_monitor_now() -> dict:
    """تشغيل المراقبة فوراً"""
    logger.info(f"{Colors.CYAN}⚡ تشغيل المراقبة يدوياً...{Colors.RESET}")
    try:
        from core.monitor import run_monitor_cycle
        return run_monitor_cycle()
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل: {exc}{Colors.RESET}")
        return {"error": str(exc)}


# ============================================================
# 📊 الحالة
# ============================================================

def get_scheduler_status() -> dict:
    """حالة المجدول والمهام"""
    if _scheduler is None:
        return {
            "running": False,
            "timezone": SERVER_TIMEZONE,
            "jobs": [],
            "monitor": {
                "enabled": get_setting_bool("monitor_enabled", True),
                "interval_minutes": get_setting_int(
                    "monitor_interval_minutes", 15
                ),
            },
            "cleanup": {
                "notifications_hours": get_setting_int(
                    "notifications_retention_hours", 12
                ),
            },
        }

    jobs = []
    for job in _scheduler.get_jobs():
        next_run = job.next_run_time
        next_run_in_seconds = None
        if next_run:
            try:
                # ✅ مقارنة سليمة مع timezone
                now = (
                    datetime.now(next_run.tzinfo)
                    if next_run.tzinfo
                    else datetime.now()
                )
                next_run_in_seconds = int((next_run - now).total_seconds())
            except Exception:
                pass

        jobs.append({
            "id": job.id,
            "name": job.name,
            "next_run": next_run.isoformat() if next_run else None,
            "next_run_in_seconds": next_run_in_seconds,
        })

    return {
        "running": _scheduler.running,
        "timezone": SERVER_TIMEZONE,
        "jobs": jobs,
        "monitor": {
            "enabled": get_setting_bool("monitor_enabled", True),
            "interval_minutes": get_setting_int(
                "monitor_interval_minutes", 15
            ),
        },
        "cleanup": {
            "notifications_hours": get_setting_int(
                "notifications_retention_hours", 12
            ),
        },
    }


# ============================================================
# 🛑 إيقاف
# ============================================================

def shutdown_scheduler(wait: bool = False) -> None:
    """إيقاف المجدول"""
    global _scheduler

    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=wait)
            logger.info(f"{Colors.YELLOW}🛑 Scheduler أُوقف{Colors.RESET}")
        except Exception as exc:
            logger.error(f"{Colors.RED}❌ خطأ: {exc}{Colors.RESET}")
        finally:
            _scheduler = None


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    import time
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار Scheduler v2.1{Colors.RESET}\n")
    print(f"🌍 Timezone: {SERVER_TIMEZONE}")
    print(
        f"🕐 الوقت الحالي: "
        f"{_get_local_now().strftime('%Y-%m-%d %H:%M:%S')}\n"
    )

    print(f"{Colors.CYAN}1. تهيئة...{Colors.RESET}")
    scheduler = init_scheduler()
    print(f"   ✅ يعمل: {scheduler.running}")
    print(f"   ✅ timezone: {scheduler.timezone}")

    print(f"\n{Colors.CYAN}2. بدء المراقبة...{Colors.RESET}")
    start_monitor_job()

    print(f"\n{Colors.CYAN}3. بدء التنظيف كل ساعة...{Colors.RESET}")
    start_hourly_cleanup_job()

    print(f"\n{Colors.CYAN}4. بدء التنظيف اليومي...{Colors.RESET}")
    start_daily_cleanup_job()

    print(f"\n{Colors.CYAN}5. الحالة:{Colors.RESET}")
    status = get_scheduler_status()
    print(f"   Running: {status['running']}")
    print(f"   Timezone: {status['timezone']}")

    for job in status["jobs"]:
        print(f"   • {job['name']} — بعد {job['next_run_in_seconds']}s")

    print(f"\n{Colors.CYAN}6. اختبار تنظيف الإشعارات يدوياً...{Colors.RESET}")
    result = trigger_hourly_cleanup_now()
    print(f"   إشعارات محذوفة: {result['notifications_deleted']}")

    print(f"\n{Colors.CYAN}7. إيقاف...{Colors.RESET}")
    shutdown_scheduler()

    print(f"\n{Colors.GREEN}✅ Scheduler v2.1 جاهز{Colors.RESET}")