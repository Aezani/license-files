"""
📊 MizPlex — API تقدم المشاهدة
=================================
مسؤول عن:
- حفظ مكان التوقف (last_position) لكل جهاز
- تعليم الحلقة كمُشاهدة (watched)
- جلب تقدم جهاز معيّن على وسائط محددة
- "متابعة المشاهدة" لجهاز معيّن (Continue Watching)
- حذف تقدم جهاز
- إحصائيات المشاهدة

المفهوم:
كل جهاز (Android) له device_id (ANDROID_ID).
كل جهاز يحفظ تقدمه بشكل مستقل تماماً.
لا حاجة لحساب مستخدم — فقط بصمة الجهاز.

✅ الإصدار 2.0:
- 🆕 السماح بالتراجع: watched=true → watched=false مسموح
   إذا last_position < 95% من مدة الحلقة
   (المستخدم يريد إعادة المشاهدة من البداية)
- 🆕 حساب total_duration تلقائياً من Item
- 🆕 منع فقدان Progress بعد إعادة المشاهدة
"""

import logging

from flask import Blueprint, request, jsonify

from core.models import ProgressModel, ItemModel, MediaModel
from core.database import log_activity
from config import Colors

logger = logging.getLogger("mizplex.api.progress")

progress_bp = Blueprint("progress", __name__, url_prefix="/api/progress")


# ============================================================
# 🔢 ثوابت
# ============================================================

# نسبة الإكمال التي تُعتبر watched=true تلقائياً
WATCHED_THRESHOLD = 0.95  # 95%


# ============================================================
# 🧰 Helpers
# ============================================================

def _get_item_duration(item_id: int) -> int:
    """
    ✅ v3.0: جلب مدة العنصر بالثواني.

    الأولوية:
      1. DB (سرعة)
      2. ffprobe (دقة) + cache في DB
    """
    import os
    import subprocess

    try:
        item = ItemModel.get_by_id(item_id)
        if not item:
            return 0

        # 1) من DB
        duration = item.get("duration") or 0
        try:
            duration = int(duration)
            if duration > 0:
                return duration
        except (ValueError, TypeError):
            duration = 0

        # 2) من ffprobe (fallback)
        file_path = item.get("file_path")
        if not file_path or not os.path.exists(file_path):
            return 0

        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    file_path,
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )

            duration_str = (result.stdout or "").strip()
            if duration_str:
                duration = int(float(duration_str))

                # Cache في DB
                try:
                    from core.database import get_db_connection
                    conn = get_db_connection()
                    cursor = conn.cursor()
                    cursor.execute(
                        "UPDATE items SET duration = ? WHERE id = ?",
                        (duration, item_id),
                    )
                    cursor.close()
                except Exception:
                    pass

                return duration
        except Exception:
            pass

        return 0
    except Exception:
        return 0


def _compute_final_watched(
    requested_watched: bool,
    last_position: int,
    duration: int,
    existing_watched: bool,
) -> bool:
    """
    ✅ v2.0: تحديد قيمة watched النهائية.

    القواعد:
    1. إذا last_position >= 95% من المدة → watched=true
    2. إذا last_position < 95%:
       - إذا كان existing_watched=true و requested_watched=false
         → اسمح بالتراجع (watched=false) ← 🆕 v2.0
       - إذا existing_watched=false → احتفظ بـ requested_watched
    3. إذا duration=0 (غير معروفة) → استخدم requested_watched مباشرة

    Args:
        requested_watched: القيمة المُرسلة من التطبيق
        last_position: آخر موضع بالثواني
        duration: مدة العنصر بالثواني (0 = غير معروفة)
        existing_watched: قيمة watched الحالية في DB

    Returns:
        watched النهائية (True/False)
    """
    # الحالة 1: duration غير معروفة → احترم الطلب
    if duration <= 0:
        return requested_watched

    # الحالة 2: الموضع >= 95% → watched=true
    completion_ratio = last_position / duration
    if completion_ratio >= WATCHED_THRESHOLD:
        return True

    # الحالة 3: الموضع < 95%
    # 🆕 v2.0: اسمح بالتراجع من true → false
    # (المستخدم يعيد المشاهدة من البداية)
    if existing_watched and not requested_watched:
        # تراجع مسموح
        return False

    # الحالة 4: احترم طلب التطبيق
    return requested_watched


