"""
📱 MizPlex — API الأجهزة
===========================
- register / heartbeat / list
- Heartbeat يجلب الإشعارات
- Heartbeat يُحدّث HLS watching
- 🆕 /live endpoint — لوحة "الآن" لحظية
- 🆕 close_player action — مسح فوري لحالة المشاهدة
- 🆕 دعم null صريح لـ current_item_id
- 🆕 توقيت السيرفر المعتمد في كل الأوقات
"""

import logging
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify, g

from core.models import (
    DeviceModel,
    DeviceActivityModel,
    MediaModel,
    ItemModel,
    ProgressModel,
    NotificationModel,
)
from core.database import (
    get_db_connection,
    log_activity,
)
from core.settings import get_live_tv_enabled, get_setting
from api.auth import login_required, auth_required
from config import Colors

logger = logging.getLogger("mizplex.api.devices")

devices_bp = Blueprint("devices", __name__, url_prefix="/api/devices")


# ============================================================
# 🕐 أدوات التوقيت — توقيت السيرفر المعتمد
# ============================================================

# ✅ v2.0: استخدام core.time_utils الموحّد
from core.time_utils import (
    now_utc as _get_now_utc,
    now_local as _get_now_local,
    utc_datetime_str,
    local_datetime_str,
    parse_db_timestamp as _parse_utc_timestamp,
    seconds_since as _seconds_ago,
    human_ago_ar_plural as _human_ago,
    format_for_display,
    local_minutes_ago_utc,
)


def _format_local_time(dt=None) -> str:
    if dt is None:
        return _get_now_local().strftime("%H:%M:%S")
    return dt.strftime("%H:%M:%S")


def _format_local_datetime(dt=None) -> str:
    if dt is None:
        return _get_now_local().strftime("%Y-%m-%d %H:%M:%S")
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _format_db_time_for_display(ts_str: str) -> str:
    return format_for_display(ts_str)["time"]


# ============================================================
# 🧰 أدوات عامة
# ============================================================

def _get_client_ip() -> str:
    """جلب IP العميل"""
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.headers.get("X-Real-IP")
        or request.remote_addr
        or "unknown"
    )


def _parse_nullable_int(value):
    """
    🆕 تحويل قيمة إلى int أو None.
    
    مهم للتعامل مع:
    - None → None
    - 0 → None (يعني "لا يشاهد")
    - "5" → 5
    - "" → None
    """
    if value is None:
        return None

    if value == "" or value == "null":
        return None

    try:
        int_val = int(value)
        return int_val if int_val > 0 else None
    except (ValueError, TypeError):
        return None


# ============================================================
# 📝 POST /api/devices/register
# ============================================================

@devices_bp.route("/register", methods=["POST"])
@auth_required
def register_device():
    """تسجيل جهاز جديد"""
    data = request.get_json(silent=True) or {}
    device_id = (data.get("device_id") or "").strip()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
            "code": "MISSING_DEVICE_ID",
        }), 400

    existing = DeviceModel.get_by_device_id(device_id)
    is_new = existing is None

    api_token_id = None
    if hasattr(g, "api_token") and g.api_token:
        api_token_id = g.api_token.get("id")

    try:
        device = DeviceModel.register(
            device_id=device_id,
            device_name=data.get("device_name"),
            device_model=data.get("device_model"),
            device_type=data.get("device_type"),
            os_version=data.get("os_version"),
            app_version=data.get("app_version"),
            ip_address=_get_client_ip(),
            api_token_id=api_token_id,
        )

        # 🆕 إذا تسجيل جديد → امسح الحالة القديمة
        if is_new:
            DeviceModel.clear_watching_state(device_id)

        DeviceActivityModel.log(
            device_id=device_id,
            action="register",
            ip_address=_get_client_ip(),
        )

        logger.info(
            f"{Colors.GREEN}{'🆕' if is_new else '🔄'} "
            f"{device.get('device_name') or device_id[:12]}{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "is_new": is_new,
            "message": "تم تسجيل الجهاز" if is_new else "تم تحديث الجهاز",
            "device": device,
        }), 201 if is_new else 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل التسجيل: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل تسجيل الجهاز",
            "details": str(exc),
        }), 500


# ============================================================
# 💓 POST /api/devices/heartbeat
# ============================================================

