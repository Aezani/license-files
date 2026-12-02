"""
⚙️ MizPlex — API الإعدادات
=============================
- إعدادات عامة (GET/PUT)
- المراقبة
- ✅ سرعة التنزيل (KB/s)
- 📺 البث المباشر (مع الروابط)
- التحديث الإجباري
- 📱 Telegram Notifications
- 🆕 🤖 AI Agent (Gemini/DeepSeek/OpenAI)

الإصدار: 2.2
"""

import logging

from flask import Blueprint, request, jsonify

from core.settings import (
    get_all_settings,
    get_settings_with_meta,
    get_setting,
    get_setting_bool,
    get_setting_int,
    set_setting,
    set_settings,
    reset_to_default,
    reload_cache,
    get_download_speed_enabled,
    get_max_download_speed_kbps,
    set_download_speed,
    get_download_speed_info,
    get_live_tv_enabled,
    set_live_tv_enabled,
    set_live_tv_config,  # 🆕
    get_live_tv_info,
    get_app_update_info,
    set_app_update_info,
    # 🆕 AI
    get_ai_info,
    set_ai_settings,
)
from core.scheduler import (
    get_scheduler_status,
    restart_monitor_job,
    start_monitor_job,
    stop_monitor_job,
    trigger_monitor_now,
)
from core.database import log_activity
from api.auth import login_required
from config import Colors

logger = logging.getLogger("mizplex.api.settings")

settings_bp = Blueprint("settings", __name__, url_prefix="/api/settings")


# ============================================================
# 📋 GET /api/settings
# ============================================================

@settings_bp.route("", methods=["GET"])
def get_settings():
    with_meta = request.args.get("with_meta", "true").lower() == "true"

    try:
        settings = get_all_settings()

        response = {
            "success": True,
            "settings": settings,
            "count": len(settings),
        }

        if with_meta:
            response["meta"] = get_settings_with_meta()

        return jsonify(response), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب الإعدادات",
            "details": str(exc),
        }), 500


# ============================================================
# 🔍 GET /api/settings/<key>
# ============================================================

@settings_bp.route("/<key>", methods=["GET"])
def get_single_setting(key: str):
    value = get_setting(key)

    if value is None:
        return jsonify({
            "success": False,
            "error": "الإعداد غير موجود",
        }), 404

    return jsonify({
        "success": True,
        "key": key,
        "value": value,
    }), 200


# ============================================================
# ✏️ PUT /api/settings
# ============================================================

@settings_bp.route("", methods=["PUT"])
@login_required
def update_settings():
    data = request.get_json(silent=True) or {}
    settings_to_update = data.get("settings") or data

    reserved = {"settings"}
    settings_to_update = {k: v for k, v in settings_to_update.items() if k not in reserved}

    if not settings_to_update:
        return jsonify({
            "success": False,
            "error": "لا توجد إعدادات للتحديث",
        }), 400

    try:
        result = set_settings(settings_to_update)

        monitor_keys = {"monitor_enabled", "monitor_interval_minutes"}

        if monitor_keys & set(result["updated"]):
            logger.info(f"{Colors.CYAN}🔄 إعادة جدولة المراقبة...{Colors.RESET}")
            restart_monitor_job()

        return jsonify({
            "success": True,
            "message": "تم تحديث الإعدادات",
            "updated": result["updated"],
            "failed": result["failed"],
            "settings": get_all_settings(),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل تحديث الإعدادات",
            "details": str(exc),
        }), 500


# ============================================================
# 🔄 POST /api/settings/reset
# ============================================================

@settings_bp.route("/reset", methods=["POST"])
@login_required
def reset_settings():
    data = request.get_json(silent=True) or {}
    key = data.get("key")

    try:
        if key:
            success = reset_to_default(key)
            message = f"تم إعادة «{key}» للافتراضي" if success else "فشل"
        else:
            reset_to_default()
            message = "تم إعادة كل الإعدادات للافتراضي"

        restart_monitor_job()
        log_activity("settings_reset", f"key={key or 'all'}")

        return jsonify({
            "success": True,
            "message": message,
            "settings": get_all_settings(),
        }), 200

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


# ============================================================
# 🔄 POST /api/settings/reload
# ============================================================

@settings_bp.route("/reload", methods=["POST"])
@login_required
def reload_settings():
    try:
        reload_cache()
        return jsonify({
            "success": True,
            "message": "تم إعادة التحميل",
            "settings": get_all_settings(),
        }), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


# ============================================================
# ✅ v2.0: سرعة التنزيل (KB/s)
# ============================================================

