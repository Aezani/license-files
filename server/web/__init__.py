"""
🎨 MizPlex Web Package
========================
حزمة الواجهة (HTML/CSS/JS).
- تسجيل الـ Blueprint الخاص بالواجهة
- تسجيل الفلاتر المخصصة للقوالب
- دوال مساعدة للقوالب
"""

import logging
import os
from datetime import datetime
from pathlib import Path

from flask import Flask, url_for
from jinja2 import ChoiceLoader, FileSystemLoader

from web.routes import web_bp
from config import Colors, APP_NAME, APP_VERSION

logger = logging.getLogger("mizplex.web")

__version__ = "1.0.0"


# ============================================================
# 🔧 تسجيل الواجهة في تطبيق Flask
# ============================================================

def register_web(app: Flask) -> None:
    """
    تسجيل Blueprint الواجهة + إعداد الفلاتر.

    Args:
        app: تطبيق Flask
    """
    app.register_blueprint(web_bp)

    _register_template_filters(app)
    _register_template_globals(app)

    # التأكد من أن مجلد القوالب مُسجَّل في Flask
    templates_dir = Path(__file__).parent / "templates"

    if templates_dir.exists():
        loaders = [FileSystemLoader(str(templates_dir))]

        if app.jinja_loader:
            if hasattr(app.jinja_loader, "loaders"):
                loaders.extend(app.jinja_loader.loaders)
            else:
                loaders.append(app.jinja_loader)

        app.jinja_loader = ChoiceLoader(loaders)

    logger.info(
        f"{Colors.GREEN}✅ تم تسجيل الواجهة (Blueprint: {web_bp.name}){Colors.RESET}"
    )


# ============================================================
# 🎨 فلاتر القوالب المخصصة
# ============================================================

def _register_template_filters(app: Flask) -> None:
    """تسجيل الفلاتر المخصصة للاستخدام في القوالب"""

    @app.template_filter("format_size")
    def format_size_filter(size_bytes) -> str:
        """تحويل حجم البايت إلى صيغة مقروءة"""
        if not size_bytes:
            return "0 ب"
        try:
            size = float(size_bytes)
        except (ValueError, TypeError):
            return "0 ب"

        for unit in ["ب", "ك.ب", "م.ب", "ج.ب", "ت.ب"]:
            if size < 1024:
                return f"{size:.2f} {unit}"
            size /= 1024
        return f"{size:.2f} ب.ت"

    @app.template_filter("format_number")
    def format_number_filter(value) -> str:
        """تنسيق الأرقام بفواصل الآلاف"""
        try:
            return f"{int(value):,}"
        except (ValueError, TypeError):
            return str(value)

    @app.template_filter("truncate_text")
    def truncate_text_filter(text, length=100) -> str:
        """قطع النص مع ..."""
        if not text:
            return ""
        text = str(text)
        if len(text) <= length:
            return text
        return text[:length].rsplit(" ", 1)[0] + "..."

    @app.template_filter("format_date")
    def format_date_filter(date_value) -> str:
        """تنسيق التاريخ بالعربية"""
        if not date_value:
            return ""

        try:
            if isinstance(date_value, str):
                dt = datetime.fromisoformat(date_value.replace(" ", "T"))
            else:
                dt = date_value

            now = datetime.now()
            diff = now - dt
            seconds = diff.total_seconds()

            if seconds < 60:
                return "الآن"
            if seconds < 3600:
                minutes = int(seconds / 60)
                return f"منذ {minutes} دقيقة"
            if seconds < 86400:
                hours = int(seconds / 3600)
                return f"منذ {hours} ساعة"
            if seconds < 604800:
                days = int(seconds / 86400)
                return f"منذ {days} يوم"
            if seconds < 2592000:
                weeks = int(seconds / 604800)
                return f"منذ {weeks} أسبوع"

            return dt.strftime("%Y-%m-%d")

        except (ValueError, TypeError, AttributeError):
            return str(date_value)

    @app.template_filter("rating_stars")
    def rating_stars_filter(rating) -> str:
        """تحويل التقييم إلى نجوم"""
        try:
            r = float(rating)
        except (ValueError, TypeError):
            return "☆☆☆☆☆"

        stars = round(r / 2)
        stars = max(0, min(5, stars))
        return "★" * stars + "☆" * (5 - stars)

    @app.template_filter("poster_url")
    def poster_url_filter(path) -> str:
        """بناء URL كامل للبوستر"""
        if not path:
            return "/static/img/placeholder_poster.svg"
        return f"/cache/{path}"

    @app.template_filter("backdrop_url")
    def backdrop_url_filter(path) -> str:
        """بناء URL كامل للخلفية"""
        if not path:
            return ""
        return f"/cache/{path}"

    @app.template_filter("actor_url")
    def actor_url_filter(path) -> str:
        """بناء URL لصورة ممثل"""
        if not path:
            return "/static/img/placeholder_actor.svg"
        return f"/cache/{path}"


# ============================================================
# 🌐 متغيرات عامة للقوالب
# ============================================================

def _register_template_globals(app: Flask) -> None:
    """تسجيل متغيرات ودوال عامة متاحة في كل القوالب"""

    @app.context_processor
    def inject_globals():
        return {
            "APP_NAME": APP_NAME,
            "APP_VERSION": APP_VERSION,
            "current_year": datetime.now().year,
        }


# ============================================================
# 📦 التصدير
# ============================================================

__all__ = [
    "register_web",
    "web_bp",
]