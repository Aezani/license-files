"""
🖼️ MizPlex — مدير الكاش المحلي
================================
- تحميل الصور من الإنترنت
- نسخ الصور من مجلدات محلية
- Transliteration للأسماء العربية
- البحث عن بوسترات
- إحصائيات الكاش
"""

import os
import re
import shutil
import logging
import requests
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from config import (
    CACHE_DIR,
    CACHE_POSTERS_DIR,
    CACHE_BACKDROPS_DIR,
    CACHE_LOGOS_DIR,
    CACHE_ACTORS_DIR,
    CACHE_THUMBS_DIR,
    REQUEST_TIMEOUT,
    TMDB_API_KEY,
    Colors,
)

logger = logging.getLogger("mizplex.cache")


# ============================================================
# 🗂️ خريطة أنواع الكاش
# ============================================================

CACHE_FOLDERS = {
    "poster": CACHE_POSTERS_DIR,
    "backdrop": CACHE_BACKDROPS_DIR,
    "logo": CACHE_LOGOS_DIR,
    "actor": CACHE_ACTORS_DIR,
    "thumb": CACHE_THUMBS_DIR,
}



# ============================================================
# 🆕 patch_h6: كشف أوسع للبوسترات
# ============================================================

_POSTER_PATTERNS_H6 = [
    # الأسماء الأساسية (بحسب الأولوية)
    "poster", "folder", "cover", "thumb", "movie",
    "show", "default", "بوستر", "ملصق", "غلاف",
    # أنماط تحتوي على كلمات
    "poster_", "poster-", "cover_", "cover-",
    "_poster", "-poster",
]

# كلمات لا تُعتبر بوستر
_EXCLUDE_WORDS_H6 = {
    "logo", "backdrop", "fanart", "banner", "thumb_small",
    "screenshot", "still", "frame", "preview", "trailer",
}


def _is_poster_like(filename: str) -> bool:
    """هل هذا الملف يشبه البوستر؟ (ليس logo/backdrop/thumbnail)"""
    stem = Path(filename).stem.lower()
    for exclude in _EXCLUDE_WORDS_H6:
        if exclude in stem:
            return False
    return True


def _score_poster(filename: str) -> int:
    """أعطِ تقييمًا للبوستر (الأعلى = الأفضل)."""
    stem = Path(filename).stem.lower()
    score = 0

    # أسماء كاملة
    if stem in ("poster", "folder", "cover"):
        score += 1000
    elif stem in ("بوستر", "ملصق", "غلاف"):
        score += 950
    elif stem.startswith("poster") or stem.startswith("cover"):
        score += 800
    elif stem.endswith("_poster") or stem.endswith("-poster"):
        score += 700
    elif "poster" in stem:
        score += 500
    elif "cover" in stem:
        score += 400
    else:
        score += 100  # أي صورة أخرى

    # تجنب الأيقونات
    if any(w in stem for w in _EXCLUDE_WORDS_H6):
        score -= 10000

    return score


def find_all_posters(folder_path: str, max_items: int = 20) -> list:
    """يجد كل الصور في مجلد (مرتبة بالأفضلية)."""
    if not folder_path or not os.path.isdir(folder_path):
        return []

    images = []
    try:
        for entry in os.listdir(folder_path):
            full_path = os.path.join(folder_path, entry)
            if not os.path.isfile(full_path):
                continue

            ext = Path(entry).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                continue

            # تجاهل ملفات النظام
            if entry.startswith(".") or entry.startswith("_"):
                continue

            if not _is_poster_like(entry):
                continue

            score = _score_poster(entry)

            try:
                size = os.path.getsize(full_path)
            except OSError:
                size = 0

            images.append({
                "path": full_path,
                "filename": entry,
                "score": score,
                "size": size,
            })

        # ترتيب: التقييم أولاً، ثم الحجم
        images.sort(key=lambda x: (-x["score"], -x["size"]))
        return images[:max_items]

    except OSError:
        return []


ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


# ============================================================
# 🆕 خريطة Transliteration للعربية
# ============================================================

