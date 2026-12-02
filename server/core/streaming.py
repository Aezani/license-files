"""
📡 MizPlex — محرك البث الذكي
===============================
مسؤول عن:
- دعم HTTP Range Requests (206 Partial Content)
- قراءة الملفات كـ bytes في قنوات (chunks)
- استنتاج MIME type حسب امتداد الملف
- التعامل مع طلبات التقديم/التأخير (Seeking) في ExoPlayer
- حماية من المسارات الخطيرة

✅ الإصدار 1.1:
- 🆕 _safe_content_disposition() لدعم الأسماء العربية (RFC 5987)
"""

import os
import re
import logging
from pathlib import Path
from typing import Optional, Iterator
from urllib.parse import quote

from config import (
    STREAM_CHUNK_SIZE,
    STREAM_MIME_TYPES,
    Colors,
)

logger = logging.getLogger("mizplex.streaming")


# ============================================================
# 🌍 Safe Content-Disposition (RFC 5987)
# ============================================================

def _safe_content_disposition(filename: str, inline: bool = True) -> str:
    """
    بناء Content-Disposition آمن يدعم الأسماء العربية.

    يستخدم RFC 5987:
        filename*=UTF-8''<percent-encoded>

    Args:
        filename: اسم الملف (قد يحتوي على عربي)
        inline: True للعرض، False للتحميل

    Returns:
        نص Header صالح للترميز latin-1
    """
    if not filename:
        filename = "file"

    # نوع الـ disposition
    disp_type = "inline" if inline else "attachment"

    # احتفظ بالاسم فقط (بدون مسارات)
    safe_name = filename.replace(chr(92), "/").split("/")[-1]

    # ✅ ASCII fallback: استبدل غير ASCII بـ _
    ascii_chars = []
    for c in safe_name:
        code = ord(c)
        if code < 128 and c not in ['"', chr(13), chr(10)]:
            ascii_chars.append(c)
        else:
            ascii_chars.append("_")

    ascii_name = "".join(ascii_chars)

    # ✅ UTF-8 percent-encoded (RFC 5987)
    utf8_name = quote(safe_name, safe="")

    # ─── البناء ───
    return (
        disp_type + "; "
        + 'filename="' + ascii_name + '"; '
        + "filename*=UTF-8''" + utf8_name
    )


# ============================================================
# 🧰 أدوات مساعدة
# ============================================================

def _get_mime_type(file_path: str) -> str:
    """استنتاج MIME type من امتداد الملف"""
    ext = Path(file_path).suffix.lower()
    return STREAM_MIME_TYPES.get(ext, "application/octet-stream")


def _is_safe_file(file_path: str) -> bool:
    """التحقق من أن الملف موجود وآمن للقراءة"""
    if not file_path:
        return False
    try:
        path = Path(file_path).resolve()
        return path.exists() and path.is_file()
    except (OSError, ValueError):
        return False


def _parse_range_header(range_header: str, file_size: int) -> Optional[tuple]:
    """
    تحليل ترويسة Range وإرجاع (start, end).

    أمثلة:
        "bytes=0-1023"       → (0, 1023)
        "bytes=500-"         → (500, file_size - 1)
        "bytes=-500"         → (file_size - 500, file_size - 1)
        "bytes=0-"           → (0, file_size - 1)
    """
    if not range_header or not range_header.startswith("bytes="):
        return None

    range_value = range_header[6:].strip()

    # نمط bytes=-N → آخر N بايت
    suffix_match = re.match(r"^-(\d+)$", range_value)
    if suffix_match:
        length = int(suffix_match.group(1))
        if length <= 0:
            return None
        if length >= file_size:
            return (0, file_size - 1)
        start = file_size - length
        end = file_size - 1
        return (start, end)

    # نمط bytes=START-END أو bytes=START-
    match = re.match(r"^(\d+)-(\d*)$", range_value)
    if not match:
        return None

    start_str, end_str = match.groups()
    start = int(start_str)
    end = int(end_str) if end_str else file_size - 1

    if start < 0 or start >= file_size:
        return None
    if end >= file_size:
        end = file_size - 1
    if start > end:
        return None

    return (start, end)


# ============================================================
# 📖 قراءة الملف في قنوات
# ============================================================

def read_file_chunks(
    file_path: str,
    start: int = 0,
    end: Optional[int] = None,
    chunk_size: int = None,
) -> Iterator[bytes]:
    """قراءة ملف في قنوات (chunks) من موضع لموضع."""
    if chunk_size is None:
        chunk_size = STREAM_CHUNK_SIZE

    try:
        file_size = os.path.getsize(file_path)
        if end is None:
            end = file_size - 1

        remaining = end - start + 1

        with open(file_path, "rb") as f:
            f.seek(start)

            while remaining > 0:
                to_read = min(chunk_size, remaining)
                data = f.read(to_read)

                if not data:
                    break

                remaining -= len(data)
                yield data

    except OSError as exc:
        logger.error(f"{Colors.RED}❌ خطأ في قراءة الملف: {exc}{Colors.RESET}")
        return


