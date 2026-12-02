"""
🚩 MizPlex — API البلاغات
============================
- إرسال بلاغ من جهاز
- قائمة البلاغات (للسيرفر)
- تفاصيل بلاغ
- تحديث الحالة / الأولوية / ملاحظات أدمن
- أرشفة / إلغاء أرشفة / حذف
- إحصائيات (أكثر وسيط فيه بلاغات)
- ✨ حذف جماعي (جديد)

✅ الإصدار 1.1:
- 🆕 POST /api/reports/bulk-delete

✅ الإصدار 1.0:
- 🆕 9 endpoints
- 🆕 @auth_required للتطبيق (Token أو Session)
- 🆕 @login_required للوحة السيرفر
- 🆕 priority تلقائي (no_play=2, incomplete=1)
"""

import logging

from flask import Blueprint, request, jsonify

from core.models import DeviceModel
from core.reports import (
    ReportModel,
    VALID_ISSUE_TYPES,
    VALID_STATUSES,
    MAX_NOTES_LENGTH,
)
from core.database import log_activity
from api.auth import (
    login_required,
    auth_required,
    _extract_device_id,
)
from config import Colors
from core.telegram import notify_report_async

logger = logging.getLogger("mizplex.api.reports")

reports_bp = Blueprint(
    "reports",
    __name__,
    url_prefix="/api/reports",
)


# ============================================================
# 📤 POST /api/reports/send — إرسال بلاغ من جهاز
# ============================================================

@reports_bp.route("/send", methods=["POST"])
@auth_required
def send_report():
    """
    استقبال بلاغ فيديو من جهاز.

    Body (JSON):
        {
            "media_id": 2511,
            "media_title": "بابا المجال",
            "media_type": "series",
            "item_id": 2667343,
            "season_number": 1,
            "episode_number": 3,
            "issue_type": "slow",
            "notes": "..."
        }
    """
    data = request.get_json(silent=True) or {}

    device_id = data.get("device_id") or _extract_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
            "code": "MISSING_DEVICE_ID",
        }), 400

    try:
        media_id = int(data.get("media_id", 0))
    except (TypeError, ValueError):
        media_id = 0

    if media_id <= 0:
        return jsonify({
            "success": False,
            "error": "media_id مطلوب",
            "code": "MISSING_MEDIA_ID",
        }), 400

    media_title = (data.get("media_title") or "").strip()
    if not media_title:
        return jsonify({
            "success": False,
            "error": "media_title مطلوب",
            "code": "MISSING_MEDIA_TITLE",
        }), 400

    media_type = (data.get("media_type") or "movie").strip().lower()
    if media_type not in ("movie", "series"):
        media_type = "movie"

    issue_type = (data.get("issue_type") or "other").strip().lower()
    if issue_type not in VALID_ISSUE_TYPES:
        issue_type = "other"

    notes = data.get("notes")
    if notes and len(notes) > MAX_NOTES_LENGTH:
        return jsonify({
            "success": False,
            "error": f"الملاحظات طويلة جداً (الحد: {MAX_NOTES_LENGTH} حرف)",
            "code": "NOTES_TOO_LONG",
            "max_length": MAX_NOTES_LENGTH,
        }), 400

    item_id = data.get("item_id")
    season_number = data.get("season_number")
    episode_number = data.get("episode_number")

    if media_type == "movie":
        item_id = None
        season_number = None
        episode_number = None

    device_name = data.get("device_name")
    device_model = data.get("device_model")
    device_os = data.get("device_os")
    app_version = data.get("app_version")

    if not device_name:
        try:
            device = DeviceModel.get_by_device_id(device_id)
            if device:
                device_name = device.get("device_name")
                device_model = device.get("device_model")
                device_os = device.get("os_version")
                app_version = app_version or device.get("app_version")
        except Exception as exc:
            logger.warning(f"⚠️ فشل جلب بيانات الجهاز: {exc}")

    report_id = ReportModel.create(
        device_id=device_id,
        media_id=media_id,
        media_title=media_title,
        media_type=media_type,
        issue_type=issue_type,
        device_name=device_name,
        device_model=device_model,
        device_os=device_os,
        app_version=app_version,
        item_id=item_id,
        season_number=season_number,
        episode_number=episode_number,
        notes=notes,
    )

    if not report_id:
        return jsonify({
            "success": False,
            "error": "فشل حفظ البلاغ",
        }), 500

    try:
        rep = ReportModel.get_by_id(report_id)
        if rep:
            notify_report_async(rep)
    except Exception as tg_exc:
        logger.warning(f"⚠️ فشل إشعار تليجرام: {tg_exc}")

    return jsonify({
        "success": True,
        "message": "تم استلام بلاغك، شكراً لك!",
        "report_id": report_id,
    }), 200


