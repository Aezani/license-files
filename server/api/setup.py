"""
🌐 MizPlex — Discovery & Health Check
=======================================
✅ الإصدار 2.1:
- 🆕 _get_server_url() يفرض HTTPS دائماً (لا http)
- 🆕 إزالة المنفذ 9909 من الرابط المُعاد
- 🆕 live_tv: الحفاظ على بروتوكول وروابط خادم البث كما أدخلها المسؤول
"""

import os
import time
import socket
import logging
from datetime import datetime
from pathlib import Path

from flask import Blueprint, request, jsonify, send_from_directory

from core.models import (
    ApiTokenModel,
    LibraryModel,
    MediaModel,
    ItemModel,
    DeviceModel,
)
from core.settings import (
    get_setting,
    get_setting_int,
    get_setting_bool,
    get_download_speed_enabled,
    get_max_download_speed_kbps,
    get_live_tv_enabled,
    get_app_update_info,
)
from core.database import log_activity
from api.auth import is_rate_limited
from config import (
    APP_NAME,
    APP_VERSION,
    PORT,
    BASE_DIR,
    Colors,
)

logger = logging.getLogger("mizplex.api.setup")

setup_bp = Blueprint("setup", __name__)

_server_start_time = time.time()


def _get_uptime_seconds() -> int:
    return int(time.time() - _server_start_time)


def _get_server_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return request.host.split(":")[0]


def _get_server_url() -> str:
    """
    ✅ الإصدار 2.0: يفرض HTTPS دائماً، ويحذف المنفذ.
    """
    # نحاول قراءة الهيدر من Nginx
    proto = request.headers.get("X-Forwarded-Proto", "").strip().lower()

    # إذا لم يكن موجوداً، نعتمد على host
    host = request.headers.get("X-Forwarded-Host") or request.host

    # إزالة أي منفذ من host
    if ":" in host:
        host = host.split(":")[0]

    # إجبار HTTPS (لأننا نستخدم Nginx Reverse Proxy)
    # يمكن تغييرها إلى http فقط إذا كنت تطور محلياً
    if proto not in ("https", "http"):
        proto = "https"

    # إذا كان http (تطوير محلي)، نتركه، وإلا نفرض https
    if proto == "http" and host not in ("localhost", "127.0.0.1"):
        proto = "https"

    return f"{proto}://{host}"


def _get_client_ip() -> str:
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.headers.get("X-Real-IP")
        or request.remote_addr
        or "unknown"
    )


def _get_client_info() -> dict:
    return {
        "ip": _get_client_ip(),
        "user_agent": request.headers.get("User-Agent", "")[:200],
    }


def _is_live_tv_allowed_for_request() -> bool:
    """قرار ظهور البث: التفعيل العام + سماح الجهاز المسجل نفسه."""
    try:
        if not get_live_tv_enabled():
            return False
        device_id = (
            request.headers.get("X-Device-ID", "").strip()
            or request.args.get("device_id", "").strip()
        )
        if not device_id:
            return False
        device = DeviceModel.get_by_device_id(device_id)
        return bool(device and device.get("is_active") and device.get("live_tv_allowed", 0))
    except Exception as exc:
        logger.warning(f"⚠️ تعذر التحقق من صلاحية بث الجهاز: {exc}")
        return False


# ============================================================
# 🏥 GET /setup.json — Discovery + Health Check
# ============================================================

