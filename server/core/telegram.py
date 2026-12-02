"""
📱 MizPlex — Telegram Notifications
=====================================
إرسال إشعارات إلى تليجرام عند:
- رسالة جديدة في صندوق البريد
- بلاغ جديد

المزايا:
- ✅ فحص الاتصال قبل الإرسال (getMe)
- ✅ retry مع backoff أسّي (2, 4, 8 ثوانٍ)
- ✅ Session مُعاد استخدامه (keep-alive) — يحل ConnectionResetError
- ✅ تمييز 4xx (توقف) عن 5xx (retry)
- ✅ Async (لا يعطّل API)
- ✅ HTML formatting
- ✅ إغلاق نظيف عند إيقاف السيرفر

الاستخدام:
    from core.telegram import (
        notify_feedback_async,
        notify_report_async,
        send_test_message,
        is_telegram_enabled,
        is_telegram_reachable,
        close_telegram_session,
    )
"""

import html
import time
import logging
import threading
import requests
from typing import Optional

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from requests.exceptions import (
    Timeout,
    ConnectionError as RequestsConnectionError,
    RequestException,
)

from config import REQUEST_TIMEOUT, Colors

logger = logging.getLogger("mizplex.telegram")


# ============================================================
# ⚙️ الثوابت
# ============================================================

TELEGRAM_API_SEND = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_API_GETME = "https://api.telegram.org/bot{token}/getMe"

# إيموجي لكل نوع
FEEDBACK_TYPE_EMOJI = {
    "suggestion": "💡",
    "complaint": "😤",
    "bug": "🐞",
    "question": "❓",
    "other": "📝",
}

REPORT_TYPE_EMOJI = {
    "slow": "🐌",
    "incomplete": "✂️",
    "audio": "🔊",
    "video": "📺",
    "no_play": "❌",
    "other": "📝",
}

PRIORITY_EMOJI = {
    0: "🟢 عادي",
    1: "⚡ مهم",
    2: "🔥 عاجل",
}


# ============================================================
# 🌐 Session مُعاد استخدامه — يحل ConnectionReset
# ============================================================

_session: Optional[requests.Session] = None
_session_lock = threading.Lock()


def _build_session() -> requests.Session:
    """إنشاء Session مع keep-alive و retry على مستوى TCP."""
    session = requests.Session()

    retry_strategy = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
    )

    adapter = HTTPAdapter(
        max_retries=retry_strategy,
        pool_connections=4,
        pool_maxsize=8,
    )

    session.mount("https://", adapter)
    session.mount("http://", adapter)

    session.headers.update({
        "Connection": "keep-alive",
        "User-Agent": "MizPlex/1.4.0 (+python-requests)",
    })

    return session


def _get_session() -> requests.Session:
    """Singleton Session — thread-safe."""
    global _session

    if _session is not None:
        return _session

    with _session_lock:
        if _session is not None:
            return _session
        _session = _build_session()
        return _session


def close_telegram_session() -> None:
    """إغلاق الـ Session عند إيقاف السيرفر."""
    global _session
    if _session is not None:
        try:
            _session.close()
            logger.debug("✅ Telegram Session أُغلق")
        except Exception as exc:
            logger.debug(f"⚠️ فشل إغلاق Telegram Session: {exc}")
        finally:
            _session = None


# ============================================================
# 🔧 إعدادات
# ============================================================

def _get_setting(key: str, default: str = "") -> str:
    """جلب إعداد من DB بأمان."""
    try:
        from core.settings import get_setting
        return get_setting(key, default) or default
    except Exception:
        return default


def _get_setting_bool(key: str, default: bool = False) -> bool:
    """جلب إعداد bool من DB."""
    try:
        from core.settings import get_setting_bool
        return get_setting_bool(key, default)
    except Exception:
        return default


def is_telegram_enabled() -> bool:
    """فحص: هل تليجرام مفعّل ومهيأ؟"""
    enabled = _get_setting_bool("telegram_enabled", False)
    if not enabled:
        return False

    token = _get_setting("telegram_bot_token", "").strip()
    chat_id = _get_setting("telegram_chat_id", "").strip()

    return bool(token and chat_id)


