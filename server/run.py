"""
🚀 MizPlex — نقطة الدخول الرئيسية
====================================
يجمع كل المكونات ويشغّل السيرفر على 9909.

✅ الإصدار 2.6:
- 🆕 إغلاق Telegram Session عند إيقاف السيرفر
- 🆕 init_reports_tables() — تهيئة جدول البلاغات
- 🆕 teardown_appcontext — إغلاق DB بعد كل طلب
- 🆕 معالج InterfaceError مع retry
- 🆕 traceback كامل لخطأ 500
- 🆕 PROPAGATE_EXCEPTIONS
"""

import os
import sys
import logging
import atexit
import traceback as tb
from logging.handlers import TimedRotatingFileHandler
from datetime import timedelta
from pathlib import Path

from flask import Flask, jsonify, send_from_directory, request
from jinja2 import ChoiceLoader, FileSystemLoader
from werkzeug.exceptions import HTTPException

from config import (
    APP_NAME,
    APP_VERSION,
    HOST,
    PORT,
    DEBUG,
    SECRET_KEY,
    CACHE_DIR,
    LOG_FILE,
    LOG_LEVEL,
    LOG_FORMAT,
    LOG_DATE_FORMAT,
    Colors,
)


# ============================================================
# 📝 إعداد التسجيل
# ============================================================

LOG_RETENTION_DAYS = 7
LOG_MAX_BYTES_PER_FILE = 50 * 1024 * 1024
LOG_BACKUP_COUNT = LOG_RETENTION_DAYS


def setup_logging() -> logging.Logger:
    """إعداد نظام التسجيل (ملف + طرفية)."""
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("mizplex")
    logger.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
    logger.handlers.clear()

    formatter = logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT)

    try:
        file_handler = TimedRotatingFileHandler(
            filename=str(LOG_FILE),
            when="midnight",
            interval=1,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
            delay=False,
            utc=False,
        )
        file_handler.suffix = "%Y-%m-%d"
        file_handler.setFormatter(formatter)
        file_handler.setLevel(logging.DEBUG)
        logger.addHandler(file_handler)

    except Exception as e:
        print(f"⚠️ فشل إعداد FileHandler: {e}")
        try:
            file_handler = logging.FileHandler(str(LOG_FILE), encoding="utf-8")
            file_handler.setFormatter(formatter)
            file_handler.setLevel(logging.DEBUG)
            logger.addHandler(file_handler)
        except Exception as e2:
            print(f"❌ فشل fallback: {e2}")

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)
    logger.addHandler(console_handler)

    logger.info("=" * 60)
    logger.info(f"📝 Logging initialized — rotation: daily at midnight")
    logger.info(f"   Retention: {LOG_RETENTION_DAYS} days")
    logger.info(f"   Log file: {LOG_FILE}")
    logger.info("=" * 60)

    return logger


logger = setup_logging()


# ============================================================
# 🆕 دوال مساعدة
# ============================================================

def get_logs_size() -> dict:
    """حساب حجم الـ logs الحالي."""
    try:
        logs_dir = LOG_FILE.parent

        current_size = 0
        total_size = 0
        backup_files = 0
        backup_size = 0
        files_list = []

        if LOG_FILE.exists():
            current_size = LOG_FILE.stat().st_size
            total_size += current_size
            files_list.append({
                "name": LOG_FILE.name,
                "size_bytes": current_size,
                "size_mb": round(current_size / (1024 * 1024), 3),
                "is_current": True,
            })

        for f in sorted(logs_dir.glob(f"{LOG_FILE.name}.*")):
            if not f.is_file():
                continue
            try:
                size = f.stat().st_size
                total_size += size
                backup_size += size
                backup_files += 1
                files_list.append({
                    "name": f.name,
                    "size_bytes": size,
                    "size_mb": round(size / (1024 * 1024), 3),
                    "is_current": False,
                })
            except OSError:
                continue

        return {
            "current_file_mb": round(current_size / (1024 * 1024), 3),
            "total_size_mb": round(total_size / (1024 * 1024), 3),
            "backup_files": backup_files,
            "backup_size_mb": round(backup_size / (1024 * 1024), 3),
            "files": files_list,
        }

    except Exception as e:
        return {
            "error": str(e),
            "current_file_mb": 0,
            "total_size_mb": 0,
            "backup_files": 0,
            "backup_size_mb": 0,
            "files": [],
        }


# ============================================================
# 🏗️ إنشاء التطبيق
# ============================================================

