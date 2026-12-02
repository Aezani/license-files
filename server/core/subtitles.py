"""
📝 MizPlex — Subtitles Manager
================================
اكتشاف ملفات الترجمة بجانب ملفات الفيديو وتحويلها إلى VTT.

✅ الإصدار 1.2:
- 🆕 تعيين أول ملف ترجمة كافتراضي (is_default=True) إذا لم يوجد default صريح.
- 🆕 تحسين اكتشاف اللغة (في حال عدم وجودها، يظل und).

يدعم:
- .srt → تحويل إلى VTT
- .vtt → كما هو
- .ass / .ssa → عبر pysubs2 (إن وُجد)
- .sub / .sbv → غير مدعومة
"""

import os
import re
import logging
from pathlib import Path
from typing import Optional

from config import Colors

logger = logging.getLogger("mizplex.subtitles")


# ═══════════════════════════════════════════════════════════
# 🎯 الثوابت
# ═══════════════════════════════════════════════════════════

SUBTITLE_EXTENSIONS = {
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".ass": "text/x-ssa",
    ".ssa": "text/x-ssa",
    ".sub": "text/plain",
    ".sbv": "text/plain",
}

LANGUAGE_CODES = {
    "ar": ("العربية", "Arabic"),
    "en": ("الإنجليزية", "English"),
    "fr": ("الفرنسية", "French"),
    "es": ("الإسبانية", "Spanish"),
    "de": ("الألمانية", "German"),
    "it": ("الإيطالية", "Italian"),
    "ru": ("الروسية", "Russian"),
    "tr": ("التركية", "Turkish"),
    "ja": ("اليابانية", "Japanese"),
    "ko": ("الكورية", "Korean"),
    "zh": ("الصينية", "Chinese"),
    "hi": ("الهندية", "Hindi"),
    "fa": ("الفارسية", "Persian"),
    "ur": ("الأردية", "Urdu"),
    "he": ("العبرية", "Hebrew"),
    "pt": ("البرتغالية", "Portuguese"),
    "nl": ("الهولندية", "Dutch"),
    "pl": ("البولندية", "Polish"),
    "sv": ("السويدية", "Swedish"),
}

LANGUAGE_KEYWORDS = {
    "arabic": "ar", "عربي": "ar", "عربية": "ar", "العربية": "ar", "عربى": "ar",
    "ara": "ar", "ar": "ar",
    "english": "en", "انجليزي": "en", "إنجليزية": "en", "الإنجليزية": "en",
    "eng": "en", "en": "en",
    "french": "fr", "فرنسي": "fr", "fra": "fr", "fre": "fr", "fr": "fr",
    "spanish": "es", "اسباني": "es", "spa": "es", "es": "es",
    "german": "de", "الماني": "de", "ger": "de", "deu": "de", "de": "de",
    "italian": "it", "ايطالي": "it", "ita": "it", "it": "it",
    "russian": "ru", "روسي": "ru", "rus": "ru", "ru": "ru",
    "turkish": "tr", "تركي": "tr", "tur": "tr", "tr": "tr",
    "japanese": "ja", "ياباني": "ja", "jpn": "ja", "ja": "ja",
    "korean": "ko", "كوري": "ko", "kor": "ko", "ko": "ko",
    "chinese": "zh", "صيني": "zh", "chi": "zh", "zho": "zh", "zh": "zh",
    "hindi": "hi", "هندي": "hi", "hin": "hi", "hi": "hi",
    "persian": "fa", "فارسي": "fa", "per": "fa", "fas": "fa", "fa": "fa",
    "portuguese": "pt", "برتغالي": "pt", "por": "pt", "pt": "pt",
    "dutch": "nl", "هولندي": "nl", "dut": "nl", "nld": "nl", "nl": "nl",
    "polish": "pl", "بولندي": "pl", "pol": "pl", "pl": "pl",
    "swedish": "sv", "سويدي": "sv", "swe": "sv", "sv": "sv",
}

FORCED_KEYWORDS = ("forced", "إجباري", "force")
SDH_KEYWORDS = ("sdh", "cc", "hearing", " impaired")
DEFAULT_KEYWORDS = ("default", "افتراضي")


# ═══════════════════════════════════════════════════════════
# 🔍 اكتشاف ملفات الترجمة
# ═══════════════════════════════════════════════════════════

def detect_subtitles(video_path: str) -> list[dict]:
    """
    اكتشاف كل ملفات الترجمة بجانب ملف الفيديو.

    المثال:
        Breaking.Bad.S03E01.HDTV.XviD-LOL.avi
        Breaking.Bad.S03E01.HDTV.XviD-LOL.srt      ← يُكتشف
    """
    if not video_path or not os.path.exists(video_path):
        return []

    video = Path(video_path)
    folder = video.parent
    video_stem_lower = video.stem.lower()

    subtitles = []

    try:
        for entry in os.scandir(folder):
            if not entry.is_file():
                continue

            entry_path = Path(entry.path)
            ext = entry_path.suffix.lower()

            if ext not in SUBTITLE_EXTENSIONS:
                continue

            entry_stem_lower = entry_path.stem.lower()

            # يجب أن يبدأ اسم الترجمة بنفس اسم الفيديو
            if not entry_stem_lower.startswith(video_stem_lower):
                continue

            info = _parse_subtitle_filename(
                filename=entry.name,
                video_stem=video_stem_lower,
                ext=ext,
                full_path=entry.path,
            )

            if info:
                subtitles.append(info)

    except OSError as exc:
        logger.warning(f"⚠️ فشل قراءة مجلد الترجمات: {exc}")

    # ✅ ترتيب: default أولاً، ثم العربية، ثم الباقي
    subtitles.sort(key=_sort_key)

    # ✅ إذا لم يوجد أي ملف default، اجعل أول ملف (بعد الفرز) هو الافتراضي
    if subtitles and not any(s["is_default"] for s in subtitles):
        subtitles[0]["is_default"] = True
        logger.info(f"📝 تعيين أول ترجمة كافتراضية: {subtitles[0]['filename']}")

    if subtitles:
        logger.info(
            f"{Colors.GREEN}📝 {len(subtitles)} ترجمة لـ "
            f"{video.name}: "
            f"{', '.join(s['language'] for s in subtitles)}"
            f"{Colors.RESET}"
        )

    return subtitles


