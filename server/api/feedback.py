"""
📬 MizPlex — API صندوق البريد
================================
- إرسال رسالة من جهاز
- قائمة الرسائل (للسيرفر)
- تفاصيل رسالة
- رد على رسالة
- أرشفة / إلغاء أرشفة / حذف
- أولوية / ملاحظات أدمن
- الردود المعلقة للجهاز
- ✨ حذف جماعي (جديد)

✅ الإصدار 1.1:
- 🆕 POST /api/feedback/bulk-delete

✅ الإصدار 1.0:
- 🆕 7 endpoints للوحة السيرفر
- 🆕 3 endpoints للتطبيق (send + pending + dismiss)
- 🆕 @auth_required للتطبيق (Token أو Session)
- 🆕 @login_required للوحة السيرفر
- 🆕 إنشاء إشعار تلقائي عند الرد (في FeedbackReplyModel)
"""

import logging

from flask import Blueprint, request, jsonify

from core.models import DeviceModel
from core.feedback import (
    FeedbackModel,
    FeedbackReplyModel,
    VALID_TYPES,
    MAX_MESSAGE_LENGTH,
    MAX_REPLY_LENGTH,
)
from core.database import log_activity
from api.auth import (
    login_required,
    auth_required,
    _extract_device_id,
)
from config import Colors
from core.telegram import notify_feedback_async

logger = logging.getLogger("mizplex.api.feedback")

feedback_bp = Blueprint(
    "feedback",
    __name__,
    url_prefix="/api/feedback",
)


# ============================================================
# 📤 POST /api/feedback/send — إرسال رسالة من جهاز
# ============================================================