def create_app() -> Flask:
    """إنشاء وتكوين تطبيق Flask."""

    base_dir = Path(__file__).parent.resolve()
    web_templates_dir = base_dir / "web" / "templates"
    web_static_dir = base_dir / "web" / "static"

    app = Flask(
        __name__,
        static_folder=str(web_static_dir),
        static_url_path="/static",
        template_folder=str(web_templates_dir),
    )

    app.config.update(
        SECRET_KEY=SECRET_KEY,
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        JSON_SORT_KEYS=False,
        JSON_AS_ASCII=False,
        TEMPLATES_AUTO_RELOAD=DEBUG,
        PROPAGATE_EXCEPTIONS=True,
    )

    # ─── Jinja Loaders ───
    loaders = []
    if web_templates_dir.exists():
        loaders.append(FileSystemLoader(str(web_templates_dir)))

    if app.jinja_loader:
        if hasattr(app.jinja_loader, "loaders"):
            loaders.extend(app.jinja_loader.loaders)
        else:
            loaders.append(app.jinja_loader)

    if loaders:
        app.jinja_loader = ChoiceLoader(loaders)
        logger.info(f"✅ مسار القوالب: {web_templates_dir}")

    # ─── قاعدة البيانات ───
    from core.database import init_database
    from core.feedback import init_feedback_tables
    from core.reports import init_reports_tables
    try:
        init_database()
        init_feedback_tables()
        init_reports_tables()
        logger.info("✅ قاعدة البيانات جاهزة")
    except Exception as exc:
        logger.error(f"❌ فشل تهيئة DB: {exc}")
        raise

    # ─── APIs ───
    from api import register_api
    register_api(app)
    logger.info("✅ تم تسجيل APIs")

    # ─── الواجهة ───
    from web import register_web
    register_web(app)
    logger.info("✅ تم تسجيل الواجهة")

    register_cache_route(app)
    register_logs_routes(app)

    start_scheduler()

    register_error_handlers(app)

    # ═══════════════════════════════════════════════════════════
    # ✅ إغلاق DB بعد كل طلب
    # ═══════════════════════════════════════════════════════════
    @app.teardown_appcontext
    def close_db(error):
        """إغلاق اتصال DB لـ Thread الحالي بعد كل طلب."""
        try:
            from core.database import close_db_connection
            close_db_connection()
        except Exception as exc:
            logger.debug(f"⚠️ فشل إغلاق DB: {exc}")

    return app


# ============================================================
# 📊 Logs Routes
# ============================================================

def register_logs_routes(app: Flask) -> None:
    """مسارات لعرض إحصائيات الـ logs."""

    @app.route("/api/logs/stats", methods=["GET"])
    def api_logs_stats():
        return jsonify({
            "success": True,
            "stats": get_logs_size(),
            "config": {
                "rotation": "daily",
                "retention_days": LOG_RETENTION_DAYS,
                "max_size_per_file_mb": LOG_MAX_BYTES_PER_FILE / (1024 * 1024),
            },
        })


# ============================================================
# 🆕 تشغيل Scheduler
# ============================================================

def start_scheduler() -> None:
    """تشغيل المراقبة والتنظيف التلقائي."""
    try:
        from core.scheduler import (
            init_scheduler,
            start_monitor_job,
            start_hourly_cleanup_job,
            start_daily_cleanup_job,
            SERVER_TIMEZONE,
        )
        from core.settings import get_setting_bool, get_setting_int

        scheduler = init_scheduler()

        logger.info(f"🌍 Scheduler timezone: {SERVER_TIMEZONE}")

        enabled = get_setting_bool("monitor_enabled", True)
        interval = get_setting_int("monitor_interval_minutes", 15)

        if enabled:
            start_monitor_job()
            logger.info(f"✅ المراقبة: كل {interval} دقيقة")
        else:
            logger.info("ℹ️ المراقبة معطّلة")

        start_hourly_cleanup_job()
        hours = get_setting_int("notifications_retention_hours", 12)
        logger.info(f"✅ التنظيف الساعي: إشعارات > {hours} ساعة")

        start_daily_cleanup_job()
        logger.info("✅ التنظيف اليومي: 03:00 صباحاً")

        try:
            logs_stats = get_logs_size()
            logger.info(
                f"📝 Logs: current={logs_stats['current_file_mb']}MB, "
                f"backup={logs_stats['backup_files']} files, "
                f"total={logs_stats['total_size_mb']}MB"
            )
        except Exception:
            pass

    except ImportError as exc:
        logger.warning(f"⚠️ APScheduler غير مثبت: {exc}")
        logger.info("💡 pip install APScheduler")
    except Exception as exc:
        logger.error(f"❌ فشل تشغيل Scheduler: {exc}")


def stop_scheduler() -> None:
    """إيقاف Scheduler عند إنهاء السيرفر."""
    try:
        from core.scheduler import shutdown_scheduler
        shutdown_scheduler(wait=False)
    except Exception:
        pass


