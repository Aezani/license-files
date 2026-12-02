"""
📡 MizPlex — API البث
========================
مسؤول عن:
- بث ملف فيديو عبر HTTP مع دعم Range Requests (206)
- إرجاع MIME type الصحيح لكل صيغة
- دعم Seeking (التقديم/التأخير) لـ ExoPlayer
- حماية المسارات (لا بث خارج المكتبات)
- إرجاع معلومات الملف قبل البث
- ✅ endpoint /play_mode لتحديد الوضع الأمثل
- 🆕 endpoint /remux للـ Direct Stream (إعادة تغليف)
- 🆕 endpoints الترجمات (/subtitles + /subtitles/<index>)

✅ الإصدار 2.1:
- 🆕 GET /api/stream/<item_id>/subtitles (القائمة)
- 🆕 GET /api/stream/<item_id>/subtitles/<index> (المحتوى VTT)
- 🆕 /info يشمل الترجمات المتاحة

✅ الإصدار 2.0:
- 🆕 GET /api/stream/<item_id>/remux (Direct Stream)
- 🆕 /play_mode يستخدم Client Capabilities من DB
"""

import os
import logging
from pathlib import Path

from flask import (
    Blueprint,
    request,
    Response,
    jsonify,
    stream_with_context,
    g,
)

from core.models import ItemModel, MediaModel, ClientCapabilitiesModel
from core.streaming import stream_file, get_stream_info, _safe_content_disposition
from core.direct_play import analyze_media, PlayMode
from core.client_capabilities import ClientCapabilities
from core.subtitles import detect_subtitles, read_subtitle_as_vtt
from api.auth import login_required, auth_required
from config import Colors

logger = logging.getLogger("mizplex.api.stream")

stream_bp = Blueprint("stream", __name__, url_prefix="/api/stream")


# ============================================================
# 🧰 Helpers
# ============================================================

def _get_device_id() -> str:
    """جلب device_id من الطلب."""
    if hasattr(g, "device_id") and g.device_id:
        return g.device_id

    return (
        request.headers.get("X-Device-ID", "").strip()
        or request.args.get("device_id", "").strip()
        or ""
    )


def _get_client_caps():
    """جلب قدرات الجهاز من DB (أو الافتراضية)."""
    if request.args.get("platform", "").lower() == "browser":
        # قدرات متحفظة للمتصفحات: MP4/H.264/AAC فقط مباشرة؛
        # الصيغ أو الترميزات الأخرى تُعاد تغليفها أو تحويلها إلى HLS.
        return ClientCapabilities(
            containers=[".mp4", ".m4v"],
            video_codecs=["h264"],
            audio_codecs=["aac", "mp3"],
            device_model="Web Browser",
        )

    device_id = _get_device_id()

    if device_id:
        return ClientCapabilitiesModel.get_or_default(device_id)

    return ClientCapabilities.default_android()


def _is_file_in_libraries(file_path: str) -> bool:
    """التحقق من أن الملف موجود في قاعدة البيانات."""
    if not file_path:
        return False

    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM items WHERE file_path = ? LIMIT 1",
        (file_path,),
    )
    exists = cursor.fetchone() is not None
    cursor.close()

    return exists


def _build_subtitles_payload(item_id: int, file_path: str) -> list:
    """بناء قائمة الترجمات الجاهزة للإرسال."""
    detected = detect_subtitles(file_path)
    result = []

    for idx, sub in enumerate(detected):
        label = sub["language_name"]
        if sub["is_forced"]:
            label += " (إجباري)"
        if sub["is_sdh"]:
            label += " (SDH)"
        if sub["language"] == "und":
            label = sub["filename"]

        result.append({
            "index": idx,
            "language": sub["language"],
            "language_name": sub["language_name"],
            "language_name_en": sub["language_name_en"],
            "label": label,
            "is_forced": sub["is_forced"],
            "is_sdh": sub["is_sdh"],
            "is_default": sub["is_default"],
            "filename": sub["filename"],
            "format": "vtt",
            "url": f"/api/stream/{item_id}/subtitles/{idx}",
        })

    return result


# ============================================================
# 🆕 GET /api/stream/<item_id>/play_mode
# ============================================================