# ============================================================
# 📊 معلومات البث
# ============================================================

def get_stream_info(file_path: str) -> Optional[dict]:
    """إرجاع معلومات الملف للبث."""
    if not _is_safe_file(file_path):
        return None

    try:
        file_size = os.path.getsize(file_path)
    except OSError as exc:
        logger.error(f"{Colors.RED}❌ تعذّر قراءة الملف: {exc}{Colors.RESET}")
        return None

    return {
        "file_path": str(Path(file_path).resolve()),
        "file_size": file_size,
        "mime_type": _get_mime_type(file_path),
        "accepts_ranges": True,
        "extension": Path(file_path).suffix.lower(),
    }


# ============================================================
# 📤 الدالة الرئيسية للبث
# ============================================================

def stream_file(file_path: str, range_header: str = None) -> dict:
    """
    تجهيز بيانات البث للملف.

    Args:
        file_path: مسار الملف على القرص
        range_header: قيمة ترويسة Range من الطلب

    Returns:
        {
            'status': 200 | 206 | 404 | 416,
            'headers': dict,
            'iterator': generator أو None,
        }
    """
    # 1. التحقق من وجود الملف
    if not _is_safe_file(file_path):
        logger.warning(f"{Colors.YELLOW}⚠️ ملف غير موجود: {file_path}{Colors.RESET}")
        return {
            "status": 404,
            "headers": {"Content-Type": "text/plain; charset=utf-8"},
            "iterator": None,
        }

    # 2. معلومات الملف
    info = get_stream_info(file_path)
    if not info:
        return {
            "status": 404,
            "headers": {"Content-Type": "text/plain; charset=utf-8"},
            "iterator": None,
        }

    file_size = info["file_size"]
    mime_type = info["mime_type"]
    filename = Path(file_path).name

    # 3. معالجة Range
    if range_header:
        parsed = _parse_range_header(range_header, file_size)

        if parsed is None:
            logger.warning(
                f"{Colors.YELLOW}⚠️ Range غير صالح: {range_header}{Colors.RESET}"
            )
            return {
                "status": 416,
                "headers": {
                    "Content-Range": f"bytes */{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Type": mime_type,
                },
                "iterator": None,
            }

        start, end = parsed
        length = end - start + 1

        logger.debug(
            f"{Colors.CYAN}📡 بث جزئي: {filename} [{start}-{end}/{file_size}]{Colors.RESET}"
        )

        return {
            "status": 206,
            "headers": {
                "Content-Type": mime_type,
                "Content-Length": str(length),
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Content-Disposition": _safe_content_disposition(filename, inline=True),
            },
            "iterator": read_file_chunks(file_path, start, end),
        }

    # 4. بث كامل
    logger.debug(f"{Colors.CYAN}📡 بث كامل: {filename} ({file_size} بايت){Colors.RESET}")

    return {
        "status": 200,
        "headers": {
            "Content-Type": mime_type,
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Content-Disposition": _safe_content_disposition(filename, inline=True),
        },
        "iterator": read_file_chunks(file_path, 0, file_size - 1),
    }


# ============================================================
# 🎬 بث مقطع فيديو بموضع محدد (Seeking)
# ============================================================

def stream_from_position(
    file_path: str,
    start_seconds: int,
) -> dict:
    """بث من موضع زمني معيّن."""
    info = get_stream_info(file_path)
    if not info:
        return {
            "status": 404,
            "headers": {"Content-Type": "text/plain; charset=utf-8"},
            "iterator": None,
        }

    estimated_bytes_per_second = 625 * 1024
    start_byte = max(0, start_seconds * estimated_bytes_per_second)

    if start_byte >= info["file_size"]:
        start_byte = 0

    range_header = f"bytes={start_byte}-"
    return stream_file(file_path, range_header)


# ============================================================
# 🧪 اختبار مباشر
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار محرك البث{Colors.RESET}\n")

    # اختبار Content-Disposition
    print(f"{Colors.CYAN}اختبار Content-Disposition:{Colors.RESET}")
    test_names = [
        "ام التنين.mp4",
        "movie.mkv",
        "فيديو عربي.mp4",
        'file"with"quotes.mkv',
    ]
    for name in test_names:
        result = _safe_content_disposition(name, inline=True)
        try:
            result.encode("latin-1")
            status = "✅"
        except UnicodeEncodeError:
            status = "❌"
        print(f"   {status} {name}")
        print(f"      {result[:80]}...")

    print(f"\n{Colors.GREEN}✅ جاهز{Colors.RESET}")