@devices_bp.route("/heartbeat", methods=["POST"])
@auth_required
def heartbeat():
    """
    نبضة حية من الجهاز.
    
    🆕 يدعم action خاص:
    - "close_player": امسح حالة المشاهدة فوراً
    - "stop": امسح حالة المشاهدة فوراً
    - current_item_id=null صراحةً → امسح
    
    Returns:
        200: نجاح
    """
    data = request.get_json(silent=True) or {}
    device_id = (data.get("device_id") or "").strip()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({
            "success": False,
            "error": "الجهاز غير مسجّل",
            "code": "DEVICE_NOT_REGISTERED",
        }), 404

    # ✅ فحص الحظر
    if not device.get("is_active"):
        return jsonify({
            "success": False,
            "error": "هذا الجهاز محظور من قبل الإدارة",
            "code": "DEVICE_BANNED",
        }), 403

    try:
        # ─── استخراج البيانات ───
        current_media_id = _parse_nullable_int(data.get("current_media_id"))
        current_item_id = _parse_nullable_int(data.get("current_item_id"))
        current_position = int(data.get("current_position") or 0)
        current_duration = int(data.get("current_duration") or 0)
        is_playing = 1 if data.get("is_playing") else 0
        action = (data.get("action") or "").strip().lower()

        # 🆕 ─── فحص الحالات الخاصة ───
        # إذا action = close_player / stop / exit
        # أو current_item_id = null صراحةً
        should_clear = False

        if action in ("close_player", "stop", "exit", "close"):
            should_clear = True
            logger.debug(
                f"🚪 close action: item={current_item_id}, "
                f"action={action}"
            )

        elif current_item_id is None:
            # التطبيق أخبرنا صراحةً أنه لا يشاهد
            should_clear = True

        # ─── التنفيذ ───
        if should_clear:
            # ✅ مسح الحالة فوراً
            DeviceModel.clear_watching_state(device_id)

            # إزالة من HLS watching
            if current_item_id:
                try:
                    from core.hls_manager import get_hls_manager
                    manager = get_hls_manager()
                    manager.unregister_watching(
                        item_id=int(current_item_id),
                        device_id=device_id,
                    )
                except Exception:
                    pass

            # سجّل النشاط
            if action:
                DeviceActivityModel.log(
                    device_id=device_id,
                    action=action if action in ("stop", "close_player") else "stop",
                    media_id=None,
                    item_id=None,
                    media_title=None,
                    position=0,
                    percentage=0.0,
                    ip_address=_get_client_ip(),
                )

            logger.info(
                f"{Colors.YELLOW}🧹 {device_id[:12]}: "
                f"مسح حالة المشاهدة ({action or 'null_item'}){Colors.RESET}"
            )

        else:
            # ─── المستخدم يشاهد → حدّث طبيعياً ───

            # 1. تحديث حالة الجهاز
            DeviceModel.update_heartbeat(
                device_id=device_id,
                current_media_id=current_media_id,
                current_item_id=current_item_id,
                current_position=current_position,
                current_duration=current_duration,
                is_playing=is_playing,
                ip_address=_get_client_ip(),
            )

            # 2. حفظ التقدم
            if current_item_id and current_position > 0:
                watched = 0
                if current_duration > 0:
                    percentage = (current_position / current_duration) * 100
                    if percentage >= 95:
                        watched = 1
                        current_position = 0  # 🆕 watched=1 → pos=0

                ProgressModel.upsert(
                    device_id=device_id,
                    item_id=current_item_id,
                    last_position=current_position,
                    watched=watched,
                )

            # 3. سجّل النشاط
            if action in ("play", "pause", "seek", "resume"):
                media_title = None
                if current_media_id:
                    media = MediaModel.get_by_id(current_media_id)
                    if media:
                        media_title = media.get("title")

                percentage = 0.0
                if current_duration > 0:
                    percentage = round(
                        (current_position / current_duration) * 100, 2)

                DeviceActivityModel.log(
                    device_id=device_id,
                    action=action,
                    media_id=current_media_id,
                    item_id=current_item_id,
                    media_title=media_title,
                    position=current_position,
                    percentage=percentage,
                    ip_address=_get_client_ip(),
                )

            # 4. HLS watching
            if current_item_id and is_playing:
                try:
                    from core.hls_manager import get_hls_manager
                    manager = get_hls_manager()
                    manager.touch_watching(
                        item_id=int(current_item_id),
                        device_id=device_id,
                    )
                except Exception as exc:
                    logger.warning(f"⚠️ فشل HLS watching: {exc}")

        # ─── الإشعارات ───
        notifications = []
        unread_count = 0

        try:
            notifications_raw = NotificationModel.get_unread(limit=10)
            unread_count = NotificationModel.count_unread()

            for n in notifications_raw:
                notifications.append({
                    "id": n["id"],
                    "type": n["notification_type"],
                    "title": n["title"],
                    "body": n["body"],
                    "library_id": n["library_id"],
                    "library_name": n["library_name"],
                    "library_type": n["library_type"],
                    "created_at": n["created_at"],
                })
        except Exception as exc:
            logger.error(f"{Colors.RED}❌ فشل جلب الإشعارات: {exc}{Colors.RESET}")

        return jsonify({
            "success": True,
            "device_id": device_id,
            "server_time": _format_local_datetime(),
            "server_time_short": _format_local_time(),
            "cleared": should_clear,
            "notifications": notifications,
            "unread_count": unread_count,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل Heartbeat: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل النبضة",
            "details": str(exc),
        }), 500


