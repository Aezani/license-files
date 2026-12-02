"""
📡 MizPlex — مراقبة المجلدات
===============================
- حساب fingerprint (حجم + عدد ملفات)
- مقارنة مع DB
- عند التغيير → Quick Scan + إشعار تلقائي

✅ الإصدار 2.0:
- 🆕 أي تغيير (زيادة أو نقصان) → Quick Scan
- 🆕 حفظ fingerprint دائماً عند أي تغيير
- 🆕 توحيد change_type = "changed"
- 🆕 تسجيل old → new في اللوج
- 🆕 فصل Prune (يُشغَّل في Daily Cleanup)
"""

import os
import time
import logging
import threading
from datetime import datetime
from typing import Optional

from config import (
    VIDEO_EXTENSIONS,
    Colors,
)
from core.database import get_db_connection, log_activity
from core.settings import (
    get_setting_bool,
    get_setting_int,
)
from core.models import (
    LibraryModel,
    LibraryPathModel,
    NotificationModel,
)

logger = logging.getLogger("mizplex.monitor")


# ============================================================
# 🧮 حساب Fingerprint
# ============================================================

def get_folder_fingerprint(path: str, max_seconds: int = 120) -> dict:
    """حساب fingerprint سريع للمجلد (metadata فقط)"""
    result = {
        "valid": False,
        "size_bytes": 0,
        "file_count": 0,
        "video_count": 0,
        "error": None,
        "duration": 0.0,
    }

    if not path or not os.path.isdir(path):
        result["error"] = "المسار غير موجود"
        return result

    start = time.time()
    total_size = 0
    file_count = 0
    video_count = 0

    try:
        for root, dirs, files in os.walk(path, followlinks=False):
            if time.time() - start > max_seconds:
                result["error"] = f"تجاوز الحد الزمني ({max_seconds}s)"
                break

            for f in files:
                full_path = os.path.join(root, f)
                try:
                    st = os.stat(full_path)
                    total_size += st.st_size
                    file_count += 1
                    if f.lower().endswith(VIDEO_EXTENSIONS):
                        video_count += 1
                except (OSError, FileNotFoundError):
                    continue
    except OSError as exc:
        result["error"] = str(exc)

    result["valid"] = True
    result["size_bytes"] = total_size
    result["file_count"] = file_count
    result["video_count"] = video_count
    result["duration"] = round(time.time() - start, 2)

    return result


def format_size(bytes_val: int) -> str:
    """تنسيق الحجم"""
    if not bytes_val:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    size = float(bytes_val)
    idx = 0
    while size >= 1024 and idx < len(units) - 1:
        size /= 1024
        idx += 1
    return f"{size:.2f} {units[idx]}"


# ============================================================
# 🆕 فحص مسار واحد (v2.0)
# ============================================================

def check_path_changes(library_path: dict) -> dict:
    """
    فحص مسار واحد ومقارنته مع DB.

    ✅ v2.0:
    - إذا تغيّر (سواء زيادة أو نقصان) → حفظ fingerprint + result["changed"] = True
    - change_type = "changed" (موحّد)
    """
    path_id = library_path["id"]
    path = library_path["path"]
    old_size = library_path.get("size_bytes") or 0
    old_count = library_path.get("file_count") or 0

    result = {
        "path_id": path_id,
        "path": path,
        "changed": False,
        "old_size": old_size,
        "new_size": 0,
        "old_count": old_count,
        "new_count": 0,
        "change_type": "none",
        "duration": 0.0,
        "error": None,
    }

    fp = get_folder_fingerprint(path, max_seconds=600)  # ✅ رفعنا من 180 إلى 600
    result["duration"] = fp["duration"]
    result["error"] = fp["error"]

    if not fp["valid"]:
        result["change_type"] = "error"
        return result

    new_size = fp["size_bytes"]
    new_count = fp["file_count"]

    result["new_size"] = new_size
    result["new_count"] = new_count

    # ─── الحالة 1: أول فحص (لا يوجد fingerprint سابق) ───
    if old_size == 0 and old_count == 0:
        _save_fingerprint(path_id, new_size, new_count)
        result["change_type"] = "initial"
        logger.info(
            f"{Colors.CYAN}🆕 Fingerprint أولي لـ {path} "
            f"({new_count} ملف، {format_size(new_size)}){Colors.RESET}"
        )
        return result

    # ─── الحالة 2: تغيّر (زيادة أو نقصان) ───
    if new_size != old_size or new_count != old_count:
        result["changed"] = True
        result["change_type"] = "changed"

        # ✅ حفظ fingerprint الجديد دائماً
        _save_fingerprint(path_id, new_size, new_count)

        # 🆕 تسجيل الفرق
        size_diff = new_size - old_size
        count_diff = new_count - old_count

        logger.info(
            f"{Colors.YELLOW}🔄 تغيّر في {path}: "
            f"files: {old_count} → {new_count} ({count_diff:+d}), "
            f"size: {format_size(old_size)} → {format_size(new_size)} "
            f"({format_size(abs(size_diff))} {'+' if size_diff > 0 else '-'})"
            f"{Colors.RESET}"
        )

    # ─── الحالة 3: لا تغيير ───
    else:
        _save_fingerprint(path_id, new_size, new_count, update_time_only=True)
        result["change_type"] = "none"

    return result