@stream_bp.route("/<int:item_id>/play_mode", methods=["GET"])
@auth_required
def get_play_mode(item_id: int):
    """تحديد وضع التشغيل الأمثل (Direct Play / Direct Stream / HLS)."""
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

    caps = _get_client_caps()

    try:
        analysis = analyze_media(file_path, caps)
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل analyze_media: {exc}{Colors.RESET}")
        analysis = {
            "success": False,
            "mode": PlayMode.TRANSCODE,
            "reason": f"فشل الفحص: {exc}",
            "container": os.path.splitext(file_path)[1].lower(),
            "video_codec": "",
            "audio_codec": "",
            "duration": item.get("duration", 0) or 0,
            "file_size": 0,
            "safe": False,
        }

    mode = analysis.get("mode", "transcode")

    if mode == "transcode":
        url = f"/api/hls/{item_id}/playlist.m3u8"
    elif mode == "direct_stream":
        url = f"/api/stream/{item_id}/remux"
    else:
        url = f"/api/stream/{item_id}"

    logger.info(
        f"{Colors.CYAN}🎯 play_mode [{item_id}]: {mode} "
        f"— {analysis.get('reason', '')[:60]}"
        f"{Colors.RESET}"
    )

    # 🆕 الترجمات
    subtitles = _build_subtitles_payload(item_id, file_path)

    return jsonify({
        "success": True,
        "item_id": item_id,
        "mode": mode,
        "url": url,
        "reason": analysis.get("reason", ""),
        "container": analysis.get("container", ""),
        "video_codec": analysis.get("video_codec", ""),
        "audio_codec": analysis.get("audio_codec", ""),
        "duration": analysis.get("duration", 0),
        "file_size": analysis.get("file_size", 0),
        "safe": analysis.get("safe", False),
        "warnings": analysis.get("warnings", []),
        "device_tier": caps.device_tier,
        # 🆕
        "subtitles": subtitles,
        "subtitles_count": len(subtitles),
    }), 200


# ============================================================
# 🆕 GET /api/stream/<item_id>/remux — Direct Stream
# ============================================================

@stream_bp.route("/<int:item_id>/remux", methods=["GET"])
@auth_required
def remux_item(item_id: int):
    """بث remux مباشر (Direct Stream)."""
    from core.remux import can_remux, remux_stream

    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    file_path = item["file_path"]

    if not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
        }), 404

    can, reason = can_remux(file_path, "mp4")

    if not can:
        logger.warning(
            f"{Colors.YELLOW}⚠️ Remux غير ممكن: {reason}{Colors.RESET}"
        )
        return jsonify({
            "success": False,
            "error": f"Remux غير ممكن: {reason}",
            "code": "REMUX_NOT_SUPPORTED",
        }), 400

    start_seconds = 0.0

    logger.info(
        f"{Colors.GREEN}🎬 بدء remux: "
        f"item={item_id} «{Path(file_path).name}»"
        f"{Colors.RESET}"
    )

    try:
        iterator = remux_stream(file_path, start_seconds=start_seconds)

        if iterator is None:
            return jsonify({
                "success": False,
                "error": "فشل بدء الـ remux — حاول لاحقًا",
                "code": "REMUX_BUSY",
            }), 503

        filename = Path(file_path).name
        filename_mp4 = filename.rsplit(".", 1)[0] + ".mp4"

        headers = {
            "Content-Type": "video/mp4",
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Content-Disposition": _safe_content_disposition(
                filename_mp4, inline=True
            ),
            "Accept-Ranges": "none",
        }

        return Response(
            stream_with_context(iterator),
            status=200,
            headers=headers,
        )

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ remux خطأ: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": f"خطأ في remux: {str(exc)[:100]}",
        }), 500


# ============================================================
# 📺 GET /api/stream/<item_id> — بث عادي
# ============================================================

@stream_bp.route("/<int:item_id>", methods=["GET"])
def stream_item(item_id: int):
    """بث عنصر (Direct Play) عبر HTTP مع دعم Range."""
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

    range_header = request.headers.get("Range")
    result = stream_file(file_path, range_header)

    if result["status"] == 404:
        return jsonify({
            "success": False,
            "error": "فشل الوصول للملف",
        }), 404

    if result["status"] == 416:
        return Response(
            "",
            status=416,
            headers=result["headers"],
        )

    logger.debug(
        f"{Colors.CYAN}📡 بث item={item_id} [{result['status']}] "
        f"— {os.path.basename(file_path)}{Colors.RESET}"
    )

    return Response(
        stream_with_context(result["iterator"]),
        status=result["status"],
        headers=result["headers"],
    )


# ============================================================
# 📊 GET /api/stream/<item_id>/info
# ============================================================

@stream_bp.route("/<int:item_id>/info", methods=["GET"])
def stream_info(item_id: int):
    """معلومات الملف قبل البث — يشمل الترجمات."""
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    file_path = item["file_path"]

    if not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
        }), 404

    info = get_stream_info(file_path)
    if not info:
        return jsonify({
            "success": False,
            "error": "تعذّر قراءة معلومات الملف",
        }), 500

    media = MediaModel.get_by_id(item["media_id"])

    # 🆕 الترجمات
    subtitles = _build_subtitles_payload(item_id, file_path)

    return jsonify({
        "success": True,
        "info": {
            "item_id": item_id,
            "media_id": item["media_id"],
            "media_title": media["title"] if media else None,
            "media_type": media["type"] if media else None,
            "file_name": item["file_name"],
            "file_size": info["file_size"],
            "file_size_mb": round(info["file_size"] / (1024 * 1024), 2),
            "mime_type": info["mime_type"],
            "extension": info["extension"],
            "accepts_ranges": info["accepts_ranges"],
            "season_number": item.get("season_number", 0),
            "episode_number": item.get("episode_number", 0),
            "stream_url": f"/api/stream/{item_id}",
            "remux_url": f"/api/stream/{item_id}/remux",
            "subtitles": subtitles,
            "subtitles_count": len(subtitles),
        },
    }), 200


