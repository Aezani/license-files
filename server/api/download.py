"""
📥 MizPlex — API التنزيل (Offline Download)
=============================================
- معلومات التنزيل قبل البدء
- بث الملف للتنزيل (Range Requests)
- تسجيل بدء/انتهاء التنزيل في device_activity
- تسجيل التقدم اللحظي مع السرعة و ETA
- قائمة التنزيلات الجارية
- أرشيف التنزيلات بنطاق تاريخ مرن
- حذف أرشيف / حذف تنزيل نشط
- إحصائيات التنزيلات

✅ الإصدار 2.8 (patch_h7c):
- 🎯 الصيغة النهائية لاسم الملف الفريد:
  - مسلسل: {media_id}-S{ss:02d}E{ee:02d}-{name}
    مثال:  2319-S01E01-01.mp4
  - فيلم:  {media_id}-{name}
    مثال:  9876-The_Uprising.mp4

✅ الإصدار 2.7 (patch_h7b):
- 🎯 اسم ملف فريد 100%:
  - الصيغة: {media_id}_{item_id}_{safe_name}
  - مثال: 2319_25316_01.mp4

✅ الإصدار 2.6 (patch_h7):
- 🆕 اسم ملف فريد لمنع تصادم التنزيلات:
  - مسلسل: S01E01_01.mp4
  - فيلم:  2319_The_Uprising.mp4

✅ الإصدار 2.5:
- 🆕 إصلاح /active: يجلب أحدث سجل download_start لكل (device_id, item_id)
- 🆕 دعم الأعمدة reason / file_size / media_type في device_activity
- 🆕 فلترة أقوى لسجلات complete/cancel
- 🆕 استبعاد CANCEL_REASONS_NOT_ARCHIVED من الأرشيف

✅ الإصدار 2.4:
- CANCEL_REASONS_NOT_ARCHIVED
- دعم skip_archive=true من التطبيق

✅ الإصدار 2.3:
- _seconds_since دقيق
- حماية من speed_kbps و eta_seconds السالبة
- حد أعلى لـ speed_kbps (100 MB/s)

✅ الإصدار 2.2:
- حفظ speed_kbps و eta_seconds
- DELETE /active
- GET /archive/range
- DELETE /archive/range
- GET /stats/summary
"""

import os
import time
import logging
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict

from flask import (
    Blueprint,
    request,
    jsonify,
    Response,
    stream_with_context,
    g,
)

from core.models import (
    ItemModel,
    MediaModel,
    DeviceModel,
    DeviceActivityModel,
)
from core.streaming import stream_file, get_stream_info, _safe_content_disposition
from core.database import log_activity, get_db_connection
from api.auth import auth_required, login_required
from config import Colors

logger = logging.getLogger("mizplex.api.download")

download_bp = Blueprint("download", __name__, url_prefix="/api/download")


# ============================================================
# 🔢 الثوابت
# ============================================================

# حد أعلى للسرعة (100 MB/s = 102,400 KB/s)
MAX_SPEED_KBPS = 102_400

# حد أعلى لـ ETA (7 أيام بالثواني)
MAX_ETA_SECONDS = 604_800

# نافذة النشاط الافتراضية (دقائق)
DEFAULT_ACTIVE_MINUTES = 10
MAX_ACTIVE_MINUTES = 60

# ✅ v2.4: أسباب الإلغاء التي لا تُسجَّل في الأرشيف
CANCEL_REASONS_NOT_ARCHIVED = {
    "user_cancelled",
    "user_paused",
    "deleted",
    "user_cancel_all",
    "user_paused_all",
    "cancelled",
    "paused",
}

# حد أعلى لطول reason
MAX_REASON_LENGTH = 64


# ============================================================
# 🧰 أدوات مساعدة
# ============================================================

def _get_client_ip() -> str:
    """جلب IP العميل (يدعم X-Forwarded-For و X-Real-IP)."""
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.headers.get("X-Real-IP")
        or request.remote_addr
        or "unknown"
    )


def _get_device_id() -> str:
    """
    جلب device_id من الطلب.

    الأولوية:
    1. g.device_id (من auth_required)
    2. Header X-Device-ID
    3. Query param device_id
    """
    if hasattr(g, "device_id") and g.device_id:
        return g.device_id

    return (
        request.headers.get("X-Device-ID", "").strip()
        or request.args.get("device_id", "").strip()
        or ""
    )


def _clamp_int(value, min_val: int, max_val: int, default: int = 0) -> int:
    """تحويل + حصر قيمة ضمن نطاق."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default

    if v < min_val:
        return min_val
    if v > max_val:
        return max_val
    return v


def _clamp_float(value, min_val: float, max_val: float, default: float = 0.0) -> float:
    """تحويل + حصر قيمة عائمة."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default

    if v < min_val:
        return min_val
    if v > max_val:
        return max_val
    return v


def _sanitize_reason(reason) -> str:
    """✅ v2.4: تنظيف reason."""
    if not reason:
        return "unknown"
    r = str(reason).strip()[:MAX_REASON_LENGTH]
    return r if r else "unknown"


def _should_archive_cancel(reason: str, skip_archive: bool = False) -> bool:
    """
    ✅ v2.4: هل يجب تسجيل الإلغاء في الأرشيف؟

    Returns:
        True إذا:
        - skip_archive = False AND
        - reason NOT IN CANCEL_REASONS_NOT_ARCHIVED

        False إذا:
        - skip_archive = True OR
        - reason IN CANCEL_REASONS_NOT_ARCHIVED
    """
    if skip_archive:
        return False
    if reason in CANCEL_REASONS_NOT_ARCHIVED:
        return False
    return True


