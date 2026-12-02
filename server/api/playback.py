"""
🎯 MizPlex — API Playback
===========================
- استقبال قدرات الأجهزة (Client Capabilities)
- قرار التشغيل الموحّد (Direct Play / Direct Stream / Transcode)
- استعلام عن قرار سابق
- 🆕 الترجمات ضمن قرار التشغيل

Endpoints:
- POST /api/playback/capabilities             ← استقبال قدرات
- POST /api/playback/decide/<item_id>         ← قرار التشغيل
- GET  /api/playback/decision/<item_id>       ← استعلام
- GET  /api/playback/capabilities/<device_id> ← للوحة السيرفر

✅ الإصدار 1.1:
- 🆕 الترجمات في استجابة decide_playback
- 🆕 _build_subtitles_payload() helper
- 🆕 يظهر subtitles_count في كل الحالات (نجاح / فشل / fallback)

✅ الإصدار 1.0:
- Client Capabilities
- Playback Decision
- Session Management
"""

import os
import logging

from flask import Blueprint, request, jsonify, g

from core.models import ItemModel, MediaModel
from core.direct_play import analyze_media, PlayMode
from core.client_capabilities import ClientCapabilities
from core.subtitles import detect_subtitles
from api.auth import auth_required
from config import Colors

logger = logging.getLogger("mizplex.api.playback")

playback_bp = Blueprint(
    "playback",
    __name__,
    url_prefix="/api/playback",
)


# ═══════════════════════════════════════════════════════════════
# 🧰 Helpers
# ═══════════════════════════════════════════════════════════════

def _get_device_id() -> str:
    """جلب device_id من الطلب."""
    if hasattr(g, "device_id") and g.device_id:
        return g.device_id

    return (
        request.headers.get("X-Device-ID", "").strip()
        or request.args.get("device_id", "").strip()
        or ""
    )


def _get_client_ip() -> str:
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.headers.get("X-Real-IP")
        or request.remote_addr
        or "unknown"
    )


def _build_subtitles_payload(item_id: int, file_path: str) -> list:
    """
    🆕 بناء قائمة الترجمات الجاهزة للإرسال.

    Args:
        item_id: معرف العنصر
        file_path: مسار ملف الفيديو

    Returns:
        list of dicts جاهزة للـ JSON response
    """
    try:
        detected = detect_subtitles(file_path)
    except Exception as exc:
        logger.warning(f"⚠️ فشل اكتشاف الترجمات: {exc}")
        return []

    result = []

    for idx, sub in enumerate(detected):
        label = sub.get("language_name") or "ترجمة"

        if sub.get("is_forced"):
            label += " (إجباري)"
        if sub.get("is_sdh"):
            label += " (SDH)"
        if sub.get("language") == "und":
            label = sub.get("filename") or f"ترجمة {idx + 1}"

        result.append({
            "index": idx,
            "language": sub.get("language", "und"),
            "language_name": sub.get("language_name", "غير محددة"),
            "language_name_en": sub.get("language_name_en", "Undetermined"),
            "label": label,
            "is_default": bool(sub.get("is_default", False)),
            "is_forced": bool(sub.get("is_forced", False)),
            "is_sdh": bool(sub.get("is_sdh", False)),
            "filename": sub.get("filename", ""),
            "format": "vtt",
            "url": f"/api/stream/{item_id}/subtitles/{idx}",
        })

    return result