ARABIC_TRANSLITERATION = {
    # حروف عربية
    'ا': 'a', 'أ': 'a', 'إ': 'i', 'آ': 'aa', 'ٱ': 'a',
    'ب': 'b', 'ت': 't', 'ث': 'th',
    'ج': 'j', 'ح': 'h', 'خ': 'kh',
    'د': 'd', 'ذ': 'dh', 'ر': 'r',
    'ز': 'z', 'س': 's', 'ش': 'sh',
    'ص': 's', 'ض': 'd', 'ط': 't',
    'ظ': 'z', 'ع': 'a', 'غ': 'gh',
    'ف': 'f', 'ق': 'q', 'ك': 'k',
    'ل': 'l', 'م': 'm', 'ن': 'n',
    'ه': 'h', 'و': 'w', 'ي': 'y', 'ى': 'y',
    'ة': 'h', 'ء': '', 'ئ': 'y', 'ؤ': 'w',
    # أرقام عربية
    '٠': '0', '١': '1', '٢': '2', '٣': '3', '٤': '4',
    '٥': '5', '٦': '6', '٧': '7', '٨': '8', '٩': '9',
    # علامات
    ' ': '_', '-': '-', '.': '.', '_': '_',
}

# خرائط للغات أخرى
OTHER_TRANSLITERATIONS = {
    # الروسية
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
    # اليونانية
    'α': 'a', 'β': 'b', 'γ': 'g', 'δ': 'd', 'ε': 'e', 'ζ': 'z', 'η': 'i',
    'θ': 'th', 'ι': 'i', 'κ': 'k', 'λ': 'l', 'μ': 'm', 'ν': 'n', 'ξ': 'x',
    'ο': 'o', 'π': 'p', 'ρ': 'r', 'σ': 's', 'τ': 't', 'υ': 'y', 'φ': 'f',
    'χ': 'ch', 'ψ': 'ps', 'ω': 'o',
    # الصينية/اليابانية — نستخدم unicode مباشرة
}


def _transliterate(text: str) -> str:
    """
    تحويل النص إلى ASCII.
    - العربية → حروف لاتينية
    - الروسية → حروف لاتينية
    - اليونانية → حروف لاتينية
    - الإنجليزية → كما هي
    - الصينية/اليابانية → unicode hex
    """
    if not text:
        return ""

    result = []

    for char in text:
        # عربي
        if char in ARABIC_TRANSLITERATION:
            result.append(ARABIC_TRANSLITERATION[char])
        # لغات أخرى
        elif char in OTHER_TRANSLITERATIONS:
            result.append(OTHER_TRANSLITERATIONS[char])
        # ASCII
        elif char.isascii():
            if char.isalnum() or char in '._-':
                result.append(char)
            else:
                result.append('_')
        # أحرف CJK — نستخدم unicode range
        elif '\u4e00' <= char <= '\u9fff':  # الصينية
            result.append(f'u{ord(char):04x}')
        elif '\u3040' <= char <= '\u309f':  # هيراغانا
            result.append(f'h{ord(char):04x}')
        elif '\u30a0' <= char <= '\u30ff':  # كاتاكانا
            result.append(f'k{ord(char):04x}')
        elif '\uac00' <= char <= '\ud7af':  # الكورية
            result.append(f'k{ord(char):04x}')
        # أي شيء آخر — تجاهل
        else:
            result.append('_')

    result_str = ''.join(result)
    # تنظيف
    result_str = re.sub(r'_+', '_', result_str)
    result_str = result_str.strip('_.')

    return result_str or "unknown"


# ============================================================
# 🧼 أدوات مساعدة
# ============================================================

def _sanitize_name(name: str) -> str:
    """
    تنظيف الاسم — مع Transliteration.
    """
    if not name:
        return "unknown"

    # خطوة 1: transliterate
    transliterated = _transliterate(name)

    # خطوة 2: تنظيف إضافي
    cleaned = re.sub(r'[^\w\-_.]', '_', transliterated).strip('_.')

    # خطوة 3: تحديد الطول
    if len(cleaned) > 100:
        cleaned = cleaned[:100]

    return cleaned or "unknown"


def _guess_extension(url: str, default: str = ".jpg") -> str:
    path = urlparse(url).path
    ext = Path(path).suffix.lower()
    if ext in ALLOWED_EXTENSIONS:
        return ext
    return default


def _is_api_ready() -> bool:
    if not TMDB_API_KEY:
        return False
    if "YOUR_TMDB" in TMDB_API_KEY:
        return False
    if len(TMDB_API_KEY) < 10:
        return False
    return True


def _build_local_path(cache_type: str, filename: str) -> Path:
    folder = CACHE_FOLDERS.get(cache_type)
    if folder is None:
        raise ValueError(f"نوع كاش غير معروف: {cache_type}")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / filename


def _relative_path(full_path: Path) -> str:
    try:
        return str(full_path.relative_to(CACHE_DIR)).replace("\\", "/")
    except ValueError:
        return str(full_path).replace("\\", "/")


# ============================================================
# ⬇️ تحميل الصور
# ============================================================