def _get_telegram_config() -> tuple:
    """
    جلب إعدادات تليجرام.

    Returns:
        (token, chat_id) أو (None, None)
    """
    if not _get_setting_bool("telegram_enabled", False):
        return (None, None)

    token = _get_setting("telegram_bot_token", "").strip()
    chat_id = _get_setting("telegram_chat_id", "").strip()

    if not token or not chat_id:
        return (None, None)

    return (token, chat_id)


# ============================================================
# 🔍 فحص الاتصال بـ Telegram
# ============================================================

def is_telegram_reachable(bot_token: str, timeout: int = 5) -> bool:
    """
    فحص سريع عبر getMe endpoint.

    Args:
        bot_token: توكن البوت
        timeout: مهلة الفحص بالثواني

    Returns:
        True إذا كان البوت متاحاً
    """
    if not bot_token:
        logger.warning("⚠️ Telegram: bot_token فارغ — تخطي الفحص")
        return False

    url = TELEGRAM_API_GETME.format(token=bot_token)

    try:
        session = _get_session()
        response = session.get(url, timeout=timeout)

        if response.status_code != 200:
            logger.warning(
                f"⚠️ Telegram getMe: HTTP {response.status_code}"
            )
            return False

        data = response.json()
        if not data.get("ok", False):
            logger.warning(f"⚠️ Telegram getMe: {data}")
            return False

        logger.debug("✅ Telegram متاح")
        return True

    except (Timeout, RequestsConnectionError, RequestException) as exc:
        logger.warning(f"⚠️ Telegram غير قابل للوصول: {exc}")
        return False

    except Exception as exc:
        logger.error(f"❌ Telegram خطأ غير متوقع في الفحص: {exc}")
        return False


# ============================================================
# 📤 الإرسال الأساسي
# ============================================================

def send_message(
    text: str,
    parse_mode: str = "HTML",
    disable_notification: bool = False,
    disable_web_page_preview: bool = True,
    timeout: int = None,
    max_retries: int = 3,
    skip_health_check: bool = False,
) -> bool:
    """
    إرسال رسالة إلى Telegram مع:
      1) فحص getMe أولاً (يمكن تخطيه بـ skip_health_check)
      2) retry على 5xx + أخطاء الشبكة
      3) backoff أسّي (2, 4, 8 ثوانٍ)
      4) تمييز 4xx (لا فائدة من الإعادة)

    Args:
        text: النص (HTML مسموح)
        parse_mode: "HTML" أو "Markdown" أو None
        disable_notification: صامت بدون صوت
        disable_web_page_preview: منع معاينة الروابط
        timeout: مهلة بالثواني (الافتراضي REQUEST_TIMEOUT)
        max_retries: عدد محاولات الإرسال
        skip_health_check: تجاوز فحص getMe (للسرعة)

    Returns:
        True إذا نجح الإرسال
    """
    token, chat_id = _get_telegram_config()

    if not token or not chat_id:
        logger.debug("⚠️ Telegram غير مهيأ — تخطي الإرسال")
        return False

    if not text or not text.strip():
        return False

    if timeout is None:
        timeout = REQUEST_TIMEOUT

    # ─── 1. فحص الاتصال (اختياري) ───
    if not skip_health_check:
        if not is_telegram_reachable(token):
            logger.warning("⏭️ Telegram غير متاح — تخطي الإرسال")
            return False

    # ─── 2. الإرسال مع retry ───
    url = TELEGRAM_API_SEND.format(token=token)

    payload = {
        "chat_id": chat_id,
        "text": text[:4096],  # حد تليجرام 4096 حرف
        "disable_notification": disable_notification,
        "disable_web_page_preview": disable_web_page_preview,
    }

    if parse_mode:
        payload["parse_mode"] = parse_mode

    session = _get_session()

    for attempt in range(max_retries):
        try:
            response = session.post(
                url,
                data=payload,
                timeout=timeout,
            )

            # ✅ نجاح
            if response.status_code == 200:
                data = response.json()
                if data.get("ok"):
                    logger.info(
                        f"{Colors.GREEN}📤 Telegram: أُرسلت "
                        f"({len(text)} حرف){Colors.RESET}"
                    )
                    return True

                logger.warning(
                    f"{Colors.YELLOW}⚠️ Telegram ok=False: "
                    f"{data.get('description', 'unknown')}{Colors.RESET}"
                )
                return False

            # 🔁 خطأ سيرفر → أعد المحاولة
            if 500 <= response.status_code < 600:
                logger.warning(
                    f"{Colors.YELLOW}🔁 Telegram HTTP "
                    f"{response.status_code} — "
                    f"محاولة {attempt + 1}/{max_retries}{Colors.RESET}"
                )
                # يكمل للـ backoff أدناه

            # ❌ خطأ عميل → لا فائدة من الإعادة
            else:
                logger.error(
                    f"{Colors.RED}❌ Telegram HTTP "
                    f"{response.status_code}: "
                    f"{response.text[:200]}{Colors.RESET}"
                )
                return False

        except (Timeout, RequestsConnectionError, RequestException) as exc:
            logger.warning(
                f"{Colors.YELLOW}🔁 فشل شبكة — محاولة "
                f"{attempt + 1}/{max_retries}: {exc}{Colors.RESET}"
            )

        except Exception as exc:
            logger.error(
                f"{Colors.RED}❌ Telegram خطأ غير متوقع: "
                f"{exc}{Colors.RESET}"
            )
            return False

        # backoff قبل المحاولة التالية
        if attempt < max_retries - 1:
            delay = 2 ** (attempt + 1)  # 2, 4, 8
            logger.info(
                f"{Colors.CYAN}⏳ انتظار {delay} ثانية...{Colors.RESET}"
            )
            time.sleep(delay)

    logger.error(
        f"{Colors.RED}❌ Telegram: فشل بعد "
        f"{max_retries} محاولات{Colors.RESET}"
    )
    return False