# ═══════════════════════════════════════════════════════════════
# 📱 POST /api/playback/capabilities
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/capabilities", methods=["POST"])
@auth_required
def post_capabilities():
    """
    استقبال قدرات الجهاز من التطبيق.

    Body (JSON):
        {
            "device_id": "...",
            "containers": [".mp4", ".mkv"],
            "video_codecs": ["h264", "hevc"],
            "audio_codecs": ["aac", "ac3"],
            "max_width": 1920,
            "max_height": 1080,
            "max_bitrate_kbps": 20000,
            "hdr_support": false,
            "max_h264_profile": "high",
            "max_h264_level": "4.1",
            "max_audio_channels": 2,
            "bit_depth": 8,
            "device_tier": "mid",
            "device_model": "Samsung Galaxy S24",
            "android_version": 14,
            "exoplayer_version": "1.2.1"
        }

    Returns:
        200: {'success': True, 'saved': True}
        400: بيانات ناقصة
    """
    data = request.get_json(silent=True) or {}

    device_id = data.get("device_id") or _get_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
            "code": "MISSING_DEVICE_ID",
        }), 400

    try:
        caps = ClientCapabilities.from_dict(data)
    except Exception as exc:
        logger.error(f"❌ فشل تحليل capabilities: {exc}")
        return jsonify({
            "success": False,
            "error": f"بيانات capabilities غير صحيحة: {exc}",
            "code": "INVALID_CAPABILITIES",
        }), 400

    from core.models import ClientCapabilitiesModel

    saved = ClientCapabilitiesModel.save(device_id, caps)

    if not saved:
        return jsonify({
            "success": False,
            "error": "فشل حفظ capabilities",
            "code": "SAVE_FAILED",
        }), 500

    logger.info(
        f"{Colors.GREEN}🎯 capabilities: "
        f"{device_id[:12]}... [{caps.device_tier}] "
        f"{caps.get_display_summary()}"
        f"{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "saved": True,
        "device_id": device_id,
        "device_tier": caps.device_tier,
        "summary": caps.get_display_summary(),
    }), 200


# ═══════════════════════════════════════════════════════════════
# 🎯 POST /api/playback/decide/<item_id>
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/decide/<int:item_id>", methods=["POST", "GET"])
@auth_required
def decide_playback(item_id: int):
    """
    القرار الموحّد: كيف يُشغَّل هذا الفيديو على هذا الجهاز؟

    الرد يحتوي:
        - mode: direct_play | direct_stream | transcode
        - stream_url: الرابط الجاهز للتشغيل
        - reason: شرح مختصر
        - تفاصيل الملف والقدرات
        - 🆕 subtitles: قائمة الترجمات المتاحة
        - 🆕 subtitles_count: عددها

    Returns:
        200: قرار التشغيل
        404: item أو ملف غير موجود
        500: خطأ
    """
    # ─── 1. جلب item ───
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
            "code": "ITEM_NOT_FOUND",
        }), 404

    file_path = item.get("file_path", "")
    if not file_path or not os.path.exists(file_path):
        logger.warning(f"{Colors.YELLOW}⚠️ ملف مفقود: {file_path}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
            "code": "FILE_MISSING",
        }), 404

    # ─── 2. جلب قدرات الجهاز ───
    device_id = _get_device_id()

    from core.models import ClientCapabilitiesModel

    if device_id:
        caps = ClientCapabilitiesModel.get_or_default(device_id)
    else:
        caps = ClientCapabilities.default_android()

    # ─── 3. فحص الملف ───
    try:
        analysis = analyze_media(file_path, caps)
    except Exception as exc:
        logger.error(f"❌ فشل analyze_media: {exc}")

        # 🆕 الترجمات في حالة الفشل
        subtitles = _build_subtitles_payload(item_id, file_path)

        # Fallback: HLS
        return jsonify({
            "success": True,
            "item_id": item_id,
            "mode": PlayMode.TRANSCODE,
            "stream_url": f"/api/hls/{item_id}/playlist.m3u8",
            "reason": f"فشل الفحص: {str(exc)[:100]}",
            "device_id": device_id,
            "device_tier": caps.device_tier,
            # 🆕
            "subtitles": subtitles,
            "subtitles_count": len(subtitles),
        }), 200

    # ─── 4. بناء الـ URL المناسب ───
    mode = analysis.get("mode", PlayMode.TRANSCODE)

    if mode == PlayMode.TRANSCODE:
        stream_url = f"/api/hls/{item_id}/playlist.m3u8"
    elif mode == PlayMode.DIRECT_STREAM:
        stream_url = f"/api/stream/{item_id}/remux"
    else:
        stream_url = f"/api/stream/{item_id}"

    # ─── 5. Log ───
    media = MediaModel.get_by_id(item.get("media_id"))
    media_title = media.get("title") if media else "?"

    logger.info(
        f"{Colors.CYAN}🎯 decide: [{device_id[:12] if device_id else 'default'}] "
        f"item={item_id} «{media_title}» "
        f"→ {mode} ({analysis.get('reason', '')[:60]})"
        f"{Colors.RESET}"
    )

    # 🆕 ─── 6. الترجمات ───
    subtitles = _build_subtitles_payload(item_id, file_path)

    # ─── 7. الرد ───
    return jsonify({
        "success": True,
        "item_id": item_id,
        "mode": mode,
        "stream_url": stream_url,
        "reason": analysis.get("reason", ""),
        "container": analysis.get("container", ""),
        "video_codec": analysis.get("video_codec", ""),
        "audio_codec": analysis.get("audio_codec", ""),
        "duration": analysis.get("duration", 0),
        "file_size": analysis.get("file_size", 0),
        "warnings": analysis.get("warnings", []),

        # 🆕 الترجمات
        "subtitles": subtitles,
        "subtitles_count": len(subtitles),

        # قدرات الجهاز (للتشخيص)
        "device_id": device_id,
        "device_tier": caps.device_tier,
        "device_summary": caps.get_display_summary(),
    }), 200