# ============================================================
# 📥 POST /api/progress — حفظ تقدم المشاهدة
# ============================================================

@progress_bp.route("", methods=["POST"])
def save_progress():
    """
    حفظ تقدم المشاهدة لجهاز.

    Body (JSON):
        {
            "device_id": "abc123def456",
            "item_id": 42,
            "last_position": 340,     # بالثواني
            "watched": false           # اختياري (افتراضي false)
        }

    ✅ v2.0:
    - يحسب watched تلقائياً إذا last_position >= 95%
    - يسمح بالتراجع من watched=true → false
      عندما last_position < 95%
      (لإعادة المشاهدة من البداية)

    Returns:
        200: نجاح
        400: بيانات ناقصة
        404: العنصر غير موجود
    """
    data = request.get_json(silent=True) or {}

    device_id = (data.get("device_id") or "").strip()
    item_id = data.get("item_id")
    last_position = data.get("last_position", 0)
    requested_watched = bool(data.get("watched", False))

    # التحقق
    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
            "code": "MISSING_DEVICE_ID",
        }), 400

    if item_id is None:
        return jsonify({
            "success": False,
            "error": "item_id مطلوب",
            "code": "MISSING_ITEM_ID",
        }), 400

    try:
        item_id = int(item_id)
        last_position = max(0, int(last_position))
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "item_id و last_position يجب أن يكونا أرقاماً",
            "code": "INVALID_TYPES",
        }), 400

    # التحقق من وجود العنصر
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
            "code": "ITEM_NOT_FOUND",
        }), 404

    # ✅ v2.0: احسب watched النهائية
    duration = _get_item_duration(item_id)

    # اجلب القيمة الحالية
    existing = ProgressModel.get(device_id, item_id)
    existing_watched = bool(existing.get("watched", 0)) if existing else False

    final_watched = _compute_final_watched(
        requested_watched=requested_watched,
        last_position=last_position,
        duration=duration,
        existing_watched=existing_watched,
    )

    # ✅ v2.0: إذا watched=true، صفّر last_position
    # (لا حاجة لتخزين موضع لحلقة مكتملة)
    if final_watched:
        final_position = 0
    else:
        final_position = last_position

    # الحفظ
    ProgressModel.upsert(
        device_id=device_id,
        item_id=item_id,
        last_position=final_position,
        watched=1 if final_watched else 0,
    )

    # ✅ v3.0: logging تفصيلي
    logger.info(
        f"📊 progress: item={item_id} "
        f"req(watched={requested_watched}, pos={last_position}) "
        f"dur={duration} "
        f"existing(watched={existing_watched}) "
        f"→ final(watched={final_watched}, pos={final_position})"
    )

    return jsonify({
        "success": True,
        "message": "تم حفظ التقدم",
        "progress": {
            "device_id": device_id,
            "item_id": item_id,
            "last_position": final_position,
            "watched": final_watched,
            "duration": duration,
        },
    }), 200


# ============================================================
# 📤 GET /api/progress — جلب تقدم جهاز
# ============================================================

@progress_bp.route("", methods=["GET"])
def get_progress():
    """
    جلب تقدم جهاز.

    Query params:
        device_id: بصمة الجهاز (مطلوب)
        item_id: عنصر محدد (اختياري)
        media_id: كل تقدم جهاز على وسائط (اختياري)

    Returns:
        200: التقدم
        400: بيانات ناقصة
    """
    device_id = (request.args.get("device_id") or "").strip()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    item_id = request.args.get("item_id", type=int)
    media_id = request.args.get("media_id", type=int)

    # حالة 1: عنصر محدد
    if item_id:
        progress = ProgressModel.get(device_id, item_id)
        return jsonify({
            "success": True,
            "progress": progress or {
                "device_id": device_id,
                "item_id": item_id,
                "last_position": 0,
                "watched": 0,
            },
        }), 200

    # حالة 2: كل تقدم الجهاز على وسائط
    if media_id:
        progresses = ProgressModel.get_by_device(device_id, media_id=media_id)
        return jsonify({
            "success": True,
            "progress": progresses,
            "count": len(progresses),
        }), 200

    # حالة 3: كل تقدم الجهاز
    progresses = ProgressModel.get_by_device(device_id)
    return jsonify({
        "success": True,
        "progress": progresses,
        "count": len(progresses),
    }), 200