def send_message_async(
    text: str,
    parse_mode: str = "HTML",
    disable_notification: bool = False,
) -> None:
    """
    إرسال رسالة في thread منفصل (لا يعطّل الطلب).
    """
    if not is_telegram_enabled():
        return

    thread = threading.Thread(
        target=send_message,
        args=(text, parse_mode, disable_notification),
        daemon=True,
        name="TelegramSend",
    )
    thread.start()


# ============================================================
# 📬 إشعار رسالة صندوق بريد
# ============================================================

def build_feedback_message(feedback: dict) -> str:
    """
    بناء نص رسالة تليجرام لرسالة صندوق بريد.

    Args:
        feedback: dict من FeedbackModel.get_by_id()

    Returns:
        نص HTML جاهز للإرسال
    """
    if not feedback:
        return ""

    # جلب البيانات بأمان
    fb_id = feedback.get("id", "?")
    fb_type = feedback.get("type", "other")
    content = feedback.get("content", "")
    priority = feedback.get("priority", 0)
    device_name = feedback.get("device_name") or "جهاز مجهول"
    device_model = feedback.get("device_model") or ""
    device_os = feedback.get("device_os") or ""
    app_version = feedback.get("app_version") or ""
    created_at = feedback.get("created_at", "")

    # إيموجي النوع
    type_emoji = FEEDBACK_TYPE_EMOJI.get(fb_type, "📝")

    # نوع عربي
    type_ar = {
        "suggestion": "اقتراح",
        "complaint": "شكوى",
        "bug": "خطأ تقني",
        "question": "استفسار",
        "other": "أخرى",
    }.get(fb_type, fb_type)

    priority_text = PRIORITY_EMOJI.get(priority, "🟢 عادي")

    # تنسيق
    lines = [
        "📬 <b>رسالة جديدة في MizPlex</b>",
        "",
        f"<b>النوع:</b> {type_emoji} {type_ar}",
        f"<b>الأولوية:</b> {priority_text}",
        "",
        "📱 <b>الجهاز:</b>",
        f"   • {html.escape(device_name)}",
    ]

    if device_model:
        lines.append(f"   • الموديل: {html.escape(device_model)}")

    if device_os:
        lines.append(f"   • النظام: {html.escape(device_os)}")

    if app_version:
        lines.append(f"   • التطبيق: {html.escape(app_version)}")

    lines.append("")
    lines.append("💬 <b>الرسالة:</b>")
    lines.append(f"<blockquote>{html.escape(content[:1000])}</blockquote>")

    lines.append("")
    lines.append(f"🕐 <b>الوقت:</b> {html.escape(created_at)}")
    lines.append(f"🆔 <b>الرقم:</b> #{fb_id}")

    return "\n".join(lines)