# ============================================================
# 📋 GET /api/reports/list — قائمة البلاغات (للسيرفر)
# ============================================================

@reports_bp.route("/list", methods=["GET"])
@login_required
def list_reports():
    """
    قائمة البلاغات مع فلاتر.

    Query params:
        status: new / investigating / fixed / ignored
        issue_type: slow / incomplete / audio / video / no_play / other
        media_id: رقم الوسيط
        archived: 0 | 1 (افتراضي 0)
        limit: 100
        offset: 0
    """
    try:
        limit = request.args.get("limit", type=int, default=100)
        limit = max(1, min(limit, 500))

        offset = request.args.get("offset", type=int, default=0)
        offset = max(0, offset)

        status = request.args.get("status") or None
        if status and status not in VALID_STATUSES:
            status = None

        issue_type = request.args.get("issue_type") or None
        if issue_type and issue_type not in VALID_ISSUE_TYPES:
            issue_type = None

        media_id = request.args.get("media_id", type=int) or None

        is_archived = request.args.get("archived", type=int, default=0)
        if is_archived not in (0, 1):
            is_archived = 0

        reports = ReportModel.get_all(
            limit=limit,
            offset=offset,
            status=status,
            issue_type=issue_type,
            media_id=media_id,
            is_archived=is_archived,
        )

        stats = ReportModel.count_stats()

        return jsonify({
            "success": True,
            "reports": reports,
            "count": len(reports),
            "stats": stats,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب البلاغات: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# ✨ POST /api/reports/bulk-delete — حذف جماعي
# ⚠️ يجب أن يكون قبل /<int:report_id>
# ============================================================

@reports_bp.route("/bulk-delete", methods=["POST"])
@login_required
def bulk_delete_reports():
    """
    حذف عدة بلاغات دفعة واحدة.

    Body (JSON):
        { "ids": [1, 2, 3] }

    Response:
        { "success": true, "deleted": 3, "requested": 3 }
    """
    data = request.get_json(silent=True) or {}
    ids = data.get("ids", [])

    if not isinstance(ids, list) or not ids:
        return jsonify({
            "success": False,
            "error": "قائمة المعرفات (ids) مطلوبة",
        }), 400

    if len(ids) > 500:
        return jsonify({
            "success": False,
            "error": "لا يمكن حذف أكثر من 500 عنصر في طلب واحد",
        }), 400

    try:
        clean_ids = [int(i) for i in ids]
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "معرفات غير صالحة (يجب أن تكون أرقاماً)",
        }), 400

    try:
        deleted = ReportModel.delete_many(clean_ids)

        log_activity(
            "report_bulk_delete_api",
            f"requested={len(clean_ids)}, deleted={deleted}"
        )

        return jsonify({
            "success": True,
            "message": f"تم حذف {deleted} بلاغ",
            "deleted": deleted,
            "requested": len(clean_ids),
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل الحذف الجماعي: {exc}", exc_info=True)
        return jsonify({
            "success": False,
            "error": "فشل الحذف الجماعي",
        }), 500


# ============================================================
# 🔍 GET /api/reports/<id> — تفاصيل بلاغ
# ============================================================

@reports_bp.route("/<int:report_id>", methods=["GET"])
@login_required
def get_report(report_id: int):
    """تفاصيل بلاغ واحد."""
    try:
        report = ReportModel.get_by_id(report_id)

        if not report:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "report": report,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب البلاغ: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📊 POST /api/reports/<id>/status — تحديث الحالة
# ============================================================

@reports_bp.route("/<int:report_id>/status", methods=["POST"])
@login_required
def update_status(report_id: int):
    """
    تحديث حالة البلاغ.

    Body: {"status": "new|investigating|fixed|ignored"}
    """
    data = request.get_json(silent=True) or {}
    status = (data.get("status") or "").strip().lower()

    if status not in VALID_STATUSES:
        return jsonify({
            "success": False,
            "error": f"status غير صالح (المسموح: {', '.join(VALID_STATUSES)})",
        }), 400

    try:
        ok = ReportModel.update_status(report_id, status)
        if not ok:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "message": "تم التحديث",
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# ⚡ POST /api/reports/<id>/priority — تعيين أولوية
# ============================================================

@reports_bp.route("/<int:report_id>/priority", methods=["POST"])
@login_required
def set_priority(report_id: int):
    """
    Body: {"priority": 0|1|2}
    """
    data = request.get_json(silent=True) or {}
    priority = data.get("priority", 0)

    try:
        priority = int(priority)
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "error": "priority يجب أن يكون 0 أو 1 أو 2",
        }), 400

    if priority not in (0, 1, 2):
        return jsonify({
            "success": False,
            "error": "priority يجب أن يكون 0 أو 1 أو 2",
        }), 400

    try:
        ok = ReportModel.set_priority(report_id, priority)
        if not ok:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "message": "تم التحديث",
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📝 POST /api/reports/<id>/notes — ملاحظات أدمن
# ============================================================

