"""
🌐 MizPlex — جلب البيانات من APIs
===================================
- بحث ذكي متعدد المستويات
- strip_prefix_keywords (مسلسل/فيلم/فلم/...)
- توليد variants للهمزات
- البحث في alternative_titles
- Fuzzy Matching باستخدام difflib
- تحميل متوازي للصور
- AI Agent Integration (Gemini/DeepSeek/OpenAI)

✅ الإصدار 7.3 (إصلاح جذري نهائي للبحث):
- 🆕 _tmdb_search_raw: نتائج en-US أولاً، ثم اللغة المطلوبة
  (السبب: عند البحث بأسماء إنجليزية مع language=ar، TMDB يعيد
   العناوين العربية في المقدمة، والفيلم الصحيح يظهر بعنوان إنجليزي
   في مكان متأخر → فلا يطابق نصياً)
- 🆕 _search_tmdb: fuzzy منخفض العتبة كحل احتياطي إذا فشل التطابق
- 🆕 _tmdb_get: تسجيل تفصيلي (401/429/timeout/connection)

✅ v2.5 (إصلاح جذري للبوسترات القديمة):
- apply_metadata_fast / apply_metadata_to_media:
  * إزالة `cover_image=meta["cover_image"] or media.get("cover_image")`
  * السبب: عند فشل تحميل البوستر الجديد، كان يبقى القديم (خاطئ)
    بدلاً من مسحه. الآن يُمرَّر `meta["cover_image"]` كما هو
    (None إذا فشل) → سيظهر placeholder بدل صورة من مسلسل مختلف.
"""

import os
import re
import json
import logging
import requests
from typing import Optional
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor, as_completed

from config import (
    TMDB_API_KEY,
    FANART_API_KEY,
    FANART_DISABLED,
    TMDB_BASE_URL,
    TMDB_IMAGE_BASE,
    TMDB_IMAGE_W500,
    REQUEST_TIMEOUT,
    METADATA_PARALLEL_DOWNLOADS,
    Colors,
)
from core.cache_manager import (
    download_image,
    copy_local_image,
    find_local_poster,
)


# ═══════════════════════════════════════════════════════════
# 🤖 AI Resolver (اختياري)
# ═══════════════════════════════════════════════════════════

try:
    from core.ai_resolver import resolve_title as _ai_resolve_title
    _AI_AVAILABLE = True
except Exception as _ai_import_error:
    _ai_resolve_title = None
    _AI_AVAILABLE = False


# ═══════════════════════════════════════════════════════════
# 🛡️ TMDB Rate Limiter
# ═══════════════════════════════════════════════════════════

import threading as _threading
import time as _time


class TMDBRateLimiter:
    def __init__(self, min_interval_ms: int = 0):
        self.min_interval = max(0.0, min_interval_ms / 1000.0)
        self._last_call = 0.0
        self._lock = _threading.Lock()

    def wait(self):
        if self.min_interval <= 0:
            return
        with self._lock:
            now = _time.time()
            elapsed = now - self._last_call
            if elapsed < self.min_interval:
                _time.sleep(self.min_interval - elapsed)
            self._last_call = _time.time()

    def configure(self, min_interval_ms: int):
        self.min_interval = max(0.0, min_interval_ms / 1000.0)


tmdb_rate_limiter = TMDBRateLimiter(min_interval_ms=0)

# ═══════════════════════════════════════════════════════════
# 🌐 HTTP Session موحّدة (لإعادة استخدام TLS)
# ═══════════════════════════════════════════════════════════
#
# 🆕 v7.7: استخدام Session واحدة بدل requests.get مباشرة.
# السبب: requests.get يُنشئ Session جديدة كل مرة → TLS handshake
# جديد كل مرة (يمكن أن يستغرق 6+ ثوانٍ على شبكات بطيئة).
# Session واحدة = إعادة استخدام TLS → كل طلب ~0.3s بعد الأول.

_tmdb_session = requests.Session()
_tmdb_session.headers.update({
    "User-Agent": "MizPlex/1.0 (metadata fetcher)",
    "Accept": "application/json",
})

try:
    _adapter = requests.adapters.HTTPAdapter(
        pool_connections=2,
        pool_maxsize=10,
        max_retries=1,
        pool_block=False,
    )
    _tmdb_session.mount("https://", _adapter)
    _tmdb_session.mount("http://", _adapter)
except Exception:
    pass

def configure_rate_limit(min_interval_ms: int = 0):
    tmdb_rate_limiter.configure(min_interval_ms)


def _load_rate_limit_from_settings():
    try:
        from core.settings import get_setting
        ms = get_setting("tmdb_rate_limit_ms", 0)
        try:
            ms = int(ms)
        except (TypeError, ValueError):
            ms = 0
        tmdb_rate_limiter.configure(ms)
    except Exception:
        pass


logger = logging.getLogger("mizplex.metadata")


# ============================================================
# ⚙️ الثوابت
# ============================================================

FUZZY_MATCH_THRESHOLD = 0.65
FUZZY_MATCH_HIGH = 0.85
FUZZY_MATCH_LOW = 0.30   # ✅ v7.3: عتبة منخفضة كحل احتياطي

HAMZA_FORMS = ("ا", "أ", "إ", "آ", "ٱ")

PREFIX_KEYWORDS = [
    "فيلم", "فلم", "فِلم",
    "مسلسل", "مسلسلة", "مسلسلات",
    "انمي", "أنمي", "أنيمي",
    "وثائقي", "وثائقية",
    "كرتون", "كرتوني",
    "مسرحية", "مسرحيات",
    "برنامج", "برامج",
    "movie", "film", "series", "tv", "show", "anime",
    "documentary", "cartoon",
]

_ARABIC_DIGITS_MAP = str.maketrans(
    '٠١٢٣٤٥٦٧٨٩',
    '0123456789'
)

JUNK_WORDS = [
    r"\b(19|20)\d{2}\b",
    r"\b(1080p|720p|480p|4k|uhd|bluray|brrip|web-dl|webrip|hdrip|dvdrip|hdtv)\b",
    r"\b(x264|x265|hevc|avc|aac|ac3|dts|dd5\.1)\b",
    r"\b(extended|unrated|remastered|directors.cut)\b"
]