# ============================================================
# 🆕 📝 GET /api/stream/<item_id>/subtitles
# ============================================================

@stream_bp.route("/<int:item_id>/subtitles", methods=["GET"])
@auth_required
def get_subtitles_list(item_id: int):
    """قائمة الترجمات المتاحة لعنصر."""
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
            "code": "ITEM_NOT_FOUND",
        }), 404

    file_path = item.get("file_path", "")
    if not file_path or not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
            "code": "FILE_MISSING",
        }), 404

    subtitles = _build_subtitles_payload(item_id, file_path)

    logger.info(
        f"{Colors.CYAN}📝 subtitles for item={item_id}: "
        f"{len(subtitles)} found{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "item_id": item_id,
        "subtitles": subtitles,
        "count": len(subtitles),
    }), 200


# ============================================================
# 🆕 📝 GET /api/stream/<item_id>/subtitles/<index>
# ============================================================

@stream_bp.route("/<int:item_id>/subtitles/<int:index>", methods=["GET"])
@auth_required
def get_subtitle_content(item_id: int, index: int):
    """بث محتوى الترجمة بصيغة VTT."""
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    file_path = item.get("file_path", "")
    if not file_path or not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود",
        }), 404

    detected = detect_subtitles(file_path)

    if index < 0 or index >= len(detected):
        return jsonify({
            "success": False,
            "error": f"الترجمة {index} غير موجودة",
            "code": "SUBTITLE_NOT_FOUND",
            "available": len(detected),
        }), 404

    sub = detected[index]
    sub_path = sub["path"]

    content = read_subtitle_as_vtt(sub_path)

    if content is None:
        return jsonify({
            "success": False,
            "error": f"صيغة غير مدعومة: {sub['extension']}",
            "code": "UNSUPPORTED_FORMAT",
            "extension": sub["extension"],
        }), 415

    logger.debug(
        f"📝 subtitle served: item={item_id}, index={index}, "
        f"lang={sub['language']}, size={len(content)}"
    )

    return Response(
        content,
        status=200,
        headers={
            "Content-Type": "text/vtt; charset=utf-8",
            "Cache-Control": "public, max-age=3600",
            "Access-Control-Allow-Origin": "*",
        },
    )


# ============================================================
# 🎬 GET /api/stream/media/<media_id>/first
# ============================================================

@stream_bp.route("/media/<int:media_id>/first", methods=["GET"])
def stream_first_item(media_id: int):
    """بث أول عنصر من وسائط."""
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({
            "success": False,
            "error": "الوسائط غير موجودة",
        }), 404

    items = ItemModel.get_by_media(media_id)
    if not items:
        return jsonify({
            "success": False,
            "error": "لا توجد عناصر لهذه الوسائط",
        }), 404

    first_item = items[0]
    file_path = first_item["file_path"]

    if not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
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

    return Response(
        stream_with_context(result["iterator"]),
        status=result["status"],
        headers=result["headers"],
    )


# ============================================================
# 🎞️ GET /api/stream/media/<media_id>/s<season>/e<episode>
# ============================================================

@stream_bp.route("/media/<int:media_id>/s<int:season>/e<int:episode>", methods=["GET"])
def stream_specific_episode(media_id: int, season: int, episode: int):
    """بث حلقة محددة."""
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({
            "success": False,
            "error": "الوسائط غير موجودة",
        }), 404

    items = ItemModel.get_by_media(media_id, season=season)

    target = None
    for item in items:
        if item["episode_number"] == episode:
            target = item
            break

    if not target:
        return jsonify({
            "success": False,
            "error": f"الحلقة S{season:02d}E{episode:02d} غير موجودة",
        }), 404

    file_path = target["file_path"]

    if not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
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

    return Response(
        stream_with_context(result["iterator"]),
        status=result["status"],
        headers=result["headers"],
    )


# ============================================================
# 📥 GET /api/stream/<item_id>/download
# ============================================================

@stream_bp.route("/<int:item_id>/download", methods=["GET"])
def download_item(item_id: int):
    """تحميل الملف بالكامل."""
    item = ItemModel.get_by_id(item_id)
    if not item:
        return jsonify({
            "success": False,
            "error": "العنصر غير موجود",
        }), 404

    file_path = item["file_path"]

    if not os.path.exists(file_path):
        return jsonify({
            "success": False,
            "error": "الملف غير موجود على القرص",
        }), 404

    info = get_stream_info(file_path)
    filename = os.path.basename(file_path)

    return Response(
        stream_with_context(stream_file(file_path, None)["iterator"]),
        status=200,
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Length": str(info["file_size"]),
            "Content-Disposition": _safe_content_disposition(filename, inline=False),
            "Accept-Ranges": "bytes",
        },
    )


# ============================================================
# 📊 GET /api/stream/remux/stats (للوحة)
# ============================================================

@stream_bp.route("/remux/stats", methods=["GET"])
@auth_required
def remux_stats():
    """إحصائيات remux."""
    from core.remux import get_remux_stats
    return jsonify({
        "success": True,
        "stats": get_remux_stats(),
    }), 200
