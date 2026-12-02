"""
🔔 MizPlex — API الإشعارات
=============================
- قائمة الإشعارات (لكل جهاز)
- عدد غير المقروء (لكل جهاز)
- تعليم كمقروء (لكل جهاز)
- حذف (لكل جهاز)

✅ الإصدار 3.1 (🆕):
- 🆕 clear_all(): منطق مزدوج — device_id → إخفاء / بدون → حذف نهائي
- 🆕 delete_notification(): نفس المنطق المزدوج
- 🆕 POST /delete-all: endpoint صريح للـ Dashboard
- 🆕 إزالة التحذير المتكرر في get_notifications()
- 🆕 log_activity في كل عملية
- 🆕 cleanup يستدعي cleanup_hours المُحسَّنة (تحذف من الجدولين)

✅ الإصدار 3.0:
- 🆕 دعم device_id (الإشعارات خاصة بكل جهاز)
- 🆕 DeviceNotificationModel لحالة كل جهاز
- 🆕 الحذف من التطبيق لا يؤثر على الأجهزة الأخرى
- 🆕 @auth_required بدل @login_required (يدعم API Token + Cookie)

✅ الإصدار 2.0:
- 🆕 created_at_iso (ISO 8601 UTC)
"""

import logging
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify

from core.models import NotificationModel, DeviceNotificationModel
from core.database import log_activity
from api.auth import (
    login_required,
    auth_required,
    _extract_device_id,
)
from config import Colors

logger = logging.getLogger("mizplex.api.notifications")

notifications_bp = Blueprint(
    "notifications",
    __name__,
    url_prefix="/api/notifications",
)


# ============================================================
# 🆕 Helper: تحويل created_at إلى ISO 8601 UTC
# ============================================================

# ✅ v2.0: استخدام core.time_utils الموحّد
from core.time_utils import to_iso_utc as _to_iso_utc


def _enrich_notification(notification: dict) -> dict:
    """إضافة created_at_iso لكل إشعار."""
    if not notification:
        return notification

    enriched = dict(notification)

    if "created_at" in enriched and enriched["created_at"]:
        enriched["created_at_iso"] = _to_iso_utc(str(enriched["created_at"]))
    else:
        enriched["created_at_iso"] = ""

    return enriched


# ============================================================
# 📋 GET /api/notifications — قائمة الإشعارات (لكل جهاز)
# ============================================================

@notifications_bp.route("", methods=["GET"])
@auth_required
def get_notifications():
    """
    قائمة الإشعارات لجهاز معيّن.

    🆕 يستبعد الإشعارات المحذوفة **لهذا الجهاز فقط**.
    🆕 is_read مخصص لكل جهاز.

    Headers:
        X-Device-ID: معرّف الجهاز (مطلوب)

    Query params:
        limit: 50 (افتراضي)
        unread_only: true | false
    """
    limit = request.args.get("limit", type=int, default=50)
    limit = max(1, min(limit, 200))

    unread_only = request.args.get("unread_only", "false").lower() == "true"

    device_id = _extract_device_id()

    try:
        if device_id:
            # 🆕 استخدام DeviceNotificationModel
            notifications = DeviceNotificationModel.get_notifications_for_device(
                device_id=device_id,
                limit=limit,
                unread_only=unread_only,
            )
            unread_count = DeviceNotificationModel.count_unread_for_device(device_id)
        else:
            # fallback: القائمة العامة (لو لم يُرسل device_id)
            # 🆕 v3.1: نخفض مستوى اللوج إلى debug لتجنب الإغراق
            logger.debug(
                "لا يوجد device_id — استخدام القائمة العامة"
            )
            notifications = NotificationModel.get_all(
                limit=limit, unread_only=unread_only
            )
            unread_count = NotificationModel.count_unread()

        enriched = [_enrich_notification(n) for n in notifications]

        return jsonify({
            "success": True,
            "notifications": enriched,
            "count": len(enriched),
            "unread_count": unread_count,
            "device_id": device_id or "",
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب الإشعارات",
        }), 500


# ============================================================
# 🔢 GET /api/notifications/unread_count (لكل جهاز)
# ============================================================

