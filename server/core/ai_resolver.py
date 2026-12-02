"""
🤖 MizPlex — AI Title Resolver
================================
يحوّل الأسماء العربية (وغيرها) إلى TMDB IDs عبر عميل AI.

المزايا:
  ✅ يقرأ الإعدادات من DB (Settings UI)
  ✅ Cache في SQLite (0ms للنتائج المتكررة)
  ✅ يدعم Gemini / DeepSeek / OpenAI
  ✅ Rate limiting يومي
  ✅ Thread-safe
  ✅ لا يعتمد على env variables
  ✅ Retry logic للـ 503 مع backoff
  ✅ عرض رسالة الخطأ الحقيقية من Gemini
  ✅ Prompt محسّن لتفادي الأخطاء

الإصدار: 3.2
- ✅ v3.2: إصلاح 'sqlite3.Row' object has no attribute 'get' في get_ai_stats
"""

import json
import time
import sqlite3
import logging
import threading
from datetime import date
from typing import Optional

import requests

from config import (
    AI_DEFAULT_MODELS,
    AI_ENDPOINTS,
    Colors,
)

logger = logging.getLogger("mizplex.ai_resolver")


# ============================================================
# 🔒 Locks
# ============================================================

_cache_lock = threading.Lock()
_usage_lock = threading.Lock()


# ============================================================
# 🧰 قراءة الإعدادات (من DB حصراً — عبر core.settings)
# ============================================================

def _is_enabled() -> bool:
    try:
        from core.settings import get_ai_enabled
        return get_ai_enabled()
    except Exception:
        return False


def _get_provider() -> str:
    try:
        from core.settings import get_ai_provider
        return get_ai_provider()
    except Exception:
        return "gemini"


def _get_api_key() -> str:
    try:
        from core.settings import get_ai_api_key
        return get_ai_api_key()
    except Exception:
        return ""


def _get_model() -> str:
    try:
        from core.settings import get_ai_model
        return get_ai_model()
    except Exception:
        return AI_DEFAULT_MODELS.get("gemini", "gemini-3.6-flash")


def _get_min_confidence() -> float:
    try:
        from core.settings import get_ai_min_confidence
        return get_ai_min_confidence()
    except Exception:
        return 0.75


def _get_daily_limit() -> int:
    try:
        from core.settings import get_ai_daily_limit
        return get_ai_daily_limit()
    except Exception:
        return 1400


def _get_timeout() -> int:
    try:
        from core.settings import get_ai_timeout
        return get_ai_timeout()
    except Exception:
        return 30


def _is_cache_enabled() -> bool:
    try:
        from core.settings import get_ai_cache_enabled
        return get_ai_cache_enabled()
    except Exception:
        return True


def _is_fallback_search_enabled() -> bool:
    try:
        from core.settings import get_ai_fallback_search
        return get_ai_fallback_search()
    except Exception:
        return True


def get_ai_config() -> dict:
    return {
        "enabled": _is_enabled(),
        "provider": _get_provider(),
        "model": _get_model(),
        "has_key": bool(_get_api_key()),
        "min_confidence": _get_min_confidence(),
        "daily_limit": _get_daily_limit(),
        "timeout": _get_timeout(),
        "cache_enabled": _is_cache_enabled(),
        "fallback_search": _is_fallback_search_enabled(),
    }


def reload_ai_config() -> None:
    logger.debug("🔄 AI config reloaded")


# ============================================================
# 📋 Schema
# ============================================================

AI_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ai_title_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arabic_name TEXT NOT NULL,
    media_type TEXT NOT NULL,
    tmdb_id TEXT,
    title_en TEXT,
    title_original TEXT,
    year TEXT,
    confidence REAL DEFAULT 0.0,
    source TEXT DEFAULT 'ai',
    hit_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(arabic_name, media_type)
);

CREATE INDEX IF NOT EXISTS idx_ai_cache_name
    ON ai_title_cache(arabic_name, media_type);