# ═══════════════════════════════════════════════════════════════
# 🔍 GET /api/playback/decision/<item_id>
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/decision/<int:item_id>", methods=["GET"])
@auth_required
def get_decision(item_id: int):
    """استعلام (نفس decide لكن GET صريح)."""
    return decide_playback(item_id)


# ═══════════════════════════════════════════════════════════════
# 📱 GET /api/playback/capabilities/<device_id>
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/capabilities/<device_id>", methods=["GET"])
@auth_required
def get_capabilities(device_id: str):
    """جلب قدرات جهاز محدد (للوحة)."""
    from core.models import ClientCapabilitiesModel

    caps = ClientCapabilitiesModel.get(device_id)

    if not caps:
        return jsonify({
            "success": False,
            "error": "الجهاز غير موجود",
            "code": "DEVICE_NOT_FOUND",
        }), 404

    return jsonify({
        "success": True,
        "device_id": device_id,
        "capabilities": caps.to_dict(),
        "summary": caps.get_display_summary(),
    }), 200


# ═══════════════════════════════════════════════════════════════
# 📋 GET /api/playback/capabilities
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/capabilities", methods=["GET"])
@auth_required
def list_capabilities():
    """قائمة كل الأجهزة وقدراتها."""
    from core.models import ClientCapabilitiesModel

    devices = ClientCapabilitiesModel.get_all()

    return jsonify({
        "success": True,
        "devices": devices,
        "count": len(devices),
    }), 200


# ═══════════════════════════════════════════════════════════════
# 🎬 POST /api/playback/session/start
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/session/start", methods=["POST"])
@auth_required
def session_start():
    """بدء جلسة تشغيل جديدة."""
    import uuid
    from core.models import PlaybackSessionModel

    data = request.get_json(silent=True) or {}
    device_id = data.get("device_id") or _get_device_id()

    if not device_id:
        return jsonify({
            "success": False,
            "error": "device_id مطلوب",
        }), 400

    item_id = data.get("item_id")
    if not item_id:
        return jsonify({
            "success": False,
            "error": "item_id مطلوب",
        }), 400

    try:
        item_id = int(item_id)
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "item_id غير صالح",
        }), 400

    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    session_id = str(uuid.uuid4())[:16]

    ok = PlaybackSessionModel.start(
        session_id=session_id,
        device_id=device_id,
        item_id=item_id,
        media_id=item.get("media_id"),
        mode=data.get("mode", "direct_play"),
        stream_url=data.get("stream_url"),
        start_position=int(data.get("start_position", 0)),
        duration=int(data.get("duration", 0)),
    )

    if not ok:
        return jsonify({
            "success": False,
            "error": "فشل إنشاء الجلسة",
        }), 500

    try:
        from core.hls_manager import get_hls_manager
        get_hls_manager().register_watching(item_id, device_id)
    except Exception:
        pass

    return jsonify({
        "success": True,
        "session_id": session_id,
        "item_id": item_id,
    }), 200


# ═══════════════════════════════════════════════════════════════
# 💓 POST /api/playback/session/<session_id>/heartbeat
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/session/<session_id>/heartbeat", methods=["POST"])
@auth_required
def session_heartbeat(session_id):
    """تحديث نبضة الجلسة."""
    from core.models import PlaybackSessionModel

    data = request.get_json(silent=True) or {}
    last_position = data.get("last_position")

    if last_position is not None:
        try:
            last_position = int(last_position)
        except (ValueError, TypeError):
            last_position = None

    session = PlaybackSessionModel.get(session_id)
    if not session:
        return jsonify({
            "success": False,
            "error": "الجلسة غير موجودة",
        }), 404

    ok = PlaybackSessionModel.heartbeat(session_id, last_position)

    if session.get("is_active"):
        try:
            from core.hls_manager import get_hls_manager
            get_hls_manager().touch_watching(
                session["item_id"], session["device_id"]
            )
        except Exception:
            pass

    return jsonify({
        "success": ok,
        "session_id": session_id,
    }), 200 if ok else 404


