"""
📡 MizPlex — API HLS
======================
نقاط النهاية لتحويل الفيديو إلى HLS للتشغيل السلس.

النقاط:
- GET  /api/hls/<item_id>/playlist.m3u8   ← الملف الرئيسي
- GET  /api/hls/<item_id>/<segment>.ts    ← القطع
- POST /api/hls/<item_id>/prepare         ← تحويل استباقي
- GET  /api/hls/<item_id>/status          ← حالة التحويل
- POST /api/hls/<item_id>/cleanup         ← حذف فوري
- GET  /api/hls/<item_id>/watchers        ← 🆕 قائمة الأجهزة المشاهدة
- GET  /api/hls/stats                     ← إحصائيات (Dashboard)
- POST /api/hls/cleanup-all               ← حذف الكل (Dashboard)

المصادقة:
- @auth_required (Session OR API Token)

🆕 الإصدار 2.0:
- تسجيل الأجهزة التي تشاهد (heartbeat tracking)
- get_watchers endpoint
- cleanup يحذف من _watching أيضاً
"""

import os
import re
import time
import logging

from flask import (
    Blueprint,
    request,
    jsonify,
    Response,
    send_file,
    g,
)

from core.models import ItemModel
from core.hls_manager import get_hls_manager
from api.auth import auth_required
from config import Colors

logger = logging.getLogger("mizplex.api.hls")

hls_bp = Blueprint("hls", __name__, url_prefix="/api/hls")


# ============================================================
# 🧰 أدوات مساعدة
# ============================================================

def _get_client_ip() -> str:
    """جلب IP العميل"""
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.headers.get("X-Real-IP")
        or request.remote_addr
        or "unknown"
    )


def _get_device_id() -> str:
    """
    جلب device_id من الطلب.
    
    المصادر (بالترتيب):
    1. g.device_id (من auth_required)
    2. X-Device-ID header
    3. Query param
    """
    # من g (تم تعبئته في auth_required)
    if hasattr(g, "device_id") and g.device_id:
        return g.device_id

    # من Header
    device_id = request.headers.get("X-Device-ID", "").strip()
    if device_id:
        return device_id

    # من Query
    device_id = request.args.get("device_id", "").strip()
    if device_id:
        return device_id

    return ""


def _get_item_or_404(item_id: int):
    """جلب item أو إرجاع خطأ 404"""
    item = ItemModel.get_by_id(item_id)

    if not item:
        return None, (jsonify({
            "success": False,
            "error": "العنصر غير موجود",
            "code": "ITEM_NOT_FOUND",
        }), 404)

    return item, None


def _check_source_file(item: dict):
    """التحقق من وجود الملف الأصلي"""
    source_path = item.get("file_path")

    if not source_path:
        return None, (jsonify({
            "success": False,
            "error": "مسار الملف غير موجود",
            "code": "NO_FILE_PATH",
        }), 404)

    if not os.path.exists(source_path):
        logger.warning(f"{Colors.YELLOW}⚠️ الملف مفقود: {source_path}{Colors.RESET}")
        return None, (jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
            "code": "FILE_MISSING",
        }), 404)

    return source_path, None


# ============================================================
# 🎬 GET /api/hls/<item_id>/playlist.m3u8
# ============================================================