# ============================================================
# 🔴 GET /api/devices/live — لوحة "الآن"
# ============================================================

@devices_bp.route("/live", methods=["GET"])
@login_required
def get_live_viewers():
    """
    🆕 لوحة "الآن" — المشاهدون لحظياً.
    
    الآن يُظهر فقط الأجهزة التي:
    - is_playing = 1
    - current_item_id ليس NULL
    - آخر نبضة < window ثانية
    
    الأجهزة "المتصلة بلا مشاهدة" تظهر بشكل منفصل في العدادات.
    """
    # ─── نافذة الوقت ───
    try:
        window = request.args.get("window", type=int, default=60)
    except (ValueError, TypeError):
        window = 60

    window = max(15, min(window, 300))

    now_local = _get_now_local()
    now_utc = _get_now_utc()

    # ─── جلب كل الأجهزة النشطة ───
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(f"""
            SELECT 
                device_id,
                device_name,
                device_model,
                device_type,
                os_version,
                app_version,
                ip_address,
                current_media_id,
                current_item_id,
                current_position,
                current_duration,
                is_playing,
                last_seen
            FROM connected_devices
            WHERE is_active = 1
              AND last_seen > datetime('now', '-{window} seconds')
            ORDER BY 
                is_playing DESC,
                last_seen DESC
        """)

        rows = [dict(r) for r in cursor.fetchall()]

        viewers = []
        connected_only = []  # 🆕 الأجهزة المتصلة بلا مشاهدة

        for row in rows:
            seconds_ago = _seconds_ago(row.get("last_seen"))
            last_seen_display = _format_db_time_for_display(row.get("last_seen"))
            last_seen_human = _human_ago(seconds_ago)

            is_playing = bool(row.get("is_playing", 0))
            has_item = row.get("current_item_id") is not None
            has_media = row.get("current_media_id") is not None

            # ─── معلومات المشاهدة ───
            current_info = None

            if has_item or has_media:
                media = None
                item = None

                if row.get("current_media_id"):
                    media = MediaModel.get_by_id(row["current_media_id"])

                if row.get("current_item_id"):
                    item = ItemModel.get_by_id(row["current_item_id"])

                if media or item:
                    position = row.get("current_position") or 0
                    duration = row.get("current_duration") or 0

                    progress = 0.0
                    if duration > 0:
                        progress = round((position / duration) * 100, 1)

                    item_label = None
                    if item:
                        season = item.get("season_number", 0)
                        episode = item.get("episode_number", 0)

                        if season > 0 and episode > 0:
                            item_label = f"S{season:02d}E{episode:02d}"
                        elif episode > 0:
                            item_label = f"E{episode:02d}"
                        else:
                            item_label = "فيلم"

                    current_info = {
                        "media_id": media["id"] if media else None,
                        "media_title": media["title"] if media else "غير معروف",
                        "media_type": media["type"] if media else None,
                        "media_cover": media.get("cover_image") if media else None,
                        "item_id": item["id"] if item else None,
                        "item_label": item_label,
                        "position": position,
                        "duration": duration,
                        "progress_percent": progress,
                    }

            viewer = {
                "device_id": row["device_id"],
                "device_name": row.get("device_name") or row["device_id"][:16],
                "device_model": row.get("device_model") or "",
                "device_type": row.get("device_type") or "Android",
                "os_version": row.get("os_version") or "",
                "app_version": row.get("app_version") or "",
                "ip_address": row.get("ip_address") or "",
                "is_playing": is_playing,
                "last_seen_seconds": seconds_ago,
                "last_seen_display": last_seen_display,
                "last_seen_human": last_seen_human,
                "current": current_info,
            }

            # ─── تصنيف ───
            if is_playing and current_info:
                # 🟢 يشاهد الآن
                viewers.append(viewer)

            elif current_info:
                # 🟡 متوقف مؤقتاً (is_playing=0 لكن عنده item)
                viewers.append(viewer)

            else:
                # ⚪ متصل بلا مشاهدة
                connected_only.append(viewer)

        # ─── إحصائيات ───
        watching_count = sum(
            1 for v in viewers if v["is_playing"] and v["current"]
        )
        paused_count = sum(
            1 for v in viewers if not v["is_playing"] and v["current"]
        )
        connected_count = len(connected_only)

        return jsonify({
            "success": True,
            "timestamp_utc": now_utc.isoformat(),
            "timestamp_local": now_local.strftime("%Y-%m-%d %H:%M:%S"),
            "timestamp_short": now_local.strftime("%H:%M:%S"),
            "timezone": str(now_local.astimezone().tzinfo),
            "window_seconds": window,
            "counts": {
                "watching": watching_count,
                "paused": paused_count,
                "connected": connected_count,
                "total": len(viewers) + len(connected_only),
            },
            "viewers": viewers,
            "connected_only": connected_only,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل live: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب البيانات الحية",
            "details": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 📋 GET /api/devices — القائمة الكاملة
# ============================================================

@devices_bp.route("", methods=["GET"])
@login_required
def get_all_devices():
    """قائمة الأجهزة الكاملة مع الإحصائيات."""
    active_only = request.args.get("active_only", "true").lower() == "true"
    online_only = request.args.get("online_only", "false").lower() == "true"
    seconds = request.args.get("seconds", type=int, default=60)

    try:
        if online_only:
            devices = DeviceModel.get_online(seconds=seconds)
        else:
            devices = DeviceModel.get_all(active_only=active_only)

        for device in devices:
            device["status"] = DeviceModel.get_status_label(device)
            
            # ✅ إضافة الإحصائيات لكل جهاز
            device["stats"] = DeviceModel.get_device_stats(device["device_id"])
            # ------------------------------------

            if device.get("last_seen"):
                device["last_seen_display"] = _format_db_time_for_display(
                    device["last_seen"]
                )
                device["last_seen_human"] = _human_ago(
                    _seconds_ago(device["last_seen"])
                )

            if device.get("current_media_id"):
                media = MediaModel.get_by_id(device["current_media_id"])
                if media:
                    device["current_media_title"] = media.get("title")
                    device["current_media_cover"] = media.get("cover_image")
                    device["current_media_type"] = media.get("type")

            if device.get("current_item_id"):
                item = ItemModel.get_by_id(device["current_item_id"])
                if item:
                    device["current_item_season"] = item.get("season_number")
                    device["current_item_episode"] = item.get("episode_number")
                    device["current_item_filename"] = item.get("file_name")

            if device.get("current_duration", 0) > 0:
                device["progress_percent"] = round(
                    (device["current_position"] / device["current_duration"]) * 100, 1)
            else:
                device["progress_percent"] = 0

        return jsonify({
            "success": True,
            "timestamp_short": _format_local_time(),
            "devices": devices,
            "count": len(devices),
            "online_count": DeviceModel.count_online(seconds=seconds),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب الأجهزة",
            "details": str(exc),
        }), 500


# ============================================================
# 🔍 GET /api/devices/<device_id>
# ============================================================

@devices_bp.route("/<device_id>", methods=["GET"])
@login_required
def get_device(device_id: str):
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({
            "success": False,
            "error": "الجهاز غير موجود",
        }), 404

    device["status"] = DeviceModel.get_status_label(device)

    if device.get("last_seen"):
        device["last_seen_display"] = _format_db_time_for_display(
            device["last_seen"]
        )
        device["last_seen_human"] = _human_ago(
            _seconds_ago(device["last_seen"])
        )

    activities = DeviceActivityModel.get_by_device(device_id, limit=10)

    return jsonify({
        "success": True,
        "device": device,
        "activities": activities,
    }), 200


# ============================================================
# 📺 صلاحية البث المباشر لكل جهاز
# ============================================================

@devices_bp.route("/<device_id>/live_tv_access", methods=["GET"])
@auth_required
def get_device_live_tv_access(device_id: str):
    """إرجاع إعداد البث الفعلي لهذا الجهاز ليستهلكه تطبيق أندرويد."""
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({"success": False, "error": "الجهاز غير موجود"}), 404

    allowed = bool(device.get("live_tv_allowed", 0))
    globally_enabled = get_live_tv_enabled()
    return jsonify({
        "success": True,
        "live_tv": {
            "enabled": globally_enabled and allowed and bool(device.get("is_active", 0)),
            "allowed": allowed,
            "api_url": get_setting("live_tv_api_url", ""),
            "base_url": get_setting("live_tv_base_url", ""),
        },
    }), 200


@devices_bp.route("/<device_id>/live_tv_access", methods=["POST"])
@login_required
def set_device_live_tv_access(device_id: str):
    data = request.get_json(silent=True) or {}
    if "enabled" not in data:
        return jsonify({"success": False, "error": "enabled مطلوب"}), 400

    value = data["enabled"]
    if isinstance(value, str):
        allowed = value.strip().lower() in ("true", "1", "yes", "on")
    else:
        allowed = bool(value)

    if not DeviceModel.set_live_tv_allowed(device_id, allowed):
        return jsonify({"success": False, "error": "الجهاز غير موجود"}), 404

    return jsonify({
        "success": True,
        "device_id": device_id,
        "live_tv_allowed": allowed,
    }), 200


@devices_bp.route("/live_tv_access/bulk", methods=["POST"])
@login_required
def set_all_devices_live_tv_access():
    data = request.get_json(silent=True) or {}
    if "enabled" not in data:
        return jsonify({"success": False, "error": "enabled مطلوب"}), 400

    value = data["enabled"]
    if isinstance(value, str):
        allowed = value.strip().lower() in ("true", "1", "yes", "on")
    else:
        allowed = bool(value)

    updated = DeviceModel.set_live_tv_allowed_for_all(allowed)
    return jsonify({
        "success": True,
        "live_tv_allowed": allowed,
        "updated_count": updated,
    }), 200


# ============================================================
# 🗑️ DELETE /api/devices/<device_id>
# ============================================================

@devices_bp.route("/<device_id>", methods=["DELETE"])
@login_required
def delete_device(device_id: str):
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({
            "success": False,
            "error": "الجهاز غير موجود",
        }), 404

    DeviceModel.delete(device_id)

    logger.info(
        f"{Colors.YELLOW}🗑️ حذف جهاز: {device_id[:12]}...{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": "تم حذف الجهاز",
    }), 200


# ============================================================
# 🔄 POST /api/devices/<device_id>/toggle
# ============================================================

@devices_bp.route("/<device_id>/toggle", methods=["POST"])
@login_required
def toggle_device(device_id: str):
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({
            "success": False,
            "error": "الجهاز غير موجود",
        }), 404

    if device["is_active"]:
        DeviceModel.deactivate(device_id)
        message = "تم تعطيل الجهاز"
    else:
        DeviceModel.activate(device_id)
        message = "تم تفعيل الجهاز"

    return jsonify({
        "success": True,
        "message": message,
        "device": DeviceModel.get_by_device_id(device_id),
    }), 200


# ============================================================
# 🧹 POST /api/devices/cleanup
# ============================================================

@devices_bp.route("/cleanup", methods=["POST"])
@login_required
def cleanup_activity():
    """حذف سجلات النشاط القديمة"""
    data = request.get_json(silent=True) or {}
    days = int(data.get("days") or 30)
    days = max(1, min(days, 365))

    deleted = DeviceActivityModel.cleanup(days=days)

    logger.info(
        f"{Colors.YELLOW}🧹 حذف {deleted} سجل نشاط (>{days} يوم){Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": f"تم حذف {deleted} سجل قديم",
        "deleted": deleted,
        "days": days,
    }), 200


