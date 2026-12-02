"""
⚙️ MizPlex — API النظام
==========================
مسؤول عن:
- Quick Scan شامل
- تحديث ميتا شامل
- التنظيف الشامل
- الإحصائيات الشاملة
- سجل النشاطات
- صحة النظام
- إدارة الكاش
- 🆕 معلومات المراقبة
"""

import os
import logging
import platform
from datetime import datetime

from flask import Blueprint, request, jsonify

from core.database import get_db_connection, get_database_stats, log_activity
from core.scanner import scan_all_libraries_quick
from core.pruner import prune_deleted_media, get_prune_preview
from core.cache_manager import get_cache_stats, clear_cache
from core.similarity import get_similar_stats, clear_similar_cache
from core.models import (
    MediaModel,
    LibraryModel,
    LibraryPathModel,
)
from core.tasks import (
    get_task_manager,
    TaskType,
    submit_quick_scan,
    submit_update_metadata,
)
from api.auth import login_required
from config import (
    APP_NAME,
    APP_VERSION,
    DB_PATH,
    CACHE_DIR,
    PORT,
    Colors,
)

logger = logging.getLogger("mizplex.api.system")

system_bp = Blueprint("system", __name__, url_prefix="/api/system")


# ============================================================
# 🎯 دوال المهام
# ============================================================

def _task_scan_all_quick(task):
    """Quick Scan شامل"""
    task.update_progress(current_step="بدء المسح السريع...")

    result = scan_all_libraries_quick()

    task.update_progress(
        progress=100,
        current_step=f"اكتمل — {result.get('total_media', 0)} وسائط جديدة",
    )
    return result


def _task_update_all_metadata(task):
    """تحديث الميتا لكل المكتبات"""
    libraries = LibraryModel.get_all()

    if not libraries:
        task.update_progress(progress=100, current_step="لا توجد مكتبات")
        return {"libraries": 0, "updated": 0, "failed": 0}

    total_libs = len(libraries)
    total_updated = 0
    total_failed = 0

    task.update_progress(
        total_steps=total_libs,
        current_step=f"بدء تحديث {total_libs} مكتبة...",
    )

    for idx, lib in enumerate(libraries, start=1):
        if task.cancelled:
            break

        task.update_progress(
            completed_steps=idx - 1,
            total_steps=total_libs,
            current_step=f"تحديث «{lib['name']}» ({idx}/{total_libs})",
        )

        try:
            from core.scanner import update_metadata_for_library
            result = update_metadata_for_library(lib["id"], only_pending=True)

            if result:
                total_updated += result.get("updated", 0)
                total_failed += result.get("failed", 0)
        except Exception as exc:
            logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
            total_failed += 1

    task.update_progress(
        progress=100,
        current_step=f"اكتمل — نجح: {total_updated}, فشل: {total_failed}",
    )

    return {
        "libraries": total_libs,
        "updated": total_updated,
        "failed": total_failed,
    }


def _task_prune_all(task):
    """تنظيف شامل"""
    task.update_progress(current_step="فحص المهملات...")
    result = prune_deleted_media(clean_orphan_cache=True)
    task.update_progress(progress=100, current_step="اكتمل")
    return result


def _task_clear_cache(task, cache_type: str = None):
    """حذف الكاش"""
    task.update_progress(current_step="جاري الحذف...")
    result = clear_cache(cache_type)
    task.update_progress(progress=100, current_step="اكتمل")
    return result


# ============================================================
# ⚡ POST /api/system/scan
# ============================================================