@hls_bp.route("/<int:item_id>/playlist.m3u8", methods=["GET"])
@auth_required
def get_playlist(item_id: int):
    """
    إرجاع ملف playlist.m3u8.
    
    - إذا التحويل جاهز → يُرجع الملف فوراً
    - إذا جارٍ → ينتظر أول مقطع صالح ثم يرسل القائمة الحية
    - إذا لم يبدأ → يبدأ وينتظر
    - إذا فشل → يُرجع خطأ
    
    🆕 يسجّل device_id في قائمة المشاهدين.
    
    Returns:
        200: playlist.m3u8
        404: item أو ملف غير موجود
        500: فشل التحويل
        504: انتهت المهلة
    """
    item, error = _get_item_or_404(item_id)
    if error:
        return error

    source_path, error = _check_source_file(item)
    if error:
        return error

    manager = get_hls_manager()

    # 🆕 تسجيل الجهاز
    device_id = _get_device_id()
    if device_id:
        manager.register_watching(item_id, device_id)

    # فحص الحالة
    status = manager.get_status(item_id)
    current = status.get("status")
    progressive = request.args.get("progressive") == "1"

    # ─── حالة: failed ───
    if current == "failed":
        return jsonify({
            "success": False,
            "error": "فشل التحويل السابق",
            "code": "CONVERSION_FAILED",
            "details": status.get("error"),
        }), 500

    # ─── حالة: not_started → ابدأ ───
    if current == "not_started":
        logger.info(
            f"{Colors.CYAN}🎬 بدء HLS تلقائي: item={item_id}{Colors.RESET}"
        )
        manager.prepare(item_id, source_path, device_id=device_id)
        current = "converting"

    # ─── حالة: converting → انتظر الجاهزية الكاملة أو أول مقطع حسب العميل ───
    playlist_available = current == "ready"
    if current == "converting":
        logger.info(
            f"{Colors.CYAN}⏳ انتظار أول مقطع HLS: item={item_id} "
            f"— client={_get_client_ip()}{Colors.RESET}"
        )

        max_wait = 120
        start = time.time()

        while time.time() - start < max_wait:
            time.sleep(0.5)

            # 🆕 تحديث التسجيل أثناء الانتظار
            if device_id:
                manager.touch_watching(item_id, device_id)

            status = manager.get_status(item_id)
            current = status.get("status")

            if current == "ready":
                playlist_available = True
                break
            if current == "failed":
                return jsonify({
                    "success": False,
                    "error": "فشل التحويل",
                    "code": "CONVERSION_FAILED",
                    "details": status.get("error"),
                }), 500

            # Progressive clients may start as soon as the first listed segment exists.
            # Legacy clients keep waiting for ENDLIST/full conversion.
            candidate = manager.get_playlist_path(item_id) if progressive else None
            if candidate:
                try:
                    candidate_text = candidate.read_text(encoding="utf-8")
                    for raw_line in candidate_text.splitlines():
                        segment_name = raw_line.strip()
                        if (segment_name.startswith("#") or not segment_name
                                or not re.fullmatch(r"seg_\d{4,}\.ts", segment_name)):
                            continue
                        if manager.get_segment_path(item_id, segment_name):
                            playlist_available = True
                        break
                except OSError:
                    playlist_available = False
                if playlist_available:
                    break

        if not playlist_available:
            return jsonify({
                "success": False,
                "error": f"انتهت المهلة ({max_wait}s)",
                "code": "TIMEOUT",
                "progress": status.get("progress", 0),
            }), 504

    # ─── أرسل القائمة الحالية (قد تكون حية أثناء التحويل) ───
    playlist_path = manager.get_playlist_path(item_id)

    if not playlist_path:
        return jsonify({
            "success": False,
            "error": "الملف لم يُنشأ",
            "code": "PLAYLIST_MISSING",
        }), 500

    try:
        content = playlist_path.read_text(encoding="utf-8")

        logger.debug(
            f"{Colors.GREEN}▶️ HLS playlist: item={item_id} "
            f"— {len(content)} bytes{Colors.RESET}"
        )

        return Response(
            content,
            status=200,
            headers={
                "Content-Type": "application/vnd.apple.mpegurl",
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Access-Control-Allow-Origin": "*",
            },
        )

    except OSError as exc:
        logger.error(f"❌ فشل قراءة playlist: {exc}")
        return jsonify({
            "success": False,
            "error": "فشل قراءة الملف",
        }), 500


# ============================================================
# 📦 GET /api/hls/<item_id>/<segment>
# ============================================================

@hls_bp.route("/<int:item_id>/<segment>", methods=["GET"])
@auth_required
def get_segment(item_id: int, segment: str):
    """
    إرجاع قطعة .ts.
    
    الاسم يجب أن يطابق: seg_XXXX.ts
    
    Returns:
        200: ملف .ts
        404: القطعة غير موجودة
        400: اسم غير صالح
    """
    if not segment.endswith(".ts"):
        return jsonify({
            "success": False,
            "error": "اسم قطعة غير صالح",
        }), 400

    manager = get_hls_manager()

    segment_path = manager.get_segment_path(item_id, segment)

    if not segment_path:
        logger.debug(f"⚠️ قطعة مفقودة: item={item_id}, seg={segment}")
        return jsonify({
            "success": False,
            "error": "القطعة غير موجودة",
            "code": "SEGMENT_NOT_FOUND",
        }), 404

    try:
        return send_file(
            str(segment_path),
            mimetype="video/mp2t",
            as_attachment=False,
            conditional=True,
            max_age=3600,
        )
    except OSError as exc:
        logger.error(f"❌ فشل إرسال قطعة: {exc}")
        return jsonify({
            "success": False,
            "error": "فشل قراءة القطعة",
        }), 500