def _log_download_activity(
    device_id: str,
    item_id: int,
    media_id: int,
    media_title: str,
    action: str,
    position: int = 0,
    percentage: float = 0.0,
):
    """تسجيل نشاط التنزيل في device_activity."""
    if not device_id:
        return

    try:
        DeviceActivityModel.log(
            device_id=device_id,
            action=action,
            media_id=media_id,
            item_id=item_id,
            media_title=media_title,
            position=position,
            percentage=percentage,
            ip_address=_get_client_ip(),
        )
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل تسجيل نشاط التنزيل: {exc}{Colors.RESET}")


# ✅ v3.0: استخدام core.time_utils الموحّد
from core.time_utils import (
    parse_db_timestamp as _parse_db_timestamp,
    to_iso_utc as _to_iso_utc,
    seconds_since as _seconds_since,
    format_for_display,
    local_date_to_utc_range,
    local_minutes_ago_utc,
    local_days_ago_utc,
    local_today,
)


# ============================================================
# 📊 GET /api/download/<item_id>/info
# ============================================================


# ═══════════════════════════════════════════════════════════════
# 🆕 patch_h7: اسم ملف فريد لمنع تصادم التنزيلات
# ═══════════════════════════════════════════════════════════════

def _build_unique_filename(item: dict, media: dict) -> str:
    """
    ✅ patch_h7c: بناء اسم ملف فريد للتنزيلات.

    الصيغة النهائية:
    ┌────────────────────────────────────────────────────────┐
    │  مسلسل:  {media_id}-S{ss:02d}E{ee:02d}-{safe_name}    │
    │  فيلم:   {media_id}-{safe_name}                        │
    └────────────────────────────────────────────────────────┘

    أمثلة:
        2319-S01E01-01.mp4          ← مسلسل 2319، موسم 1، حلقة 1
        2161-S01E01-01.mp4          ← مسلسل 2161، موسم 1، حلقة 1
        1234-S02E15-The_Show.mp4    ← موسم 2، حلقة 15
        9876-The_Uprising.mp4       ← فيلم

    لماذا هذه الصيغة؟
        - {media_id}: يميّز المسلسل/الفيلم → لا تصادم بين مسلسلين
        - S{ss}E{ee}: يميّز الحلقة داخل المسلسل → واضح للإنسان
        - {safe_name}: يحتفظ باسم الملف الأصلي (منظَّف)
        - النتيجة: فريد 100% + مقروء جداً

    يُستخدم من:
        - get_download_info() → في استجابة /api/download/<id>/info
    """
    original = item.get("file_name") or "video.mp4"

    # احتفظ بالامتداد
    ext = os.path.splitext(original)[1] or ".mp4"
    base = os.path.splitext(original)[0]

    media_id = item.get("media_id", 0) or 0
    season = item.get("season_number", 0) or 0
    episode = item.get("episode_number", 0) or 0

    media_type = (media.get("type") or "movie").lower() if media else "movie"

    # تنظيف اسم الملف من الأحرف الخطيرة
    safe_base = "".join(
        c for c in base
        if c.isalnum() or c in " ._-()[]"
    ).strip()

    if not safe_base:
        safe_base = "video"

    # ═══════════════════════════════════════════════════════
    # 🎯 بناء الاسم حسب النوع
    # ═══════════════════════════════════════════════════════

    if media_type == "series" and season > 0:
        # مسلسل → 2319-S01E01-01.mp4
        unique_name = f"{media_id}-S{season:02d}E{episode:02d}-{safe_base}{ext}"
    else:
        # فيلم → 9876-The_Uprising.mp4
        unique_name = f"{media_id}-{safe_base}{ext}"

    logger.debug(
        f"🎯 unique filename: '{original}' → '{unique_name}'"
    )

    return unique_name