def notify_feedback_async(feedback: dict) -> None:
    """
    إرسال إشعار رسالة صندوق بريد (async).
    """
    if not is_telegram_enabled():
        return

    if not _get_setting_bool("telegram_notify_feedback", True):
        return

    # فقط الأولويات العاجلة (إذا مُفعّل)
    if _get_setting_bool("telegram_notify_urgent_only", False):
        priority = feedback.get("priority", 0)
        if priority < 2:
            return

    message = build_feedback_message(feedback)
    if message:
        send_message_async(message)


# ============================================================
# 🚩 إشعار بلاغ
# ============================================================

def build_report_message(report: dict) -> str:
    """
    بناء نص رسالة تليجرام لبلاغ.

    Args:
        report: dict من ReportModel.get_by_id()

    Returns:
        نص HTML جاهز للإرسال
    """
    if not report:
        return ""

    # جلب البيانات
    r_id = report.get("id", "?")
    media_title = report.get("media_title", "—")
    media_type = report.get("media_type", "movie")
    media_id = report.get("media_id", "?")
    item_id = report.get("item_id")
    season_number = report.get("season_number")
    episode_number = report.get("episode_number")
    issue_type = report.get("issue_type", "other")
    notes = report.get("notes", "")
    priority = report.get("priority", 0)
    device_name = report.get("device_name") or "جهاز مجهول"
    device_model = report.get("device_model") or ""
    device_os = report.get("device_os") or ""
    app_version = report.get("app_version") or ""
    created_at = report.get("created_at", "")

    # إيموجي
    type_emoji = REPORT_TYPE_EMOJI.get(issue_type, "📝")

    # نوع عربي
    type_ar = {
        "slow": "بطيء",
        "incomplete": "ناقص",
        "audio": "مشكلة صوت",
        "video": "مشكلة صورة",
        "no_play": "لا يعمل",
        "other": "أخرى",
    }.get(issue_type, issue_type)

    priority_text = PRIORITY_EMOJI.get(priority, "🟢 عادي")

    # نوع الوسائط
    media_type_ar = "🎬 فيلم" if media_type == "movie" else "📺 مسلسل"

    # بناء
    lines = [
        "🚩 <b>بلاغ جديد في MizPlex</b>",
        "",
        f"{media_type_ar}: <b>{html.escape(media_title)}</b>",
    ]

    # الحلقة
    if season_number and episode_number:
        lines.append(
            f"📺 الموسم/الحلقة: "
            f"S{int(season_number):02d}E{int(episode_number):02d}"
        )
    elif episode_number:
        lines.append(f"📺 الحلقة: {episode_number}")

    lines.append("")
    lines.append(f"<b>المشكلة:</b> {type_emoji} {type_ar}")
    lines.append(f"<b>الأولوية:</b> {priority_text}")

    # ملاحظات المستخدم
    if notes and notes.strip():
        lines.append("")
        lines.append("📝 <b>ملاحظات المستخدم:</b>")
        lines.append(f"<blockquote>{html.escape(notes[:500])}</blockquote>")

    lines.append("")
    lines.append("📱 <b>الجهاز:</b>")
    lines.append(f"   • {html.escape(device_name)}")

    if device_model:
        lines.append(f"   • الموديل: {html.escape(device_model)}")

    if device_os:
        lines.append(f"   • النظام: {html.escape(device_os)}")

    if app_version:
        lines.append(f"   • التطبيق: {html.escape(app_version)}")

    lines.append("")
    lines.append(f"🕐 <b>الوقت:</b> {html.escape(created_at)}")
    lines.append(f"🆔 <b>الرقم:</b> #{r_id} • media={media_id}")

    if item_id:
        lines.append(f"🎞️ item_id: {item_id}")

    return "\n".join(lines)