# ═══════════════════════════════════════════════════════════════
# 🛑 POST /api/playback/session/<session_id>/stop
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/session/<session_id>/stop", methods=["POST"])
@auth_required
def session_stop(session_id):
    """إيقاف جلسة."""
    from core.models import PlaybackSessionModel

    data = request.get_json(silent=True) or {}
    reason = data.get("reason", "user_stop")

    session = PlaybackSessionModel.get(session_id)
    if not session:
        return jsonify({
            "success": False,
            "error": "الجلسة غير موجودة",
        }), 404

    ok = PlaybackSessionModel.stop(session_id, reason)

    try:
        from core.hls_manager import get_hls_manager
        manager = get_hls_manager()
        manager.unregister_watching(
            session["item_id"], session["device_id"]
        )
        if not manager.has_active_watchers(session["item_id"]):
            manager.cleanup(session["item_id"])
    except Exception as exc:
        logger.debug(f"⚠️ فشل cleanup HLS: {exc}")

    return jsonify({
        "success": ok,
        "session_id": session_id,
    }), 200 if ok else 404


# ═══════════════════════════════════════════════════════════════
# 📊 GET /api/playback/sessions/active
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/sessions/active", methods=["GET"])
@auth_required
def list_active_sessions():
    """قائمة الجلسات النشطة."""
    from core.models import PlaybackSessionModel

    seconds = request.args.get("seconds", type=int, default=120)
    seconds = max(15, min(seconds, 3600))

    sessions = PlaybackSessionModel.get_active(seconds=seconds)
    count = PlaybackSessionModel.count_active(seconds=seconds)

    return jsonify({
        "success": True,
        "sessions": sessions,
        "count": count,
        "window_seconds": seconds,
    }), 200


# ═══════════════════════════════════════════════════════════════
# 🔍 GET /api/playback/session/<session_id>
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/session/<session_id>", methods=["GET"])
@auth_required
def get_session(session_id):
    """جلب جلسة."""
    from core.models import PlaybackSessionModel

    session = PlaybackSessionModel.get(session_id)

    if not session:
        return jsonify({
            "success": False,
            "error": "الجلسة غير موجودة",
        }), 404

    return jsonify({
        "success": True,
        "session": session,
    }), 200


# ═══════════════════════════════════════════════════════════════
# 🧹 POST /api/playback/sessions/cleanup
# ═══════════════════════════════════════════════════════════════

@playback_bp.route("/sessions/cleanup", methods=["POST"])
@auth_required
def cleanup_sessions():
    """تنظيف الجلسات الميتة."""
    from core.models import PlaybackSessionModel

    data = request.get_json(silent=True) or {}
    seconds = int(data.get("seconds", 300))

    stale = PlaybackSessionModel.cleanup_stale(seconds=seconds)
    old = PlaybackSessionModel.cleanup_old(days=7)

    return jsonify({
        "success": True,
        "stale_stopped": stale,
        "old_deleted": old,
    }), 200


# ═══════════════════════════════════════════════════════════════
# 🧪 اختبار
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print(f"{Colors.BOLD}🧪 api/playback.py v1.1{Colors.RESET}")
    print(f"   blueprint: {playback_bp.name}")
    print(f"   url_prefix: {playback_bp.url_prefix}")
    print(f"   routes:")
    print(f"     • POST /api/playback/capabilities")
    print(f"     • POST /api/playback/decide/<item_id>   🆕 subtitles")
    print(f"     • GET  /api/playback/decision/<item_id> 🆕 subtitles")
    print(f"     • GET  /api/playback/capabilities")
    print(f"     • GET  /api/playback/capabilities/<device_id>")
    print(f"     • POST /api/playback/session/start")
    print(f"     • POST /api/playback/session/<sid>/heartbeat")
    print(f"     • POST /api/playback/session/<sid>/stop")
    print(f"     • GET  /api/playback/sessions/active")
    print(f"     • GET  /api/playback/session/<sid>")
    print(f"     • POST /api/playback/sessions/cleanup")