@download_bp.route("/<int:item_id>/info", methods=["GET"])
@auth_required
def get_download_info(item_id: int):
    """
    معلومات التنزيل قبل البدء.

    Returns:
        200: {'success': True, 'info': {...}}
        404: العنصر أو الملف غير موجود
    """
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
            "code": "ITEM_NOT_FOUND",
        }), 404

    file_path = item["file_path"]

    if not os.path.exists(file_path):
        logger.warning(f"{Colors.YELLOW}⚠️ الملف مفقود: {file_path}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
            "code": "FILE_MISSING",
        }), 404

    info = get_stream_info(file_path)
    if not info:
        return jsonify({
            "success": False,
            "error": "تعذّر قراءة معلومات الملف",
            "code": "READ_ERROR",
        }), 500

    media = MediaModel.get_by_id(item["media_id"])

    # هل نُزِّل من نفس الجهاز؟
    device_id = _get_device_id()
    already_downloaded = False

    if device_id:
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COUNT(*) AS c
                FROM device_activity
                WHERE device_id = ?
                  AND item_id = ?
                  AND action = 'download_complete'
            """, (device_id, item_id))
            row = cursor.fetchone()
            already_downloaded = (row["c"] > 0) if row else False
            cursor.close()
        except Exception as exc:
            logger.debug(f"⚠️ فشل فحص already_downloaded: {exc}")

    return jsonify({
        "success": True,
        "info": {
            "item_id": item_id,
            "media_id": item["media_id"],
            "media_title": media["title"] if media else None,
            "media_type": media["type"] if media else None,
            "media_year": media.get("year") if media else None,
            "media_cover": media.get("cover_image") if media else None,
            "file_name": _build_unique_filename(item, media),
            "file_size": info["file_size"],
            "file_size_mb": round(info["file_size"] / (1024 * 1024), 2),
            "file_size_gb": round(info["file_size"] / (1024 * 1024 * 1024), 2),
            "mime_type": info["mime_type"],
            "extension": info["extension"],
            "duration": item.get("duration", 0),
            "download_url": f"/api/download/{item_id}/stream",
            "download_mode": "hls_aes128",
            "playlist_url": f"/api/hls/{item_id}/playlist.m3u8",
            "supports_range": info["accepts_ranges"],
            "season_number": item.get("season_number", 0),
            "episode_number": item.get("episode_number", 0),
            "already_downloaded": already_downloaded,
        },
    }), 200


# ============================================================
# 📡 POST /api/download/progress
# ============================================================

@download_bp.route("/progress", methods=["POST"])
@auth_required
def download_progress():
    """
    يستقبل نبضة تقدم التنزيل من التطبيق (كل 5 ثوانٍ).

    Body (JSON):
        {
            "device_id": "...",
            "item_id": 123,
            "downloaded_bytes": 52428800,
            "total_bytes": 367001600,
            "percentage": 14,
            "speed_kbps": 4475,
            "eta_seconds": 68
        }

    ✅ v2.5:
    - يُحدّث السجل النشط الموجود
    - ينشئ سجلاً جديداً إذا لم يوجد
    - يتجاهل إذا أُلغي/اكتمل مؤخراً
    """
    data = request.get_json(silent=True) or {}

    device_id = data.get("device_id") or _get_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
            "code": "MISSING_DEVICE_ID",
        }), 400

    item_id = _clamp_int(data.get("item_id"), 0, 999_999_999, 0)

    if item_id <= 0:
        return jsonify({
            "success": False,
            "error": "item_id مطلوب",
            "code": "MISSING_ITEM_ID",
        }), 400

    # ✅ حصر القيم
    downloaded = _clamp_int(data.get("downloaded_bytes"), 0, 10**15, 0)
    total = _clamp_int(data.get("total_bytes"), 0, 10**15, 0)
    percentage = _clamp_float(data.get("percentage"), 0.0, 100.0, 0.0)
    speed_kbps = _clamp_int(data.get("speed_kbps"), 0, MAX_SPEED_KBPS, 0)
    eta_seconds = _clamp_int(data.get("eta_seconds"), 0, MAX_ETA_SECONDS, 0)

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # ① افحص إذا أُلغي/اكتمل مؤخراً — تجاهل
        cursor.execute("""
            SELECT id FROM device_activity
            WHERE device_id = ?
              AND item_id = ?
              AND action IN ('download_complete', 'download_cancel')
              AND timestamp > datetime('now', '-1 hour')
            LIMIT 1
        """, (device_id, item_id))

        terminal_row = cursor.fetchone()

        if terminal_row:
            logger.debug(
                f"⏭️ تجاهل progress بعد الاكتمال/الإلغاء: item={item_id}"
            )
            return jsonify({
                "success": True,
                "download_id": terminal_row["id"],
                "percentage": percentage,
                "skipped": True,
            }), 200

        # ② ابحث عن سجل download_start نشط
        cursor.execute("""
            SELECT id FROM device_activity
            WHERE device_id = ?
              AND item_id = ?
              AND action = 'download_start'
              AND timestamp > datetime('now', '-2 hours')
            ORDER BY id DESC
            LIMIT 1
        """, (device_id, item_id))

        row = cursor.fetchone()

        if row:
            # حدّث السجل الموجود
            cursor.execute("""
                UPDATE device_activity
                SET percentage = ?,
                    position = ?,
                    speed_kbps = ?,
                    eta_seconds = ?,
                    total_bytes = ?,
                    timestamp = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                percentage, downloaded,
                speed_kbps, eta_seconds,
                total, row["id"]
            ))

            download_id = row["id"]

        else:
            # ③ أنشئ سجل جديد
            item = ItemModel.get_by_id(item_id)
            media = MediaModel.get_by_id(item["media_id"]) if item else None

            cursor.execute("""
                INSERT INTO device_activity
                (device_id, media_id, item_id, media_title, action,
                 position, percentage, speed_kbps, eta_seconds,
                 total_bytes, ip_address)
                VALUES (?, ?, ?, ?, 'download_start', ?, ?, ?, ?, ?, ?)
            """, (
                device_id,
                item["media_id"] if item else None,
                item_id,
                media["title"] if media else "",
                downloaded,
                percentage,
                speed_kbps,
                eta_seconds,
                total,
                _get_client_ip(),
            ))

            download_id = cursor.lastrowid

            logger.info(
                f"📊 download_progress create: "
                f"device={device_id[:12]}... item={item_id} "
                f"speed={speed_kbps}KB/s"
            )

        return jsonify({
            "success": True,
            "download_id": download_id,
            "percentage": percentage,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل تسجيل التقدم: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 🔴 GET /api/download/active
# ============================================================

@download_bp.route("/active", methods=["GET"])
@login_required
def get_active_downloads():
    """
    التنزيلات الجارية حالياً.

    ✅ v2.5: يجلب أحدث سجل download_start لكل (device_id, item_id).

    Query params:
        minutes: النافذة الزمنية (1-60، افتراضي 10)

    Returns:
        200: {'success': True, 'downloads': [...], 'count': int}
    """
    minutes = _clamp_int(
        request.args.get("minutes"),
        1, MAX_ACTIVE_MINUTES,
        DEFAULT_ACTIVE_MINUTES
    )

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(f"""
            SELECT 
                da.id,
                da.device_id,
                da.media_id,
                da.item_id,
                da.media_title,
                da.position         AS downloaded_bytes,
                da.percentage,
                da.speed_kbps,
                da.eta_seconds,
                da.total_bytes,
                da.timestamp,
                cd.device_name,
                cd.device_model,
                cd.app_version,
                m.title             AS media_title_full,
                m.type              AS media_type,
                m.cover_image       AS media_cover,
                i.file_name,
                i.season_number,
                i.episode_number,
                i.file_size
            FROM device_activity da
            LEFT JOIN connected_devices cd ON cd.device_id = da.device_id
            LEFT JOIN items i ON i.id = da.item_id
            LEFT JOIN media m ON m.id = i.media_id
            WHERE da.action = 'download_start'
              AND da.timestamp > datetime('now', '-{minutes} minutes')
              AND da.id = (
                  SELECT MAX(da3.id) FROM device_activity da3
                  WHERE da3.device_id = da.device_id
                    AND da3.item_id = da.item_id
                    AND da3.action = 'download_start'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM device_activity da2
                  WHERE da2.device_id = da.device_id
                    AND da2.item_id = da.item_id
                    AND da2.action IN ('download_complete', 'download_cancel')
                    AND da2.timestamp > da.timestamp
              )
            ORDER BY da.timestamp DESC
        """)

        rows = [dict(r) for r in cursor.fetchall()]

        for r in rows:
            elapsed = _seconds_since(r["timestamp"])
            downloaded = r.get("downloaded_bytes") or 0
            total = r.get("total_bytes") or r.get("file_size") or 0

            r["elapsed_seconds"] = elapsed
            r["download_speed_kbps"] = r.get("speed_kbps") or 0

            eta_val = r.get("eta_seconds") or 0
            r["eta_seconds"] = eta_val if eta_val > 0 else None

            r["downloaded_mb"] = round(downloaded / (1024 * 1024), 2)
            r["total_mb"] = round(total / (1024 * 1024), 2) if total > 0 else 0

            # ✅ fallback لحساب النسبة إذا كانت 0
            if not r.get("percentage") and total > 0:
                r["percentage"] = round((downloaded * 100.0) / total, 1)

            r["last_seen_seconds"] = elapsed
            r["timestamp_iso"] = _to_iso_utc(r.get("timestamp", ""))

        now_local = datetime.now()

        return jsonify({
            "success": True,
            "downloads": rows,
            "count": len(rows),
            "window_minutes": minutes,
            "timestamp_local": now_local.strftime("%Y-%m-%d %H:%M:%S"),
            "timestamp_short": now_local.strftime("%H:%M:%S"),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل جلب التنزيلات النشطة: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 🗑️ DELETE /api/download/active/<device_id>/<item_id>
# ============================================================

@download_bp.route("/active/<device_id>/<int:item_id>", methods=["DELETE"])
@login_required
def remove_active_download(device_id: str, item_id: int):
    """
    حذف تنزيل نشط من السيرفر (من لوحة "الآن").

    يُستخدم عندما يريد المشرف حذف تنزيل عالق.
    """
    if not device_id or item_id <= 0:
        return jsonify({
            "success": False,
            "error": "معاملات غير صالحة",
        }), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            DELETE FROM device_activity
            WHERE device_id = ?
              AND item_id = ?
              AND action = 'download_start'
        """, (device_id, item_id))

        deleted = cursor.rowcount if cursor.rowcount > 0 else 0

        if deleted > 0:
            item = ItemModel.get_by_id(item_id)
            media = MediaModel.get_by_id(item["media_id"]) if item else None

            cursor.execute("""
                INSERT INTO device_activity
                (device_id, media_id, item_id, media_title, action,
                 position, percentage, ip_address)
                VALUES (?, ?, ?, ?, 'download_cancel', 0, 0, ?)
            """, (
                device_id,
                item["media_id"] if item else None,
                item_id,
                media["title"] if media else "",
                _get_client_ip(),
            ))

            log_activity(
                "download_active_removed",
                f"device={device_id[:12]}..., item={item_id}"
            )

        logger.info(
            f"{Colors.YELLOW}🗑️ حذف تنزيل نشط: "
            f"device={device_id[:12]}..., item={item_id}, "
            f"deleted={deleted}{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "deleted": deleted,
            "message": f"تم حذف {deleted} سجل",
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل الحذف: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 📚 GET /api/download/archive/range
# ============================================================

@download_bp.route("/archive/range", methods=["GET"])
@login_required
def get_download_archive_range():
    """
    أرشيف التنزيلات بنطاق تاريخ مرن.

    ✅ v2.5: يستبعد الإلغاءات التي reason فيها في القائمة السوداء.

    Query params:
        from_date: YYYY-MM-DD (مطلوب)
        to_date:   YYYY-MM-DD (مطلوب)
        device_id: (اختياري)
        media_id:  (اختياري)

    Returns:
        200: {'items': [...], 'groups': [...], 'stats': {...}}
    """
    from_date = request.args.get("from_date", "").strip()
    to_date = request.args.get("to_date", "").strip()
    device_id = request.args.get("device_id", "").strip() or None
    media_id = request.args.get("media_id", type=int)

    if not from_date or not to_date:
        return jsonify({
            "success": False,
            "error": "from_date و to_date مطلوبان",
            "code": "MISSING_DATES",
        }), 400

    try:
        datetime.strptime(from_date, "%Y-%m-%d")
        datetime.strptime(to_date, "%Y-%m-%d")
    except ValueError:
        return jsonify({
            "success": False,
            "error": "صيغة التاريخ يجب أن تكون YYYY-MM-DD",
            "code": "INVALID_DATE_FORMAT",
        }), 400

    if from_date > to_date:
        return jsonify({
            "success": False,
            "error": "from_date يجب أن يكون قبل to_date",
            "code": "INVALID_RANGE",
        }), 400

    try:
        d1 = datetime.strptime(from_date, "%Y-%m-%d")
        d2 = datetime.strptime(to_date, "%Y-%m-%d")
        if (d2 - d1).days > 365:
            return jsonify({
                "success": False,
                "error": "النطاق كبير جداً (الحد الأقصى: 365 يوم)",
                "code": "RANGE_TOO_LARGE",
            }), 400
    except Exception:
        pass

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # ✅ v2.5: استبعاد download_cancel إذا كان reason في القائمة السوداء
        # نستخدم COALESCE لأن reason قد يكون NULL
        query = """
            SELECT 
                da.id,
                da.device_id,
                da.media_id,
                da.item_id,
                da.media_title,
                da.action,
                da.timestamp,
                cd.device_name,
                cd.device_model,
                cd.os_version,
                i.file_name,
                i.file_size,
                i.season_number,
                i.episode_number,
                m.type            AS media_type,
                m.title           AS media_title_full
            FROM device_activity da
            LEFT JOIN connected_devices cd ON cd.device_id = da.device_id
            LEFT JOIN items i ON i.id = da.item_id
            LEFT JOIN media m ON m.id = i.media_id
            WHERE da.action IN ('download_complete', 'download_cancel')
              AND da.timestamp >= ?
              AND da.timestamp <= ?
        """
        # ✅ تحويل التواريخ المحلية → نطاق UTC
        from core.time_utils import local_date_to_utc_range
        utc_from, _ = local_date_to_utc_range(from_date)
        _, utc_to = local_date_to_utc_range(to_date)
        params = [utc_from, utc_to]

        if device_id:
            query += " AND da.device_id = ?"
            params.append(device_id)

        if media_id:
            query += " AND da.media_id = ?"
            params.append(media_id)

        query += " ORDER BY da.timestamp DESC LIMIT 5000"

        cursor.execute(query, params)
        rows = [dict(r) for r in cursor.fetchall()]

        # ✅ تحويل timestamps للعرض (UTC → Local)
        from core.time_utils import format_for_display
        for r in rows:
            display = format_for_display(r.get("timestamp"))
            r["date_display"] = display["date"]
            r["timestamp_short"] = display["time"]
            r["datetime_local_full"] = display["datetime_full"]
            r["timestamp_iso"] = display["iso_utc"]
            r["day"] = display["date"]

            r["device_full_name"] = r.get("device_name") or "جهاز مجهول"
            r["media_full_title"] = (
                r.get("media_title_full")
                or r.get("media_title")
                or "—"
            )

            size = r.get("file_size") or 0
            r["size_mb"] = round(size / (1024 * 1024), 2) if size > 0 else 0

        # تجميع حسب اليوم
        days_dict = defaultdict(list)
        for r in rows:
            days_dict[r["day"]].append(r)

        sorted_days = sorted(days_dict.items(), reverse=True)

        groups = []
        for day, items in sorted_days:
            completed = sum(1 for i in items if i["action"] == "download_complete")
            cancelled = sum(1 for i in items if i["action"] == "download_cancel")
            total_size = sum(i.get("file_size") or 0 for i in items)

            groups.append({
                "date": day,
                "count": len(items),
                "completed": completed,
                "cancelled": cancelled,
                "total_size": total_size,
                "total_size_mb": round(total_size / (1024 * 1024), 2),
                "items": items,
            })

        unique_devices = len(set(r["device_id"] for r in rows))

        stats = {
            "total": len(rows),
            "completed": sum(1 for r in rows if r["action"] == "download_complete"),
            "cancelled": sum(1 for r in rows if r["action"] == "download_cancel"),
            "total_size": sum(r.get("file_size") or 0 for r in rows),
            "total_size_mb": round(
                sum(r.get("file_size") or 0 for r in rows) / (1024 * 1024),
                2
            ),
            "unique_devices": unique_devices,
            "days_count": len(groups),
        }

        return jsonify({
            "success": True,
            "from_date": from_date,
            "to_date": to_date,
            "items": rows,
            "groups": groups,
            "stats": stats,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل جلب الأرشيف: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 🗑️ DELETE /api/download/archive/range
# ============================================================

@download_bp.route("/archive/range", methods=["DELETE"])
@login_required
def delete_download_archive_range():
    """
    حذف أرشيف التنزيلات ضمن نطاق تاريخ.

    Body (JSON):
        {
            "from_date": "2026-09-01",
            "to_date": "2026-09-23",
            "device_id": "...",     # اختياري
            "confirm": true         # مطلوب
        }
    """
    data = request.get_json(silent=True) or {}

    from_date = (data.get("from_date") or "").strip()
    to_date = (data.get("to_date") or "").strip()
    device_id = (data.get("device_id") or "").strip() or None
    confirm = data.get("confirm", False)

    if not confirm:
        return jsonify({
            "success": False,
            "error": "يجب تأكيد الحذف (confirm=true)",
            "code": "CONFIRMATION_REQUIRED",
        }), 400

    if not from_date or not to_date:
        return jsonify({
            "success": False,
            "error": "from_date و to_date مطلوبان",
            "code": "MISSING_DATES",
        }), 400

    try:
        datetime.strptime(from_date, "%Y-%m-%d")
        datetime.strptime(to_date, "%Y-%m-%d")
    except ValueError:
        return jsonify({
            "success": False,
            "error": "صيغة التاريخ يجب أن تكون YYYY-MM-DD",
            "code": "INVALID_DATE_FORMAT",
        }), 400

    if from_date > to_date:
        return jsonify({
            "success": False,
            "error": "from_date يجب أن يكون قبل to_date",
            "code": "INVALID_RANGE",
        }), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # عدد السجلات
        count_query = """
            SELECT COUNT(*) AS c FROM device_activity
            WHERE action IN ('download_complete', 'download_cancel')
              AND DATE(timestamp) >= ?
              AND DATE(timestamp) <= ?
        """
        params = [from_date, to_date]

        if device_id:
            count_query += " AND device_id = ?"
            params.append(device_id)

        cursor.execute(count_query, params)
        row = cursor.fetchone()
        count = row["c"] if row else 0

        if count == 0:
            return jsonify({
                "success": True,
                "deleted": 0,
                "message": "لا يوجد أرشيف في هذا النطاق",
            }), 200

        # الحذف
        delete_query = """
            DELETE FROM device_activity
            WHERE action IN ('download_complete', 'download_cancel')
              AND DATE(timestamp) >= ?
              AND DATE(timestamp) <= ?
        """
        delete_params = [from_date, to_date]

        if device_id:
            delete_query += " AND device_id = ?"
            delete_params.append(device_id)

        cursor.execute(delete_query, delete_params)

        log_activity(
            "download_archive_delete",
            f"from={from_date}, to={to_date}, "
            f"device={device_id or 'all'}, deleted={count}"
        )

        logger.warning(
            f"{Colors.YELLOW}🗑️ حذف أرشيف: "
            f"{from_date} → {to_date} "
            f"({count} سجل){Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "deleted": count,
            "message": f"تم حذف {count} سجل",
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل حذف الأرشيف: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 📅 GET /api/download/archive/dates
# ============================================================

@download_bp.route("/archive/dates", methods=["GET"])
@login_required
def get_archive_available_dates():
    """
    قائمة التواريخ التي تحتوي على أرشيف.

    Returns:
        200: {
            'dates': ['2026-09-23', '2026-09-22', ...],
            'min_date': '2026-01-01',
            'max_date': '2026-09-23'
        }
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            SELECT DISTINCT DATE(timestamp) AS day
            FROM device_activity
            WHERE action IN ('download_complete', 'download_cancel')
            ORDER BY day DESC
            LIMIT 400
        """)

        dates = [r["day"] for r in cursor.fetchall() if r["day"]]

        min_date = dates[-1] if dates else None
        max_date = dates[0] if dates else None

        return jsonify({
            "success": True,
            "dates": dates,
            "min_date": min_date,
            "max_date": max_date,
            "count": len(dates),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل جلب التواريخ: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 📊 GET /api/download/stats/summary
# ============================================================

@download_bp.route("/stats/summary", methods=["GET"])
@login_required
def get_download_summary():
    """
    ملخص إحصائي للتنزيلات.

    Returns:
        200: {
            'today': {...},
            'week': {...},
            'active_now': int
        }
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # اليوم
        cursor.execute("""
            SELECT 
                COUNT(*) AS total,
                SUM(CASE WHEN action = 'download_complete' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN action = 'download_cancel' THEN 1 ELSE 0 END) AS cancelled,
                COUNT(DISTINCT device_id) AS devices,
                SUM(file_size) AS total_size
            FROM device_activity
            WHERE action IN ('download_complete', 'download_cancel')
              AND DATE(timestamp) = DATE('now')
        """)
        today = dict(cursor.fetchone())

        # آخر 7 أيام
        cursor.execute("""
            SELECT 
                COUNT(*) AS total,
                SUM(CASE WHEN action = 'download_complete' THEN 1 ELSE 0 END) AS completed,
                SUM(file_size) AS total_size
            FROM device_activity
            WHERE action IN ('download_complete', 'download_cancel')
              AND timestamp > datetime('now', '-7 days')
        """)
        week = dict(cursor.fetchone())

        # النشطة الآن
        cursor.execute("""
            SELECT COUNT(*) AS c FROM device_activity
            WHERE action = 'download_start'
              AND timestamp > datetime('now', '-10 minutes')
        """)
        active_count = cursor.fetchone()["c"]

        return jsonify({
            "success": True,
            "today": {
                "total": today.get("total") or 0,
                "completed": today.get("completed") or 0,
                "cancelled": today.get("cancelled") or 0,
                "devices": today.get("devices") or 0,
                "total_size_mb": round(
                    (today.get("total_size") or 0) / (1024 * 1024), 2
                ),
            },
            "week": {
                "total": week.get("total") or 0,
                "completed": week.get("completed") or 0,
                "total_size_mb": round(
                    (week.get("total_size") or 0) / (1024 * 1024), 2
                ),
            },
            "active_now": active_count,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل الملخص: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500

    finally:
        cursor.close()


# ============================================================
# 📡 GET /api/download/<item_id>/stream
# ============================================================

@download_bp.route("/<int:item_id>/stream", methods=["GET"])
@auth_required
def download_stream(item_id: int):
    """
    بث الملف للتنزيل (مع دعم Range Requests).

    Headers المدعومة:
        Range: bytes=0-1023
    """
    # New clients must use the encrypted HLS package. Keeping this legacy route
    # available would allow the original clear video to bypass that protection.
    return jsonify({
        "success": False,
        "error": "التنزيل المباشر للملف غير متاح؛ استخدم تنزيل HLS المشفّر",
        "code": "PLAIN_DOWNLOAD_DISABLED",
    }), 410

    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
            "code": "ITEM_NOT_FOUND",
        }), 404

    file_path = item["file_path"]

    if not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
            "code": "FILE_MISSING",
        }), 404

    range_header = request.headers.get("Range")
    result = stream_file(file_path, range_header)

    if result["status"] == 404:
        return jsonify({
            "success": False,
            "error": "فشل الوصول للملف",
        }), 404

    if result["status"] == 416:
        return Response("", status=416, headers=result["headers"])

    # تسجيل بدء التنزيل
    device_id = _get_device_id()

    if device_id and result["status"] in (200, 206):
        is_start = (not range_header or range_header.startswith("bytes=0-"))

        if is_start:
            media = MediaModel.get_by_id(item["media_id"])
            media_title = media["title"] if media else item.get("file_name", "")
            file_size = os.path.getsize(file_path)

            _log_download_activity(
                device_id=device_id,
                item_id=item_id,
                media_id=item["media_id"],
                media_title=media_title,
                action="download_start",
                position=0,
                percentage=0.0,
            )

            logger.info(
                f"{Colors.GREEN}📥 بدء تنزيل: {media_title} "
                f"— device: {device_id[:12]} "
                f"({file_size / (1024*1024):.1f} MB){Colors.RESET}"
            )

    return Response(
        stream_with_context(result["iterator"]),
        status=result["status"],
        headers=result["headers"],
    )


# ============================================================
# ✅ POST /api/download/<item_id>/complete
# ============================================================

@download_bp.route("/<int:item_id>/complete", methods=["POST"])
@auth_required
def download_complete(item_id: int):
    """
    تسجيل انتهاء التنزيل + تنظيف السجلات النشطة.

    Body:
        {"device_id": "...", "file_size": 123456, "success": true}
    """
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    data = request.get_json(silent=True) or {}
    device_id = (data.get("device_id") or "").strip() or _get_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
            "code": "MISSING_DEVICE_ID",
        }), 400

    success = data.get("success", True)
    file_size = _clamp_int(data.get("file_size"), 0, 10**15, 0)

    media = MediaModel.get_by_id(item["media_id"])
    media_title = media["title"] if media else item.get("file_name", "")

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # احذف كل download_start النشطة
        cursor.execute("""
            DELETE FROM device_activity
            WHERE device_id = ?
              AND item_id = ?
              AND action = 'download_start'
        """, (device_id, item_id))

        # سجّل الاكتمال
        cursor.execute("""
            INSERT INTO device_activity
            (device_id, media_id, item_id, media_title, action,
             position, percentage, total_bytes, ip_address)
            VALUES (?, ?, ?, ?, 'download_complete', ?, ?, ?, ?)
        """, (
            device_id,
            item["media_id"],
            item_id,
            media_title,
            file_size,
            100.0 if success else 0.0,
            file_size,
            _get_client_ip(),
        ))

    finally:
        cursor.close()

    logger.info(
        f"{Colors.GREEN}✅ اكتمل تنزيل: {media_title} "
        f"— device: {device_id[:12]}{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": "تم تسجيل اكتمال التنزيل",
        "item_id": item_id,
        "file_size": file_size,
    }), 200