@reports_bp.route("/<int:report_id>/notes", methods=["POST"])
@login_required
def set_admin_notes(report_id: int):
    """
    Body: {"notes": "..."}
    """
    data = request.get_json(silent=True) or {}
    notes = (data.get("notes") or "").strip()

    try:
        ok = ReportModel.set_admin_notes(report_id, notes)
        if not ok:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "message": "تم حفظ الملاحظات",
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📦 POST /api/reports/<id>/archive — أرشفة
# ============================================================

@reports_bp.route("/<int:report_id>/archive", methods=["POST"])
@login_required
def archive_report(report_id: int):
    """أرشفة بلاغ."""
    try:
        ok = ReportModel.archive(report_id)
        if not ok:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "message": "تم الأرشفة",
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📤 POST /api/reports/<id>/unarchive — إلغاء الأرشفة
# ============================================================

@reports_bp.route("/<int:report_id>/unarchive", methods=["POST"])
@login_required
def unarchive_report(report_id: int):
    """إلغاء أرشفة بلاغ."""
    try:
        ok = ReportModel.unarchive(report_id)
        if not ok:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "message": "تم إلغاء الأرشفة",
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🗑️ DELETE /api/reports/<id> — حذف نهائي
# ============================================================

@reports_bp.route("/<int:report_id>", methods=["DELETE"])
@login_required
def delete_report(report_id: int):
    """حذف بلاغ نهائياً."""
    try:
        ok = ReportModel.delete(report_id)
        if not ok:
            return jsonify({
                "success": False,
                "error": "البلاغ غير موجود",
            }), 404

        return jsonify({
            "success": True,
            "message": "تم الحذف",
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🔢 GET /api/reports/unread_count — عدد البلاغات الجديدة
# ============================================================

@reports_bp.route("/unread_count", methods=["GET"])
@login_required
def get_new_count():
    """عدد البلاغات الجديدة (للبادج)."""
    try:
        count = ReportModel.count_new()
        return jsonify({
            "success": True,
            "new_count": count,
        }), 200
    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📊 GET /api/reports/top — أكثر الوسائط المبلَّغ عنها
# ============================================================

@reports_bp.route("/top", methods=["GET"])
@login_required
def get_top_reported():
    """أكثر الوسائط التي فيها بلاغات (رسم بياني)."""
    try:
        limit = request.args.get("limit", type=int, default=10)
        limit = max(1, min(limit, 50))

        top = ReportModel.get_top_reported(limit=limit)

        return jsonify({
            "success": True,
            "top": top,
            "count": len(top),
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500