@notifications_bp.route("/unread_count", methods=["GET"])
@auth_required
def get_unread_count():
    """عدد الإشعارات غير المقروءة لجهاز معيّن."""
    device_id = _extract_device_id()

    try:
        if device_id:
            count = DeviceNotificationModel.count_unread_for_device(device_id)
        else:
            count = NotificationModel.count_unread()

        return jsonify({
            "success": True,
            "unread_count": count,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🔍 GET /api/notifications/<id>
# ============================================================

@notifications_bp.route("/<int:notification_id>", methods=["GET"])
@auth_required
def get_notification(notification_id: int):
    """جلب إشعار واحد."""
    notification = NotificationModel.get_by_id(notification_id)

    if not notification:
        return jsonify({
            "success": False,
            "error": "الإشعار غير موجود",
        }), 404

    return jsonify({
        "success": True,
        "notification": _enrich_notification(notification),
    }), 200


# ============================================================
# ✅ POST /api/notifications/<id>/read (لكل جهاز)
# ============================================================

@notifications_bp.route("/<int:notification_id>/read", methods=["POST"])
@auth_required
def mark_read(notification_id: int):
    """تعليم إشعار كمقروء لجهاز معيّن."""
    notification = NotificationModel.get_by_id(notification_id)

    if not notification:
        return jsonify({
            "success": False,
            "error": "الإشعار غير موجود",
        }), 404

    device_id = _extract_device_id()

    try:
        if device_id:
            # 🆕 تعليم لكل جهاز
            DeviceNotificationModel.mark_read(device_id, notification_id)
            unread_count = DeviceNotificationModel.count_unread_for_device(device_id)
        else:
            # fallback
            NotificationModel.mark_read(notification_id)
            unread_count = NotificationModel.count_unread()

        return jsonify({
            "success": True,
            "message": "تم التعليم كمقروء",
            "unread_count": unread_count,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# ✅ POST /api/notifications/read-all (لكل جهاز)
# ============================================================

@notifications_bp.route("/read-all", methods=["POST"])
@auth_required
def mark_all_read():
    """تعليم كل الإشعارات كمقروءة لجهاز معيّن."""
    device_id = _extract_device_id()

    try:
        if device_id:
            # 🆕 تعليم لكل جهاز
            count = DeviceNotificationModel.mark_all_read(device_id)
            unread_count = DeviceNotificationModel.count_unread_for_device(device_id)
        else:
            # fallback
            count = NotificationModel.mark_all_read()
            unread_count = 0

        return jsonify({
            "success": True,
            "message": f"تم تعليم {count} إشعار كمقروء",
            "marked_count": count,
            "unread_count": unread_count,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🗑️ DELETE /api/notifications/<id> (منطق مزدوج)
# ============================================================

@notifications_bp.route("/<int:notification_id>", methods=["DELETE"])
@auth_required
def delete_notification(notification_id: int):
    """
    🆕 v3.1: حذف إشعار — منطق مزدوج.

    - إذا device_id موجود (تطبيق):
        → إخفاء لهذا الجهاز فقط (لا يحذف من DB)

    - إذا لا device_id (Dashboard):
        → حذف نهائي من DB (لكل الأجهزة)

    Returns:
        200 + { success, message, count }
    """
    notification = NotificationModel.get_by_id(notification_id)

    if not notification:
        return jsonify({
            "success": False,
            "error": "الإشعار غير موجود",
        }), 404

    device_id = _extract_device_id()

    try:
        if device_id:
            # 🆕 للجهاز: إخفاء فقط
            DeviceNotificationModel.delete(device_id, notification_id)
            unread_count = DeviceNotificationModel.count_unread_for_device(device_id)

            log_activity(
                "notification_hide_device",
                f"device_id={device_id[:12]}..., notif_id={notification_id}"
            )

            return jsonify({
                "success": True,
                "message": "تم الحذف (من هذا الجهاز فقط)",
                "mode": "device",
                "unread_count": unread_count,
            }), 200

        else:
            # 🆕 للـ Dashboard: حذف نهائي
            NotificationModel.delete(notification_id)

            log_activity(
                "notification_delete_global",
                f"notif_id={notification_id} (Dashboard)"
            )

            return jsonify({
                "success": True,
                "message": "تم الحذف نهائياً من السيرفر",
                "mode": "global",
            }), 200

    except Exception as exc:
        logger.error(f"❌ فشل الحذف: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🗑️ DELETE /api/notifications/clear (منطق مزدوج)
# ============================================================

@notifications_bp.route("/clear", methods=["DELETE"])
@auth_required
def clear_all():
    """
    🆕 v3.1: حذف كل الإشعارات — منطق مزدوج.

    - إذا device_id موجود (تطبيق):
        → إخفاء كل الإشعارات لهذا الجهاز فقط

    - إذا لا device_id (Dashboard):
        → حذف نهائي من DB (لكل الأجهزة)

    Returns:
        200 + { success, message, count, mode }
    """
    device_id = _extract_device_id()

    try:
        if device_id:
            # 🆕 للجهاز: إخفاء الكل لهذا الجهاز
            all_notifications = NotificationModel.get_all(limit=10000)

            count = 0
            for n in all_notifications:
                DeviceNotificationModel.delete(device_id, n["id"])
                count += 1

            log_activity(
                "notifications_hide_device",
                f"device_id={device_id[:12]}..., count={count}"
            )

            return jsonify({
                "success": True,
                "message": f"تم إخفاء {count} إشعار لهذا الجهاز",
                "count": count,
                "mode": "device",
            }), 200

        else:
            # 🆕 للـ Dashboard: حذف نهائي من DB
            deleted_count = NotificationModel.delete_all()

            log_activity(
                "notifications_delete_global",
                f"Dashboard clear — deleted={deleted_count}"
            )

            return jsonify({
                "success": True,
                "message": f"تم حذف {deleted_count} إشعار نهائياً",
                "count": deleted_count,
                "mode": "global",
            }), 200

    except Exception as exc:
        logger.error(f"❌ فشل حذف الإشعارات: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🆕 POST /api/notifications/delete-all (للـ Dashboard فقط)
# ============================================================

@notifications_bp.route("/delete-all", methods=["POST"])
@login_required
def delete_all_notifications():
    """
    🆕 v3.1: حذف نهائي لكل الإشعارات من DB.

    - مخصص للـ Dashboard (admin).
    - يحذف من notifications + device_notifications.
    - لا يحتاج device_id.

    Returns:
        200 + { success, message, count }
    """
    try:
        deleted_count = NotificationModel.delete_all()

        log_activity(
            "notifications_delete_all_api",
            f"count={deleted_count}"
        )

        return jsonify({
            "success": True,
            "message": f"تم حذف {deleted_count} إشعار نهائياً",
            "count": deleted_count,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل حذف كل الإشعارات: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🧹 POST /api/notifications/cleanup
# ============================================================

@notifications_bp.route("/cleanup", methods=["POST"])
@login_required
def cleanup_notifications():
    """
    حذف الإشعارات القديمة من السيرفر.

    🆕 v3.1: cleanup_hours() المُحسَّنة تحذف من الجدولين معاً.
    """
    hours = request.get_json(silent=True) or {}
    hours = hours.get("hours", 12)

    try:
        hours = int(hours)
        if hours < 1:
            hours = 1
        if hours > 720:
            hours = 720
    except (TypeError, ValueError):
        hours = 12

    try:
        deleted = NotificationModel.cleanup_hours(hours)

        return jsonify({
            "success": True,
            "deleted": deleted,
            "hours": hours,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📊 GET /api/notifications/stats
# ============================================================

@notifications_bp.route("/stats", methods=["GET"])
@login_required
def get_notifications_stats():
    """إحصائيات الإشعارات (للداشبورد)."""
    try:
        total = NotificationModel.count()
        unread = NotificationModel.count_unread()

        return jsonify({
            "success": True,
            "stats": {
                "total": total,
                "unread": unread,
                "read": total - unread,
            },
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🧹 POST /api/notifications/cleanup-orphans (اختياري)
# ============================================================

@notifications_bp.route("/cleanup-orphans", methods=["POST"])
@login_required
def cleanup_orphans():
    """
    🆕 v3.1: حذف السجلات اليتيمة في device_notifications.

    - السجلات التي notification_id لم يعد موجوداً.
    """
    try:
        deleted = DeviceNotificationModel.cleanup_orphans()

        return jsonify({
            "success": True,
            "deleted": deleted,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500