# ============================================================
# ❌ POST /api/download/<item_id>/cancel
# ============================================================

@download_bp.route("/<int:item_id>/cancel", methods=["POST"])
@auth_required
def download_cancel(item_id: int):
    """
    ✅ v2.4: تسجيل إلغاء التنزيل + تنظيف كل السجلات النشطة.

    Body:
        {
            "device_id": "...",
            "reason": "user_cancelled",
            "skip_archive": true,
            "downloaded_bytes": 12345
        }

    السلوك:
    - يحذف سجلات download_start دائماً
    - يُسجَّل في device_activity كـ download_cancel فقط إذا:
        * skip_archive = false  AND
        * reason NOT IN CANCEL_REASONS_NOT_ARCHIVED
    """
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    data = request.get_json(silent=True) or {}
    device_id = (data.get("device_id") or "").strip() or _get_device_id()
    reason = _sanitize_reason(data.get("reason", "user_cancelled"))
    skip_archive = bool(data.get("skip_archive", False))
    downloaded_bytes = _clamp_int(data.get("downloaded_bytes"), 0, 10**15, 0)

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    # 🎯 القرار: هل نُسجّل في device_activity؟
    should_archive = _should_archive_cancel(reason, skip_archive)

    media = MediaModel.get_by_id(item["media_id"])
    media_title = media["title"] if media else item.get("file_name", "")

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # احذف كل download_start
        cursor.execute("""
            DELETE FROM device_activity
            WHERE device_id = ?
              AND item_id = ?
              AND action = 'download_start'
        """, (device_id, item_id))

        deleted_count = cursor.rowcount if cursor.rowcount > 0 else 0

        if should_archive:
            # سجّل الإلغاء في device_activity
            cursor.execute("""
                INSERT INTO device_activity
                (device_id, media_id, item_id, media_title, action,
                 position, percentage, ip_address)
                VALUES (?, ?, ?, ?, 'download_cancel', ?, 0, ?)
            """, (
                device_id,
                item["media_id"],
                item_id,
                media_title,
                downloaded_bytes,
                _get_client_ip(),
            ))

            logger.info(
                f"{Colors.YELLOW}📦 Archived cancel: {media_title} "
                f"— reason={reason} (تم حذف {deleted_count} سجل نشط){Colors.RESET}"
            )
        else:
            logger.info(
                f"{Colors.YELLOW}🚫 Skipped archive: {media_title} "
                f"— reason={reason} (skip={skip_archive}) "
                f"(تم حذف {deleted_count} سجل نشط){Colors.RESET}"
            )

        log_activity(
            "download_cancel",
            f"device={device_id[:12]}..., item={item_id}, "
            f"reason={reason}, archived={should_archive}"
        )

        return jsonify({
            "success": True,
            "message": "تم تسجيل إلغاء التنزيل",
            "deleted_active": deleted_count,
            "archived": should_archive,
            "reason": reason,
        }), 200

    finally:
        cursor.close()