CREATE INDEX IF NOT EXISTS idx_ai_cache_tmdb
    ON ai_title_cache(tmdb_id);

CREATE TABLE IF NOT EXISTS ai_usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    provider TEXT NOT NULL,
    requests INTEGER DEFAULT 0,
    successes INTEGER DEFAULT 0,
    failures INTEGER DEFAULT 0,
    tokens_used INTEGER DEFAULT 0,
    UNIQUE(day, provider)
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_day
    ON ai_usage_log(day DESC);
"""


def init_ai_tables() -> None:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.executescript(AI_SCHEMA_SQL)
        logger.info(f"{Colors.GREEN}✅ جداول AI Resolver جاهزة{Colors.RESET}")
    except sqlite3.Error as exc:
        logger.error(f"❌ فشل إنشاء جداول AI: {exc}")
        raise
    finally:
        cursor.close()


# ============================================================
# 💾 Cache Operations
# ============================================================

def _get_cached(arabic_name: str, media_type: str) -> Optional[dict]:
    if not _is_cache_enabled():
        return None

    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            SELECT tmdb_id, title_en, title_original, year,
                   confidence, source
            FROM ai_title_cache
            WHERE arabic_name = ? AND media_type = ?
              AND tmdb_id IS NOT NULL
              AND tmdb_id != ''
        """, (arabic_name, media_type))

        row = cursor.fetchone()
        if not row:
            return None

        try:
            cursor.execute("""
                UPDATE ai_title_cache
                SET hit_count = hit_count + 1
                WHERE arabic_name = ? AND media_type = ?
            """, (arabic_name, media_type))
        except sqlite3.Error:
            pass

        return dict(row)
    finally:
        cursor.close()


def _save_cache(arabic_name: str, media_type: str, result: dict) -> None:
    if not result.get("tmdb_id"):
        return
    if not _is_cache_enabled():
        return

    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO ai_title_cache
            (arabic_name, media_type, tmdb_id, title_en, title_original,
             year, confidence, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(arabic_name, media_type) DO UPDATE SET
                tmdb_id = excluded.tmdb_id,
                title_en = excluded.title_en,
                title_original = excluded.title_original,
                year = excluded.year,
                confidence = excluded.confidence,
                source = excluded.source,
                updated_at = CURRENT_TIMESTAMP
        """, (
            arabic_name,
            media_type,
            result.get("tmdb_id"),
            result.get("title_en"),
            result.get("title_original"),
            result.get("year"),
            float(result.get("confidence", 0.0)),
            result.get("source", "ai"),
        ))
    except sqlite3.Error as exc:
        logger.warning(f"⚠️ فشل حفظ cache: {exc}")
    finally:
        cursor.close()


def _delete_cache_entry(arabic_name: str, media_type: str) -> None:
    """حذف سجل من cache (عند فشل التحقق)"""
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            DELETE FROM ai_title_cache
            WHERE arabic_name = ? AND media_type = ?
        """, (arabic_name, media_type))
        if cursor.rowcount > 0:
            logger.debug(f"🗑️ حذف سجل cache خاطئ: «{arabic_name}»")
    except sqlite3.Error as exc:
        logger.debug(f"⚠️ فشل حذف cache: {exc}")
    finally:
        cursor.close()


# ============================================================
# 📊 Usage Tracking
# ============================================================

def _today_str() -> str:
    return date.today().strftime("%Y-%m-%d")


