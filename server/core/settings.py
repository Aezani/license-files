"""
⚙️ MizPlex — إدارة الإعدادات
==============================
- قراءة/كتابة الإعدادات في DB
- قيم افتراضية
- كاش في الذاكرة (للسرعة)
- ✅ سرعة التنزيل بـ KB/s
- إعداد البث المباشر (live_tv_enabled) + الروابط الجديدة
- إعدادات التحديث الإجباري (app_update)
- 🆕 إعدادات AI Agent (Gemini / DeepSeek / OpenAI)
- 🆕 إعدادات صندوق البريد والبلاغات

الإصدار: 2.2
"""

import logging
import threading
from typing import Optional

from core.database import get_db_connection, log_activity
from config import Colors

logger = logging.getLogger("mizplex.settings")


# ============================================================
# 🗂️ القيم الافتراضية
# ============================================================

DEFAULT_SETTINGS = {
    "tmdb_rate_limit_ms": "0",
    "monitor_enabled": "true",
    "monitor_interval_minutes": "15",
    "monitor_auto_scan": "true",
    "monitor_auto_metadata": "true",

    "tmdb_language": "ar",
    "tmdb_max_actors": "4",
    "tmdb_download_actor_images": "false",

    "cache_ttl_days": "7",

    "recently_added_limit": "10",
    "items_per_page": "60",

    "notifications_enabled": "true",

    # ✅ v2.0: سرعة التنزيل بـ KB/s
    "download_speed_enabled": "true",
    "max_download_speed_kbps": "0",

    # 📺 البث المباشر
    "live_tv_enabled": "false",
    "live_tv_api_url": "",       # 🆕 رابط جلب القنوات (JSON)
    "live_tv_base_url": "",      # 🆕 رابط سيرفر البث (HLS Base)

    # 🆕 صندوق البريد والبلاغات
    "feedback_enabled": "true",
    "reports_enabled": "true",

    # التحديث الإجباري
    "app_latest_version": "1.0.0",
    "app_min_version": "1.0.0",
    "app_force_update": "false",
    "app_update_url": "",
    "app_update_message": "يرجى تحديث التطبيق للاستمرار",
    "app_update_size_mb": "0",

    # 📱 Telegram Notifications
    "telegram_enabled": "false",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "telegram_notify_feedback": "true",
    "telegram_notify_reports": "true",
    "telegram_notify_urgent_only": "false",

    # 🆕 🤖 AI Agent — TMDB Title Resolution
    "ai_enabled": "false",
    "ai_provider": "gemini",
    "ai_api_key": "",
    "ai_model": "",
    "ai_min_confidence": "0.75",
    "ai_daily_limit": "1400",
    "ai_auto_scan": "true",
    "ai_fallback_search": "true",
    "ai_cache_enabled": "true",
    "ai_timeout_seconds": "30",
    # 🆕 Feed للـ MikroTik Hotspot
    "plex_feed_public_limit": "20",
    "plex_feed_public_key": "mizplex-feed-2026",   # ← مفتاح افتراضي (غيّره!)
}


# ============================================================
# 📝 الأنواع المسموحة
# ============================================================

SETTING_TYPES = {
    "monitor_enabled": "bool",
    "monitor_interval_minutes": "int_range:1-1440",
    "monitor_auto_scan": "bool",
    "monitor_auto_metadata": "bool",

    "tmdb_language": "choices:ar,en-US",
    "tmdb_max_actors": "int_range:1-20",
    "tmdb_download_actor_images": "bool",

    "cache_ttl_days": "int_range:1-365",

    "recently_added_limit": "int_range:1-50",
    "items_per_page": "int_range:10-200",

    "notifications_enabled": "bool",

    # ✅ v2.0: KB/s (0 - 100 MB/s)
    "download_speed_enabled": "bool",
    "max_download_speed_kbps": "int_range:0-102400",

    "live_tv_enabled": "bool",
    "live_tv_api_url": "string",
    "live_tv_base_url": "string",

    # 🆕 صندوق البريد والبلاغات
    "feedback_enabled": "bool",
    "reports_enabled": "bool",

    "app_latest_version": "string",
    "app_min_version": "string",
    "app_force_update": "bool",
    "app_update_url": "string",
    "app_update_message": "string",
    "app_update_size_mb": "string",

    # 🆕 🤖 AI Agent
    "ai_enabled": "bool",
    "ai_provider": "choices:gemini,deepseek,openai",
    "ai_api_key": "string_500",
    "ai_model": "string",
    "ai_min_confidence": "float_range:0.0-1.0",
    "ai_daily_limit": "int_range:10-100000",
    "ai_auto_scan": "bool",
    "ai_fallback_search": "bool",
    "ai_cache_enabled": "bool",
    "ai_timeout_seconds": "int_range:5-120",
    # 🆕 Feed
    "plex_feed_public_limit": "int_range:1-50",
    "plex_feed_public_key": "string",
}