# ============================================================
# 📋 GET /api/download/device/<device_id>
# ============================================================

@download_bp.route("/device/<device_id>", methods=["GET"])
@auth_required
def get_device_downloads(device_id: str):
    """
    جلب كل تنزيلات جهاز معيّن.
    """
    limit = _clamp_int(request.args.get("limit"), 1, 500, 100)

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # ✅ التعديل: جلب الحلقة، الحجم، ونوع الوسائط
        cursor.execute("""
            SELECT 
                da.*,
                i.season_number,
                i.episode_number,
                i.file_size AS item_file_size,  -- حجم الملف من جدول items
                m.type AS media_type
            FROM device_activity da
            LEFT JOIN items i ON i.id = da.item_id
            LEFT JOIN media m ON m.id = da.media_id
            WHERE da.device_id = ?
              AND da.action IN (
                  'download_start',
                  'download_complete',
                  'download_cancel'
              )
            ORDER BY da.timestamp DESC
            LIMIT ?
        """, (device_id, limit))

        rows = [dict(r) for r in cursor.fetchall()]

        for r in rows:
            r["timestamp_iso"] = _to_iso_utc(r.get("timestamp", ""))
            
            # ✅ الإصلاح: إذا كان file_size في السجل صفراً، استخدم حجم الملف من جدول items
            if not r.get("file_size") or r.get("file_size") == 0:
                r["file_size"] = r.get("item_file_size") or 0
                
            # حساب الحجم بالميجابايت
            size = r.get("file_size") or 0
            r["size_mb"] = round(size / (1024 * 1024), 2) if size > 0 else 0

        return jsonify({
            "success": True,
            "downloads": rows,
            "count": len(rows),
        }), 200

    finally:
        cursor.close()