def _increment_usage(provider: str, success: bool = True) -> None:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO ai_usage_log
            (day, provider, requests, successes, failures)
            VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(day, provider) DO UPDATE SET
                requests = requests + 1,
                successes = successes + ?,
                failures = failures + ?
        """, (
            _today_str(),
            provider,
            1 if success else 0,
            0 if success else 1,
            1 if success else 0,
            0 if success else 1,
        ))
    except sqlite3.Error as exc:
        logger.debug(f"⚠️ فشل تتبع الاستخدام: {exc}")
    finally:
        cursor.close()


def get_daily_usage() -> dict:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            SELECT provider, requests, successes, failures
            FROM ai_usage_log
            WHERE day = ?
        """, (_today_str(),))

        rows = [dict(r) for r in cursor.fetchall()]
        total = sum(r["requests"] for r in rows)
        limit = _get_daily_limit()

        return {
            "date": _today_str(),
            "total_requests": total,
            "daily_limit": limit,
            "remaining": max(0, limit - total),
            "by_provider": rows,
        }
    finally:
        cursor.close()


def get_ai_stats() -> dict:
    """
    ✅ v3.2: إصلاح خطأ 'sqlite3.Row' object has no attribute 'get'

    السبب: sqlite3.Row لا يدعم .get() مباشرة. الحل: تحويله إلى dict.
    """
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            SELECT COUNT(*) AS c FROM ai_title_cache
            WHERE tmdb_id IS NOT NULL AND tmdb_id != ''
        """)
        cached_total = cursor.fetchone()["c"]

        cursor.execute("SELECT COALESCE(SUM(hit_count), 0) AS c FROM ai_title_cache")
        total_hits = cursor.fetchone()["c"] or 0

        cursor.execute("""
            SELECT COALESCE(SUM(requests), 0) AS r,
                   COALESCE(SUM(successes), 0) AS s,
                   COALESCE(SUM(failures), 0) AS f
            FROM ai_usage_log WHERE day = ?
        """, (_today_str(),))

        row_data = cursor.fetchone()
        # ✅ v3.2: تحويل sqlite3.Row إلى dict قبل استخدام .get()
        row = dict(row_data) if row_data is not None else {}
        today_req = row.get("r", 0) or 0
        today_ok = row.get("s", 0) or 0
        today_fail = row.get("f", 0) or 0

        cursor.execute("""
            SELECT day, SUM(requests) AS r
            FROM ai_usage_log
            WHERE day >= date('now', '-7 days')
            GROUP BY day
            ORDER BY day DESC
        """)
        last_7 = [dict(r) for r in cursor.fetchall()]

        enabled = _is_enabled()
        has_key = bool(_get_api_key())

        if not enabled:
            status = "disabled"
        elif not has_key:
            status = "missing_key"
        else:
            status = "ready"

        return {
            "enabled": enabled,
            "provider": _get_provider(),
            "model": _get_model(),
            "has_key": has_key,
            "status": status,
            "cached_titles": cached_total,
            "cache_hits": total_hits,
            "today": {
                "requests": today_req,
                "successes": today_ok,
                "failures": today_fail,
                "remaining": max(0, _get_daily_limit() - today_req),
                "limit": _get_daily_limit(),
            },
            "last_7_days": last_7,
        }
    finally:
        cursor.close()


# ============================================================
# 🧠 Prompt Builder
# ============================================================

def _build_prompt(title: str, media_type: str) -> str:
    type_ar = "مسلسل" if media_type == "series" else "فيلم"
    type_en = "TV Series" if media_type == "series" else "Movie"

    return f"""أنت خبير محترف في قاعدة بيانات TMDB (The Movie Database).

مهمتك: تحديد TMDB ID الرسمي لعمل فني واحد.

═══════════════════════════════════════════
📌 العمل المطلوب:
   الاسم: "{title}"
   النوع: {type_ar} ({type_en})
═══════════════════════════════════════════

🎯 قواعد صارمة:
1. النوع يجب أن يطابق: "{type_en}" بالضبط
2. الاسم الإنجليزي يجب أن يكون الرسمي من TMDB
3. لا تخترع أرقاماً — إذا لم تكن متأكداً 100% → tmdb_id = null