# ============================================================
# 🧹 DELETE /api/devices/inactive
# ============================================================

@devices_bp.route("/inactive", methods=["DELETE"])
@login_required
def purge_inactive_devices():
    """حذف الأجهزة التي لم تظهر منذ N يوم"""
    days = request.args.get("days", type=int, default=7)
    days = max(1, min(days, 365))

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(f"""
            SELECT device_id FROM connected_devices
            WHERE last_seen < datetime('now', '-{days} days')
        """)

        device_ids = [r["device_id"] for r in cursor.fetchall()]

        deleted = 0
        for device_id in device_ids:
            try:
                DeviceModel.delete(device_id)
                deleted += 1
            except Exception:
                pass

        logger.info(
            f"{Colors.YELLOW}🧹 حذف {deleted} جهاز غير نشط "
            f"(>{days} يوم){Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "deleted": deleted,
            "days": days,
            "message": f"تم حذف {deleted} جهاز قديم",
        }), 200

    finally:
        cursor.close()
        
# ============================================================
# 📊 GET /api/devices/<device_id>/stats — إحصائيات الجهاز
# ============================================================

@devices_bp.route("/<device_id>/stats", methods=["GET"])
@login_required
def get_device_stats(device_id: str):
    """جلب إحصائيات الجهاز (تنزيلات، حجم، مشاهدات)."""
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({"success": False, "error": "الجهاز غير موجود"}), 404
    
    stats = DeviceModel.get_device_stats(device_id)
    return jsonify({"success": True, "stats": stats}), 200