@hls_bp.route("/<int:item_id>/key", methods=["GET"])
@auth_required
def get_hls_key(item_id: int):
    """Serve the AES-128 HLS key only to authenticated clients."""
    key_path = get_hls_manager().get_key_path(item_id)
    if not key_path:
        return jsonify({
            "success": False,
            "error": "مفتاح التشفير غير متاح",
            "code": "HLS_KEY_NOT_FOUND",
        }), 404

    try:
        return send_file(
            str(key_path),
            mimetype="application/octet-stream",
            as_attachment=False,
            max_age=0,
            conditional=False,
        )
    except OSError as exc:
        logger.error(f"❌ فشل إرسال مفتاح HLS: {exc}")
        return jsonify({"success": False, "error": "فشل قراءة المفتاح"}), 500


@hls_bp.route("/<int:item_id>/touch", methods=["POST"])
@auth_required
def touch_hls_download(item_id: int):
    """Keep temporary encrypted HLS assets alive during offline downloads."""
    device_id = _get_device_id()
    if device_id:
        get_hls_manager().touch_watching(item_id, device_id)
    return jsonify({"success": True}), 200


# ============================================================
# 🚀 POST /api/hls/<item_id>/prepare
# ============================================================

@hls_bp.route("/<int:item_id>/prepare", methods=["POST"])
@auth_required
def prepare_hls(item_id: int):
    """
    بدء التحويل استباقياً (بدون انتظار).
    
    يُستخدم من MediaDetailActivity عند فتح التفاصيل،
    بحيث يكون التحويل جاهزاً قبل ضغط Play.
    
    🆕 يسجّل device_id في قائمة المشاهدين.
    
    Returns:
        200: بدأ التحويل أو جاهز مسبقاً
        404: item غير موجود
        500: خطأ
    """
    item, error = _get_item_or_404(item_id)
    if error:
        return error

    source_path, error = _check_source_file(item)
    if error:
        return error

    manager = get_hls_manager()

    # 🆕 device_id
    device_id = _get_device_id()

    result = manager.prepare(
        item_id,
        source_path,
        device_id=device_id if device_id else None,
    )

    logger.info(
        f"{Colors.CYAN}🚀 prepare: item={item_id} → {result['status']}"
        f"{Colors.RESET}"
    )

    return jsonify({
        "success": result["status"] not in ("error",),
        "status": result["status"],
        "message": result["message"],
        "item_id": item_id,
    }), 200 if result["status"] != "error" else 500


# ============================================================
# 📊 GET /api/hls/<item_id>/status
# ============================================================

@hls_bp.route("/<int:item_id>/status", methods=["GET"])
@auth_required
def get_hls_status(item_id: int):
    """
    حالة التحويل لـ item_id.
    
    🆕 يعرض أيضاً قائمة الأجهزة المشاهدة.
    
    Returns:
        200: {
            'success': True,
            'item_id': int,
            'status': 'not_started' | 'converting' | 'ready' | 'failed',
            'progress': int (0-100),
            'error': str | None,
            'playlist_url': str | None,
            'watchers': [{'device_id': str, 'age_seconds': int}, ...]
        }
    """
    manager = get_hls_manager()
    status = manager.get_status(item_id)

    playlist_url = None
    if status["status"] == "ready":
        playlist_url = f"/api/hls/{item_id}/playlist.m3u8"

    return jsonify({
        "success": True,
        "item_id": item_id,
        "status": status["status"],
        "progress": status["progress"],
        "error": status.get("error"),
        "playlist_url": playlist_url,
        "started_at": status.get("started_at"),
        "finished_at": status.get("finished_at"),
        "watchers": status.get("watchers", []),
    }), 200


# ============================================================
# 🆕 GET /api/hls/<item_id>/watchers
# ============================================================