def _save_fingerprint(path_id: int, size_bytes: int, file_count: int,
                       update_time_only: bool = False) -> None:
    """حفظ fingerprint في DB"""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        if update_time_only:
            cursor.execute("""
                UPDATE library_paths
                SET last_checked = CURRENT_TIMESTAMP WHERE id = ?
            """, (path_id,))
        else:
            cursor.execute("""
                UPDATE library_paths
                SET size_bytes = ?, file_count = ?,
                    last_checked = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (size_bytes, file_count, path_id))
    finally:
        cursor.close()


# ============================================================
# 🎯 فحص مكتبة
# ============================================================

def check_library_changes(library_id: int) -> dict:
    """فحص كل مسارات مكتبة"""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return {"error": "مكتبة غير موجودة"}

    paths = LibraryPathModel.get_paths(library_id)
    if not paths:
        return {
            "library_id": library_id,
            "library_name": lib["name"],
            "changed": False,
            "change_type": "none",
            "paths": [],
            "total_duration": 0.0,
        }

    start = time.time()
    path_results = []
    any_changed = False
    any_error = False

    for path in paths:
        result = check_path_changes(path)
        path_results.append(result)

        if result["change_type"] == "changed":
            any_changed = True
        elif result["change_type"] == "error":
            any_error = True

    change_type = "none"
    if any_changed:
        change_type = "changed"
    elif any_error:
        change_type = "error"

    return {
        "library_id": library_id,
        "library_name": lib["name"],
        "changed": any_changed,
        "change_type": change_type,
        "paths": path_results,
        "total_duration": round(time.time() - start, 2),
    }


# ============================================================
# 🔄 فحص كل المكتبات
# ============================================================

def check_all_libraries() -> dict:
    """فحص كل المكتبات"""
    if not get_setting_bool("monitor_enabled", True):
        return {
            "checked": 0,
            "changed": 0,
            "details": [],
            "disabled": True,
            "total_duration": 0.0,
            "timestamp": datetime.now().isoformat(),
        }

    libraries = LibraryModel.get_all()
    if not libraries:
        return {
            "checked": 0,
            "changed": 0,
            "details": [],
            "total_duration": 0.0,
            "timestamp": datetime.now().isoformat(),
        }

    start = time.time()
    details = []
    changed_count = 0

    logger.info(f"{Colors.CYAN}📡 فحص {len(libraries)} مكتبة...{Colors.RESET}")

    for lib in libraries:
        result = check_library_changes(lib["id"])
        details.append(result)

        if result.get("changed"):
            changed_count += 1
            logger.info(
                f"{Colors.GREEN}🔄 تغيير في «{lib['name']}» "
                f"({result['change_type']}){Colors.RESET}"
            )

    total_duration = round(time.time() - start, 2)

    if changed_count > 0:
        log_activity(
            "monitor_check",
            f"مكتبات متغيّرة: {changed_count}/{len(libraries)} — {total_duration}s")

    logger.info(
        f"{Colors.CYAN}📡 اكتمل الفحص — "
        f"{changed_count}/{len(libraries)} متغيّرة في {total_duration}s{Colors.RESET}"
    )

    return {
        "checked": len(libraries),
        "changed": changed_count,
        "details": details,
        "total_duration": total_duration,
        "timestamp": datetime.now().isoformat(),
    }


# ============================================================
# 🎯 معالجة التغييرات (v2.0)
# ============================================================

def handle_changes(check_result: dict) -> dict:
    """
    معالجة التغييرات + Quick Scan + إشعار تلقائي.

    ✅ v2.0:
    - أي تغيير (زيادة أو نقصان) → Quick Scan
    - Prune يُترك للـ Daily Cleanup (لا يُشغَّل هنا)
    """
    from core.tasks import submit_quick_scan, submit_update_metadata

    result = {
        "scanned": [],
        "metadata_queued": [],
        "notifications_created": [],
        "errors": [],
    }

    if not check_result.get("details"):
        return result

    auto_scan = get_setting_bool("monitor_auto_scan", True)
    auto_metadata = get_setting_bool("monitor_auto_metadata", True)
    notifications_enabled = get_setting_bool("notifications_enabled", True)

    for detail in check_result["details"]:
        if not detail.get("changed"):
            continue

        library_id = detail["library_id"]
        library_name = detail["library_name"]

        try:
            # ✅ v2.0: أي تغيير → Quick Scan
            if auto_scan:
                task = submit_quick_scan(library_id, library_name)

                if task:
                    result["scanned"].append(library_id)
                    logger.info(
                        f"{Colors.GREEN}⚡ Quick Scan: [{task.id}] "
                        f"«{library_name}»{Colors.RESET}"
                    )

                    if notifications_enabled:
                        result["notifications_created"].append(library_id)

                    # تحديث الميتا تلقائياً (إن مُفعَّل)
                    if auto_metadata:
                        md_task = submit_update_metadata(library_id, library_name)
                        if md_task:
                            result["metadata_queued"].append(library_id)
                            logger.info(
                                f"{Colors.CYAN}🔄 Auto Metadata: "
                                f"[{md_task.id}] «{library_name}»{Colors.RESET}"
                            )

        except Exception as exc:
            result["errors"].append(library_id)
            logger.error(
                f"{Colors.RED}❌ خطأ في «{library_name}»: {exc}{Colors.RESET}"
            )

    return result


# ============================================================
# 📊 حالة المراقبة
# ============================================================

_monitor_state = {
    "is_running": False,
    "last_check": None,
    "last_result": None,
    "lock": threading.Lock(),
}


def get_monitor_status() -> dict:
    with _monitor_state["lock"]:
        return {
            "is_running": _monitor_state["is_running"],
            "last_check": _monitor_state["last_check"],
            "last_result": _monitor_state["last_result"],
        }


def _set_monitor_state(**kwargs) -> None:
    with _monitor_state["lock"]:
        _monitor_state.update(kwargs)


# ============================================================
# 🔄 الدورة الكاملة
# ============================================================

def run_monitor_cycle() -> dict:
    """دورة كاملة: فحص + معالجة"""
    logger.info(f"{Colors.BOLD}🔄 بدء دورة المراقبة{Colors.RESET}")

    _set_monitor_state(is_running=True)

    try:
        check_result = check_all_libraries()
        handled_result = handle_changes(check_result)

        timestamp = datetime.now().isoformat()
        _set_monitor_state(
            last_check=timestamp,
            last_result={
                "checked": check_result["checked"],
                "changed": check_result["changed"],
                "scanned": len(handled_result["scanned"]),
                "metadata_queued": len(handled_result["metadata_queued"]),
                "notifications_created": len(handled_result["notifications_created"]),
                "duration": check_result["total_duration"],
            },
        )

        return {
            "check": check_result,
            "handled": handled_result,
            "timestamp": timestamp,
        }

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ خطأ في المراقبة: {exc}{Colors.RESET}")
        return {
            "error": str(exc),
            "timestamp": datetime.now().isoformat(),
        }

    finally:
        _set_monitor_state(is_running=False)


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار المراقبة v2.0{Colors.RESET}\n")

    print(f"{Colors.CYAN}=== اختبار fingerprint ==={Colors.RESET}")
    for path in ["/tmp", "/home"]:
        if os.path.isdir(path):
            fp = get_folder_fingerprint(path, max_seconds=5)
            print(f"\n   📂 {path}")
            print(f"      الحجم: {format_size(fp['size_bytes'])}")
            print(f"      الملفات: {fp['file_count']:,}")
            print(f"      الزمن: {fp['duration']}s")

    print(f"\n{Colors.CYAN}=== اختبار فحص المكتبات ==={Colors.RESET}")
    result = check_all_libraries()
    print(f"\n   📡 فُحصت: {result['checked']}")
    print(f"   🔄 متغيّرة: {result['changed']}")
    print(f"   ⏱️ الزمن: {result['total_duration']}s")

    for detail in result.get("details", []):
        if detail.get("changed"):
            print(f"      ⚠️ «{detail['library_name']}» — {detail['change_type']}")

    print(f"\n{Colors.GREEN}✅ المراقبة v2.0 جاهزة{Colors.RESET}")