# ============================================================
# ✅ POST /api/progress/watched — تعليم كمُشاهد
# ============================================================

@progress_bp.route("/watched", methods=["POST"])
def mark_watched():
    """
    تعليم عنصر كمُشاهد.

    Body (JSON):
        {"device_id": "...", "item_id": 42}

    ✅ v2.0: يصفّر last_position أيضاً

    Returns:
        200: نجاح
        400: بيانات ناقصة
    """
    data = request.get_json(silent=True) or {}

    device_id = (data.get("device_id") or "").strip()
    item_id = data.get("item_id")

    if not device_id or item_id is None:
        return jsonify({
            "success": False,
            "error": "device_id و item_id مطلوبان",
        }), 400

    try:
        item_id = int(item_id)
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "item_id يجب أن يكون رقماً",
        }), 400

    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    ProgressModel.mark_watched(device_id, item_id)

    logger.debug(
        f"{Colors.GREEN}✅ watched: device={device_id[:8]}... item={item_id}{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": "تم تعليم العنصر كمُشاهد",
    }), 200


# ============================================================
# 🎬 GET /api/progress/continue — متابعة المشاهدة
# ============================================================

@progress_bp.route("/continue", methods=["GET"])
def continue_watching():
    """
    قائمة "متابعة المشاهدة" لجهاز — العناصر التي بدأ مشاهدتها ولم تُكمل.

    ✅ v2.0:
    - يستخدم مدة الحلقة الحقيقية لحساب النسبة (بدل 2700 ثابتة)
    - يحسب النسبة بدقة
    - يحفظ progress_percent من DB

    Query params:
        device_id: بصمة الجهاز (مطلوب)
        limit: عدد العناصر (افتراضي 10)

    Returns:
        200: {'items': [...], 'count': int}
    """
    device_id = (request.args.get("device_id") or "").strip()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    limit = request.args.get("limit", type=int, default=10)
    limit = max(1, min(limit, 50))

    items = ProgressModel.get_continue_watching(device_id, limit=limit)

    # ✅ v2.0: إضافة progress_percent بدقة
    for item in items:
        item_id = item.get("item_id")
        last_position = item.get("last_position") or 0

        if last_position <= 0:
            item["progress_percent"] = 0
            continue

        # جلب مدة الحلقة الحقيقية
        duration = _get_item_duration(item_id)

        if duration > 0:
            # ✅ حساب دقيق
            percent = int((last_position / duration) * 100)
        else:
            # ⚠️ fallback: افتراض 45 دقيقة
            percent = int((last_position / 2700) * 100)

        # clamp 0-99 (لأن 100% = مكتمل ولا يجب أن يظهر)
        item["progress_percent"] = max(0, min(99, percent))

        # أضف duration
        item["duration"] = duration

    return jsonify({
        "success": True,
        "items": items,
        "count": len(items),
    }), 200


# ============================================================
# 🗑️ DELETE /api/progress — حذف تقدم جهاز
# ============================================================

@progress_bp.route("", methods=["DELETE"])
def delete_progress():
    """
    حذف تقدم جهاز.

    Query params:
        device_id: بصمة الجهاز (مطلوب)
        item_id: عنصر محدد (اختياري)
                 - إذا مُرر: يُحذف التقدم لهذا العنصر فقط
                 - إذا لم يُمرر: يُحذف كل تقدم الجهاز

    Returns:
        200: نجاح
    """
    device_id = (request.args.get("device_id") or "").strip()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    item_id = request.args.get("item_id", type=int)

    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        if item_id:
            cursor.execute(
                "DELETE FROM device_progress WHERE device_id = ? AND item_id = ?",
                (device_id, item_id),
            )
            message = f"تم حذف تقدم الجهاز على العنصر {item_id}"
        else:
            cursor.execute(
                "DELETE FROM device_progress WHERE device_id = ?",
                (device_id,),
            )
            message = "تم حذف كل تقدم الجهاز"

        deleted = cursor.rowcount if cursor.rowcount > 0 else 0

        log_activity("progress_delete", f"device={device_id[:8]}, deleted={deleted}")

        return jsonify({
            "success": True,
            "message": message,
            "deleted": deleted,
        }), 200

    finally:
        cursor.close()


# ============================================================
# 📊 GET /api/progress/stats — إحصائيات
# ============================================================