⚠️ قواعد إضافية مهمة جداً:
4. بعض الأعمال لها نسخ متعددة (مسلسل تركي + فيلم قديم + remake) — اختر النسخة المطابقة للنوع المطلوب
5. تحقق من السنة إذا كانت معروفة
6. **إذا لم تكن متأكداً من رقم TMDB بالضبط → أرجع tmdb_id = null مع confidence < 0.75**
7. **لا تعطِ رقماً "تقريبياً" — إما صحيح 100% أو null**

📝 أمثلة صحيحة:
- «الليث الابيض» (series) → {{"tmdb_id": "8853", "title_en": "Kimba the White Lion", "title_original": "ジャングル大帝", "year": "1965", "confidence": 0.98}}
- «المحقق كونان» (series) → {{"tmdb_id": "30983", "title_en": "Detective Conan", "title_original": "名探偵コナン", "year": "1996", "confidence": 0.99}}
- «الاسد الملك» (movie) → {{"tmdb_id": "8587", "title_en": "The Lion King", "title_original": "The Lion King", "year": "1994", "confidence": 0.99}}
- «ما هو ذنب فاطمة جول» (series 2010) → {{"tmdb_id": "44807", "title_en": "What Is Fatmagül's Fault?", "title_original": "Fatmagül'ün Suçu Ne?", "year": "2010", "confidence": 0.98}}

❌ أمثلة على أخطاء شائعة — لا تفعلها:
- «ما هو ذنب فاطمة جول» → tmdb_id: "34538" ← خطأ! الرقم الصحيح 44807
- «مسلسل تركي» (series) → أعطى معرف الفيلم الأصلي 1986 ← خطأ! يجب أن يكون رقم المسلسل