def download_image(
    url: str,
    cache_type: str,
    filename: str,
    force: bool = False,
) -> Optional[str]:
    """تحميل صورة من الإنترنت"""
    if not url:
        return None

    if not _is_api_ready():
        return None

    ext = _guess_extension(url)
    safe_name = _sanitize_name(filename) + ext
    local_path = _build_local_path(cache_type, safe_name)

    if local_path.exists() and local_path.stat().st_size > 0 and not force:
        return _relative_path(local_path)

    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT, stream=True)
        response.raise_for_status()

        with open(local_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        if local_path.stat().st_size == 0:
            local_path.unlink(missing_ok=True)
            return None

        logger.debug(f"{Colors.GREEN}⬇️ {safe_name}{Colors.RESET}")
        return _relative_path(local_path)

    except requests.RequestException as exc:
        logger.debug(f"{Colors.YELLOW}⚠️ فشل {safe_name}: {exc}{Colors.RESET}")
    except OSError as exc:
        logger.error(f"{Colors.RED}❌ خطأ في الكتابة: {exc}{Colors.RESET}")

    return None


def copy_local_image(
    source_path: str,
    cache_type: str,
    filename: str,
) -> Optional[str]:
    """نسخ صورة من مجلد محلي"""
    if not source_path:
        return None

    if not os.path.exists(source_path) or not os.path.isfile(source_path):
        return None

    ext = Path(source_path).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return None

    safe_name = _sanitize_name(filename) + ext
    local_path = _build_local_path(cache_type, safe_name)

    try:
        if local_path.exists() and local_path.stat().st_size > 0:
            return _relative_path(local_path)
    except OSError:
        pass

    try:
        shutil.copy2(source_path, local_path)
        return _relative_path(local_path)
    except (OSError, shutil.Error) as exc:
        logger.warning(f"{Colors.YELLOW}⚠️ فشل نسخ: {exc}{Colors.RESET}")
        return None


def find_local_poster(folder_path: str) -> Optional[str]:
    """البحث عن بوستر محلي"""
    if not folder_path or not os.path.isdir(folder_path):
        return None

    poster_names = ["poster", "folder", "cover", "thumb", "movie", "show", "default"]

    image_files = []
    try:
        for entry in os.listdir(folder_path):
            full_path = os.path.join(folder_path, entry)
            if not os.path.isfile(full_path):
                continue

            ext = Path(entry).suffix.lower()
            if ext in ALLOWED_EXTENSIONS:
                image_files.append((entry, full_path))
    except OSError:
        return None

    if not image_files:
        return None

    for name in poster_names:
        for entry, full_path in image_files:
            stem = Path(entry).stem.lower()
            if stem == name or stem.startswith(f"{name}_") or stem.startswith(f"{name}-"):
                return full_path

    for entry, full_path in image_files:
        if entry.lower().startswith("poster"):
            return full_path

    try:
        image_files.sort(key=lambda x: os.path.getsize(x[1]), reverse=True)
        return image_files[0][1]
    except OSError:
        return None


# ============================================================
# 🆕 قائمة البوسترات المتاحة
# ============================================================

def list_available_posters(
    folder_path: str = None,
    tmdb_poster_path: str = None,
    custom_poster_path: str = None,
) -> list[dict]:
    """جلب كل البوسترات المتاحة"""
    posters = []

    if tmdb_poster_path:
        full_path = CACHE_DIR / tmdb_poster_path
        exists = full_path.exists()
        size = 0
        if exists:
            try:
                size = full_path.stat().st_size
            except OSError:
                pass

        posters.append({
            "source": "tmdb",
            "label": "صورة TMDB",
            "path": f"/cache/{tmdb_poster_path}",
            "raw_path": tmdb_poster_path,
            "filename": Path(tmdb_poster_path).name,
            "size_bytes": size,
            "size_mb": round(size / (1024 * 1024), 2),
            "exists": exists,
        })

    if custom_poster_path:
        full_path = CACHE_DIR / custom_poster_path
        exists = full_path.exists()
        size = 0
        if exists:
            try:
                size = full_path.stat().st_size
            except OSError:
                pass

        posters.append({
            "source": "custom",
            "label": "صورة مخصصة",
            "path": f"/cache/{custom_poster_path}",
            "raw_path": custom_poster_path,
            "filename": Path(custom_poster_path).name,
            "size_bytes": size,
            "size_mb": round(size / (1024 * 1024), 2),
            "exists": exists,
        })

    if folder_path and os.path.isdir(folder_path):
        try:
            # 🆕 patch_h6: استخدام find_all_posters المرتب
            found = find_all_posters(folder_path, max_items=30)

            for img in found:
                entry = img["filename"]
                full_path = img["path"]
                size = img["size"]

                # استخدام quote للروابط العربية
                from urllib.parse import quote as _quote
                encoded_path = _quote(full_path, safe='')

                posters.append({
                    "source": "local",
                    "label": f"محلي: {entry}",
                    "path": f"/api/media/local_image?path={encoded_path}",
                    "raw_path": full_path,
                    "filename": entry,
                    "size_bytes": size,
                    "size_mb": round(size / (1024 * 1024), 2),
                    "exists": True,
                    "score": img["score"],
                })
        except OSError:
            pass

    return posters


# ============================================================
# 🗑️ حذف
# ============================================================

def delete_cached_image(relative_path: str) -> bool:
    if not relative_path:
        return False

    full_path = CACHE_DIR / relative_path
    try:
        if full_path.exists() and full_path.is_file():
            full_path.unlink()
            return True
    except OSError:
        pass

    return False


def delete_media_images(
    cover_image: str = None,
    backdrop_image: str = None,
    logo_image: str = None,
) -> int:
    deleted = 0
    for img in (cover_image, backdrop_image, logo_image):
        if img and delete_cached_image(img):
            deleted += 1
    return deleted


# ============================================================
# 🧹 تنظيف
# ============================================================

def clear_cache(cache_type: str = None) -> dict:
    results = {"deleted_files": 0, "freed_bytes": 0}

    if cache_type:
        folders = [CACHE_FOLDERS.get(cache_type)]
        if folders[0] is None:
            return results
    else:
        folders = list(CACHE_FOLDERS.values())

    for folder in folders:
        if not folder.exists():
            continue

        for file in folder.rglob("*"):
            if file.is_file():
                try:
                    size = file.stat().st_size
                    file.unlink()
                    results["deleted_files"] += 1
                    results["freed_bytes"] += size
                except OSError:
                    continue

    results["freed_mb"] = round(results["freed_bytes"] / (1024 * 1024), 2)
    return results


def clear_orphan_files(known_paths: set) -> dict:
    results = {"deleted_files": 0, "freed_bytes": 0, "freed_mb": 0.0}

    for folder in CACHE_FOLDERS.values():
        if not folder.exists():
            continue

        for file in folder.rglob("*"):
            if not file.is_file():
                continue

            rel = _relative_path(file)
            if rel not in known_paths:
                try:
                    size = file.stat().st_size
                    file.unlink()
                    results["deleted_files"] += 1
                    results["freed_bytes"] += size
                except OSError:
                    continue

    results["freed_mb"] = round(results["freed_bytes"] / (1024 * 1024), 2)
    return results


# ============================================================
# 📊 إحصائيات
# ============================================================

def get_cache_stats() -> dict:
    stats = {
        "total_files": 0,
        "total_bytes": 0,
        "total_mb": 0.0,
        "by_type": {},
    }

    for cache_type, folder in CACHE_FOLDERS.items():
        type_stats = {"files": 0, "bytes": 0, "mb": 0.0}

        if folder.exists():
            for file in folder.rglob("*"):
                if file.is_file():
                    try:
                        size = file.stat().st_size
                        type_stats["files"] += 1
                        type_stats["bytes"] += size
                    except OSError:
                        continue

        type_stats["mb"] = round(type_stats["bytes"] / (1024 * 1024), 2)
        stats["by_type"][cache_type] = type_stats
        stats["total_files"] += type_stats["files"]
        stats["total_bytes"] += type_stats["bytes"]

    stats["total_mb"] = round(stats["total_bytes"] / (1024 * 1024), 2)
    return stats


# ============================================================
# 🔍 أدوات
# ============================================================

def image_exists(relative_path: str) -> bool:
    if not relative_path:
        return False
    return (CACHE_DIR / relative_path).exists()


def get_full_path(relative_path: str) -> Optional[Path]:
    if not relative_path:
        return None
    full = CACHE_DIR / relative_path
    return full if full.exists() else None


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار Transliteration{Colors.RESET}\n")

    tests = [
        "أحمد حلمي",
        "محمد رمضان",
        "روبي",
        "Mayar El Ghity",
        "Robert Downey Jr",
        "Николай Костер-Вальдау",
        "李小龍",
        "Αριστοτέλης",
    ]

    for name in tests:
        result = _sanitize_name(name)
        print(f"   «{name}» → «{result}»")

    print(f"\n{Colors.GREEN}✅ جاهز{Colors.RESET}")