@setup_bp.route("/setup.json", methods=["GET"])
def setup_json():
    client_ip = _get_client_ip()
    rate_limit = get_setting_int("setup_rate_limit_per_minute", 10)

    if is_rate_limited(f"setup:{client_ip}",
                        max_requests=rate_limit,
                        window_seconds=60):
        return jsonify({
            "status": "error",
            "error": "طلبات كثيرة — حاول بعد دقيقة",
            "code": "RATE_LIMITED",
        }), 429

    client = _get_client_info()

    # ─── Token ───
    try:
        token = ApiTokenModel.get_or_create(
            name="Default Discovery Token",
            description="Auto-generated for Android/discovery",
        )
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل Token: {exc}{Colors.RESET}")
        return jsonify({
            "status": "error",
            "error": "فشل إنشاء Token",
        }), 500

    # ─── إحصائيات ───
    try:
        lib_stats = {
            "libraries": LibraryModel.count(),
            "total_media": MediaModel.count(),
            "total_episodes": ItemModel.count(),
            "connected_devices": DeviceModel.count(active_only=True),
        }
    except Exception:
        lib_stats = {
            "libraries": 0, "total_media": 0,
            "total_episodes": 0, "connected_devices": 0,
        }

    # ─── سرعة التنزيل ───
    try:
        download_speed_enabled = get_download_speed_enabled()
        max_download_speed_kbps = get_max_download_speed_kbps()
        max_download_speed_mbps = round(max_download_speed_kbps / 125.0) if max_download_speed_kbps > 0 else 0
    except Exception:
        download_speed_enabled = True
        max_download_speed_kbps = 0
        max_download_speed_mbps = 0

    # ─── البث المباشر ───
    try:
        live_tv_enabled = _is_live_tv_allowed_for_request()
        # خادم القنوات قد يعمل عبر HTTP ومنافذ داخلية مختلفة (مثل 3232 و88).
        # لا نحوّل هذه الروابط إلى HTTPS؛ نعيدها كما حُفظت كي لا يتغير عنوان الخدمة.
        live_tv_api_url = get_setting("live_tv_api_url", "")
        live_tv_base_url = get_setting("live_tv_base_url", "")
    except Exception:
        live_tv_enabled = False
        live_tv_api_url = ""
        live_tv_base_url = ""

    # ─── صندوق البريد والبلاغات ───
    try:
        feedback_enabled = get_setting_bool("feedback_enabled", True)
        reports_enabled = get_setting_bool("reports_enabled", True)
    except Exception:
        feedback_enabled = True
        reports_enabled = True

    # ─── التحديث الإجباري ───
    try:
        app_update_info = get_app_update_info()
    except Exception as exc:
        logger.warning(f"⚠️ فشل جلب معلومات التحديث: {exc}")
        app_update_info = {
            "latest_version": "1.0.0", "min_version": "1.0.0",
            "force_update": False, "update_url": "",
            "message": "يرجى تحديث التطبيق للاستمرار", "size_mb": "0",
        }

    try:
        log_activity("discovery", f"IP: {client['ip']}, UA: {client['user_agent'][:50]}")
    except Exception:
        pass

    speed_display = "غير محدود" if max_download_speed_kbps == 0 else f"{max_download_speed_kbps} KB/s"

    logger.info(
        f"{Colors.CYAN}🔍 Discovery من: {client_ip} "
        f"— سرعة: {speed_display}, "
        f"LiveTV: {'مفعّل' if live_tv_enabled else 'معطّل'}, "
        f"URL: {_get_server_url()}"
        f"{Colors.RESET}"
    )

    response = {
        "status": "ok",
        "server_name": APP_NAME,
        "server_url": _get_server_url(),  # ✅ HTTPS فقط
        "version": APP_VERSION,
        "api_token": token["token"],
        "server_time": datetime.now().isoformat(),
        "uptime_seconds": _get_uptime_seconds(),
        "server_ip": _get_server_ip(),
        "port": PORT,
        "stats": lib_stats,

        "download_speed_enabled": download_speed_enabled,
        "max_download_speed_kbps": max_download_speed_kbps,
        "max_download_speed_mbps": max_download_speed_mbps,

        "features": {
            "streaming": True, "progress_tracking": True, "multi_device": True,
            "similar_media": True, "cast_crew": True, "recently_added": True,
            "heartbeat": True, "offline_downloads": True,
            "live_tv_enabled": live_tv_enabled,
            "force_update_enabled": app_update_info["force_update"],
            "feedback_enabled": feedback_enabled,
            "reports_enabled": reports_enabled,
        },

        "endpoints": {
            "register_device": "/api/devices/register",
            "heartbeat": "/api/devices/heartbeat",
            "libraries": "/api/libraries",
            "media": "/api/media",
            "recently_added": "/api/recently_added",
            "stream": "/api/stream/{item_id}",
            "progress": "/api/progress",
            "continue_watching": "/api/progress/continue",
            "verify_token": "/api/verify_token",
            "download_info": "/api/download/{item_id}/info",
            "download_stream": "/api/download/{item_id}/stream",
            "updates": "/updates/{filename}",
        },

        "auth": {
            "methods": ["header:X-API-Token", "header:Authorization:Bearer", "query:api_token"],
            "recommended": "X-API-Token",
        },

        "download_speed": {
            "enabled": download_speed_enabled,
            "max_kbps": max_download_speed_kbps,
            "max_mbps": max_download_speed_mbps,
            "unlimited": max_download_speed_kbps <= 0,
        },

        "live_tv": {
            "enabled": live_tv_enabled,
            "api_url": live_tv_api_url,
            "base_url": live_tv_base_url,
        },

        "app_update": app_update_info,
    }

    return jsonify(response), 200