def _smart_clean_title(title: str) -> str:
    """تنظيف شامل لاسم العمل."""
    if not title:
        return title
    clean = title
    for pattern in JUNK_WORDS:
        clean = re.sub(pattern, '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'[._]', ' ', clean)
    clean = re.sub(r'[\(\)\[\]\{\}]', ' ', clean)
    clean = re.sub(r'^[\s\-\.\_]+|[\s\-\.\_]+$', '', clean)
    return re.sub(r'\s+', ' ', clean).strip()


# ============================================================
# ⚙️ الإعدادات من DB
# ============================================================

def _get_max_actors() -> int:
    try:
        from core.settings import get_setting_int
        return get_setting_int("tmdb_max_actors", 4)
    except Exception:
        return 4


def _get_download_actor_images() -> bool:
    """🆕 إجبار تحميل صور الممثلين دائماً إذا كان الإعداد مفعلاً"""
    try:
        from core.settings import get_setting_bool
        # نقرأ الإعداد الذي قمت بتفعيله في الصورة (True)
        return get_setting_bool("tmdb_download_actor_images", True)
    except Exception:
        return True


def _get_tmdb_language() -> str:
    try:
        from core.settings import get_setting
        return get_setting("tmdb_language", "ar") or "ar"
    except Exception:
        return "ar"


def _is_ai_enabled() -> bool:
    try:
        from core.settings import get_ai_enabled
        return get_ai_enabled()
    except Exception:
        return False


def _is_ai_fallback_enabled() -> bool:
    try:
        from core.settings import get_ai_fallback_search
        return get_ai_fallback_search()
    except Exception:
        return True


def _try_ai_resolve(title: str, media_type: str) -> Optional[str]:
    if not _AI_AVAILABLE or _ai_resolve_title is None:
        return None
    if not title or not title.strip():
        return None
    if not _is_ai_enabled():
        return None

    try:
        result = _ai_resolve_title(title.strip(), media_type)
        if not result:
            return None
        tmdb_id = result.get("tmdb_id")
        if not tmdb_id:
            return None
        tmdb_id_str = str(tmdb_id).strip()
        if not tmdb_id_str or not tmdb_id_str.isdigit():
            return None
        logger.info(
            f"{Colors.CYAN}🤖 AI resolved: «{title}» → TMDB {tmdb_id_str}{Colors.RESET}"
        )
        return tmdb_id_str
    except Exception:
        return None


# ============================================================
# 🧰 أدوات مساعدة
# ============================================================

def strip_prefix_keywords(title: str) -> str:
    if not title:
        return title
    current = title.strip()
    for _ in range(2):
        matched = False
        for keyword in PREFIX_KEYWORDS:
            pattern_space = rf"^{re.escape(keyword)}\s+(.+)$"
            match = re.match(pattern_space, current, re.IGNORECASE)
            if match and match.group(1).strip():
                current = match.group(1).strip()
                matched = True
                break

            pattern_sep = rf"^{re.escape(keyword)}[-_.]+\s*(.+)$"
            match = re.match(pattern_sep, current, re.IGNORECASE)
            if match and match.group(1).strip():
                current = match.group(1).strip()
                matched = True
                break

            pattern_colon = rf"^{re.escape(keyword)}\s*:\s*(.+)$"
            match = re.match(pattern_colon, current, re.IGNORECASE)
            if match and match.group(1).strip():
                current = match.group(1).strip()
                matched = True
                break
        if not matched:
            break
    return current


def _normalize_arabic(text: str) -> str:
    if not text:
        return text
    for form in HAMZA_FORMS:
        text = text.replace(form, "ا")
    text = text.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي").replace("ء", "")
    text = re.sub(r'[\u064B-\u065F\u0670]', '', text).replace("\u0640", "")
    text = text.lower()
    return re.sub(r'\s+', ' ', text).strip()


def is_tmdb_id(value: str) -> bool:
    if not value:
        return False
    value = value.strip()
    if not value:
        return False
    value = value.translate(_ARABIC_DIGITS_MAP)
    if not value.isdigit():
        return False
    if len(value) > 10:
        return False
    try:
        num = int(value)
        return num > 0
    except (ValueError, TypeError):
        return False


def normalize_tmdb_id(value: str) -> str:
    if not value:
        return ""
    return value.strip().translate(_ARABIC_DIGITS_MAP)


def _generate_arabic_variants(text: str) -> list:
    if not text:
        return []
    variants = []
    seen = set()

    def _add(v: str):
        v = v.strip()
        if v and v not in seen:
            seen.add(v)
            variants.append(v)

    stripped = strip_prefix_keywords(text)
    if stripped and stripped != text:
        _add(stripped)
        for form in HAMZA_FORMS:
            if form in stripped:
                for replacement in HAMZA_FORMS:
                    if form != replacement:
                        _add(stripped.replace(form, replacement))

    _add(text)

    for form in HAMZA_FORMS:
        if form in text:
            for replacement in HAMZA_FORMS:
                if form != replacement:
                    _add(text.replace(form, replacement))

    normalized = _normalize_arabic(text)
    _add(normalized)

    if stripped:
        _add(_normalize_arabic(stripped))

    for v in list(variants):
        if v.startswith("ال") and len(v) > 2:
            _add(v[2:])
        words = v.split()
        if len(words) > 1 and words[0].startswith("ال") and len(words[0]) > 3:
            _add(" ".join([words[0][2:]] + words[1:]))
    return variants


def _clean_title_for_search(title: str) -> str:
    if not title:
        return title
    cleaned = re.sub(r'\[.*?\]|\(.*?\)', '', title)
    cleaned = re.sub(r'\s+\d{4}\s*$', '', cleaned)
    cleaned = re.sub(r'[._\-]', ' ', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, _normalize_arabic(a.lower()), _normalize_arabic(b.lower())).ratio()


def _fuzzy_match_title(query: str, candidates: list,
                        min_threshold: float = FUZZY_MATCH_THRESHOLD) -> Optional[dict]:
    if not candidates:
        return None
    best_match = None
    best_score = min_threshold
    for item in candidates:
        title = item.get("title") or item.get("name") or ""
        original = item.get("original_title") or item.get("original_name") or ""
        score = max(_similarity(query, title), _similarity(query, original))
        if score > best_score:
            best_score = score
            best_match = item
    if best_match:
        logger.debug(
            f"{Colors.CYAN}🎯 Fuzzy: «{query}» → "
            f"«{best_match.get('title') or best_match.get('name')}» "
            f"({best_score:.2%}){Colors.RESET}"
        )
    return best_match


def _tmdb_ready() -> bool:
    return (
        bool(TMDB_API_KEY)
        and "YOUR_TMDB" not in TMDB_API_KEY
        and len(TMDB_API_KEY) > 10
    )


# ============================================================
# 🌐 طلبات TMDB (مع تسجيل تفصيلي)
# ============================================================

def _tmdb_get(endpoint: str, params: dict = None) -> Optional[dict]:
    """✅ v7.7: طلب TMDB مع Session (TLS reused) + تسجيل تفصيلي."""
    if not _tmdb_ready():
        logger.debug("⚠️ TMDB غير جاهز (API key مفقود أو غير صالح)")
        return None

    params = dict(params or {})
    params["api_key"] = TMDB_API_KEY

    try:
        url = f"{TMDB_BASE_URL}{endpoint}"
        tmdb_rate_limiter.wait()

        # ✅ v7.7: استخدام Session بدل requests.get
        res = _tmdb_session.get(url, params=params, timeout=REQUEST_TIMEOUT)

        if res.status_code == 401:
            logger.error(
                "❌ TMDB 401: API Key غير صالح — "
                "تحقق من TMDB_API_KEY في config.py"
            )
            return None

        if res.status_code == 429:
            logger.warning(
                "⚠️ TMDB 429: Rate Limited — "
                "انتظر قليلاً أو قلّل tmdb_rate_limit_ms"
            )
            return None

        res.raise_for_status()
        logger.debug(f"📡 [TMDB] {res.status_code} — {res.url}")
        return res.json()

    except requests.Timeout:
        logger.error(
            f"❌ TMDB timeout ({REQUEST_TIMEOUT}s) — endpoint={endpoint}"
        )
        return None

    except requests.ConnectionError as exc:
        logger.error(
            f"❌ TMDB ConnectionError: {exc} — تحقق من الشبكة/DNS"
        )
        return None

    except requests.RequestException as exc:
        logger.debug(f"⚠️ TMDB: {exc}")
        return None

    except Exception as exc:
        logger.error(f"❌ TMDB غير متوقع: {exc}")
        return None


# ============================================================
# 🔍 _tmdb_search_raw — ✅ v7.3 الإصلاح الجذري
# ============================================================

def _tmdb_search_raw(query: str, media_type: str, language: str = "ar") -> list:
    """
    ✅ v7.3: بحث خام في TMDB مع إعطاء أولوية لنتائج en-US.

    السبب:
    عند البحث بأسماء إنجليزية (مثل "Under Paris") مع language='ar'،
    TMDB يعيد العناوين العربية في المقدمة (مثل "في أعماق النهر")،
    والفيلم الصحيح يظهر بعنوانه الإنجليزي في مكان متأخر أو لا يظهر
    → فلا يطابق نصياً مع query، فيفشل البحث.

    الحل:
    - نبحث دائماً بـ en-US أولاً.
    - نُرجع النتائج الإنجليزية أولاً، ثم اللغة المطلوبة.
    - اللغة المطلوبة تُستخدم لاحقاً في `fetch_tmdb_details` لـ enrich
      (جلب العنوان/الوصف بالعربية بعد العثور على الفيلم الصحيح).
    """
    if not query or not _tmdb_ready():
        return []

    endpoint = "/search/tv" if media_type == "series" else "/search/movie"

    # ═══════════════════════════════════════════════════════
    # 1. البحث بـ en-US أولاً (دائماً)
    # ═══════════════════════════════════════════════════════
    results_en = []
    data_en = _tmdb_get(endpoint, {"query": query, "language": "en-US"})
    if data_en and data_en.get("results"):
        results_en = data_en["results"]
        logger.debug(
            f"🔍 TMDB [en-US] «{query}» ({media_type}): "
            f"{len(results_en)} نتيجة"
        )

    # إذا كانت اللغة المطلوبة en-US → نُرجع النتائج مباشرة
    if language == "en-US":
        return results_en

    # ═══════════════════════════════════════════════════════
    # 2. البحث باللغة المطلوبة (للـ fallback)
    # ═══════════════════════════════════════════════════════
    results_other = []
    data_other = _tmdb_get(endpoint, {"query": query, "language": language})
    if data_other and data_other.get("results"):
        results_other = data_other["results"]
        logger.debug(
            f"🔍 TMDB [{language}] «{query}» ({media_type}): "
            f"{len(results_other)} نتيجة"
        )

    # ═══════════════════════════════════════════════════════
    # 3. الدمج: en-US أولاً، ثم اللغة المطلوبة
    # ═══════════════════════════════════════════════════════
    seen = set()
    merged = []

    for item in results_en:
        item_id = str(item.get("id", ""))
        if item_id and item_id not in seen:
            seen.add(item_id)
            merged.append(item)

    for item in results_other:
        item_id = str(item.get("id", ""))
        if item_id and item_id not in seen:
            seen.add(item_id)
            merged.append(item)

    return merged


# ============================================================
# 🔍 _search_tmdb — ✅ v7.3
# ============================================================

def _search_tmdb(title: str, media_type: str, language: str = None) -> Optional[dict]:
    """
    ✅ v7.3: بحث ذكي متعدد المستويات مع fuzzy احتياطي.

    الخطوات:
    1. تطابق دقيق مع أي variant
    2. بدون سنة
    3. التنظيف الشامل
    4. fuzzy بالعتبة العادية (0.65)
    5. 🆕 fuzzy بالعتبة المنخفضة (0.30) — حل احتياطي أخير
    """
    if language is None:
        language = _get_tmdb_language()

    clean_title = _clean_title_for_search(title)
    if not clean_title:
        return None

    stripped_title = strip_prefix_keywords(clean_title)
    variants = _generate_arabic_variants(clean_title)

    logger.debug(
        f"{Colors.CYAN}🔍 بحث «{title}» → {len(variants)} variant{Colors.RESET}"
    )

    all_candidates = []

    # ═══════════════════════════════════════════════════════
    # 1. تطابق دقيق
    # ═══════════════════════════════════════════════════════
    for variant in variants:
        results = _tmdb_search_raw(variant, media_type, language)
        if results:
            for item in results:
                item_title = item.get("title") or item.get("name") or ""
                item_orig = (
                    item.get("original_title")
                    or item.get("original_name")
                    or ""
                )
                if (
                    _normalize_arabic(item_title) == _normalize_arabic(variant)
                    or _normalize_arabic(item_orig) == _normalize_arabic(variant)
                ):
                    logger.info(
                        f"{Colors.GREEN}✅ تطابق دقيق: "
                        f"«{variant}» = «{item_title}»{Colors.RESET}"
                    )
                    return item
            all_candidates.extend(results[:10])
        if len(all_candidates) >= 20:
            break

    # ═══════════════════════════════════════════════════════
    # 2. بدون سنة
    # ═══════════════════════════════════════════════════════
    if not all_candidates:
        no_year = re.sub(r"\s+\b(19|20)\d{2}\b\s*$", "", clean_title).strip()
        if no_year and no_year != clean_title:
            logger.info(f"✨ محاولة بدون سنة: «{no_year}»")
            results = _tmdb_search_raw(no_year, media_type, language)
            if results:
                for item in results:
                    item_title = item.get("title") or item.get("name") or ""
                    item_orig = (
                        item.get("original_title")
                        or item.get("original_name")
                        or ""
                    )
                    if (
                        _normalize_arabic(item_title) == _normalize_arabic(no_year)
                        or _normalize_arabic(item_orig) == _normalize_arabic(no_year)
                    ):
                        logger.info(
                            f"{Colors.GREEN}✅ تطابق دقيق (بدون سنة): "
                            f"«{no_year}» = «{item_title}»{Colors.RESET}"
                        )
                        return item
                all_candidates.extend(results[:10])

    # ═══════════════════════════════════════════════════════
    # 3. التنظيف الشامل
    # ═══════════════════════════════════════════════════════
    if not all_candidates:
        smart_clean = _smart_clean_title(title)
        if smart_clean and smart_clean != clean_title:
            logger.info(f"✨ البحث الذكي: «{smart_clean}»")
            results = _tmdb_search_raw(smart_clean, media_type, language)
            if results:
                all_candidates.extend(results[:10])

    # ═══════════════════════════════════════════════════════
    # 4. تطابق دقيق في المرشحين
    # ═══════════════════════════════════════════════════════
    if all_candidates:
        for candidate in all_candidates:
            candidate_title = candidate.get("title") or candidate.get("name") or ""
            if _normalize_arabic(candidate_title) == _normalize_arabic(stripped_title):
                return candidate

        # ═══════════════════════════════════════════════════
        # 5. fuzzy بالعتبة العادية (0.65)
        # ═══════════════════════════════════════════════════
        best = _fuzzy_match_title(stripped_title, all_candidates)
        if best:
            tmdb_id = str(best.get("id", ""))
            if tmdb_id:
                alt_check = _search_alternative_titles(
                    tmdb_id, media_type, stripped_title
                )
                if alt_check:
                    logger.info(
                        f"{Colors.GREEN}✅ مؤكَّد بـ alt titles: "
                        f"{alt_check['match_type']}{Colors.RESET}"
                    )
            return best

        # ═══════════════════════════════════════════════════
        # ✅ v7.3: 6. fuzzy بالعتبة المنخفضة (0.30) — احتياطي
        # ═══════════════════════════════════════════════════
        logger.info(
            f"🔍 لم ينجح fuzzy العادي — محاولة بعتبة منخفضة (0.30)"
        )
        best_low = _fuzzy_match_title(
            stripped_title, all_candidates, min_threshold=FUZZY_MATCH_LOW
        )
        if best_low:
            logger.info(
                f"{Colors.CYAN}🎯 fuzzy منخفض: "
                f"«{best_low.get('title') or best_low.get('name')}» "
                f"(ID: {best_low.get('id')})"
                f"{Colors.RESET}"
            )
            return best_low

    logger.debug(f"{Colors.YELLOW}⚠️ لا نتيجة لـ «{title}»{Colors.RESET}")
    return None


# ============================================================
# 🔍 البحث في alternative_titles
# ============================================================

def _search_alternative_titles(tmdb_id: str, media_type: str,
                                query: str) -> Optional[dict]:
    if not tmdb_id:
        return None
    sub = "tv" if media_type == "series" else "movie"
    data = _tmdb_get(f"/{sub}/{tmdb_id}/alternative_titles")
    if not data:
        return None
    titles = data.get("titles") or data.get("results") or []
    if not titles:
        return None
    normalized_query = _normalize_arabic(query)
    for entry in titles:
        alt_title = entry.get("title") or ""
        if alt_title and normalized_query == _normalize_arabic(alt_title):
            return {
                "match_type": "alternative_title_exact",
                "matched_title": alt_title,
                "score": 1.0,
            }
    return None


# ============================================================
# 🔍 search_tmdb_multi — ✅ v7.3
# ============================================================

def search_tmdb_multi(query: str, media_type: str = "movie",
                       language: str = "ar", limit: int = 10) -> list:
    if not query or not _tmdb_ready():
        return []
    query = query.strip()

    ai_tmdb_id = _try_ai_resolve(query, media_type)
    if ai_tmdb_id:
        details = fetch_tmdb_details(ai_tmdb_id, media_type, language=language)
        if details:
            simplified = _simplify_search_result(details, media_type)
            simplified["similarity"] = 1.0
            simplified["ai_resolved"] = True
            return [simplified]

    clean_query = _clean_title_for_search(query)
    if not clean_query:
        return []

    variants = _generate_arabic_variants(clean_query)
    raw_results_dict = {}

    for variant in variants:
        results = _tmdb_search_raw(variant, media_type, language)
        for item in results:
            tmdb_id = str(item.get("id", ""))
            if tmdb_id and tmdb_id not in raw_results_dict:
                raw_results_dict[tmdb_id] = item
        if len(raw_results_dict) >= limit * 2:
            break

    # حذف السنة
    if not raw_results_dict:
        no_year = re.sub(r"\s+\b(19|20)\d{2}\b\s*$", "", clean_query).strip()
        if no_year and no_year != clean_query:
            logger.info(f"✨ بحث بدون سنة: «{no_year}»")
            results = _tmdb_search_raw(no_year, media_type, language)
            for item in results:
                tmdb_id = str(item.get("id", ""))
                if tmdb_id and tmdb_id not in raw_results_dict:
                    raw_results_dict[tmdb_id] = item

    # التنظيف الشامل
    if not raw_results_dict:
        smart_clean = _smart_clean_title(query)
        if smart_clean and smart_clean != clean_query:
            logger.info(f"✨ بحث ذكي: «{smart_clean}»")
            results = _tmdb_search_raw(smart_clean, media_type, language)
            for item in results:
                tmdb_id = str(item.get("id", ""))
                if tmdb_id and tmdb_id not in raw_results_dict:
                    raw_results_dict[tmdb_id] = item

    if not raw_results_dict:
        return []

    simplified_results = []
    for tmdb_id, raw_item in raw_results_dict.items():
        details = fetch_tmdb_details(tmdb_id, media_type, language=language)
        simplified = (
            _simplify_search_result(details, media_type)
            if details
            else _simplify_search_result(raw_item, media_type)
        )
        similarity = max(
            _similarity(query, raw_item.get("title", "") or ""),
            _similarity(query, raw_item.get("name", "") or ""),
            _similarity(query, raw_item.get("original_title", "") or ""),
            _similarity(query, raw_item.get("original_name", "") or ""),
        )
        simplified["similarity"] = round(similarity, 3)
        simplified["ai_resolved"] = False
        simplified_results.append(simplified)

    results_list = sorted(
        simplified_results,
        key=lambda x: (x.get("similarity", 0), x.get("popularity", 0)),
        reverse=True,
    )
    return results_list[:limit]


def _simplify_search_result(item: dict, media_type: str) -> dict:
    tmdb_id = str(item.get("id", ""))
    title = item.get("name") if media_type == "series" else item.get("title")
    original_title = (
        item.get("original_name") if media_type == "series"
        else item.get("original_title")
    )
    date_key = "first_air_date" if media_type == "series" else "release_date"
    year = item[date_key].split("-")[0] if item.get(date_key) else ""
    poster_path = item.get("poster_path")
    backdrop_path = item.get("backdrop_path")
    return {
        "tmdb_id": tmdb_id,
        "title": title or "",
        "original_title": original_title or title or "",
        "year": year,
        "rating": str(item.get("vote_average", "0.0")),
        "overview": item.get("overview", ""),
        "poster_url": (
            f"{TMDB_IMAGE_W500}{poster_path}" if poster_path else None
        ),
        "backdrop_url": (
            f"{TMDB_IMAGE_BASE}{backdrop_path}" if backdrop_path else None
        ),
        "media_type": media_type,
        "popularity": item.get("popularity", 0),
    }


def lookup_by_tmdb_id(tmdb_id: str, media_type: str = "movie",
                       language: str = "ar") -> Optional[dict]:
    if not tmdb_id or not _tmdb_ready():
        return None
    tmdb_id = normalize_tmdb_id(tmdb_id)
    if not tmdb_id or not tmdb_id.isdigit():
        return None
    details = fetch_tmdb_details(tmdb_id, media_type, language=language)
    if not details:
        return None
    simplified = _simplify_search_result(details, media_type)
    simplified["similarity"] = 1.0
    simplified["lookup_mode"] = "tmdb_id"
    return simplified


def fetch_tmdb_details(tmdb_id: str, media_type: str,
                        language: str = "ar") -> Optional[dict]:
    """
    ✅ v8.0: جلب التفاصيل بالعربية أولاً، ثم الإنجليزية كاحتياطي.
    """
    if not tmdb_id or not _tmdb_ready():
        return None
    tmdb_id = normalize_tmdb_id(tmdb_id)
    if not tmdb_id:
        return None
    sub = "tv" if media_type == "series" else "movie"

    # ═══════════════════════════════════════════════════════
    # 1. جلب العربية والإنجليزية بالتوازي (إذا كانت اللغة المطلوبة ليست إنجليزية)
    # ═══════════════════════════════════════════════════════
    if language == "en-US":
        ar_data = _tmdb_get(f"/{sub}/{tmdb_id}", {"language": "ar"})
        en_data = _tmdb_get(f"/{sub}/{tmdb_id}", {"language": "en-US"})
    else:
        with ThreadPoolExecutor(max_workers=2) as executor:
            future_ar = executor.submit(
                _tmdb_get, f"/{sub}/{tmdb_id}", {"language": "ar"}
            )
            future_en = executor.submit(
                _tmdb_get, f"/{sub}/{tmdb_id}", {"language": "en-US"}
            )
            try:
                ar_data = future_ar.result(timeout=REQUEST_TIMEOUT + 5)
            except Exception:
                ar_data = None
            try:
                en_data = future_en.result(timeout=REQUEST_TIMEOUT + 5)
            except Exception:
                en_data = None

    if not ar_data and not en_data:
        return None
    if not ar_data:
        return en_data
    if not en_data:
        return ar_data

    # ═══════════════════════════════════════════════════════
    # 2. الدمج: نأخذ العربي أولاً، ثم الإنجليزي للنواقص
    # ═══════════════════════════════════════════════════════
    merged = dict(en_data)
    for field in [
        "name", "title", "overview", "tagline",
        "poster_path", "backdrop_path",
    ]:
        ar_value = ar_data.get(field)
        if ar_value and (not isinstance(ar_value, str) or ar_value.strip()):
            merged[field] = ar_value
    return merged


def _fetch_best_title(tmdb_id: str, media_type: str) -> tuple:
    if not tmdb_id or not _tmdb_ready():
        return ("", "")
    sub = "tv" if media_type == "series" else "movie"
    en = _tmdb_get(f"/{sub}/{tmdb_id}", {"language": "en-US"})
    if en:
        return (
            (en.get("name") or en.get("title") or "").strip(),
            (en.get("original_name") or en.get("original_title") or "").strip(),
        )
    return ("", "")


def _fetch_actors(tmdb_id: str, media_type: str,
                  language: str = "ar") -> list:
    """
    جلب الممثلين من TMDB.

    🆕 v7.4: كل عنصر يُعيد الآن أيضاً `tmdb_person_id` (id الشخص في TMDB)
    لاستخدامه في صفحة تفاصيل الممثل (جلب السيرة لاحقاً بدقة).
    """
    sub = "tv" if media_type == "series" else "movie"
    data = _tmdb_get(f"/{sub}/{tmdb_id}/credits", {"language": language})
    if not data or not data.get("cast"):
        return []
    max_actors = _get_max_actors()
    return [
        {
            "name": a.get("name", "غير معروف"),
            "character": a.get("character", ""),
            "image_url": (
                f"{TMDB_IMAGE_W500}{a['profile_path']}"
                if a.get("profile_path") else None
            ),
            "tmdb_person_id": str(a.get("id")) if a.get("id") else None,
        }
        for a in data["cast"][:max_actors]
    ]


def _download_images_parallel(tasks: list) -> dict:
    if not tasks:
        return {}
    results = {}
    with ThreadPoolExecutor(max_workers=METADATA_PARALLEL_DOWNLOADS) as executor:
        futures = {
            executor.submit(
                download_image, url, cache_type, filename
            ): key
            for key, url, cache_type, filename in tasks if url
        }
        for future in as_completed(futures):
            try:
                results[futures[future]] = future.result(timeout=30)
            except Exception:
                results[futures[future]] = None
    return results

# ============================================================
# 🆕 v7.4: دوال صفحة الممثل (Person Details)
# ============================================================

def fetch_person_details(person_id: str,
                          language: str = "ar") -> Optional[dict]:
    """
    🆕 v7.6: جلب تفاصيل شخص من TMDB (/person/{id}).

    🆕 إصلاح جذري: استبدال ThreadPoolExecutor بـ جلب متسلسل مباشر.
    السبب: ThreadPoolExecutor.__exit__ كان ينتظر كل threads حتى عند
    فشلها، مما يُسبب تعليقاً 10s+ لكل ممثل. الجلب المتسلسل أسرع
    بـ 10x (0.31s لكل طلب) وأكثر موثوقية.

    إضافة تحسين: إذا كانت النبذة العربية كافية (>= 50 حرف)،
    لا نطلب الإنجليزية (توفير طلب كامل).

    Args:
        person_id: معرف TMDB للشخص (رقم أو نص رقمي)
        language:  اللغة المفضّلة ('ar' افتراضياً)

    Returns:
        dict أو None
    """
    if not person_id:
        return None

    person_id = str(person_id).strip()
    if not person_id.isdigit():
        return None

    if not _tmdb_ready():
        return None

    # ─── جلب متسلسل (بدون threads) ───
    ar_data = None
    en_data = None

    if language == "en-US":
        en_data = _tmdb_get(f"/person/{person_id}", {"language": "en-US"})
    else:
        # 1. اللغة المطلوبة أولاً (مباشر)
        ar_data = _tmdb_get(f"/person/{person_id}", {"language": language})

        # 2. الإنجليزية فقط إذا احتجناها فعلاً
        ar_bio = (ar_data.get("biography") or "").strip() if ar_data else ""
        if len(ar_bio) < 50:
            en_data = _tmdb_get(f"/person/{person_id}", {"language": "en-US"})

    main_data = ar_data or en_data
    if not main_data:
        logger.debug(f"⚠️ TMDB person {person_id}: لا نتيجة")
        return None

    # ─── الاسم ───
    name = (main_data.get("name") or "").strip()
    if not name and en_data:
        name = (en_data.get("name") or "").strip()

    # ─── السيرة ───
    biography = (main_data.get("biography") or "").strip()
    if (not biography or len(biography) < 10) and en_data:
        biography = (en_data.get("biography") or "").strip()

    # ─── تاريخ ومكان الميلاد ───
    birthday = (main_data.get("birthday") or "").strip() or None
    if not birthday and en_data:
        birthday = (en_data.get("birthday") or "").strip() or None

    place_of_birth = (main_data.get("place_of_birth") or "").strip() or None
    if not place_of_birth and en_data:
        place_of_birth = (en_data.get("place_of_birth") or "").strip() or None

    # ─── صورة ───
    profile_path = main_data.get("profile_path") or None
    if not profile_path and en_data:
        profile_path = en_data.get("profile_path") or None

    return {
        "tmdb_person_id": person_id,
        "name": name,
        "biography": biography or None,
        "birthday": birthday,
        "place_of_birth": place_of_birth,
        "profile_path": profile_path,
        "profile_url": (
            f"{TMDB_IMAGE_W500}{profile_path}" if profile_path else None
        ),
        "known_for_department": (
            main_data.get("known_for_department")
            or (en_data.get("known_for_department") if en_data else None)
        ),
        "popularity": main_data.get("popularity") or 0,
    }


def download_actor_profile(person_id: str,
                            actor_name: str = "",
                            profile_path: str = None) -> Optional[str]:
    """
    🆕 تحميل صورة ملف الممثل الشخصي إلى cache الممثلين.

    Args:
        person_id:    معرف TMDB (للاسم الفريد في الكاش)
        actor_name:   اسم الممثل (للاسم المقروء في الكاش)
        profile_path: مسار TMDB النسبي (مثل /abc.jpg)
                      إن لم يُمرَّر، سيُجلَب من `fetch_person_details`.

    Returns:
        المسار النسبي للصورة المحفوظة (مثل `data/cache/actors/xxx.jpg`)
        أو None عند الفشل.

    ملاحظة:
        - الصورة تُحفظ في `data/cache/actors/<safe_name>_profile.jpg`.
        - `download_image` موجودة في `core.cache_manager`.
    """
    if not person_id and not profile_path:
        return None

    # إن لم يُمرَّر profile_path، اجلبه من TMDB
    if not profile_path and person_id:
        details = fetch_person_details(person_id, language="en-US")
        if details:
            profile_path = details.get("profile_path")
            if not actor_name:
                actor_name = details.get("name") or ""

    if not profile_path:
        return None

    # تنظيف المسار (بعض الحالات يعود بـ / في البداية)
    if not profile_path.startswith("/"):
        profile_path = f"/{profile_path}"

    image_url = f"{TMDB_IMAGE_BASE}{profile_path}"

    # اسم آمن للكاش
    safe_name = _safe_cache_name(
        actor_name or f"person_{person_id}",
        str(person_id) if person_id else ""
    )

    try:
        result = download_image(
            image_url,
            "actor",
            f"{safe_name}_profile",
        )
        if result:
            logger.debug(
                f"🖼️ actor profile cached: {actor_name or person_id} → {result}"
            )
        return result
    except Exception as exc:
        logger.warning(
            f"⚠️ فشل تحميل صورة الممثل {actor_name or person_id}: {exc}"
        )
        return None


def fetch_person_by_name(name: str,
                          language: str = "ar") -> Optional[dict]:
    """
    🆕 البحث عن شخص في TMDB بالاسم (للممثلين القدامى بدون tmdb_person_id).

    Args:
        name:     اسم الممثل (عربي أو إنجليزي)
        language: اللغة المفضّلة للتفاصيل

    Returns:
        dict (نفس بنية fetch_person_details) أو None إن لم يُعثر عليه.

    المنطق:
        1. ابحث بـ /search/person باستخدام en-US (أدق للأسماء الإنجليزية)
        2. ابحث مرة أخرى باللغة المطلوبة (للأسماء العربية)
        3. اختر أفضل نتيجة بـ fuzzy match على الاسم
        4. اجلب التفاصيل الكاملة بـ fetch_person_details
    """
    if not name or not name.strip():
        return None

    if not _tmdb_ready():
        return None

    name = name.strip()
    variants = _generate_arabic_variants(name)

    candidates = []
    seen_ids = set()

    # ─── البحث بأول variant فقط في كل لغة (لتقليل الطلبات) ───
    primary_variant = variants[0] if variants else name

    for search_lang in ["en-US", language]:
        data = _tmdb_get(
            "/search/person",
            {"query": primary_variant, "language": search_lang},
        )
        if not data or not data.get("results"):
            continue

        for item in data["results"][:10]:
            pid = str(item.get("id", ""))
            if pid and pid not in seen_ids:
                seen_ids.add(pid)
                candidates.append(item)

        # إذا وجدنا نتائج كافية من en-US، لا داعي للبحث بالعربية
        if search_lang == "en-US" and len(candidates) >= 5:
            break

    if not candidates:
        logger.debug(f"⚠️ شخص غير موجود في TMDB: «{name}»")
        return None

    # ─── اختيار أفضل مرشح بـ fuzzy ───
    best = _fuzzy_match_title(
        primary_variant,
        candidates,
        min_threshold=0.45,  # عتبة منخفضة — الأسماء العربية قد تختلف
    )

    if not best:
        # إن لم ينجح fuzzy، خذ الأول (TMDB يرتّب حسب popularity)
        best = candidates[0]

    best_id = str(best.get("id", ""))
    if not best_id:
        return None

    logger.info(
        f"🎯 TMDB person by name: «{name}» → "
        f"«{best.get('name')}» (ID {best_id})"
    )

    # ─── جلب التفاصيل الكاملة ───
    return fetch_person_details(best_id, language=language)

def _fetch_overview_with_fallback(tmdb_id: str, media_type: str,
                                    language: str = "ar",
                                    result: dict = None) -> str:
    if result:
        overview = (result.get("overview") or "").strip()
        if overview and len(overview) > 5:
            return overview
    details = fetch_tmdb_details(tmdb_id, media_type, language=language)
    if details:
        overview = (details.get("overview") or "").strip()
        if overview and len(overview) > 5:
            return overview
    if language != "en-US":
        details_en = fetch_tmdb_details(tmdb_id, media_type, language="en-US")
        if details_en:
            overview = (details_en.get("overview") or "").strip()
            if overview and len(overview) > 5:
                return overview
    sub = "tv" if media_type == "series" else "movie"
    raw = _tmdb_get(f"/{sub}/{tmdb_id}")
    if raw:
        overview = (raw.get("overview") or "").strip()
        if overview and len(overview) > 5:
            return overview
    return "لا يوجد وصف متاح حالياً."


def _fetch_extra_fields(tmdb_id: str, media_type: str, language: str,
                          result: dict) -> tuple:
    tagline, runtime, genres = "", 0, []
    if result:
        tagline = (result.get("tagline") or "").strip()
        runtime = _extract_runtime(result, media_type)
        genres = [
            g.get("name", "")
            for g in (result.get("genres") or [])
            if g.get("name")
        ]
    if not tagline or not runtime or not genres:
        details = fetch_tmdb_details(tmdb_id, media_type, language=language)
        if details:
            if not tagline:
                tagline = (details.get("tagline") or "").strip()
            if not runtime:
                runtime = _extract_runtime(details, media_type)
            if not genres:
                genres = [
                    g.get("name", "")
                    for g in (details.get("genres") or [])
                    if g.get("name")
                ]
    return tagline, runtime, genres


def _extract_runtime(data: dict, media_type: str) -> int:
    if not data:
        return 0
    if media_type == "series":
        ep_runtime = data.get("episode_run_time") or []
        if isinstance(ep_runtime, list) and ep_runtime:
            try:
                return int(ep_runtime[0])
            except (ValueError, TypeError):
                pass
        rt = data.get("runtime") or 0
        try:
            if int(rt) > 0:
                return int(rt)
        except (ValueError, TypeError):
            pass
        tmdb_id = data.get("id")
        if tmdb_id:
            fetched = _fetch_series_runtime(str(tmdb_id))
            if fetched > 0:
                return fetched
        return 0
    rt = data.get("runtime") or 0
    try:
        return int(rt)
    except (ValueError, TypeError):
        return 0


def _fetch_series_runtime(tmdb_id: str, language: str = "ar") -> int:
    if not tmdb_id or not _tmdb_ready():
        return 0
    data = (
        _tmdb_get(f"/tv/{tmdb_id}/season/1", {"language": language})
        or _tmdb_get(f"/tv/{tmdb_id}/season/1")
    )
    if not data:
        return 0
    episodes = data.get("episodes") or []
    runtimes = [
        ep.get("runtime")
        for ep in episodes
        if ep.get("runtime") and int(ep.get("runtime", 0)) > 0
    ]
    return int(sum(runtimes) / len(runtimes)) if runtimes else 0


def fetch_metadata_by_tmdb_id(tmdb_id: str, media_type: str,
                                 language: str = None, title: str = "",
                                 folder_path: str = None) -> dict:
    if language is None:
        language = _get_tmdb_language()
    tmdb_id = normalize_tmdb_id(tmdb_id)
    default = {
        "found": False,
        "summary": "لا يوجد وصف متاح حالياً.",
        "tagline": "",
        "year": "",
        "rating": "0.0",
        "runtime": 0,
        "genres": [],
        "tmdb_id": tmdb_id or None,
        "title": title,
        "original_title": None,
        "cover_image": None,
        "backdrop_image": None,
        "logo_image": None,
        "actors": [],
        "error": None,
        "_poster_source": "tmdb",
    }
    if not tmdb_id or not tmdb_id.isdigit():
        default["error"] = "TMDB ID غير صالح"
        return default
    if not _tmdb_ready():
        default["error"] = "TMDB غير متاح"
        return default
    local_poster_path = find_local_poster(folder_path) if folder_path else None
    details = fetch_tmdb_details(tmdb_id, media_type, language=language)
    if not details:
        default["error"] = f"TMDB ID {tmdb_id} غير موجود"
        if local_poster_path:
            safe_name = _safe_cache_name(title or f"tmdb_{tmdb_id}", tmdb_id)
            default["cover_image"] = copy_local_image(
                local_poster_path, "poster", f"{safe_name}_poster"
            )
            default["_poster_source"] = "local"
        return default
    return _build_metadata_from_result(
        details, media_type,
        title or details.get("title") or details.get("name") or f"TMDB {tmdb_id}",
        language, local_poster_path,
    )


def fetch_metadata(title: str, media_type: str, language: str = None,
                     folder_path: str = None,
                     tmdb_id: str = None) -> dict:
    if language is None:
        language = _get_tmdb_language()

    # TMDB ID مباشر
    if not tmdb_id and title and is_tmdb_id(title):
        return fetch_metadata_by_tmdb_id(
            tmdb_id=title, media_type=media_type,
            language=language, title="", folder_path=folder_path,
        )

    # AI Resolver
    if not tmdb_id and title:
        ai_tmdb_id = _try_ai_resolve(title, media_type)
        if ai_tmdb_id:
            verified = fetch_tmdb_details(
                ai_tmdb_id, media_type, language=language
            )
            if verified:
                local_poster_path = (
                    find_local_poster(folder_path) if folder_path else None
                )
                result = _build_metadata_from_result(
                    verified, media_type, title, language, local_poster_path
                )
                result["_ai_resolved"] = True
                result["_ai_verified"] = True
                return result
            try:
                from core.ai_resolver import invalidate_cache_entry
                invalidate_cache_entry(title, media_type)
            except Exception:
                pass

            try:
                from core.ai_resolver import _get_cached
                cached = _get_cached(title, media_type)
                if cached and cached.get("title_en"):
                    results = search_tmdb_multi(
                        cached["title_en"], media_type,
                        language="en-US", limit=5,
                    )
                    if results and results[0].get("tmdb_id"):
                        details = fetch_tmdb_details(
                            results[0]["tmdb_id"], media_type,
                            language=language,
                        )
                        if details:
                            local_poster_path = (
                                find_local_poster(folder_path)
                                if folder_path else None
                            )
                            result = _build_metadata_from_result(
                                details, media_type, title,
                                language, local_poster_path,
                            )
                            result["_ai_resolved"] = True
                            result["_ai_fallback"] = True
                            return result
            except Exception:
                pass

            if not _is_ai_fallback_enabled():
                return {
                    "found": False,
                    "summary": "لا يوجد وصف متاح حالياً.",
                    "tagline": "",
                    "year": "",
                    "rating": "0.0",
                    "runtime": 0,
                    "genres": [],
                    "tmdb_id": ai_tmdb_id,
                    "title": title,
                    "original_title": None,
                    "cover_image": None,
                    "backdrop_image": None,
                    "logo_image": None,
                    "actors": [],
                    "_poster_source": "tmdb",
                }

    # البحث التقليدي
    default = {
        "found": False,
        "summary": "لا يوجد وصف متاح حالياً.",
        "tagline": "",
        "year": "",
        "rating": "0.0",
        "runtime": 0,
        "genres": [],
        "tmdb_id": None,
        "title": title,
        "original_title": None,
        "cover_image": None,
        "backdrop_image": None,
        "logo_image": None,
        "actors": [],
        "_poster_source": "tmdb",
    }
    local_poster_path = find_local_poster(folder_path) if folder_path else None
    if not _tmdb_ready():
        if local_poster_path:
            default["cover_image"] = copy_local_image(
                local_poster_path, "poster",
                f"{_safe_cache_name(title, '')}_poster",
            )
            default["_poster_source"] = "local"
        return default

    result = (
        fetch_tmdb_details(tmdb_id, media_type, language=language)
        if tmdb_id
        else _search_tmdb(title, media_type, language=language)
    )
    if not result:
        if local_poster_path:
            default["cover_image"] = copy_local_image(
                local_poster_path, "poster",
                f"{_safe_cache_name(title, '')}_poster",
            )
            default["_poster_source"] = "local"
        return default
    return _build_metadata_from_result(
        result, media_type, title, language, local_poster_path
    )


def _build_metadata_from_result(result: dict, media_type: str, title: str,
                                  language: str,
                                  local_poster_path: str = None) -> dict:
    """
    ✅ v7.5: جلب البيانات المطلوبة + الإنجليزية كاحتياطي (Fallback)
    🆕 v7.4: حفظ tmdb_person_id لكل ممثل لصفحة الممثل.
    """
    tmdb_id_str = str(result["id"])

    # 1. جلب التفاصيل باللغة المطلوبة (مثلاً العربية)
    full_details = fetch_tmdb_details(
        tmdb_id_str, media_type, language=language
    )
    if not full_details:
        full_details = result

    # 2. 🆕 جلب التفاصيل بالإنجليزية (للاحتياط)
    en_details = None
    if language != "en-US":
        en_details = fetch_tmdb_details(
            tmdb_id_str, media_type, language="en-US"
        )

    # ─── استخراج العنوان ───
    if media_type == "series":
        tmdb_title = full_details.get("name") or ""
        tmdb_original_title = full_details.get("original_name") or ""
        en_title = en_details.get("name") if en_details else ""
    else:
        tmdb_title = full_details.get("title") or ""
        tmdb_original_title = full_details.get("original_title") or ""
        en_title = en_details.get("title") if en_details else ""

    # 🆕 المنطق الجديد: إذا كان العنوان باللغة المطلوبة فارغاً أو مطابقاً للأصلي (مثل الصيني)
    # وكان لدينا عنوان إنجليزي، نستخدم الإنجليزي.
    if not tmdb_title or _normalize_arabic(tmdb_title) == _normalize_arabic(tmdb_original_title):
        if en_title:
            tmdb_title = en_title
        elif tmdb_original_title:
            tmdb_title = tmdb_original_title

    if not tmdb_original_title:
        tmdb_original_title = tmdb_title

    tmdb_title = (tmdb_title or "").strip()
    tmdb_original_title = (tmdb_original_title or "").strip()

    if not tmdb_title:
        tmdb_title = title or f"TMDB {tmdb_id_str}"

    # ─── استخراج الوصف (Overview) ───
    overview = (full_details.get("overview") or "").strip()

    # 🆕 إذا كان الوصف فارغاً أو قصيراً جداً، نأخذ الوصف الإنجليزي
    if (not overview or len(overview) < 5) and en_details:
        overview = (en_details.get("overview") or "").strip()

    if not overview or len(overview) < 5:
        overview = "لا يوجد وصف متاح حالياً."

    # ─── الحقول الإضافية ───
    # نستخدم full_details، وإذا كان الحقل فارغاً نستخدم en_details
    tagline = (full_details.get("tagline") or "").strip()
    if not tagline and en_details:
        tagline = (en_details.get("tagline") or "").strip()

    runtime = _extract_runtime(full_details, media_type)
    if not runtime and en_details:
        runtime = _extract_runtime(en_details, media_type)

    genres = [
        g.get("name", "")
        for g in (full_details.get("genres") or [])
        if g.get("name")
    ]
    if not genres and en_details:
        genres = [
            g.get("name", "")
            for g in (en_details.get("genres") or [])
            if g.get("name")
        ]

    meta = {
        "found": True,
        "title": tmdb_title,
        "original_title": tmdb_original_title,
        "summary": overview,
        "tagline": tagline,
        "year": "",
        "rating": str(full_details.get("vote_average", "0.0")),
        "runtime": runtime,
        "genres": genres,
        "tmdb_id": tmdb_id_str,
        "cover_image": None,
        "backdrop_image": None,
        "logo_image": None,
        "actors": [],
        "_poster_source": "tmdb",
    }

    # ─── السنة ───
    date_key = "first_air_date" if media_type == "series" else "release_date"
    if full_details.get(date_key):
        meta["year"] = full_details[date_key].split("-")[0]
    elif result.get(date_key):
        meta["year"] = result[date_key].split("-")[0]

    # ─── البوستر والخلفية ───
    safe_name = _safe_cache_name(tmdb_title, tmdb_id_str)

    download_tasks = []
    if full_details.get("poster_path"):
        download_tasks.append((
            "poster",
            f"{TMDB_IMAGE_BASE}{full_details['poster_path']}",
            "poster",
            f"{safe_name}_poster",
        ))
    elif result.get("poster_path"):
        download_tasks.append((
            "poster",
            f"{TMDB_IMAGE_BASE}{result['poster_path']}",
            "poster",
            f"{safe_name}_poster",
        ))

    if full_details.get("backdrop_path"):
        download_tasks.append((
            "backdrop",
            f"{TMDB_IMAGE_BASE}{full_details['backdrop_path']}",
            "backdrop",
            f"{safe_name}_backdrop",
        ))
    elif result.get("backdrop_path"):
        download_tasks.append((
            "backdrop",
            f"{TMDB_IMAGE_BASE}{result['backdrop_path']}",
            "backdrop",
            f"{safe_name}_backdrop",
        ))

    if download_tasks:
        results = _download_images_parallel(download_tasks)
        meta["cover_image"] = results.get("poster")
        meta["backdrop_image"] = results.get("backdrop")

    if not meta["cover_image"] and local_poster_path:
        meta["cover_image"] = copy_local_image(
            local_poster_path, "poster", f"{safe_name}_poster"
        )
        if meta["cover_image"]:
            meta["_poster_source"] = "local"

    # ─── الممثلون ───
    actors_raw = _fetch_actors(tmdb_id_str, media_type, language=language)

    # 🆕 تجهيز مهام تحميل صور الممثلين
    actor_download_tasks = []
    if _get_download_actor_images():
        for idx, actor in enumerate(actors_raw):
            if actor.get("image_url"):
                actor_download_tasks.append((
                    f"actor_{idx}",
                    actor["image_url"],
                    "actor",
                    f"{safe_name}_actor_{idx}"
                ))

    # 🆕 تحميل الصور بالتوازي (لن يبطئ العملية كثيراً)
    actor_results = {}
    if actor_download_tasks:
        logger.info(f"{Colors.CYAN}⬇️ تحميل {len(actor_download_tasks)} صورة ممثلين...{Colors.RESET}")
        actor_results = _download_images_parallel(actor_download_tasks)

    # ربط الصور المحملة بالممثلين
    # 🔴 🆕 v7.4: إضافة tmdb_person_id لكل ممثل
    for idx, actor in enumerate(actors_raw):
        image_path = actor_results.get(f"actor_{idx}")
        meta["actors"].append({
            "name": actor["name"],
            "character": actor["character"],
            "image_path": image_path,                     # ✅ مسار الصورة
            "tmdb_person_id": actor.get("tmdb_person_id"),  # 🆕 معرف TMDB
        })

    logger.info(
        f"{Colors.GREEN}✅ {tmdb_title} "
        f"(TMDB: {tmdb_id_str}, {len(meta['actors'])} ممثلين, "
        f"{len(genres)} تصنيف, runtime={runtime}min, "
        f"poster={meta['_poster_source']})"
        f"{Colors.RESET}"
    )
    return meta


def apply_metadata_fast(media_id: int, tmdb_id: str = None,
                          language: str = None) -> dict:
    """
    ✅ v2.5: تحديث الميتا بسرعة باستخدام TMDB ID.
    التعديل: إزالة `or media.get("cover_image")` — إذا فشل تحميل
    البوستر الجديد، يُمسح القديم بدلاً من إبقائه.
    """
    from core.models import MediaModel, ActorModel
    if language is None:
        language = _get_tmdb_language()
    media = MediaModel.get_by_id(media_id)
    if not media:
        return {"success": False, "media_id": media_id, "message": "غير موجودة"}
    actual_tmdb_id = tmdb_id or media.get("tmdb_id")
    if not actual_tmdb_id:
        return {
            "success": False,
            "media_id": media_id,
            "message": "لا يوجد TMDB ID",
        }
    media_type = media["type"]
    current_title = media["title"]
    user_title = media.get("user_title")
    MediaModel.mark_metadata_in_progress(media_id)
    try:
        details = fetch_tmdb_details(
            actual_tmdb_id, media_type, language=language
        )
        if not details:
            MediaModel.mark_metadata_failed(media_id)
            return {
                "success": False,
                "media_id": media_id,
                "message": "فشل جلب TMDB",
            }
        local_poster_path = (
            find_local_poster(media["folder_path"])
            if media.get("folder_path") else None
        )
        meta = _build_metadata_from_result(
            details, media_type, current_title, language, local_poster_path
        )
        if user_title:
            meta["title"] = user_title
        MediaModel.update_metadata(
            media_id=media_id,
            title=meta["title"],
            original_title=meta["original_title"],
            # ✅ v2.5: بدون احتياطي — إذا فشل التحميل، امسح بدلاً من إبقاء القديم
            cover_image=meta["cover_image"],
            backdrop_image=meta["backdrop_image"],
            logo_image=meta["logo_image"],
            summary=meta["summary"],
            year=meta["year"],
            rating=meta["rating"],
            tmdb_id=meta["tmdb_id"],
            metadata_status="completed",
            tagline=meta.get("tagline", ""),
            runtime=meta.get("runtime", 0),
            genres=json.dumps(meta.get("genres", []), ensure_ascii=False),
        )
        ActorModel.delete_by_media(media_id)
        if meta["actors"]:
            ActorModel.create_many(media_id, meta["actors"])
        return {"success": True, "media_id": media_id, "message": "تم التحديث"}
    except Exception as exc:
        MediaModel.mark_metadata_failed(media_id)
        return {"success": False, "media_id": media_id, "message": str(exc)}


def apply_metadata_to_media(media_id: int, title: str = None,
                              media_type: str = None,
                              language: str = None,
                              folder_path: str = None,
                              tmdb_id: str = None) -> dict:
    """
    ✅ v2.5: تحديث الميتا (بحث أو TMDB ID).
    التعديل: إزالة `or media.get("cover_image")` — نفس المنطق.
    """
    from core.models import MediaModel, ActorModel
    if language is None:
        language = _get_tmdb_language()
    media = MediaModel.get_by_id(media_id)
    if not media:
        return {"success": False, "media_id": media_id, "message": "غير موجودة"}
    user_title = media.get("user_title")
    MediaModel.mark_metadata_in_progress(media_id)
    try:
        meta = fetch_metadata(
            title=title or media["title"],
            media_type=media_type or media["type"],
            language=language,
            folder_path=folder_path or media.get("folder_path"),
            tmdb_id=tmdb_id,
        )
        if not meta["found"]:
            MediaModel.mark_metadata_failed(media_id)
            return {
                "success": False,
                "media_id": media_id,
                "message": "لم يُعثر عليه",
            }
        if user_title:
            meta["title"] = user_title
        MediaModel.update_metadata(
            media_id=media_id,
            title=meta["title"],
            original_title=meta["original_title"],
            # ✅ v2.5: بدون احتياطي — إذا فشل التحميل، امسح بدلاً من إبقاء القديم
            cover_image=meta["cover_image"],
            backdrop_image=meta["backdrop_image"],
            logo_image=meta["logo_image"],
            summary=meta["summary"],
            year=meta["year"],
            rating=meta["rating"],
            tmdb_id=meta["tmdb_id"],
            metadata_status="completed",
            tagline=meta.get("tagline", ""),
            runtime=meta.get("runtime", 0),
            genres=json.dumps(meta.get("genres", []), ensure_ascii=False),
        )
        ActorModel.delete_by_media(media_id)
        if meta["actors"]:
            ActorModel.create_many(media_id, meta["actors"])
        return {"success": True, "media_id": media_id, "message": "تم التحديث"}
    except Exception as exc:
        MediaModel.mark_metadata_failed(media_id)
        return {"success": False, "media_id": media_id, "message": str(exc)}


def fetch_similar_tmdb_ids(tmdb_id: str, media_type: str,
                            language: str = "ar") -> list:
    if not _tmdb_ready():
        return []
    sub = "tv" if media_type == "series" else "movie"
    all_ids = set()
    for endpoint in ["recommendations", "similar"]:
        data = (
            _tmdb_get(f"/{sub}/{tmdb_id}/{endpoint}", {"language": language})
            or _tmdb_get(f"/{sub}/{tmdb_id}/{endpoint}")
        )
        if data and data.get("results"):
            for item in data["results"]:
                if item.get("id"):
                    all_ids.add(str(item["id"]))
    return list(all_ids)


def _safe_cache_name(title: str, tmdb_id: str) -> str:
    base = re.sub(r"[^\w\-]", "_", title).strip("_") or "media"
    return f"{base}_{tmdb_id}" if tmdb_id else base


def is_api_ready() -> dict:
    return {
        "tmdb": _tmdb_ready(),
        "fanart": False,
        "fanart_disabled": FANART_DISABLED,
        "ai_available": _AI_AVAILABLE,
        "ai_enabled": _is_ai_enabled() if _AI_AVAILABLE else False,
    }


# ============================================================
# 🧪 اختبار مباشر
# ============================================================

if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO, format="%(message)s")
    print(f"{Colors.BOLD}🧪 اختبار metadata.py v7.3{Colors.RESET}\n")

    tests = [
        ("Under Paris", "movie"),
        ("The Matrix", "movie"),
        ("Inception", "movie"),
    ]

    for title, mtype in tests:
        print(f"\n{Colors.CYAN}=== «{title}» ({mtype}) ==={Colors.RESET}")
        r = fetch_metadata(title, mtype, "ar")
        if r["found"]:
            print(f"   ✅ tmdb_id: {r.get('tmdb_id')}")
            print(f"   📝 title: {r.get('title')}")
            print(f"   🌍 original: {r.get('original_title')}")
            print(f"   📅 year: {r.get('year')}")
        else:
            print(f"   ❌ NOT FOUND")

    print(f"\n{Colors.GREEN}✅ metadata.py v7.3 جاهز{Colors.RESET}")