def stop_task_manager() -> None:
    """إيقاف TaskManager عند إنهاء السيرفر."""
    try:
        from core.tasks import get_task_manager
        manager = get_task_manager()
        manager.shutdown(wait=False)
    except Exception:
        pass


# ============================================================
# 🆕 إغلاق Telegram Session
# ============================================================

def stop_telegram_session() -> None:
    """إغلاق Session Telegram عند إيقاف السيرفر."""
    try:
        from core.telegram import close_telegram_session
        close_telegram_session()
    except Exception:
        pass


# ============================================================
# 🖼️ خدمة ملفات الكاش
# ============================================================

def register_cache_route(app: Flask) -> None:
    @app.route("/cache/<path:file_path>")
    def serve_cache_file(file_path: str):
        if ".." in file_path or file_path.startswith("/"):
            return jsonify({"error": "مسار غير صالح"}), 400

        try:
            target = (CACHE_DIR / file_path).resolve()
            cache_root = CACHE_DIR.resolve()
            target.relative_to(cache_root)
        except (ValueError, OSError):
            return jsonify({"error": "غير موجود"}), 404

        if not target.exists() or not target.is_file():
            return jsonify({"error": "غير موجود"}), 404

        return send_from_directory(str(cache_root), file_path, max_age=86400 * 7)


# ============================================================
# 🚨 معالجات الأخطاء
# ============================================================

def register_error_handlers(app: Flask) -> None:
    """تسجيل معالجات 404, 405, 500, Exception."""

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "error": "نقطة الاتصال غير موجودة",
                "code": "NOT_FOUND",
                "path": request.path,
            }), 404
        return error

    @app.errorhandler(405)
    def method_not_allowed(error):
        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "error": "الطريقة غير مسموحة",
                "code": "METHOD_NOT_ALLOWED",
                "path": request.path,
            }), 405
        return error

    @app.errorhandler(500)
    def internal_error(error):
        """مع traceback كامل للتشخيص."""
        original = getattr(error, "original_exception", None)

        logger.error("=" * 70)
        logger.error(f"❌ خطأ 500 في: {request.method} {request.path}")
        logger.error(f"   Args: {dict(request.args)}")

        try:
            headers_summary = {
                k: v for k, v in request.headers.items()
                if k.lower() in (
                    "x-api-token", "x-device-id",
                    "user-agent", "content-type"
                )
            }
            logger.error(f"   Headers: {headers_summary}")
        except Exception:
            pass

        if original:
            logger.error(f"   Exception type: {type(original).__name__}")
            logger.error(f"   Exception message: {original}")
            logger.error(f"   Traceback:")
            logger.error(tb.format_exc())
        else:
            logger.error(f"   Error: {error}")

        logger.error("=" * 70)

        if request.path.startswith("/api/"):
            response = {
                "success": False,
                "error": "خطأ داخلي في السيرفر",
                "code": "INTERNAL_ERROR",
                "path": request.path,
            }

            if DEBUG:
                response["traceback"] = tb.format_exc()
                response["exception"] = (
                    str(original) if original else str(error)
                )

            return jsonify(response), 500

        return error

    @app.errorhandler(Exception)
    def unhandled_exception(error):
        """يمسك أي استثناء غير معالج."""

        if isinstance(error, HTTPException):
            return error

        logger.error("=" * 70)
        logger.error(
            f"❌ استثناء غير معالج في: "
            f"{request.method} {request.path}"
        )
        logger.error(f"   Type: {type(error).__name__}")
        logger.error(f"   Message: {error}")
        logger.error(f"   Traceback:")
        logger.error(tb.format_exc())
        logger.error("=" * 70)

        if request.path.startswith("/api/"):
            response = {
                "success": False,
                "error": "خطأ غير متوقع",
                "code": "UNHANDLED_EXCEPTION",
                "path": request.path,
            }

            if DEBUG:
                response["traceback"] = tb.format_exc()
                response["exception"] = str(error)

            return jsonify(response), 500

        return error


# ============================================================
# 🖨️ لافتة الترحيب
# ============================================================