@hls_bp.route("/<int:item_id>/watchers", methods=["GET"])
@auth_required
def get_watchers(item_id: int):
    """
    🆕 قائمة الأجهزة التي تشاهد هذا العنصر.
    
    Returns:
        200: {
            'success': True,
            'item_id': int,
            'watchers': [
                {
                    'device_id': str,
                    'last_heartbeat': float,
                    'age_seconds': int,
                    'is_active': bool
                }
            ],
            'count': int,
            'has_active': bool
        }
    """
    manager = get_hls_manager()
    watchers = manager.get_watchers(item_id)

    # إضافة is_active
    for w in watchers:
        w["is_active"] = w["age_seconds"] < 120

    has_active = any(w["is_active"] for w in watchers)

    return jsonify({
        "success": True,
        "item_id": item_id,
        "watchers": watchers,
        "count": len(watchers),
        "has_active": has_active,
    }), 200


# ============================================================
# 🧹 POST /api/hls/<item_id>/cleanup
# ============================================================

@hls_bp.route("/<int:item_id>/cleanup", methods=["POST"])
@auth_required
def cleanup_hls(item_id: int):
    """
    حذف فوري لمجلد item_id.
    
    يُستخدم من PlayerActivity عند إغلاق المشغل.
    🆕 يحذف أيضاً من قائمة المشاهدين.
    
    Returns:
        200: نجاح (حتى لو لم يكن موجوداً)
    """
    manager = get_hls_manager()

    device_id = _get_device_id()

    # 🆕 إذا device_id معيّن → أزل فقط هذا الجهاز
    # (لكن الحذف الفعلي نُفّذه على مستوى item)
    # في حالة cleanup من التطبيق، نريد حذف كل item

    deleted = manager.cleanup(item_id)

    if deleted:
        logger.info(
            f"{Colors.YELLOW}🧹 cleanup: item={item_id} "
            f"— {_get_client_ip()}"
            + (f" (device={device_id[:12]}...)" if device_id else "")
            + f"{Colors.RESET}"
        )

    return jsonify({
        "success": True,
        "item_id": item_id,
        "deleted": deleted,
        "message": "تم الحذف" if deleted else "لم يكن موجوداً",
    }), 200


# ============================================================
# 📊 GET /api/hls/stats
# ============================================================

@hls_bp.route("/stats", methods=["GET"])
@auth_required
def hls_stats():
    """
    إحصائيات HLS (للواجهة).
    
    Returns:
        200: إحصائيات كاملة
    """
    manager = get_hls_manager()
    stats = manager.get_stats()

    return jsonify({
        "success": True,
        "stats": stats,
    }), 200


# ============================================================
# 🧹 POST /api/hls/cleanup-all
# ============================================================

@hls_bp.route("/cleanup-all", methods=["POST"])
@auth_required
def cleanup_all_hls():
    """
    حذف كل مجلدات HLS (للمشرف).
    
    ⚠️ يُستخدم فقط من Dashboard.
    
    Returns:
        200: عدد المجلدات المحذوفة
    """
    manager = get_hls_manager()
    count = manager.cleanup_all()

    logger.warning(
        f"{Colors.YELLOW}🧹 cleanup-all: {count} مجلد "
        f"— {_get_client_ip()}{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "deleted": count,
        "message": f"تم حذف {count} مجلد",
    }), 200


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(
        level=_logging.INFO,
        format="%(message)s",
    )

    print(f"{Colors.BOLD}🧪 اختبار api/hls.py{Colors.RESET}\n")

    print(f"✅ hls_bp جاهز")
    print(f"   url_prefix: {hls_bp.url_prefix}")
    print(f"   routes:")
    print(f"     • GET  /api/hls/<item_id>/playlist.m3u8")
    print(f"     • GET  /api/hls/<item_id>/<segment>")
    print(f"     • POST /api/hls/<item_id>/prepare")
    print(f"     • GET  /api/hls/<item_id>/status")
    print(f"     • GET  /api/hls/<item_id>/watchers  🆕")
    print(f"     • POST /api/hls/<item_id>/cleanup")
    print(f"     • GET  /api/hls/stats")
    print(f"     • POST /api/hls/cleanup-all")

    print(f"\n{Colors.GREEN}✅ جاهز{Colors.RESET}")