@settings_bp.route("/download_speed", methods=["GET"])
def get_download_speed_endpoint():
    try:
        info = get_download_speed_info()
        info["max_mbps"] = round(info["max_kbps"] / 125.0) if info["max_kbps"] > 0 else 0

        return jsonify({
            "success": True,
            "speed": info,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب إعدادات السرعة",
            "details": str(exc),
        }), 500


@settings_bp.route("/download_speed", methods=["POST"])
@login_required
def set_download_speed_endpoint():
    data = request.get_json(silent=True) or {}

    enabled = data.get("enabled", True)
    if isinstance(enabled, str):
        enabled = enabled.lower() in ("true", "1", "yes", "on")
    else:
        enabled = bool(enabled)

    max_kbps = data.get("max_kbps")

    if max_kbps is None:
        max_mbps = data.get("max_mbps")
        if max_mbps is not None:
            try:
                max_kbps = int(max_mbps) * 125
            except (ValueError, TypeError):
                return jsonify({
                    "success": False,
                    "error": "max_mbps غير صالح",
                }), 400

    if max_kbps is None:
        return jsonify({
            "success": False,
            "error": "max_kbps مطلوب",
            "code": "MISSING_MAX_KBPS",
        }), 400

    try:
        max_kbps = int(max_kbps)
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "max_kbps يجب أن يكون رقماً",
            "code": "INVALID_MAX_KBPS",
        }), 400

    if max_kbps < 0 or max_kbps > 102400:
        return jsonify({
            "success": False,
            "error": "max_kbps يجب أن يكون بين 0 و 102400 (100 MB/s)",
            "code": "OUT_OF_RANGE",
        }), 400

    try:
        success = set_download_speed(enabled, max_kbps)

        if not success:
            return jsonify({
                "success": False,
                "error": "فشل الحفظ",
            }), 500

        log_activity(
            "download_speed_changed",
            f"enabled={enabled}, max_kbps={max_kbps}"
        )

        info = get_download_speed_info()
        info["max_mbps"] = round(info["max_kbps"] / 125.0) if info["max_kbps"] > 0 else 0

        logger.info(
            f"{Colors.GREEN}📶 سرعة التنزيل محفوظة: {info['display']}{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": f"تم الحفظ — {info['display']}",
            "speed": info,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل حفظ الإعدادات",
            "details": str(exc),
        }), 500


# ============================================================
# 📺 البث المباشر
# ============================================================

@settings_bp.route("/live_tv", methods=["GET"])
def get_live_tv_endpoint():
    try:
        info = get_live_tv_info()

        return jsonify({
            "success": True,
            "live_tv": info,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب إعداد البث المباشر",
            "details": str(exc),
        }), 500


@settings_bp.route("/live_tv", methods=["POST"])
@login_required
def set_live_tv_endpoint():
    data = request.get_json(silent=True) or {}

    enabled = data.get("enabled")
    api_url = data.get("api_url", "")
    base_url = data.get("base_url", "")

    if enabled is None:
        return jsonify({
            "success": False,
            "error": "enabled مطلوب",
            "code": "MISSING_ENABLED",
        }), 400

    if isinstance(enabled, str):
        enabled = enabled.lower() in ("true", "1", "yes", "on")
    else:
        enabled = bool(enabled)

    try:
        success = set_live_tv_config(enabled, api_url, base_url)

        if not success:
            return jsonify({
                "success": False,
                "error": "فشل الحفظ",
            }), 500

        log_activity("live_tv_changed", f"enabled={enabled}, api={api_url}")

        info = get_live_tv_info()

        logger.info(
            f"{Colors.GREEN}📺 البث المباشر محفوظ: {info['display']}{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": "تم الحفظ بنجاح",
            "live_tv": info,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل حفظ الإعداد",
            "details": str(exc),
        }), 500


# ============================================================
# 📲 التحديث الإجباري
# ============================================================