@progress_bp.route("/stats", methods=["GET"])
def progress_stats():
    """
    إحصائيات عامة عن تقدم المشاهدة.

    Query params:
        device_id: حساب لجهاز محدد (اختياري)

    Returns:
        200: إحصائيات
    """
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        device_id = (request.args.get("device_id") or "").strip()

        stats = {
            "total_devices": 0,
            "total_records": 0,
            "watched_count": 0,
            "in_progress_count": 0,
        }

        # إجمالي الأجهزة الفريدة
        cursor.execute("SELECT COUNT(DISTINCT device_id) AS c FROM device_progress")
        row = cursor.fetchone()
        stats["total_devices"] = row["c"] if row else 0

        # استعلامات حسب الفلتر
        if device_id:
            cursor.execute(
                "SELECT COUNT(*) AS c FROM device_progress WHERE device_id = ?",
                (device_id,),
            )
            row = cursor.fetchone()
            stats["total_records"] = row["c"] if row else 0

            cursor.execute(
                "SELECT COUNT(*) AS c FROM device_progress WHERE device_id = ? AND watched = 1",
                (device_id,),
            )
            row = cursor.fetchone()
            stats["watched_count"] = row["c"] if row else 0

            cursor.execute(
                "SELECT COUNT(*) AS c FROM device_progress WHERE device_id = ? AND watched = 0 AND last_position > 0",
                (device_id,),
            )
            row = cursor.fetchone()
            stats["in_progress_count"] = row["c"] if row else 0
        else:
            cursor.execute("SELECT COUNT(*) AS c FROM device_progress")
            row = cursor.fetchone()
            stats["total_records"] = row["c"] if row else 0

            cursor.execute("SELECT COUNT(*) AS c FROM device_progress WHERE watched = 1")
            row = cursor.fetchone()
            stats["watched_count"] = row["c"] if row else 0

            cursor.execute(
                "SELECT COUNT(*) AS c FROM device_progress WHERE watched = 0 AND last_position > 0"
            )
            row = cursor.fetchone()
            stats["in_progress_count"] = row["c"] if row else 0

        return jsonify({
            "success": True,
            "stats": stats,
        }), 200

    finally:
        cursor.close()


# ============================================================
# 🔄 POST /api/progress/sync — مزامنة دفعة تقدمات
# ============================================================

@progress_bp.route("/sync", methods=["POST"])
def sync_progress():
    """
    مزامنة دفعة من التقدمات (مفيد عند عودة التطبيق للاتصال).

    Body (JSON):
        {
            "device_id": "...",
            "progress": [
                {"item_id": 1, "last_position": 120, "watched": false},
                {"item_id": 2, "last_position": 0, "watched": true}
            ]
        }

    ✅ v2.0: يستخدم نفس منطق save_progress (مع السماح بالتراجع)

    Returns:
        200: {'saved': int, 'failed': int}
    """
    data = request.get_json(silent=True) or {}

    device_id = (data.get("device_id") or "").strip()
    progress_list = data.get("progress") or []

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    if not isinstance(progress_list, list):
        return jsonify({
            "success": False,
            "error": "progress يجب أن يكون قائمة",
        }), 400

    saved = 0
    failed = 0

    for entry in progress_list:
        try:
            item_id = int(entry.get("item_id"))
            last_position = max(0, int(entry.get("last_position", 0)))
            requested_watched = bool(entry.get("watched", False))

            # ✅ v2.0: احسب watched النهائية
            duration = _get_item_duration(item_id)

            existing = ProgressModel.get(device_id, item_id)
            existing_watched = bool(existing.get("watched", 0)) if existing else False

            final_watched = _compute_final_watched(
                requested_watched=requested_watched,
                last_position=last_position,
                duration=duration,
                existing_watched=existing_watched,
            )

            # إذا watched=true، صفّر last_position
            if final_watched:
                final_position = 0
            else:
                final_position = last_position

            ProgressModel.upsert(
                device_id=device_id,
                item_id=item_id,
                last_position=final_position,
                watched=1 if final_watched else 0,
            )
            saved += 1
        except (ValueError, TypeError):
            failed += 1

    logger.info(
        f"{Colors.GREEN}🔄 sync: device={device_id[:8]}... محفوظ={saved}, فشل={failed}{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "saved": saved,
        "failed": failed,
    }), 200