# ============================================================
# 🆕 جلب بيانات مواسم المسلسل (البوستر والوصف لكل موسم)
# ============================================================
def fetch_seasons_metadata(tv_id: str, language: str = "ar") -> dict:
    """
    جلب بيانات كل المواسم لمسلسل معين من TMDB.
    """
    if not _tmdb_ready() or not tv_id:
        return {}
    seasons_data = {}
    
    # جلب تفاصيل المسلسل الأساسية لمعرفة عدد المواسم
    details = fetch_tmdb_details(tv_id, "series", language=language)
    if not details or not details.get("seasons"):
        return {}

    for season in details["seasons"]:
        season_num = season.get("season_number")
        if season_num == 0:
            continue

        # ✅ جلب تفاصيل الموسم للحصول على الوصف الخاص به
        season_data = _tmdb_get(f"/tv/{tv_id}/season/{season_num}", {"language": language})
        
        overview = ""
        if season_data:
            overview = season_data.get("overview") or ""
        
        # إذا كان الوصف فارغاً، نستخدم الوصف من القائمة الأساسية
        if not overview:
            overview = season.get("overview") or ""

        poster_path = season.get("poster_path")
        if season_data and season_data.get("poster_path"):
            poster_path = season_data["poster_path"]

        seasons_data[season_num] = {
            "poster_path": poster_path,
            "overview": overview,
            "name": season.get("name") or f"الموسم {season_num}",
            "air_date": season.get("air_date") or "",
        }

    return seasons_data