# ============================================================
# 📲 GET /updates/<filename> — تقديم ملفات APK
# ============================================================

@setup_bp.route("/updates/<path:filename>", methods=["GET"])
def serve_update_apk(filename: str):
    if not filename:
        return jsonify({
            "success": False,
            "error": "اسم الملف مطلوب",
            "code": "MISSING_FILENAME",
        }), 400

    if ".." in filename or filename.startswith("/"):
        logger.warning(
            f"{Colors.YELLOW}⚠️ محاولة Path Traversal: {filename}"
            f" من {_get_client_ip()}{Colors.RESET}"
        )
        return jsonify({
            "success": False,
            "error": "مسار غير صالح",
            "code": "INVALID_PATH",
        }), 400

    if not filename.lower().endswith(".apk"):
        return jsonify({
            "success": False,
            "error": "نوع ملف غير مدعوم (APK فقط)",
            "code": "INVALID_EXTENSION",
        }), 400

    updates_dir = BASE_DIR / "static" / "updates"

    if not updates_dir.exists():
        logger.error(
            f"{Colors.RED}❌ مجلد التحديثات غير موجود: {updates_dir}"
            f"{Colors.RESET}"
        )
        return jsonify({
            "success": False,
            "error": "مجلد التحديثات غير موجود على السيرفر",
            "code": "UPDATES_DIR_MISSING",
            "hint": f"أنشئ المجلد: mkdir -p {updates_dir}",
        }), 404

    try:
        safe_path = (updates_dir / filename).resolve()

        if not str(safe_path).startswith(str(updates_dir.resolve())):
            logger.warning(
                f"{Colors.YELLOW}⚠️ محاولة وصول خارج المجلد: {filename}"
                f"{Colors.RESET}"
            )
            return jsonify({
                "success": False,
                "error": "مسار غير صالح",
            }), 400

        if not safe_path.exists() or not safe_path.is_file():
            logger.warning(
                f"{Colors.YELLOW}⚠️ ملف APK غير موجود: {filename} "
                f"— من {_get_client_ip()}{Colors.RESET}"
            )
            return jsonify({
                "success": False,
                "error": "الملف غير موجود",
                "code": "FILE_NOT_FOUND",
                "filename": filename,
            }), 404

    except (OSError, ValueError) as exc:
        logger.error(f"❌ خطأ في المسار: {exc}")
        return jsonify({
            "success": False,
            "error": "خطأ في المسار",
        }), 400

    try:
        file_size_bytes = safe_path.stat().st_size
        file_size_mb = file_size_bytes / (1024 * 1024)
    except OSError:
        file_size_bytes = 0
        file_size_mb = 0

    client_ip = _get_client_ip()

    logger.info(
        f"{Colors.GREEN}📲 تقديم APK: {filename} "
        f"({file_size_mb:.1f} MB) → {client_ip}"
        f"{Colors.RESET}"
    )

    try:
        log_activity(
            "apk_download",
            f"file={filename}, size={file_size_mb:.1f}MB, ip={client_ip}"
        )
    except Exception:
        pass

    try:
        return send_from_directory(
            str(updates_dir),
            filename,
            mimetype="application/vnd.android.package-archive",
            as_attachment=True,
            download_name=filename,
            conditional=True,
            max_age=0,
        )

    except Exception as exc:
        logger.error(
            f"{Colors.RED}❌ فشل إرسال APK {filename}: {exc}{Colors.RESET}"
        )
        return jsonify({
            "success": False,
            "error": "فشل إرسال الملف",
            "details": str(exc),
        }), 500


# ============================================================
# 📋 GET /updates/ — قائمة APK المتاحة
# ============================================================