# ============================================================
# 🎯 Cache في الذاكرة
# ============================================================

_cache: dict = {}
_cache_lock = threading.Lock()


# ============================================================
# 📖 قراءة
# ============================================================

def get_setting(key: str, default: str = None) -> Optional[str]:
    with _cache_lock:
        if key in _cache:
            return _cache[key]

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cursor.fetchone()

        if row:
            value = row["value"]
        else:
            value = DEFAULT_SETTINGS.get(key, default)

        with _cache_lock:
            _cache[key] = value

        return value

    finally:
        cursor.close()


def get_setting_bool(key: str, default: bool = False) -> bool:
    value = get_setting(key)
    if value is None:
        return default
    return str(value).lower() in ("true", "1", "yes", "on")


def get_setting_int(key: str, default: int = 0) -> int:
    value = get_setting(key)
    if value is None:
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def get_setting_float(key: str, default: float = 0.0) -> float:
    value = get_setting(key)
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def get_all_settings() -> dict:
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("SELECT key, value FROM settings ORDER BY key")
        settings = {row["key"]: row["value"] for row in cursor.fetchall()}

        for key, value in DEFAULT_SETTINGS.items():
            if key not in settings:
                settings[key] = value

        return settings

    finally:
        cursor.close()


def get_settings_with_meta() -> dict:
    settings = get_all_settings()

    meta = {
        "monitor_enabled": {
            "label": "تفعيل المراقبة التلقائية",
            "description": "فحص المكتبات دورياً لاكتشاف ملفات جديدة",
            "type": "bool",
            "value": settings.get("monitor_enabled", "true"),
            "group": "monitor",
        },
        "monitor_interval_minutes": {
            "label": "فترة الفحص (بالدقائق)",
            "description": "كل كم دقيقة يتم فحص المكتبات",
            "type": "int_range",
            "min": 1,
            "max": 1440,
            "value": settings.get("monitor_interval_minutes", "15"),
            "group": "monitor",
        },
        "monitor_auto_scan": {
            "label": "مسح تلقائي عند اكتشاف تغيير",
            "description": "عند اكتشاف إضافة → Quick Scan",
            "type": "bool",
            "value": settings.get("monitor_auto_scan", "true"),
            "group": "monitor",
        },
        "monitor_auto_metadata": {
            "label": "تحديث الميتا تلقائياً",
            "description": "بعد المسح → تحديث الميتا للـ pending",
            "type": "bool",
            "value": settings.get("monitor_auto_metadata", "true"),
            "group": "monitor",
        },
        "tmdb_language": {
            "label": "لغة الميتاداتا",
            "description": "اللغة المستخدمة لجلب البيانات من TMDB",
            "type": "choices",
            "choices": [
                {"value": "ar", "label": "العربية"},
                {"value": "en-US", "label": "English"},
            ],
            "value": settings.get("tmdb_language", "ar"),
            "group": "tmdb",
        },
        "tmdb_max_actors": {
            "label": "عدد الممثلين",
            "description": "أقصى عدد ممثلين لكل وسائط",
            "type": "int_range",
            "min": 1,
            "max": 20,
            "value": settings.get("tmdb_max_actors", "4"),
            "group": "tmdb",
        },
        "tmdb_download_actor_images": {
            "label": "تحميل صور الممثلين",
            "description": "إذا معطّل، تُحمَّل عند الحاجة",
            "type": "bool",
            "value": settings.get("tmdb_download_actor_images", "false"),
            "group": "tmdb",
        },
        "cache_ttl_days": {
            "label": "مدة صلاحية الكاش (أيام)",
            "description": "بعدها يُعاد جلب البيانات",
            "type": "int_range",
            "min": 1,
            "max": 365,
            "value": settings.get("cache_ttl_days", "7"),
            "group": "cache",
        },
        "recently_added_limit": {
            "label": "عدد Recently Added",
            "description": "كم عنصر يظهر في الرئيسية",
            "type": "int_range",
            "min": 1,
            "max": 50,
            "value": settings.get("recently_added_limit", "10"),
            "group": "ui",
        },
        "items_per_page": {
            "label": "عناصر لكل صفحة",
            "description": "في المكتبة",
            "type": "int_range",
            "min": 10,
            "max": 200,
            "value": settings.get("items_per_page", "60"),
            "group": "ui",
        },
        "notifications_enabled": {
            "label": "تفعيل الإشعارات",
            "description": "إرسال إشعارات للتطبيقات عند إضافة وسائط جديدة",
            "type": "bool",
            "value": settings.get("notifications_enabled", "true"),
            "group": "notifications",
        },
        "feedback_enabled": {
            "label": "تفعيل صندوق البريد",
            "description": "السماح للتطبيقات بإرسال رسائل عبر (راسلنا)",
            "type": "bool",
            "value": settings.get("feedback_enabled", "true"),
            "group": "features",
        },
        "reports_enabled": {
            "label": "تفعيل البلاغات",
            "description": "السماح للتطبيقات بإرسال بلاغات فيديو عبر (أبلغنا)",
            "type": "bool",
            "value": settings.get("reports_enabled", "true"),
            "group": "features",
        },
        "download_speed_enabled": {
            "label": "تفعيل حد سرعة التنزيل",
            "description": "تقييد سرعة تنزيل الفيديوهات في تطبيق الأندرويد",
            "type": "bool",
            "value": settings.get("download_speed_enabled", "true"),
            "group": "download",
        },
        "max_download_speed_kbps": {
            "label": "الحد الأقصى للسرعة (KB/s)",
            "description": "0 = غير محدود. 2500 = 2.5 MB/s",
            "type": "int_range",
            "min": 0,
            "max": 102400,
            "value": settings.get("max_download_speed_kbps", "0"),
            "group": "download",
        },
        "live_tv_enabled": {
            "label": "تفعيل البث المباشر",
            "description": "عند التفعيل، يظهر تبويب «البث المباشر» في تطبيق الأندرويد",
            "type": "bool",
            "value": settings.get("live_tv_enabled", "false"),
            "group": "live_tv",
        },
        "live_tv_api_url": {
            "label": "رابط جلب القنوات (API)",
            "description": "الرابط الذي يعيد قائمة القنوات (JSON)",
            "type": "string",
            "value": settings.get("live_tv_api_url", ""),
            "group": "live_tv",
        },
        "live_tv_base_url": {
            "label": "سيرفر البث الأساسي",
            "description": "الرابط الذي سيدمج مع مسار HLS",
            "type": "string",
            "value": settings.get("live_tv_base_url", ""),
            "group": "live_tv",
        },
        "app_latest_version": {
            "label": "آخر إصدار متاح",
            "description": "مثال: 1.0.1",
            "type": "string",
            "value": settings.get("app_latest_version", "1.0.0"),
            "group": "app_update",
        },
        "app_min_version": {
            "label": "الحد الأدنى للإصدار",
            "description": "أي إصدار أقل من هذا يُجبَر على التحديث",
            "type": "string",
            "value": settings.get("app_min_version", "1.0.0"),
            "group": "app_update",
        },
        "app_force_update": {
            "label": "فرض التحديث",
            "description": "إذا مفعّل → لا يمكن استخدام التطبيق إلا بعد التحديث",
            "type": "bool",
            "value": settings.get("app_force_update", "false"),
            "group": "app_update",
        },
        "app_update_url": {
            "label": "رابط APK",
            "description": "المسار الكامل أو النسبي لتنزيل APK الجديد",
            "type": "string",
            "value": settings.get("app_update_url", ""),
            "group": "app_update",
        },
        "app_update_size_mb": {
            "label": "حجم التحديث (MB)",
            "description": "للعرض فقط",
            "type": "string",
            "value": settings.get("app_update_size_mb", "0"),
            "group": "app_update",
        },
        "app_update_message": {
            "label": "نص رسالة التحديث",
            "description": "الرسالة التي تظهر للمستخدم",
            "type": "string",
            "value": settings.get("app_update_message", "يرجى تحديث التطبيق للاستمرار"),
            "group": "app_update",
        },
        "ai_enabled": {
            "label": "تفعيل عميل AI",
            "description": "استخدام AI لتحويل الأسماء العربية إلى TMDB ID",
            "type": "bool",
            "value": settings.get("ai_enabled", "false"),
            "group": "ai",
        },
        "ai_provider": {
            "label": "مزوّد AI",
            "description": "الخدمة التي ستقوم بالتحويل الذكي للأسماء",
            "type": "choices",
            "choices": [
                {"value": "gemini", "label": "Google Gemini (مجاني — 1500/يوم)"},
                {"value": "deepseek", "label": "DeepSeek (رخيص جداً)"},
                {"value": "openai", "label": "OpenAI (الأدق)"},
            ],
            "value": settings.get("ai_provider", "gemini"),
            "group": "ai",
        },
        "ai_api_key": {
            "label": "مفتاح API",
            "description": "المفتاح السري من مزوّد AI (يُحفظ في DB بأمان)",
            "type": "password",
            "value": settings.get("ai_api_key", ""),
            "group": "ai",
        },
        "ai_model": {
            "label": "النموذج (اختياري)",
            "description": "اتركه فارغاً لاستخدام النموذج الافتراضي للمزوّد",
            "type": "string",
            "value": settings.get("ai_model", ""),
            "group": "ai",
        },
        "ai_min_confidence": {
            "label": "الحد الأدنى للثقة",
            "description": "رفض الإجابات الأقل من هذه النسبة (0.0 - 1.0)",
            "type": "float_range",
            "min": 0.0,
            "max": 1.0,
            "value": settings.get("ai_min_confidence", "0.75"),
            "group": "ai",
        },
        "ai_daily_limit": {
            "label": "الحد اليومي للطلبات",
            "description": "أقصى عدد طلبات AI في اليوم",
            "type": "int_range",
            "min": 10,
            "max": 100000,
            "value": settings.get("ai_daily_limit", "1400"),
            "group": "ai",
        },
        "ai_timeout_seconds": {
            "label": "مهلة الاستدعاء (ثانية)",
            "description": "أقصى وقت انتظار لرد AI",
            "type": "int_range",
            "min": 5,
            "max": 120,
            "value": settings.get("ai_timeout_seconds", "30"),
            "group": "ai",
        },
        "ai_auto_scan": {
            "label": "استخدام AI في المسح التلقائي",
            "description": "عند فحص المكتبات → استخدم AI لتسريع جلب الميتا",
            "type": "bool",
            "value": settings.get("ai_auto_scan", "true"),
            "group": "ai",
        },
        "ai_fallback_search": {
            "label": "Fallback للبحث التقليدي",
            "description": "عند فشل AI → جرّب البحث العادي كشبكة أمان",
            "type": "bool",
            "value": settings.get("ai_fallback_search", "true"),
            "group": "ai",
        },
        "ai_cache_enabled": {
            "label": "Cache النتائج",
            "description": "حفظ نتائج AI في DB لتجنب إعادة السؤال",
            "type": "bool",
            "value": settings.get("ai_cache_enabled", "true"),
            "group": "ai",
        },
    }

    return meta