@system_bp.route("/scan", methods=["POST"])
@login_required
def trigger_full_scan():
    """Quick Scan شامل"""
    manager = get_task_manager()
    task = manager.submit(
        task_type=TaskType.SCAN_ALL.value,
        title="مسح سريع شامل",
        description="مسح كل المكتبات",
        func=_task_scan_all_quick,
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    return jsonify({
        "success": True,
        "message": "بدأ المسح السريع",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 🔄 POST /api/system/update_all_metadata
# ============================================================

@system_bp.route("/update_all_metadata", methods=["POST"])
@login_required
def trigger_update_all_metadata():
    """تحديث الميتا شامل"""
    manager = get_task_manager()
    task = manager.submit(
        task_type=TaskType.UPDATE_METADATA.value,
        title="تحديث ميتا شامل",
        description="جلب البيانات لكل المكتبات",
        func=_task_update_all_metadata,
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    return jsonify({
        "success": True,
        "message": "بدأ تحديث الميتا",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 🧹 POST /api/system/prune
# ============================================================

@system_bp.route("/prune", methods=["POST"])
@login_required
def trigger_prune():
    """تنظيف شامل"""
    manager = get_task_manager()
    task = manager.submit(
        task_type=TaskType.PRUNE_ALL.value,
        title="تنظيف شامل",
        description="حذف السجلات المفقودة",
        func=_task_prune_all,
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    return jsonify({
        "success": True,
        "message": "بدأ التنظيف",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 👁️ GET /api/system/prune/preview
# ============================================================

@system_bp.route("/prune/preview", methods=["GET"])
@login_required
def preview_prune():
    """معاينة التنظيف"""
    try:
        # ✅ استقبال library_id من الطلب (إن وُجد) لفلترة النتائج
        library_id = request.args.get("library_id", type=int)
        
        preview = get_prune_preview(library_id=library_id)
        return jsonify({
            "success": True,
            "preview": preview,
        }), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


# ============================================================
# 📊 GET /api/system/stats — إحصائيات شاملة
# ============================================================

@system_bp.route("/stats", methods=["GET"])
def get_system_stats():
    """
    إحصائيات شاملة.

    Returns:
        {
            'database': {...},
            'media': {...},
            'libraries': {...},
            'metadata': {...},
            'cache': {...},
            'similar': {...},
            'tasks': {...},
            'monitor': {...},    # 🆕
        }
    """
    try:
        db_stats = get_database_stats()
        media_stats = MediaModel.count_by_type()
        libraries = LibraryModel.get_all()
        cache_stats = get_cache_stats()
        similar_stats = get_similar_stats()
        metadata_stats = MediaModel.count_by_metadata_status()

        libs_movie = sum(1 for lib in libraries if lib["type"] == "movie")
        libs_series = sum(1 for lib in libraries if lib["type"] == "series")

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM items")
        total_items = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM library_paths")
        total_paths = cursor.fetchone()["c"]

        # 🆕 إحصائيات الحجم الكلي
        cursor.execute("""
            SELECT 
                SUM(size_bytes) AS total_size,
                SUM(file_count) AS total_files
            FROM library_paths
        """)
        row = cursor.fetchone()
        total_size_bytes = row["total_size"] or 0
        total_files = row["total_files"] or 0
        cursor.close()

        manager = get_task_manager()
        task_summary = manager.get_summary()

        # 🆕 حالة المراقبة
        monitor_info = {}
        try:
            from core.settings import get_setting_bool, get_setting_int
            from core.scheduler import get_scheduler_status

            scheduler_status = get_scheduler_status()

            monitor_info = {
                "enabled": get_setting_bool("monitor_enabled", True),
                "interval_minutes": get_setting_int("monitor_interval_minutes", 15),
                "scheduler_running": scheduler_status.get("running", False),
                "next_check_seconds": None,
            }

            # وقت الفحص التالي
            for job in scheduler_status.get("jobs", []):
                if job.get("id") == "monitor_job":
                    monitor_info["next_check_seconds"] = job.get("next_run_in_seconds")
                    break
        except Exception:
            pass

        return jsonify({
            "success": True,
            "stats": {
                "database": db_stats,
                "media": {
                    "movies": media_stats["movie"],
                    "series": media_stats["series"],
                    "total": media_stats["movie"] + media_stats["series"],
                    "episodes": total_items,
                },
                "libraries": {
                    "total": len(libraries),
                    "movies": libs_movie,
                    "series": libs_series,
                    "paths": total_paths,
                },
                "metadata": metadata_stats,
                "storage": {
                    "total_bytes": total_size_bytes,
                    "total_gb": round(total_size_bytes / (1024 ** 3), 2),
                    "total_tb": round(total_size_bytes / (1024 ** 4), 2),
                    "total_files": total_files,
                },
                "cache": cache_stats,
                "similar": similar_stats,
                "tasks": {
                    "active": task_summary["total_active"],
                    "running": task_summary["running"],
                    "pending": task_summary["pending"],
                },
                "monitor": monitor_info,
            },
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب الإحصائيات",
            "details": str(exc),
        }), 500


# ============================================================
# 💚 GET /api/system/health
# ============================================================

@system_bp.route("/health", methods=["GET"])
def health_check():
    """فحص صحة النظام"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        cursor.close()
        db_ok = True
    except Exception:
        db_ok = False

    db_path_ok = DB_PATH.exists()
    cache_dir_ok = CACHE_DIR.exists()

    manager = get_task_manager()
    task_summary = manager.get_summary()

    # 🆕 حالة المراقبة
    monitor_ok = False
    try:
        from core.scheduler import get_scheduler_status
        scheduler = get_scheduler_status()
        monitor_ok = scheduler.get("running", False)
    except Exception:
        pass

    return jsonify({
        "success": True,
        "status": "healthy" if (db_ok and db_path_ok) else "unhealthy",
        "app": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "port": PORT,
        },
        "checks": {
            "database": db_ok,
            "db_file": db_path_ok,
            "cache_dir": cache_dir_ok,
            "scheduler": monitor_ok,
        },
        "tasks": {
            "active": task_summary["total_active"],
            "workers": manager.max_workers,
            "queue_size": manager.max_queue_size,
        },
        "system": {
            "platform": platform.system(),
            "python_version": platform.python_version(),
            "hostname": platform.node(),
        },
        "timestamp": datetime.now().isoformat(),
    }), 200


# ============================================================
# 📜 GET /api/system/activity
# ============================================================

@system_bp.route("/activity", methods=["GET"])
@login_required
def get_activity_log():
    """سجل النشاطات"""
    limit = request.args.get("limit", type=int, default=50)
    limit = max(1, min(limit, 500))

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, action, details, created_at
        FROM activity_log
        ORDER BY created_at DESC
        LIMIT ?
    """, (limit,))
    activities = [dict(r) for r in cursor.fetchall()]
    cursor.close()

    return jsonify({
        "success": True,
        "activities": activities,
        "count": len(activities),
    }), 200


# ============================================================
# 🧹 DELETE /api/system/activity
# ============================================================

@system_bp.route("/activity", methods=["DELETE"])
@login_required
def clear_activity_log():
    """حذف سجل النشاطات"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM activity_log")
    deleted = cursor.rowcount if cursor.rowcount > 0 else 0
    cursor.close()

    log_activity("activity_clear", f"محذوف: {deleted}")

    return jsonify({
        "success": True,
        "message": "تم الحذف",
        "deleted": deleted,
    }), 200


# ============================================================
# 🖼️ GET /api/system/cache
# ============================================================

@system_bp.route("/cache", methods=["GET"])
def get_cache():
    """إحصائيات الكاش"""
    stats = get_cache_stats()
    return jsonify({
        "success": True,
        "cache": stats,
    }), 200


# ============================================================
# 🗑️ DELETE /api/system/cache
# ============================================================

@system_bp.route("/cache", methods=["DELETE"])
@login_required
def delete_cache():
    """حذف الكاش"""
    cache_type = request.args.get("type", "").strip() or None

    if cache_type and cache_type not in ("poster", "backdrop", "logo", "actor", "thumb"):
        return jsonify({
            "success": False,
            "error": "نوع كاش غير معروف",
        }), 400

    manager = get_task_manager()
    task = manager.submit(
        task_type=TaskType.CLEAR_CACHE.value,
        title=f"حذف الكاش ({cache_type or 'الكل'})",
        description="في الخلفية",
        func=_task_clear_cache,
        args=(cache_type,),
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    log_activity("cache_clear", f"نوع: {cache_type or 'all'}")

    return jsonify({
        "success": True,
        "message": "بدأ حذف الكاش",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 🔗 DELETE /api/system/similar_cache
# ============================================================

@system_bp.route("/similar_cache", methods=["DELETE"])
@login_required
def delete_similar_cache():
    """حذف كاش المشابهات"""
    deleted = clear_similar_cache()

    log_activity("similar_cache_clear", f"محذوف: {deleted}")

    return jsonify({
        "success": True,
        "message": "تم الحذف",
        "deleted": deleted,
    }), 200


# ============================================================
# 📋 GET /api/system/info
# ============================================================

@system_bp.route("/info", methods=["GET"])
def system_info():
    """معلومات النظام"""
    return jsonify({
        "success": True,
        "info": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "port": PORT,
            "db_path": str(DB_PATH),
            "cache_dir": str(CACHE_DIR),
            "supported_extensions": [
                ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".ts"
            ],
        },
    }), 200