# ============================================================
# 🔄 POST /api/devices/<device_id>/reset_downloads — تصفير العداد
# ============================================================

@devices_bp.route("/<device_id>/reset_downloads", methods=["POST"])
@login_required
def reset_downloads(device_id: str):
    """تصفير عداد التنزيلات للجهاز."""
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({"success": False, "error": "الجهاز غير موجود"}), 404
    
    if DeviceModel.reset_downloads_counter(device_id):
        logger.info(f"🔄 تم تصفير تنزيلات الجهاز: {device_id[:12]}")
        return jsonify({"success": True, "message": "تم تصفير عداد التنزيلات"}), 200
    else:
        return jsonify({"success": False, "error": "فشل التصفير"}), 500


# ============================================================
# 📺 GET /api/devices/<device_id>/watch_history — سجل المشاهدة
# ============================================================

@devices_bp.route("/<device_id>/watch_history", methods=["GET"])
@login_required
def get_watch_history(device_id: str):
    """جلب سجل المشاهدة للجهاز."""
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({"success": False, "error": "الجهاز غير موجود"}), 404
    
    history = DeviceModel.get_watch_history(device_id)
    return jsonify({"success": True, "history": history}), 200


# ============================================================
# 🗑️ DELETE /api/devices/<device_id>/watch_history/<record_id>
# ============================================================

