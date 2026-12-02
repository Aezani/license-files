"""
⚙️ MizPlex — API المهام في الخلفية
=====================================
مسؤول عن:
- عرض ملخص المهام النشطة
- عرض كل المهام
- عرض تفاصيل مهمة واحدة
- إلغاء مهمة
- حذف المهام المكتملة
"""

import logging

from flask import Blueprint, request, jsonify

from core.tasks import (
    get_task_manager,
    TaskStatus,
)
from api.auth import login_required
from config import Colors

logger = logging.getLogger("mizplex.api.tasks")

tasks_bp = Blueprint("tasks", __name__, url_prefix="/api/tasks")


# ============================================================
# 📊 GET /api/tasks/summary — ملخص سريع
# ============================================================

@tasks_bp.route("/summary", methods=["GET"])
def get_summary():
    """
    ملخص الحالة الحالية للمهام.
    يُستخدم من الواجهة لتحديث المؤشر كل ثانيتين.

    Returns:
        200: {
            'success',
            'has_active': bool,
            'total_active': int,
            'running': int,
            'pending': int,
            'current': {...} | None,
            'running_list': [...],
            'pending_list': [...],
        }
    """
    try:
        manager = get_task_manager()
        summary = manager.get_summary()

        return jsonify({
            "success": True,
            **summary,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ خطأ في summary: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📋 GET /api/tasks — كل المهام
# ============================================================

@tasks_bp.route("", methods=["GET"])
@login_required
def get_all_tasks():
    """
    عرض كل المهام (نشطة + مكتملة).

    Query params:
        limit: عدد النتائج (افتراضي 50)
        active_only: فقط النشطة (افتراضي false)

    Returns:
        200: {'tasks': [...], 'count': int}
    """
    limit = request.args.get("limit", type=int, default=50)
    active_only = request.args.get("active_only", "false").lower() == "true"

    try:
        manager = get_task_manager()

        if active_only:
            tasks = manager.get_active_tasks()
        else:
            tasks = manager.get_all_tasks()

        limit = max(1, min(limit, 200))
        tasks = tasks[:limit]

        return jsonify({
            "success": True,
            "tasks": [t.to_dict() for t in tasks],
            "count": len(tasks),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ خطأ في get_all: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🔍 GET /api/tasks/<id> — تفاصيل مهمة
# ============================================================

@tasks_bp.route("/<task_id>", methods=["GET"])
@login_required
def get_task(task_id: str):
    """عرض تفاصيل مهمة محددة"""
    manager = get_task_manager()
    task = manager.get_task(task_id)

    if not task:
        return jsonify({
            "success": False,
            "error": "المهمة غير موجودة",
            "code": "TASK_NOT_FOUND",
        }), 404

    return jsonify({
        "success": True,
        "task": task.to_dict(),
    }), 200


# ============================================================
# 🚫 POST /api/tasks/<id>/cancel — إلغاء مهمة
# ============================================================

@tasks_bp.route("/<task_id>/cancel", methods=["POST"])
@login_required
def cancel_task(task_id: str):
    """إلغاء مهمة (في الانتظار فقط)"""
    manager = get_task_manager()
    task = manager.get_task(task_id)

    if not task:
        return jsonify({
            "success": False,
            "error": "المهمة غير موجودة",
        }), 404

    cancelled = manager.cancel_task(task_id)

    if cancelled:
        return jsonify({
            "success": True,
            "message": "تم إلغاء المهمة",
            "task": task.to_dict(),
        }), 200
    else:
        return jsonify({
            "success": False,
            "error": "لا يمكن إلغاء هذه المهمة (جارية أو مكتملة)",
        }), 400


# ============================================================
# 🧹 DELETE /api/tasks/completed — حذف المهام المكتملة
# ============================================================

@tasks_bp.route("/completed", methods=["DELETE"])
@login_required
def clear_completed():
    """حذف كل المهام المكتملة/الفاشلة/الملغاة"""
    manager = get_task_manager()

    completed_ids = []
    for task_id, task in manager.tasks.items():
        if task.status in (
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        ):
            completed_ids.append(task_id)

    for task_id in completed_ids:
        del manager.tasks[task_id]

    return jsonify({
        "success": True,
        "message": f"تم حذف {len(completed_ids)} مهمة",
        "deleted": len(completed_ids),
    }), 200


# ============================================================
# ❤️ GET /api/tasks/health — فحص صحة
# ============================================================

@tasks_bp.route("/health", methods=["GET"])
def health():
    """فحص صحة نظام المهام"""
    manager = get_task_manager()
    summary = manager.get_summary()

    return jsonify({
        "success": True,
        "status": "healthy",
        "workers": manager.max_workers,
        "queue_size": manager.max_queue_size,
        "active": summary["total_active"],
    }), 200