@feedback_bp.route("/send", methods=["POST"])
@auth_required
def send_feedback():
    """
    استقبال رسالة من جهاز.

    Body (JSON):
        {
            "device_id": "...",
            "content": "...",
            "type": "suggestion",
            "priority": 0,
            "device_name": "...",
            "device_model": "...",
            "device_os": "...",
            "app_version": "..."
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

    content = (data.get("content") or "").strip()
    if not content:
        return jsonify({
            "success": False,
            "error": "نص الرسالة مطلوب",
            "code": "MISSING_CONTENT",
        }), 400

    if len(content) > MAX_MESSAGE_LENGTH:
        return jsonify({
            "success": False,
            "error": f"الرسالة طويلة جداً (الحد: {MAX_MESSAGE_LENGTH} حرف)",
            "code": "CONTENT_TOO_LONG",
            "max_length": MAX_MESSAGE_LENGTH,
        }), 400

    feedback_type = (data.get("type") or "suggestion").strip().lower()
    if feedback_type not in VALID_TYPES:
        feedback_type = "suggestion"

    priority = data.get("priority", 0)
    try:
        priority = int(priority)
    except (TypeError, ValueError):
        priority = 0

    if feedback_type == "bug" and priority == 0:
        priority = 1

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

    ip_address = request.remote_addr

    feedback_id = FeedbackModel.create(
        device_id=device_id,
        content=content,
        feedback_type=feedback_type,
        device_name=device_name,
        device_model=device_model,
        device_os=device_os,
        app_version=app_version,
        ip_address=ip_address,
        priority=priority,
    )

    if not feedback_id:
        return jsonify({
            "success": False,
            "error": "فشل حفظ الرسالة",
        }), 500

    try:
        fb = FeedbackModel.get_by_id(feedback_id)
        if fb:
            notify_feedback_async(fb)
    except Exception as tg_exc:
        logger.warning(f"⚠️ فشل إشعار تليجرام: {tg_exc}")

    return jsonify({
        "success": True,
        "message": "تم استلام رسالتك، شكراً لك!",
        "feedback_id": feedback_id,
    }), 200


# ============================================================
# 📥 GET /api/feedback/pending — الردود المعلقة للجهاز
# ============================================================

@feedback_bp.route("/pending", methods=["GET"])
@auth_required
def get_pending_replies():
    """جلب الردود غير المُسلَّمة للجهاز (تُعلَّم كمُسلَّمة فوراً)."""
    device_id = _extract_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    try:
        replies = FeedbackReplyModel.get_pending_for_device(device_id)

        return jsonify({
            "success": True,
            "replies": replies,
            "count": len(replies),
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب الردود المعلقة: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# ✅ POST /api/feedback/<reply_id>/dismiss — إغلاق رد
# ============================================================

@feedback_bp.route("/<int:reply_id>/dismiss", methods=["POST"])
@auth_required
def dismiss_reply(reply_id: int):
    """تعليم رد كمُغلق (مسحه من التطبيق)."""
    device_id = _extract_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    try:
        reply = FeedbackReplyModel.get_by_id(reply_id)
        if not reply:
            return jsonify({
                "success": False,
                "error": "الرد غير موجود",
            }), 404

        if reply.get("device_id") != device_id:
            return jsonify({
                "success": False,
                "error": "غير مصرح",
            }), 403

        FeedbackReplyModel.mark_dismissed(reply_id, device_id)

        log_activity(
            "feedback_reply_dismissed",
            f"reply_id={reply_id}, device_id={device_id[:12]}..."
        )

        return jsonify({
            "success": True,
            "message": "تم الإغلاق",
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل إغلاق الرد: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📋 GET /api/feedback/list — قائمة الرسائل (للسيرفر)
# ============================================================

@feedback_bp.route("/list", methods=["GET"])
@login_required
def list_feedback():
    """
    قائمة الرسائل مع فلاتر.

    Query params:
        status: new / read / replied / archived
        type: suggestion / complaint / bug / question / other
        archived: 0 | 1 (افتراضي 0)
        limit: 100 (افتراضي)
        offset: 0
    """
    try:
        limit = request.args.get("limit", type=int, default=100)
        limit = max(1, min(limit, 500))

        offset = request.args.get("offset", type=int, default=0)
        offset = max(0, offset)

        status = request.args.get("status") or None
        if status and status not in ("new", "read", "replied", "archived"):
            status = None

        feedback_type = request.args.get("type") or None
        if feedback_type and feedback_type not in VALID_TYPES:
            feedback_type = None

        is_archived = request.args.get("archived", type=int, default=0)
        if is_archived not in (0, 1):
            is_archived = 0

        messages = FeedbackModel.get_all(
            limit=limit,
            offset=offset,
            status=status,
            feedback_type=feedback_type,
            is_archived=is_archived,
        )

        stats = FeedbackModel.count_stats()

        return jsonify({
            "success": True,
            "messages": messages,
            "count": len(messages),
            "stats": stats,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب الرسائل: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# ✨ POST /api/feedback/bulk-delete — حذف جماعي
# ⚠️ يجب أن يكون قبل /<int:feedback_id> لتجنب التعارض
# ============================================================

@feedback_bp.route("/bulk-delete", methods=["POST"])
@login_required
def bulk_delete_feedback():
    """
    حذف عدة رسائل دفعة واحدة.

    Body (JSON):
        { "ids": [1, 2, 3] }

    Response:
        { "success": true, "deleted": 3, "requested": 3 }
    """
    data = request.get_json(silent=True) or {}
    ids = data.get("ids", [])

    # ─── التحقق ───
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
        deleted = FeedbackModel.delete_many(clean_ids)

        log_activity(
            "feedback_bulk_delete_api",
            f"requested={len(clean_ids)}, deleted={deleted}"
        )

        return jsonify({
            "success": True,
            "message": f"تم حذف {deleted} رسالة",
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
# 🔍 GET /api/feedback/<id> — تفاصيل رسالة
# ============================================================

@feedback_bp.route("/<int:feedback_id>", methods=["GET"])
@login_required
def get_feedback(feedback_id: int):
    """تفاصيل رسالة واحدة (مع الرد إن وُجد)."""
    try:
        message = FeedbackModel.get_by_id(feedback_id)

        if not message:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
            }), 404

        if message.get("status") == "new":
            FeedbackModel.mark_read(feedback_id)
            message["status"] = "read"

        return jsonify({
            "success": True,
            "message": message,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب الرسالة: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 💬 POST /api/feedback/<id>/reply — إرسال رد
# ============================================================

@feedback_bp.route("/<int:feedback_id>/reply", methods=["POST"])
@login_required
def reply_feedback(feedback_id: int):
    """
    إرسال رد على رسالة.

    Body (JSON):
        { "content": "..." }
    """
    data = request.get_json(silent=True) or {}
    content = (data.get("content") or "").strip()

    if not content:
        return jsonify({
            "success": False,
            "error": "نص الرد مطلوب",
        }), 400

    if len(content) > MAX_REPLY_LENGTH:
        return jsonify({
            "success": False,
            "error": f"الرد طويل جداً (الحد: {MAX_REPLY_LENGTH} حرف)",
            "max_length": MAX_REPLY_LENGTH,
        }), 400

    try:
        message = FeedbackModel.get_by_id(feedback_id)
        if not message:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
            }), 404

        reply_id = FeedbackReplyModel.create(feedback_id, content)

        if not reply_id:
            return jsonify({
                "success": False,
                "error": "فشل إنشاء الرد",
            }), 500

        return jsonify({
            "success": True,
            "message": "تم إرسال الرد بنجاح",
            "reply_id": reply_id,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل إرسال الرد: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📦 POST /api/feedback/<id>/archive — أرشفة
# ============================================================

@feedback_bp.route("/<int:feedback_id>/archive", methods=["POST"])
@login_required
def archive_feedback(feedback_id: int):
    """أرشفة رسالة."""
    try:
        ok = FeedbackModel.archive(feedback_id)
        if not ok:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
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
# 📤 POST /api/feedback/<id>/unarchive — إلغاء الأرشفة
# ============================================================

@feedback_bp.route("/<int:feedback_id>/unarchive", methods=["POST"])
@login_required
def unarchive_feedback(feedback_id: int):
    """إلغاء أرشفة رسالة."""
    try:
        ok = FeedbackModel.unarchive(feedback_id)
        if not ok:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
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
# ⚡ POST /api/feedback/<id>/priority — تعيين أولوية
# ============================================================

@feedback_bp.route("/<int:feedback_id>/priority", methods=["POST"])
@login_required
def set_priority(feedback_id: int):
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
        ok = FeedbackModel.set_priority(feedback_id, priority)
        if not ok:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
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
# 📝 POST /api/feedback/<id>/notes — ملاحظات أدمن
# ============================================================

@feedback_bp.route("/<int:feedback_id>/notes", methods=["POST"])
@login_required
def set_admin_notes(feedback_id: int):
    """
    Body: {"notes": "..."}
    """
    data = request.get_json(silent=True) or {}
    notes = (data.get("notes") or "").strip()

    try:
        ok = FeedbackModel.set_admin_notes(feedback_id, notes)
        if not ok:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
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
# 🗑️ DELETE /api/feedback/<id> — حذف نهائي
# ============================================================

@feedback_bp.route("/<int:feedback_id>", methods=["DELETE"])
@login_required
def delete_feedback(feedback_id: int):
    """حذف نهائي (CASCADE يحذف الردود)."""
    try:
        ok = FeedbackModel.delete(feedback_id)
        if not ok:
            return jsonify({
                "success": False,
                "error": "الرسالة غير موجودة",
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
# 🔢 GET /api/feedback/unread_count — عدد غير المقروء
# ============================================================

@feedback_bp.route("/unread_count", methods=["GET"])
@login_required
def get_unread_count():
    """عدد الرسائل الجديدة (للبادج في اللوحة)."""
    try:
        count = FeedbackModel.count_unread()
        return jsonify({
            "success": True,
            "unread_count": count,
        }), 200
    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500