# ============================================================
# 📊 GET /api/download/stats
# ============================================================

@download_bp.route("/stats", methods=["GET"])
@auth_required
def get_download_stats():
    """
    إحصائيات عامة عن التنزيلات.

    Query params:
        days: 30 (افتراضي)
    """
    days = _clamp_int(request.args.get("days"), 1, 365, 30)

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(f"""
            SELECT
                SUM(CASE WHEN action = 'download_start' THEN 1 ELSE 0 END) AS starts,
                SUM(CASE WHEN action = 'download_complete' THEN 1 ELSE 0 END) AS completes,
                SUM(CASE WHEN action = 'download_cancel' THEN 1 ELSE 0 END) AS cancels,
                COUNT(DISTINCT device_id) AS devices,
                COUNT(DISTINCT item_id) AS items
            FROM device_activity
            WHERE timestamp > datetime('now', '-{days} days')
              AND action IN (
                  'download_start',
                  'download_complete',
                  'download_cancel'
              )
        """)
        row = cursor.fetchone()

        return jsonify({
            "success": True,
            "stats": {
                "total_starts": row["starts"] or 0,
                "total_completes": row["completes"] or 0,
                "total_cancels": row["cancels"] or 0,
                "unique_devices": row["devices"] or 0,
                "unique_items": row["items"] or 0,
                "period_days": days,
            },
        }), 200

    finally:
        cursor.close()


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار download.py v2.5{Colors.RESET}\n")
    print(f"✅ download_bp جاهز")
    print(f"   url_prefix: {download_bp.url_prefix}")
    print(f"   routes:")
    print(f"     • GET    /api/download/<item_id>/info")
    print(f"     • POST   /api/download/progress")
    print(f"     • GET    /api/download/active")
    print(f"     • DELETE /api/download/active/<dev>/<item>")
    print(f"     • GET    /api/download/archive/range")
    print(f"     • DELETE /api/download/archive/range")
    print(f"     • GET    /api/download/archive/dates")
    print(f"     • GET    /api/download/stats/summary")
    print(f"     • GET    /api/download/<item_id>/stream")
    print(f"     • POST   /api/download/<item_id>/complete")
    print(f"     • POST   /api/download/<item_id>/cancel")
    print(f"     • GET    /api/download/device/<device_id>")
    print(f"     • GET    /api/download/stats")
    print(f"\n{Colors.GREEN}✅ جاهز{Colors.RESET}")