@setup_bp.route("/updates/", methods=["GET"])
def list_updates():
    updates_dir = BASE_DIR / "static" / "updates"

    if not updates_dir.exists():
        return jsonify({
            "success": True,
            "files": [],
            "count": 0,
            "message": "مجلد التحديثات غير موجود — لا توجد ملفات",
            "directory": str(updates_dir),
        }), 200

    files = []

    try:
        for entry in sorted(updates_dir.iterdir()):
            if not entry.is_file():
                continue

            if not entry.name.lower().endswith(".apk"):
                continue

            try:
                size_bytes = entry.stat().st_size
                mtime = entry.stat().st_mtime
            except OSError:
                size_bytes = 0
                mtime = 0

            files.append({
                "name": entry.name,
                "size_bytes": size_bytes,
                "size_mb": round(size_bytes / (1024 * 1024), 2),
                "modified": datetime.fromtimestamp(mtime).isoformat() if mtime else None,
                "url": f"/updates/{entry.name}",
            })

    except OSError as exc:
        logger.error(f"❌ فشل قراءة مجلد التحديثات: {exc}")
        return jsonify({
            "success": False,
            "error": "فشل قراءة المجلد",
        }), 500

    return jsonify({
        "success": True,
        "files": files,
        "count": len(files),
        "directory": str(updates_dir),
    }), 200


# ============================================================
# 🏥 GET /api/health
# ============================================================

@setup_bp.route("/api/health", methods=["GET"])
def health_check():
    return jsonify({
        "status": "healthy",
        "server_name": APP_NAME,
        "version": APP_VERSION,
        "timestamp": datetime.now().isoformat(),
        "uptime_seconds": _get_uptime_seconds(),
    }), 200


# ============================================================
# 🔍 GET /api/discover — Discovery بديل
# ============================================================

@setup_bp.route("/api/discover", methods=["GET"])
def discover():
    client_ip = _get_client_ip()
    if is_rate_limited(f"discover:{client_ip}",
                        max_requests=10, window_seconds=60):
        return jsonify({
            "status": "error",
            "error": "طلبات كثيرة",
        }), 429

    try:
        token = ApiTokenModel.get_or_create(
            name="Default Discovery Token",
            description="Auto-generated",
        )
    except Exception:
        return jsonify({
            "status": "error",
            "error": "فشل Token",
        }), 500

    try:
        download_speed_enabled = get_download_speed_enabled()
        max_download_speed_kbps = get_max_download_speed_kbps()
        max_download_speed_mbps = round(max_download_speed_kbps / 125.0) if max_download_speed_kbps > 0 else 0
    except Exception:
        download_speed_enabled = True
        max_download_speed_kbps = 0
        max_download_speed_mbps = 0

    try:
        live_tv_enabled = _is_live_tv_allowed_for_request()
        live_tv_api_url = get_setting("live_tv_api_url", "")
        live_tv_base_url = get_setting("live_tv_base_url", "")
    except Exception:
        live_tv_enabled = False
        live_tv_api_url = ""
        live_tv_base_url = ""

    # 🆕 صندوق البريد والبلاغات
    try:
        feedback_enabled = get_setting_bool("feedback_enabled", True)
        reports_enabled = get_setting_bool("reports_enabled", True)
    except Exception:
        feedback_enabled = True
        reports_enabled = True

    try:
        app_update_info = get_app_update_info()
    except Exception:
        app_update_info = {
            "latest_version": "1.0.0",
            "min_version": "1.0.0",
            "force_update": False,
            "update_url": "",
            "message": "يرجى تحديث التطبيق للاستمرار",
            "size_mb": "0",
        }

    return jsonify({
        "status": "ok",
        "server_name": APP_NAME,
        "server_url": _get_server_url(),
        "version": APP_VERSION,
        "api_token": token["token"],
        "server_time": datetime.now().isoformat(),
        "download_speed_enabled": download_speed_enabled,
        "max_download_speed_kbps": max_download_speed_kbps,
        "max_download_speed_mbps": max_download_speed_mbps,
        "live_tv_enabled": live_tv_enabled,
        "live_tv": {
            "enabled": live_tv_enabled,
            "api_url": live_tv_api_url,
            "base_url": live_tv_base_url,
        },
        # 🆕
        "feedback_enabled": feedback_enabled,
        "reports_enabled": reports_enabled,
        "app_update": app_update_info,
    }), 200