def print_banner() -> None:
    """طباعة لافتة MizPlex."""
    banner = f"""
{Colors.CYAN}{Colors.BOLD}
╔══════════════════════════════════════════════════════════════╗
║                                                              ║
║   {Colors.YELLOW}███╗   ███╗██╗███████╗██████╗ ██╗     ███████╗██╗  ██╗{Colors.CYAN}   ║
║   {Colors.YELLOW}████╗ ████║██║╚══███╔╝██╔══██╗██║     ██╔════╝╚██╗██╔╝{Colors.CYAN}   ║
║   {Colors.YELLOW}██╔████╔██║██║  ███╔╝ ██████╔╝██║     █████╗   ╚███╔╝ {Colors.CYAN}   ║
║   {Colors.YELLOW}██║╚██╔╝██║██║ ███╔╝  ██╔═══╝ ██║     ██╔══╝   ██╔██╗ {Colors.CYAN}   ║
║   {Colors.YELLOW}██║ ╚═╝ ██║██║███████╗██║     ███████╗███████╗██╔╝ ██╗{Colors.CYAN}   ║
║   {Colors.YELLOW}╚═╝     ╚═╝╚═╝╚══════╝╚═╝     ╚══════╝╚══════╝╚═╝  ╚═╝{Colors.CYAN}   ║
║                                                              ║
║              {Colors.WHITE}🎬 نظام إدارة مكتبة الوسائط المحلي{Colors.CYAN}               ║
║                       {Colors.WHITE}الإصدار {APP_VERSION}{Colors.CYAN}                            ║
║                                                              ║
╚══════════════════════════════════════════════════════════════╝
{Colors.RESET}
"""
    print(banner)


def print_startup_info() -> None:
    """معلومات التشغيل."""
    print(f"{Colors.BOLD}📋 معلومات التشغيل:{Colors.RESET}")
    print(
        f"   🌐 العنوان: {Colors.YELLOW}"
        f"http://localhost:{PORT}{Colors.RESET}"
    )
    print(
        f"   🌐 الشبكة:  {Colors.YELLOW}"
        f"http://0.0.0.0:{PORT}{Colors.RESET}"
    )
    print(
        f"   👤 المسؤول: {Colors.YELLOW}admin{Colors.RESET} / "
        f"{Colors.YELLOW}password123{Colors.RESET}"
    )

    try:
        from core.scheduler import SERVER_TIMEZONE
        print(
            f"   🌍 Timezone: {Colors.GREEN}"
            f"{SERVER_TIMEZONE}{Colors.RESET}"
        )
    except Exception:
        pass

    try:
        from core.settings import get_setting_bool, get_setting_int
        enabled = get_setting_bool("monitor_enabled", True)
        interval = get_setting_int("monitor_interval_minutes", 15)
        notif_hours = get_setting_int("notifications_retention_hours", 12)

        if enabled:
            print(
                f"   📡 المراقبة: {Colors.GREEN}"
                f"مفعّلة كل {interval} دقيقة{Colors.RESET}"
            )
        else:
            print(f"   📡 المراقبة: {Colors.YELLOW}معطّلة{Colors.RESET}")

        print(
            f"   🧹 التنظيف:  {Colors.GREEN}"
            f"إشعارات > {notif_hours} ساعة{Colors.RESET}"
        )
    except Exception:
        pass

    try:
        logs = get_logs_size()
        print(
            f"   📝 Logs:    {Colors.GREEN}"
            f"{logs['current_file_mb']:.1f} MB "
            f"({logs['backup_files']} backup files){Colors.RESET}"
        )
    except Exception:
        pass

    # ─── حالة Telegram ───
    try:
        from core.telegram import is_telegram_enabled
        if is_telegram_enabled():
            print(f"   📱 Telegram: {Colors.GREEN}مفعّل{Colors.RESET}")
        else:
            print(f"   📱 Telegram: {Colors.YELLOW}غير مفعّل{Colors.RESET}")
    except Exception:
        pass

    print(f"   🔧 الوضع:   {'تطوير' if DEBUG else 'إنتاج'}")
    print()
    print(f"{Colors.GREEN}اضغط Ctrl+C لإيقاف السيرفر{Colors.RESET}")
    print(f"{Colors.CYAN}{'─' * 62}{Colors.RESET}")
    print()


# ============================================================
# 🎯 نقطة الدخول
# ============================================================

atexit.register(stop_scheduler)
atexit.register(stop_task_manager)
atexit.register(stop_telegram_session)


def main() -> None:
    """الدالة الرئيسية."""
    print_banner()

    try:
        app = create_app()
    except Exception as exc:
        logger.critical(f"❌ فشل إنشاء التطبيق: {exc}")
        tb.print_exc()
        sys.exit(1)

    print_startup_info()

    try:
        app.run(
            host=HOST,
            port=PORT,
            debug=DEBUG,
            use_reloader=False,
            threaded=True,
        )
    except KeyboardInterrupt:
        print(
            f"\n{Colors.YELLOW}👋 تم إيقاف MizPlex بنجاح{Colors.RESET}\n"
        )
    except OSError as exc:
        logger.critical(f"❌ فشل تشغيل السيرفر على {PORT}: {exc}")
        logger.info(f"💡 تأكد من أن المنفذ {PORT} غير مستخدم:")
        logger.info(f"   lsof -i :{PORT}")
        sys.exit(1)


if __name__ == "__main__":
    main()