def _sort_key(sub: dict) -> tuple:
    return (
        0 if sub.get("is_default") else 1,
        0 if sub.get("is_forced") else 1,
        0 if sub.get("language") == "ar" else 1,
        sub.get("language", "zz"),
    )


def _parse_subtitle_filename(
    filename: str,
    video_stem: str,
    ext: str,
    full_path: str,
) -> Optional[dict]:
    """
    تحليل اسم ملف الترجمة لاستخراج اللغة والخصائص.
    """
    stem = Path(filename).stem.lower()

    remainder = stem
    if remainder.startswith(video_stem):
        remainder = remainder[len(video_stem):]

    remainder = re.sub(r"^[._\-\s]+", "", remainder)

    parts = re.split(r"[._\-\s]+", remainder) if remainder else []

    language = None
    for part in parts:
        part_lower = part.lower().strip()
        if not part_lower:
            continue

        if part_lower in LANGUAGE_CODES:
            language = part_lower
            break

        if part_lower in LANGUAGE_KEYWORDS:
            language = LANGUAGE_KEYWORDS[part_lower]
            break

    if not language:
        language = "und"

    if language in LANGUAGE_CODES:
        lang_name, lang_name_en = LANGUAGE_CODES[language]
    else:
        lang_name = "غير محددة"
        lang_name_en = "Undetermined"

    remainder_lower = remainder.lower()
    is_forced = any(k in remainder_lower for k in FORCED_KEYWORDS)
    is_sdh = any(k in remainder_lower for k in SDH_KEYWORDS)
    is_default = any(k in remainder_lower for k in DEFAULT_KEYWORDS)

    return {
        "path": full_path,
        "filename": filename,
        "extension": ext,
        "language": language,
        "language_name": lang_name,
        "language_name_en": lang_name_en,
        "is_forced": is_forced,
        "is_sdh": is_sdh,
        "is_default": is_default,
        "mime_type": SUBTITLE_EXTENSIONS.get(ext, "text/plain"),
    }


# ═══════════════════════════════════════════════════════════
# 🔄 تحويل SRT → VTT
# ═══════════════════════════════════════════════════════════

def srt_to_vtt(srt_content: str) -> str:
    """تحويل محتوى SRT إلى VTT."""
    if not srt_content:
        return "WEBVTT\n\n"

    srt_content = srt_content.lstrip("\ufeff")

    content = re.sub(
        r"(\d{2}:\d{2}:\d{2}),(\d{3})",
        r"\1.\2",
        srt_content,
    )

    return "WEBVTT\n\n" + content.strip() + "\n"


def read_subtitle_as_vtt(file_path: str) -> Optional[str]:
    """
    قراءة ملف الترجمة وتحويله إلى VTT.
    """
    if not file_path or not os.path.exists(file_path):
        return None

    ext = Path(file_path).suffix.lower()

    try:
        content = None
        for encoding in ("utf-8-sig", "utf-8", "cp1256", "iso-8859-6", "latin-1"):
            try:
                with open(file_path, "r", encoding=encoding) as f:
                    content = f.read()
                break
            except UnicodeDecodeError:
                continue

        if content is None:
            logger.warning(f"⚠️ فشل فك ترميز الترجمة: {file_path}")
            return None

        if ext == ".vtt":
            if content.lstrip().startswith("WEBVTT"):
                return content
            return "WEBVTT\n\n" + content

        if ext == ".srt":
            return srt_to_vtt(content)

        if ext in (".ass", ".ssa"):
            try:
                import pysubs2
                subs = pysubs2.load(file_path)
                vtt_content = subs.to_string("vtt")
                if vtt_content and vtt_content.lstrip().startswith("WEBVTT"):
                    return vtt_content
                return "WEBVTT\n\n" + vtt_content
            except ImportError:
                logger.debug("⚠️ pysubs2 غير مُثبّت — ASS/SSA غير مدعوم")
                return None
            except Exception as exc:
                logger.warning(f"⚠️ فشل تحويل ASS/SSA: {exc}")
                return None

        logger.debug(f"⚠️ صيغة غير مدعومة للتحويل: {ext}")
        return None

    except Exception as exc:
        logger.error(f"❌ فشل قراءة الترجمة {file_path}: {exc}")
        return None


# ═══════════════════════════════════════════════════════════
# 🧪 اختبار
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if len(sys.argv) < 2:
        print("الاستخدام: python3 core/subtitles.py <video_path>")
        sys.exit(1)

    video = sys.argv[1]
    print(f"🎬 {video}\n")

    subs = detect_subtitles(video)
    if not subs:
        print("❌ لا توجد ترجمات")
        sys.exit(0)

    for i, s in enumerate(subs, 1):
        print(f"[{i}] {s['filename']}")
        print(f"    Language: {s['language']} ({s['language_name']})")
        print(f"    Forced:   {s['is_forced']}")
        print(f"    Default:  {s['is_default']}")
        print(f"    SDH:      {s['is_sdh']}")
        print()