@settings_bp.route("/app_update", methods=["GET"])
def get_app_update_endpoint():
    try:
        info = get_app_update_info()

        return jsonify({
            "success": True,
            "app_update": info,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/app_update", methods=["POST"])
@login_required
def set_app_update_endpoint():
    data = request.get_json(silent=True) or {}

    try:
        success = set_app_update_info(
            latest_version=data.get("latest_version"),
            min_version=data.get("min_version"),
            force_update=data.get("force_update"),
            update_url=data.get("update_url"),
            message=data.get("message"),
            size_mb=data.get("size_mb"),
        )

        if not success:
            return jsonify({
                "success": False,
                "error": "فشل الحفظ",
            }), 500

        log_activity("app_update_changed", "تم تحديث إعدادات التحديث")

        info = get_app_update_info()

        return jsonify({
            "success": True,
            "message": "تم الحفظ",
            "app_update": info,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 📡 المراقبة
# ============================================================

@settings_bp.route("/monitor", methods=["GET"])
def get_monitor_info():
    try:
        from core.models import LibraryModel
        from core.monitor import get_monitor_status

        enabled = get_setting_bool("monitor_enabled", True)
        interval = get_setting_int("monitor_interval_minutes", 15)

        scheduler_status = get_scheduler_status()
        monitor_status = get_monitor_status()

        libraries = LibraryModel.get_all()

        total_size = 0
        total_files = 0

        for lib in libraries:
            paths = lib.get("paths", [])
            for p in paths:
                total_size += p.get("size_bytes") or 0
                total_files += p.get("file_count") or 0

        return jsonify({
            "success": True,
            "enabled": enabled,
            "interval_minutes": interval,
            "scheduler": scheduler_status,
            "last_check": monitor_status.get("last_check"),
            "last_result": monitor_status.get("last_result"),
            "is_running": monitor_status.get("is_running", False),
            "stats": {
                "libraries_count": len(libraries),
                "total_size_gb": round(total_size / (1024 ** 3), 2),
                "total_files": total_files,
            },
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": str(exc)}), 500


@settings_bp.route("/monitor/start", methods=["POST"])
@login_required
def start_monitor():
    try:
        set_setting("monitor_enabled", "true")
        success = start_monitor_job()

        if success:
            return jsonify({
                "success": True,
                "message": "بدأت المراقبة",
                "interval_minutes": get_setting_int("monitor_interval_minutes", 15),
            }), 200
        else:
            return jsonify({"success": False, "error": "فشل بدء المراقبة"}), 500

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@settings_bp.route("/monitor/stop", methods=["POST"])
@login_required
def stop_monitor():
    try:
        set_setting("monitor_enabled", "false")
        stop_monitor_job()
        return jsonify({"success": True, "message": "أُوقفت المراقبة"}), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@settings_bp.route("/monitor/restart", methods=["POST"])
@login_required
def restart_monitor():
    try:
        success = restart_monitor_job()
        return jsonify({
            "success": success,
            "message": "تمت إعادة الجدولة",
            "interval_minutes": get_setting_int("monitor_interval_minutes", 15),
            "scheduler": get_scheduler_status(),
        }), 200
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@settings_bp.route("/monitor/run", methods=["POST"])
@login_required
def run_monitor_now():
    try:
        from core.tasks import get_task_manager

        manager = get_task_manager()

        def _task(task):
            task.update_progress(total_steps=100, current_step="بدء الفحص...")
            result = trigger_monitor_now()

            check = result.get("check", {})
            changed = check.get("changed", 0)

            if changed > 0:
                task.update_progress(
                    progress=100,
                    current_step=f"اكتمل — {changed} مكتبة متغيّرة",
                )
            else:
                task.update_progress(
                    progress=100,
                    current_step="اكتمل — لا تغييرات",
                )

            return result

        task = manager.submit(
            task_type="monitor_run",
            title="فحص المراقبة",
            description="فحص يدوي",
            func=_task,
        )

        if not task:
            return jsonify({"success": False, "error": "الطابور ممتلئ"}), 503

        return jsonify({
            "success": True,
            "message": "بدأ الفحص",
            "task": task.to_dict(),
        }), 202

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@settings_bp.route("/stats", methods=["GET"])
def get_monitor_stats():
    try:
        from core.models import LibraryModel

        libraries = LibraryModel.get_all()

        library_stats = []
        total_size = 0
        total_files = 0

        for lib in libraries:
            paths = lib.get("paths", [])

            lib_size = sum(p.get("size_bytes") or 0 for p in paths)
            lib_files = sum(p.get("file_count") or 0 for p in paths)

            total_size += lib_size
            total_files += lib_files

            library_stats.append({
                "id": lib["id"],
                "name": lib["name"],
                "type": lib["type"],
                "paths_count": len(paths),
                "size_gb": round(lib_size / (1024 ** 3), 2),
                "files_count": lib_files,
                "paths": [
                    {
                        "path": p["path"],
                        "size_gb": round((p.get("size_bytes") or 0) / (1024 ** 3), 2),
                        "files_count": p.get("file_count") or 0,
                        "last_checked": p.get("last_checked"),
                    }
                    for p in paths
                ],
            })

        return jsonify({
            "success": True,
            "libraries": library_stats,
            "total": {
                "libraries": len(libraries),
                "size_gb": round(total_size / (1024 ** 3), 2),
                "size_tb": round(total_size / (1024 ** 4), 2),
                "files": total_files,
            },
            "scheduler": get_scheduler_status(),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": str(exc)}), 500


# ============================================================
# 📱 Telegram — اختبار الإرسال
# ============================================================

@settings_bp.route("/telegram/test", methods=["POST"])
@login_required
def telegram_test():
    try:
        from core.telegram import send_test_message

        result = send_test_message()

        if result.get("success"):
            return jsonify({
                "success": True,
                "message": "✅ تم إرسال الرسالة بنجاح — تحقق من تليجرام",
                "chat_id": result.get("chat_id"),
            }), 200
        else:
            return jsonify({
                "success": False,
                "error": result.get("error", "فشل الإرسال"),
            }), 400

    except Exception as exc:
        logger.error(f"❌ فشل اختبار تليجرام: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/telegram/info", methods=["GET"])
@login_required
def telegram_info():
    try:
        from core.telegram import get_bot_info, is_telegram_enabled

        info = get_bot_info()

        return jsonify({
            "success": True,
            "enabled": is_telegram_enabled(),
            "bot": info,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🆕 🤖 AI AGENT ENDPOINTS
# ============================================================

@settings_bp.route("/ai", methods=["GET"])
def get_ai_settings_endpoint():
    try:
        ai_info = get_ai_info()

        stats = {}
        usage = {}

        try:
            from core.ai_resolver import get_ai_stats, get_daily_usage
            stats = get_ai_stats()
            usage = get_daily_usage()
        except Exception as exc:
            logger.debug(f"⚠️ فشل جلب إحصائيات AI: {exc}")

        return jsonify({
            "success": True,
            "ai": ai_info,
            "stats": stats,
            "usage": usage,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب إعدادات AI",
            "details": str(exc),
        }), 500


@settings_bp.route("/ai", methods=["POST"])
@login_required
def set_ai_settings_endpoint():
    try:
        data = request.get_json(silent=True) or {}

        if not data:
            return jsonify({
                "success": False,
                "error": "لا توجد بيانات للتحديث",
            }), 400

        normalized = {}
        for key, value in data.items():
            if value is None:
                continue

            if isinstance(value, bool):
                normalized[key] = "true" if value else "false"
            else:
                normalized[key] = str(value)

        result = set_ai_settings(normalized)

        if result.get("failed"):
            logger.warning(
                f"⚠️ فشل حفظ بعض إعدادات AI: {result['failed']}"
            )

        log_activity(
            "ai_settings_changed",
            f"updated={len(result.get('updated', []))}"
        )

        ai_info = get_ai_info()

        logger.info(
            f"{Colors.GREEN}🤖 إعدادات AI محدَّثة: "
            f"enabled={ai_info['enabled']}, "
            f"provider={ai_info['provider']}"
            f"{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": "تم حفظ إعدادات AI",
            "updated": result.get("updated", []),
            "failed": result.get("failed", []),
            "ai": ai_info,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل حفظ إعدادات AI",
            "details": str(exc),
        }), 500


@settings_bp.route("/ai/test", methods=["POST"])
@login_required
def ai_test_endpoint():
    try:
        from core.ai_resolver import test_provider

        result = test_provider()

        if result.get("success"):
            log_activity(
                "ai_test_success",
                f"provider={result.get('provider')}"
            )

            return jsonify({
                "success": True,
                "message": result.get("message", "الاتصال ناجح ✅"),
                "provider": result.get("provider"),
                "model": result.get("model"),
            }), 200
        else:
            return jsonify({
                "success": False,
                "error": result.get("message", "فشل الاختبار"),
                "provider": result.get("provider"),
            }), 400

    except Exception as exc:
        logger.error(f"❌ فشل اختبار AI: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/ai/stats", methods=["GET"])
@login_required
def ai_stats_endpoint():
    try:
        from core.ai_resolver import get_ai_stats

        stats = get_ai_stats()

        return jsonify({
            "success": True,
            "stats": stats,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب إحصائيات AI: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/ai/cache", methods=["GET"])
@login_required
def ai_cache_list_endpoint():
    try:
        from core.ai_resolver import (
            get_cached_titles,
            count_cached_titles,
        )

        limit = request.args.get("limit", type=int, default=100)
        limit = max(1, min(limit, 500))

        offset = request.args.get("offset", type=int, default=0)
        offset = max(0, offset)

        search = request.args.get("search", "").strip() or None

        titles = get_cached_titles(
            limit=limit,
            offset=offset,
            search=search,
        )

        total = count_cached_titles(search=search)

        return jsonify({
            "success": True,
            "titles": titles,
            "count": len(titles),
            "total": total,
            "limit": limit,
            "offset": offset,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل جلب AI cache: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/ai/cache/<int:cache_id>", methods=["DELETE"])
@login_required
def ai_cache_delete_endpoint(cache_id: int):
    try:
        from core.ai_resolver import delete_cached_title

        ok = delete_cached_title(cache_id)

        if not ok:
            return jsonify({
                "success": False,
                "error": "السجل غير موجود",
            }), 404

        log_activity("ai_cache_delete", f"id={cache_id}")

        return jsonify({
            "success": True,
            "message": "تم حذف السجل",
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل حذف cache: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/ai/cache", methods=["DELETE"])
@login_required
def ai_cache_clear_endpoint():
    try:
        data = request.get_json(silent=True) or {}

        if not data.get("confirm"):
            return jsonify({
                "success": False,
                "error": "يجب تأكيد الحذف (confirm=true)",
                "code": "CONFIRMATION_REQUIRED",
            }), 400

        from core.ai_resolver import clear_cache

        deleted = clear_cache(only_failed=False)

        log_activity("ai_cache_clear", f"deleted={deleted}")

        logger.warning(
            f"{Colors.YELLOW}🧹 AI cache: مسح كامل ({deleted} سجل){Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": f"تم مسح {deleted} سجل",
            "deleted": deleted,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل مسح AI cache: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/ai/cache/clear-failed", methods=["POST"])
@login_required
def ai_cache_clear_failed_endpoint():
    try:
        from core.ai_resolver import clear_cache

        deleted = clear_cache(only_failed=True)

        log_activity("ai_cache_clear_failed", f"deleted={deleted}")

        return jsonify({
            "success": True,
            "message": f"تم حذف {deleted} سجل فاشل",
            "deleted": deleted,
        }), 200

    except Exception as exc:
        logger.error(f"❌ فشل حذف السجلات الفاشلة: {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


# ============================================================
# 🆕 معالج المعلقات
# ============================================================

@settings_bp.route("/pending/status", methods=["GET"])
@login_required
def pending_status():
    try:
        from core.pending_processor import (
            get_processor_status,
            get_pending_summary,
        )

        return jsonify({
            "success": True,
            "processor": get_processor_status(),
            "pending": get_pending_summary(),
        }), 200

    except Exception as exc:
        logger.error(f"❌ {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/pending/run", methods=["POST"])
@login_required
def pending_run_now():
    try:
        from core.pending_processor import process_pending_once
        from core.tasks import get_task_manager

        manager = get_task_manager()

        def _task(task):
            task.update_progress(
                total_steps=100,
                current_step="بدء معالجة المعلقات...",
            )

            result = process_pending_once(auto_requeue=True)

            total = result.get("total_pending", 0)
            triggered = len(result.get("triggered_libraries", []))

            if total == 0:
                task.update_progress(
                    progress=100,
                    current_step="✅ لا توجد وسائط معلقة",
                )
            else:
                task.update_progress(
                    progress=100,
                    current_step=(
                        f"اكتمل — {total} معلق، "
                        f"{triggered} مكتبة أُطلقت"
                    ),
                )

            return result

        task = manager.submit(
            task_type="pending_processor",
            title="معالجة المعلقات",
            description="معالجة فورية لكل المعلقات",
            func=_task,
        )

        if not task:
            return jsonify({
                "success": False,
                "error": "الطابور ممتلئ",
                "code": "QUEUE_FULL",
            }), 503

        return jsonify({
            "success": True,
            "message": "بدأت معالجة المعلقات",
            "task": task.to_dict(),
        }), 202

    except Exception as exc:
        logger.error(f"❌ {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@settings_bp.route("/pending/requeue-failed", methods=["POST"])
@login_required
def requeue_failed_now():
    try:
        from core.pending_processor import requeue_old_failed

        data = request.get_json(silent=True) or {}
        hours = int(data.get("hours", 0))
        hours = max(0, min(hours, 8760))

        count = requeue_old_failed(hours=hours)

        return jsonify({
            "success": True,
            "requeued": count,
            "hours": hours,
            "message": f"تم إعادة {count} وسيط فاشل إلى pending",
        }), 200

    except Exception as exc:
        logger.error(f"❌ {exc}")
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500