# ============================================================
# ✏️ كتابة
# ============================================================

def set_setting(key: str, value: str) -> bool:
    if not _validate_setting(key, value):
        return False

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            INSERT INTO settings (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = CURRENT_TIMESTAMP
        """, (key, str(value)))

        with _cache_lock:
            _cache[key] = str(value)

        log_activity("setting_changed", f"{key} = {value}")

        logger.info(f"{Colors.GREEN}⚙️ إعداد: {key} = {value}{Colors.RESET}")
        return True

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل حفظ {key}: {exc}{Colors.RESET}")
        return False
    finally:
        cursor.close()


def set_settings(settings: dict) -> dict:
    result = {"updated": [], "failed": []}

    for key, value in settings.items():
        if set_setting(key, str(value)):
            result["updated"].append(key)
        else:
            result["failed"].append(key)

    return result


def reset_to_default(key: str = None) -> bool:
    if key:
        if key not in DEFAULT_SETTINGS:
            return False
        return set_setting(key, DEFAULT_SETTINGS[key])

    for k, v in DEFAULT_SETTINGS.items():
        set_setting(k, v)

    return True


# ============================================================
# ✅ v2.0: سرعة التنزيل (KB/s)
# ============================================================

def get_download_speed_enabled() -> bool:
    return get_setting_bool("download_speed_enabled", True)


def get_max_download_speed_kbps() -> int:
    kbps = get_setting_int("max_download_speed_kbps", -1)

    if kbps >= 0:
        return kbps

    old_mbps = get_setting_int("max_download_speed_mbps", 0)
    if old_mbps > 0:
        converted = old_mbps * 125
        set_setting("max_download_speed_kbps", str(converted))
        logger.info(f"{Colors.YELLOW}🔄 ترحيل mbps={old_mbps} → kbps={converted}{Colors.RESET}")
        return converted

    return 0


def set_download_speed(enabled: bool, speed_kbps: int) -> bool:
    speed_kbps = max(0, min(int(speed_kbps), 102400))
    ok1 = set_setting("download_speed_enabled", "true" if enabled else "false")
    ok2 = set_setting("max_download_speed_kbps", str(speed_kbps))
    return ok1 and ok2


def get_download_speed_info() -> dict:
    enabled = get_download_speed_enabled()
    max_kbps = get_max_download_speed_kbps()

    if not enabled or max_kbps <= 0:
        display = "غير محدود"
        unlimited = True
    else:
        if max_kbps >= 1024:
            mb_per_s = max_kbps / 1024.0
            display = f"{mb_per_s:.2f} MB/s ({max_kbps} KB/s)"
        else:
            display = f"{max_kbps} KB/s"
        unlimited = False

    return {
        "enabled": enabled,
        "max_kbps": max_kbps,
        "unlimited": unlimited,
        "display": display,
    }


# ============================================================
# 📺 البث المباشر
# ============================================================

def get_live_tv_enabled() -> bool:
    return get_setting_bool("live_tv_enabled", False)


def set_live_tv_enabled(enabled: bool) -> bool:
    ok = set_setting("live_tv_enabled", "true" if enabled else "false")
    if ok:
        logger.info(
            f"{Colors.GREEN}📺 البث المباشر: "
            f"{'مفعّل' if enabled else 'معطّل'}"
            f"{Colors.RESET}"
        )
    return ok


def get_live_tv_info() -> dict:
    enabled = get_live_tv_enabled()
    
    return {
        "enabled": enabled,
        "api_url": get_setting("live_tv_api_url", ""),
        "base_url": get_setting("live_tv_base_url", ""),
        "display": "مفعّل" if enabled else "معطّل",
    }


def set_live_tv_config(enabled: bool, api_url: str, base_url: str) -> bool:
    """حفظ إعدادات البث المباشر كاملة."""
    api_url = (api_url or "").strip()
    base_url = (base_url or "").strip()
    
    if api_url.endswith("/"): api_url = api_url[:-1]
    if base_url.endswith("/"): base_url = base_url[:-1]

    ok1 = set_live_tv_enabled(enabled)
    ok2 = set_setting("live_tv_api_url", api_url)
    ok3 = set_setting("live_tv_base_url", base_url)

    if ok1 and ok2 and ok3:
        logger.info(f"📺 Live TV Config Saved: enabled={enabled}, api={api_url}, base={base_url}")
        return True
    return False


# ============================================================
# 📲 التحديث الإجباري
# ============================================================

def get_app_update_info() -> dict:
    return {
        "latest_version": get_setting("app_latest_version", "1.0.0"),
        "min_version": get_setting("app_min_version", "1.0.0"),
        "force_update": get_setting_bool("app_force_update", False),
        "update_url": get_setting("app_update_url", ""),
        "message": get_setting(
            "app_update_message",
            "يرجى تحديث التطبيق للاستمرار",
        ),
        "size_mb": get_setting("app_update_size_mb", "0"),
    }


def set_app_update_info(
    latest_version: str = None,
    min_version: str = None,
    force_update: bool = None,
    update_url: str = None,
    message: str = None,
    size_mb: str = None,
) -> bool:
    results = []

    if latest_version is not None:
        results.append(set_setting("app_latest_version", str(latest_version).strip()))

    if min_version is not None:
        results.append(set_setting("app_min_version", str(min_version).strip()))

    if force_update is not None:
        results.append(set_setting(
            "app_force_update",
            "true" if force_update else "false",
        ))

    if update_url is not None:
        results.append(set_setting("app_update_url", str(update_url).strip()))

    if message is not None:
        results.append(set_setting("app_update_message", str(message).strip()))

    if size_mb is not None:
        results.append(set_setting("app_update_size_mb", str(size_mb).strip()))

    return all(results) if results else True


# ============================================================
# 🆕 🤖 AI Agent Helpers
# ============================================================

def get_ai_enabled() -> bool:
    return get_setting_bool("ai_enabled", False)


def get_ai_provider() -> str:
    return (get_setting("ai_provider", "gemini") or "gemini").lower().strip()


def get_ai_api_key() -> str:
    return (get_setting("ai_api_key", "") or "").strip()


def get_ai_model() -> str:
    model = (get_setting("ai_model", "") or "").strip()
    if model:
        return model

    try:
        from config import AI_DEFAULT_MODELS
        return AI_DEFAULT_MODELS.get(get_ai_provider(), "gemini-1.5-flash")
    except Exception:
        return "gemini-1.5-flash"


def get_ai_min_confidence() -> float:
    return get_setting_float("ai_min_confidence", 0.75)


def get_ai_daily_limit() -> int:
    return get_setting_int("ai_daily_limit", 1400)


def get_ai_timeout() -> int:
    return get_setting_int("ai_timeout_seconds", 30)


def get_ai_cache_enabled() -> bool:
    return get_setting_bool("ai_cache_enabled", True)


def get_ai_auto_scan_enabled() -> bool:
    return get_setting_bool("ai_auto_scan", True)


def get_ai_fallback_search() -> bool:
    return get_setting_bool("ai_fallback_search", True)


def get_ai_info() -> dict:
    enabled = get_ai_enabled()
    provider = get_ai_provider()
    api_key = get_ai_api_key()

    if not enabled:
        status = "disabled"
        status_label = "معطّل"
    elif not api_key:
        status = "missing_key"
        status_label = "المفتاح مفقود"
    else:
        status = "ready"
        status_label = "جاهز"

    return {
        "enabled": enabled,
        "provider": provider,
        "model": get_ai_model(),
        "has_key": bool(api_key),
        "key_preview": (
            f"{api_key[:8]}...{api_key[-4:]}"
            if len(api_key) > 15
            else ("***" if api_key else "")
        ),
        "min_confidence": get_ai_min_confidence(),
        "daily_limit": get_ai_daily_limit(),
        "timeout": get_ai_timeout(),
        "cache_enabled": get_ai_cache_enabled(),
        "auto_scan": get_ai_auto_scan_enabled(),
        "fallback_search": get_ai_fallback_search(),
        "status": status,
        "status_label": status_label,
    }


def set_ai_settings(settings: dict) -> dict:
    ai_keys = {
        "ai_enabled", "ai_provider", "ai_api_key", "ai_model",
        "ai_min_confidence", "ai_daily_limit", "ai_timeout_seconds",
        "ai_auto_scan", "ai_fallback_search", "ai_cache_enabled",
    }

    filtered = {k: v for k, v in settings.items() if k in ai_keys}

    if not filtered:
        return {"updated": [], "failed": []}

    result = set_settings(filtered)

    try:
        from core.ai_resolver import reload_ai_config
        reload_ai_config()
    except Exception:
        pass

    return result


# ============================================================
# 🧪 التحقق من الصحة
# ============================================================

def _validate_setting(key: str, value: str) -> bool:
    if key not in SETTING_TYPES:
        return True

    type_spec = SETTING_TYPES[key]

    if type_spec == "bool":
        return str(value).lower() in ("true", "false", "1", "0", "yes", "no", "on", "off")

    if type_spec == "string":
        return len(str(value)) <= 500

    if type_spec == "string_500":
        return len(str(value)) <= 500

    if type_spec.startswith("int_range:"):
        try:
            range_str = type_spec.split(":")[1]
            min_val, max_val = map(int, range_str.split("-"))
            int_value = int(value)
            return min_val <= int_value <= max_val
        except (ValueError, IndexError):
            return False

    if type_spec.startswith("float_range:"):
        try:
            range_str = type_spec.split(":")[1]
            min_val, max_val = map(float, range_str.split("-"))
            float_value = float(value)
            return min_val <= float_value <= max_val
        except (ValueError, IndexError):
            return False

    if type_spec.startswith("choices:"):
        choices = type_spec.split(":")[1].split(",")
        return str(value) in choices

    return True


# ============================================================
# 🔄 إعادة التحميل
# ============================================================

def reload_cache() -> None:
    with _cache_lock:
        _cache.clear()

    get_all_settings()
    logger.info(f"{Colors.CYAN}🔄 تم إعادة تحميل الإعدادات{Colors.RESET}")