def notify_report_async(report: dict) -> None:
    """
    إرسال إشعار بلاغ (async).
    """
    if not is_telegram_enabled():
        return

    if not _get_setting_bool("telegram_notify_reports", True):
        return

    # فقط الأولويات العاجلة
    if _get_setting_bool("telegram_notify_urgent_only", False):
        priority = report.get("priority", 0)
        if priority < 2:
            return

    message = build_report_message(report)
    if message:
        send_message_async(message)


# ============================================================
# 🧪 اختبار الإرسال
# ============================================================

def send_test_message() -> dict:
    """
    إرسال رسالة اختبارية.

    Returns:
        dict مع نتيجة الاختبار
    """
    token, chat_id = _get_telegram_config()

    if not token:
        return {
            "success": False,
            "error": "البوت غير مهيأ (Token مفقود)",
        }

    if not chat_id:
        return {
            "success": False,
            "error": "Chat ID مفقود",
        }

    # فحص الاتصال أولاً
    if not is_telegram_reachable(token):
        return {
            "success": False,
            "error": "لا يمكن الوصول إلى Telegram — تحقق من الشبكة/التوكن",
        }

    from datetime import datetime

    text = (
        "🧪 <b>اختبار ناجح — MizPlex</b>\n"
        "\n"
        "✅ الإعدادات صحيحة\n"
        "✅ البوت يعمل\n"
        "✅ الاتصال سليم\n"
        "\n"
        f"🕐 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        "\n"
        "ستصلك هنا:\n"
        "📬 إشعارات صندوق البريد\n"
        "🚩 إشعارات البلاغات"
    )

    ok = send_message(text, parse_mode="HTML", skip_health_check=True)

    return {
        "success": ok,
        "error": None if ok else "فشل الإرسال — تحقق من Log",
        "chat_id": chat_id[-10:] + "..." if len(chat_id) > 10 else chat_id,
    }


def get_bot_info() -> Optional[dict]:
    """
    جلب معلومات البوت (getMe).

    Returns:
        dict أو None
    """
    token, _ = _get_telegram_config()
    if not token:
        return None

    try:
        url = TELEGRAM_API_GETME.format(token=token)
        session = _get_session()
        response = session.get(url, timeout=10)

        if response.status_code == 200:
            data = response.json()
            if data.get("ok"):
                return data.get("result")

    except Exception as exc:
        logger.debug(f"⚠️ فشل جلب معلومات البوت: {exc}")

    return None


# ============================================================
# 🧪 اختبار مباشر
# ============================================================

if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار telegram.py{Colors.RESET}\n")

    # إعدادات اختبار
    print(f"{Colors.CYAN}1. فحص الإعدادات:{Colors.RESET}")
    print(f"   مفعّل: {is_telegram_enabled()}")

    info = get_bot_info()
    if info:
        print(f"   البوت: @{info.get('username')}")
        print(f"   الاسم: {info.get('first_name')}")
    else:
        print(f"   ⚠️ لا يمكن جلب معلومات البوت")

    # فحص الاتصال
    print(f"\n{Colors.CYAN}2. فحص الاتصال:{Colors.RESET}")
    token, _ = _get_telegram_config()
    if token:
        reachable = is_telegram_reachable(token)
        print(f"   قابل للوصول: {reachable}")

    # إرسال اختبار
    print(f"\n{Colors.CYAN}3. إرسال رسالة اختبار...{Colors.RESET}")
    result = send_test_message()
    print(f"   النتيجة: {result}")

    # إغلاق
    close_telegram_session()

    print(f"\n{Colors.GREEN}✅ جاهز{Colors.RESET}")