@devices_bp.route("/<device_id>/watch_history/<int:record_id>", methods=["DELETE"])
@login_required
def delete_watch_record(device_id: str, record_id: int):
    """حذف سجل مشاهدة محدد."""
    if DeviceModel.delete_watch_record(record_id):
        return jsonify({"success": True, "message": "تم حذف السجل"}), 200
    else:
        return jsonify({"success": False, "error": "فشل الحذف"}), 500


# ============================================================
# 🗑️ DELETE /api/devices/<device_id>/full — حذف نهائي
# ============================================================

@devices_bp.route("/<device_id>/full", methods=["DELETE"])
@auth_required  # ✅ التعديل: يدعم API Token (للتطبيق) و Session (للوحة التحكم)
def full_delete_device(device_id: str):
    """حذف الجهاز وكل ما يتعلق به نهائياً."""
    device = DeviceModel.get_by_device_id(device_id)
    if not device:
        return jsonify({"success": False, "error": "الجهاز غير موجود"}), 404
    
    if DeviceModel.full_delete(device_id):
        logger.info(f"🗑️ حذف نهائي للجهاز: {device_id[:12]}")
        return jsonify({"success": True, "message": "تم حذف الجهاز نهائياً"}), 200
    else:
        return jsonify({"success": False, "error": "فشل الحذف"}), 500
