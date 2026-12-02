"""
⚙️ MizPlex — ملف الإعدادات المركزي
=====================================
الإصدار: 1.5.0 — 🆕 AI Agent for TMDB Resolution

ملاحظة: إعدادات AI الآن في DB (Settings UI).
config.py يحتفظ فقط بالقيم الافتراضية والثوابت.
"""

import os
from pathlib import Path


# ============================================================
# 📂 المسارات الأساسية
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
LOGS_DIR = BASE_DIR / "logs"
DB_PATH = DATA_DIR / "mizplex.db"

CACHE_POSTERS_DIR = CACHE_DIR / "posters"
CACHE_BACKDROPS_DIR = CACHE_DIR / "backdrops"
CACHE_LOGOS_DIR = CACHE_DIR / "logos"
CACHE_ACTORS_DIR = CACHE_DIR / "actors"
CACHE_THUMBS_DIR = CACHE_DIR / "thumbs"

for _path in (
    DATA_DIR, CACHE_DIR, CACHE_POSTERS_DIR, CACHE_BACKDROPS_DIR,
    CACHE_LOGOS_DIR, CACHE_ACTORS_DIR, CACHE_THUMBS_DIR, LOGS_DIR,
):
    _path.mkdir(parents=True, exist_ok=True)


# ============================================================
# 🔑 مفاتيح APIs (تبقى في config لأنها ثابتة)
# ============================================================

TMDB_API_KEY = os.environ.get("MIZPLEX_TMDB_KEY", "3fd2be6f0c70a2a598f084ddfb75487c")
FANART_API_KEY = os.environ.get("MIZPLEX_FANART_KEY", "f6050b1d303eb5dbd8f8d2235e128cb5")
FANART_DISABLED = True


# ============================================================
# 🌐 إعدادات السيرفر
# ============================================================

HOST = "0.0.0.0"
PORT = 9909
DEBUG = False
SECRET_KEY = os.environ.get(
    "MIZPLEX_SECRET_KEY",
    "mizplex-super-secret-key-change-me-in-production-2026",
)


# ============================================================
# 👤 المسؤول الافتراضي
# ============================================================

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "ayaali770185231**"


# ============================================================
# 🔐 قيود التصفح
# ============================================================

ALLOWED_ROOTS = [
    "/z/", "/k/", "/h/", "/i/", "/t/", "/f/", "/e/", "/g/",
    "/home/", "/media/", "/mnt/", "/data/", "/srv/", "/opt/",
    "/Volumes/",
]


# ============================================================
# 🎬 الماسح الضوئي
# ============================================================

VIDEO_EXTENSIONS = (
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".ts",
)
SEASON_FOLDER_PREFIXES = ("s", "season", "موسم")


# ============================================================
# 🖼️ إعدادات APIs والكاش
# ============================================================

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w780"
TMDB_IMAGE_W500 = "https://image.tmdb.org/t/p/w185"
FANART_BASE_URL = "https://webservice.fanart.tv/v3"

REQUEST_TIMEOUT = 10
MAX_ACTORS = 4
RECENTLY_ADDED_LIMIT = 5
SIMILAR_LIMIT = 20
CACHE_TTL_DAYS = 7

METADATA_DOWNLOAD_IMAGES = True
METADATA_DOWNLOAD_ACTORS = False
METADATA_PARALLEL_DOWNLOADS = 3


# ============================================================
# 🤖 AI Agent — ثوابت فقط
# ============================================================
# القيم الفعلية تُقرأ من DB (Settings UI)
# هذه مجرد defaults تُستخدم قبل أول تشغيل أو عند reset
# ============================================================

AI_DEFAULT_MODELS = {
    "gemini": "gemini-3.6-flash",      # ✅ محدّث سبتمبر 2026
    "deepseek": "deepseek-chat",
    "openai": "gpt-4o-mini",
}

AI_ENDPOINTS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    "deepseek": "https://api.deepseek.com/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
}

AI_PROVIDERS_LIST = [
    {
        "value": "gemini",
        "label": "Google Gemini",
        "label_ar": "جوجل جيميناي (مجاني)",
        "default_model": "gemini-1.5-flash",
        "signup_url": "https://aistudio.google.com/app/apikey",
        "free_tier": "1500 طلب/يوم",
        "color": "#4285F4",
    },
    {
        "value": "deepseek",
        "label": "DeepSeek",
        "label_ar": "ديب سيك (رخيص جداً)",
        "default_model": "deepseek-chat",
        "signup_url": "https://platform.deepseek.com/api_keys",
        "free_tier": "مدفوع (~$0.14/M)",
        "color": "#4D6BFE",
    },
    {
        "value": "openai",
        "label": "OpenAI",
        "label_ar": "أوبن إي آي (الأدق)",
        "default_model": "gpt-4o-mini",
        "signup_url": "https://platform.openai.com/api-keys",
        "free_tier": "مدفوع (~$0.15/M)",
        "color": "#10A37F",
    },
]


# ============================================================
# 📡 محرك البث
# ============================================================

STREAM_CHUNK_SIZE = 1024 * 1024
STREAM_MIME_TYPES = {
    ".mp4": "video/mp4",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".flv": "video/x-flv",
    ".ts": "video/mp2t",
}


# ============================================================
# 🎨 ألوان الطرفية
# ============================================================

class Colors:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    BLACK = "\033[30m"
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"
    BG_RED = "\033[41m"
    BG_GREEN = "\033[42m"
    BG_BLUE = "\033[44m"


# ============================================================
# 📝 التسجيل
# ============================================================

LOG_FILE = LOGS_DIR / "mizplex.log"
LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


# ============================================================
# ℹ️ معلومات المشروع
# ============================================================

APP_NAME = "MizPlex"
APP_VERSION = "1.5.0"
APP_DESCRIPTION = "نظام إدارة مكتبة وسائط محلي احترافي"
APP_LANGUAGE = "ar"
APP_DIRECTION = "rtl"