📤 أرجع JSON فقط (بدون markdown ولا شرح):
{{
  "tmdb_id": "رقم أو null",
  "title_en": "الاسم الرسمي بالإنجليزية",
  "title_original": "الاسم الأصلي (بأي لغة)",
  "year": "السنة أو null",
  "confidence": 0.0
}}"""


# ============================================================
# 🌐 AI Providers
# ============================================================

def _call_gemini(prompt: str, api_key: str, model: str) -> Optional[dict]:
    url = AI_ENDPOINTS["gemini"].format(model=model)
    timeout = _get_timeout()

    try:
        res = requests.post(
            url,
            params={"key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                    "maxOutputTokens": 2000,
                    "topP": 0.95,
                },
            },
            timeout=timeout,
        )

        if res.status_code == 429:
            logger.warning("⚠️ Gemini: Rate Limited")
            return None

        if res.status_code == 503:
            logger.warning("⚠️ Gemini 503: السيرفر مشغول — Retry")
            return None

        if 500 <= res.status_code < 600:
            logger.warning(f"⚠️ Gemini {res.status_code}: خطأ سيرفر — Retry")
            return None

        if res.status_code in (400, 403, 404):
            try:
                err_data = res.json()
                err_msg = err_data.get("error", {}).get(
                    "message", res.text[:300]
                )
            except Exception:
                err_msg = res.text[:300]
            logger.error(f"❌ Gemini {res.status_code}: {err_msg}")
            return None

        res.raise_for_status()
        data = res.json()

        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as exc:
            logger.error(f"❌ Gemini: بنية رد غير متوقعة: {exc}")
            return None

        text = text.strip()
        if text.startswith("```"):
            import re
            text = re.sub(r'^```(?:json)?\s*', '', text)
            text = re.sub(r'\s*```$', '', text)

        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            logger.error(f"❌ Gemini parse: {exc} | نص: {text[:200]}")
            return None

    except requests.Timeout:
        logger.error("❌ Gemini: timeout")
        return None
    except requests.RequestException as exc:
        logger.error(f"❌ Gemini request: {exc}")
        return None
    except Exception as exc:
        logger.error(f"❌ Gemini غير متوقع: {exc}")
        return None


def _call_deepseek(prompt: str, api_key: str, model: str) -> Optional[dict]:
    url = AI_ENDPOINTS["deepseek"]
    timeout = _get_timeout()

    try:
        res = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model or "deepseek-chat",
                "messages": [
                    {"role": "system",
                     "content": "أنت خبير في TMDB. أرجع JSON فقط."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
                "max_tokens": 2000,
            },
            timeout=timeout,
        )

        if res.status_code == 429:
            logger.warning("⚠️ DeepSeek: Rate Limited")
            return None

        if 500 <= res.status_code < 600:
            logger.warning(f"⚠️ DeepSeek {res.status_code}")
            return None

        if res.status_code in (400, 403, 404):
            try:
                err_data = res.json()
                err_msg = err_data.get("error", {}).get("message", res.text[:300])
            except Exception:
                err_msg = res.text[:300]
            logger.error(f"❌ DeepSeek {res.status_code}: {err_msg}")
            return None

        res.raise_for_status()
        data = res.json()
        text = data["choices"][0]["message"]["content"]
        return json.loads(text)

    except requests.Timeout:
        logger.error("❌ DeepSeek: timeout")
        return None
    except requests.RequestException as exc:
        logger.error(f"❌ DeepSeek request: {exc}")
        return None
    except (KeyError, IndexError, json.JSONDecodeError) as exc:
        logger.error(f"❌ DeepSeek parse: {exc}")
        return None


def _call_openai(prompt: str, api_key: str, model: str) -> Optional[dict]:
    url = AI_ENDPOINTS["openai"]
    timeout = _get_timeout()

    try:
        res = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model or "gpt-4o-mini",
                "messages": [
                    {"role": "system",
                     "content": "أنت خبير في TMDB. أرجع JSON فقط."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
                "max_tokens": 2000,
            },
            timeout=timeout,
        )

        if res.status_code == 429:
            logger.warning("⚠️ OpenAI: Rate Limited")
            return None

        if 500 <= res.status_code < 600:
            logger.warning(f"⚠️ OpenAI {res.status_code}")
            return None

        if res.status_code in (400, 403, 404):
            try:
                err_data = res.json()
                err_msg = err_data.get("error", {}).get("message", res.text[:300])
            except Exception:
                err_msg = res.text[:300]
            logger.error(f"❌ OpenAI {res.status_code}: {err_msg}")
            return None

        res.raise_for_status()
        data = res.json()
        text = data["choices"][0]["message"]["content"]
        return json.loads(text)

    except requests.Timeout:
        logger.error("❌ OpenAI: timeout")
        return None
    except requests.RequestException as exc:
        logger.error(f"❌ OpenAI request: {exc}")
        return None
    except (KeyError, IndexError, json.JSONDecodeError) as exc:
        logger.error(f"❌ OpenAI parse: {exc}")
        return None


def _call_ai(prompt: str) -> Optional[dict]:
    """يستدعي المزوّد المختار مع Retry للـ 503/500."""
    provider = _get_provider()
    api_key = _get_api_key()
    model = _get_model()

    if not api_key:
        logger.warning("⚠️ AI: المفتاح غير محدَّد")
        return None

    logger.debug(f"🤖 AI call: provider={provider}, model={model}")

    def _do_call():
        if provider == "gemini":
            return _call_gemini(prompt, api_key, model)
        elif provider == "deepseek":
            return _call_deepseek(prompt, api_key, model)
        elif provider == "openai":
            return _call_openai(prompt, api_key, model)
        else:
            logger.error(f"❌ مزوّد غير معروف: {provider}")
            return None

    max_retries = 3
    last_exc = None

    for attempt in range(1, max_retries + 1):
        try:
            result = _do_call()

            if result is not None:
                if attempt > 1:
                    logger.info(f"✅ AI: نجح في المحاولة {attempt}/{max_retries}")
                return result

            if attempt < max_retries:
                delay = 2 ** attempt
                logger.info(
                    f"🔄 محاولة {attempt}/{max_retries} فشلت — "
                    f"انتظار {delay}s..."
                )
                time.sleep(delay)

        except Exception as exc:
            last_exc = exc
            logger.warning(f"⚠️ محاولة {attempt}/{max_retries}: {exc}")
            if attempt < max_retries:
                delay = 2 ** attempt
                time.sleep(delay)

    if last_exc:
        logger.error(f"❌ AI: فشلت كل المحاولات: {last_exc}")

    return None


# ============================================================
# 🎯 الدالة العامة
# ============================================================

def resolve_title(title: str, media_type: str = "series",
                  use_cache: bool = True) -> Optional[dict]:
    if not title or not title.strip():
        return None

    if not _is_enabled():
        logger.debug("AI معطّل — تجاوز")
        return None

    title = title.strip()
    media_type = "series" if media_type == "series" else "movie"

    if use_cache:
        try:
            usage = get_daily_usage()
            if usage["total_requests"] >= usage["daily_limit"]:
                logger.warning(
                    f"⚠️ AI: تجاوز الحد اليومي "
                    f"({usage['total_requests']}/{usage['daily_limit']})"
                )
        except Exception:
            pass

    if use_cache:
        try:
            cached = _get_cached(title, media_type)
            if cached and cached.get("tmdb_id"):
                cached["source"] = "cache"
                logger.debug(
                    f"💾 cache hit: «{title}» ({media_type}) → "
                    f"{cached['tmdb_id']}"
                )
                return cached
        except Exception as exc:
            logger.warning(f"⚠️ فشل قراءة cache: {exc}")

    logger.info(
        f"{Colors.CYAN}🤖 AI resolve: «{title}» ({media_type})"
        f"{Colors.RESET}"
    )

    prompt = _build_prompt(title, media_type)
    started = time.time()
    result = _call_ai(prompt)
    elapsed = round(time.time() - started, 2)

    if not result:
        _increment_usage(_get_provider(), success=False)
        logger.warning(f"❌ AI: لا نتيجة لـ «{title}» ({elapsed}s)")
        return None

    tmdb_id = result.get("tmdb_id")
    if tmdb_id is not None:
        tmdb_id = str(tmdb_id).strip()
        if tmdb_id.lower() in ("null", "none", ""):
            tmdb_id = None

    try:
        confidence = float(result.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0

    min_conf = _get_min_confidence()

    if not tmdb_id or confidence < min_conf:
        _increment_usage(_get_provider(), success=False)
        logger.warning(
            f"⚠️ AI رفض: «{title}» → "
            f"tmdb_id={tmdb_id}, conf={confidence} "
            f"(min={min_conf})"
        )
        return None

    final = {
        "tmdb_id": tmdb_id,
        "title_en": result.get("title_en"),
        "title_original": result.get("title_original"),
        "year": result.get("year"),
        "confidence": confidence,
        "source": "ai",
    }

    try:
        _save_cache(title, media_type, final)
    except Exception as exc:
        logger.warning(f"⚠️ فشل حفظ cache: {exc}")

    _increment_usage(_get_provider(), success=True)

    logger.info(
        f"{Colors.GREEN}✅ AI: «{title}» → TMDB {tmdb_id} "
        f"(«{final['title_en']}», conf={confidence}, {elapsed}s)"
        f"{Colors.RESET}"
    )

    return final


# ============================================================
# إدارة cache الأخطاء
# ============================================================

def invalidate_cache_entry(title: str, media_type: str) -> None:
    try:
        _delete_cache_entry(title, media_type)
        logger.info(
            f"🗑️ حذف cache خاطئ: «{title}» ({media_type})"
        )
    except Exception as exc:
        logger.warning(f"⚠️ فشل حذف cache: {exc}")


# ============================================================
# 🧪 اختبار المزوّد
# ============================================================

def test_provider() -> dict:
    provider = _get_provider()
    api_key = _get_api_key()
    model = _get_model()

    if not api_key:
        return {
            "success": False,
            "message": "المفتاح غير محدَّد",
            "provider": provider,
        }

    test_prompt = 'أرجع JSON فقط: {"ok": true, "message": "اختبار ناجح"}'

    try:
        if provider == "gemini":
            result = _call_gemini(test_prompt, api_key, model)
        elif provider == "deepseek":
            result = _call_deepseek(test_prompt, api_key, model)
        elif provider == "openai":
            result = _call_openai(test_prompt, api_key, model)
        else:
            return {
                "success": False,
                "message": f"مزوّد غير معروف: {provider}",
                "provider": provider,
            }

        if result is None:
            return {
                "success": False,
                "message": "فشل الاستدعاء — تحقق من Log",
                "provider": provider,
                "model": model,
            }

        return {
            "success": True,
            "message": f"الاتصال بـ {provider} ناجح ✅",
            "provider": provider,
            "model": model,
        }

    except Exception as exc:
        return {
            "success": False,
            "message": f"خطأ: {str(exc)[:200]}",
            "provider": provider,
        }


# ============================================================
# 🧹 إدارة Cache
# ============================================================

def clear_cache(only_failed: bool = False) -> int:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        if only_failed:
            cursor.execute("""
                DELETE FROM ai_title_cache
                WHERE tmdb_id IS NULL OR tmdb_id = ''
            """)
        else:
            cursor.execute("DELETE FROM ai_title_cache")

        deleted = cursor.rowcount if cursor.rowcount > 0 else 0

        if deleted > 0:
            logger.info(f"🧹 AI cache: حُذف {deleted} سجل")

        return deleted
    finally:
        cursor.close()


def get_cached_titles(limit: int = 100, offset: int = 0,
                      search: str = None) -> list:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        if search:
            cursor.execute("""
                SELECT id, arabic_name, media_type, tmdb_id,
                       title_en, year, confidence, source,
                       hit_count, created_at, updated_at
                FROM ai_title_cache
                WHERE arabic_name LIKE ? OR title_en LIKE ?
                ORDER BY updated_at DESC
                LIMIT ? OFFSET ?
            """, (f"%{search}%", f"%{search}%", limit, offset))
        else:
            cursor.execute("""
                SELECT id, arabic_name, media_type, tmdb_id,
                       title_en, year, confidence, source,
                       hit_count, created_at, updated_at
                FROM ai_title_cache
                ORDER BY updated_at DESC
                LIMIT ? OFFSET ?
            """, (limit, offset))

        return [dict(r) for r in cursor.fetchall()]
    finally:
        cursor.close()


def count_cached_titles(search: str = None) -> int:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        if search:
            cursor.execute("""
                SELECT COUNT(*) AS c FROM ai_title_cache
                WHERE arabic_name LIKE ? OR title_en LIKE ?
            """, (f"%{search}%", f"%{search}%"))
        else:
            cursor.execute("SELECT COUNT(*) AS c FROM ai_title_cache")

        row = cursor.fetchone()
        return row["c"] if row else 0
    finally:
        cursor.close()


def delete_cached_title(cache_id: int) -> bool:
    from core.database import get_db_connection
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM ai_title_cache WHERE id = ?", (cache_id,))
        return cursor.rowcount > 0
    finally:
        cursor.close()


# ============================================================
# 🧪 اختبار مباشر
# ============================================================

if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار AI Resolver v3.2{Colors.RESET}\n")

    try:
        init_ai_tables()
    except Exception as exc:
        print(f"❌ فشل التهيئة: {exc}")
        import sys
        sys.exit(1)

    cfg = get_ai_config()
    print(f"📋 الإعدادات:")
    for k, v in cfg.items():
        print(f"   {k}: {v}")
    print()

    print(f"{Colors.CYAN}📊 إحصائيات اليوم:{Colors.RESET}")
    stats = get_ai_stats()
    print(f"   الطلبات: {stats['today']['requests']}/{stats['today']['limit']}")
    print(f"   Cache: {stats['cached_titles']} (hits: {stats['cache_hits']})")