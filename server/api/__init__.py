"""
🌐 MizPlex API Package
========================
تسجيل كل Blueprints للـ API.
"""

import logging

from flask import Flask, jsonify

from api.auth import auth_bp
from api.libraries import libraries_bp
from api.browse import browse_bp
from api.media import media_bp
from api.recently import recently_bp
from api.stream import stream_bp
from api.progress import progress_bp
from api.system import system_bp
from api.tasks import tasks_bp
from api.settings import settings_bp
from api.tokens import tokens_bp
from api.setup import setup_bp
from api.devices import devices_bp
from api.notifications import notifications_bp
from api.download import download_bp
from api.hls import hls_bp
from api.feedback import feedback_bp
from api.reports import reports_bp
from api.playback import playback_bp
from api.actors import actors_bp
from api.feed import feed_bp          # ← 🆕 أضف هذا السطر

from config import Colors

logger = logging.getLogger("mizplex.api")

__version__ = "1.0.0"


ALL_BLUEPRINTS = [
    auth_bp,
    libraries_bp,
    browse_bp,
    media_bp,
    recently_bp,
    stream_bp,
    progress_bp,
    system_bp,
    tasks_bp,
    settings_bp,
    tokens_bp,
    setup_bp,
    devices_bp,
    notifications_bp,
    download_bp,
    hls_bp,
    feedback_bp,
    reports_bp,
    playback_bp,
    actors_bp,
    feed_bp,        # ← 🆕 أضف هذا
]


def register_api(app: Flask) -> None:
    """تسجيل كل Blueprints في تطبيق Flask"""
    for blueprint in ALL_BLUEPRINTS:
        app.register_blueprint(blueprint)
    _register_error_handlers(app)
    logger.info(
        f"{Colors.GREEN}✅ {len(ALL_BLUEPRINTS)} Blueprints API{Colors.RESET}"
    )


def _register_error_handlers(app: Flask) -> None:
    """معالجات الأخطاء الموحّدة للـ API"""

    @app.errorhandler(404)
    def not_found(error):
        from flask import request
        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "error": "غير موجودة",
                "code": "NOT_FOUND",
            }), 404
        return error

    @app.errorhandler(405)
    def method_not_allowed(error):
        from flask import request
        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "error": "الطريقة غير مسموحة",
                "code": "METHOD_NOT_ALLOWED",
            }), 405
        return error

    @app.errorhandler(500)
    def internal_error(error):
        from flask import request
        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "error": "خطأ داخلي",
                "code": "INTERNAL_ERROR",
            }), 500
        return error


__all__ = ["register_api", "ALL_BLUEPRINTS"]