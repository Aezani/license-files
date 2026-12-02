"""
🎬 MizPlex — Remux Engine
==========================
إعادة تغليف الفيديو بدون إعادة ترميز (Direct Stream).

الفلسفة:
- عندما يكون الفيديو + الصوت مدعومين على الجهاز
- لكن الحاوية (container) غير مدعومة
- نُعيد التغليف من MKV → MP4 مثلاً بـ -c copy
- بدون استخدام CPU تقريبًا

الاستراتيجيات:
1. **ترميز فوري (on-the-fly)**: ffmpeg يكتب إلى stdout، Flask يبث مباشرة
   - ✅ لا انتظار
   - ✅ Seeking يعمل (بـ -ss)
   - ❌ CPU خفيف (فك/إعادة تغليف)
   
2. **ملف مؤقت (fallback)**: إذا فشل الأول، نُنتج ملفًا مؤقتًا
   - ✅ أسرع seeking بعد البناء
   - ❌ انتظار أولي

الاستراتيجية الافتراضية: **1 (on-the-fly)**

الإصدار: 1.0
"""

import os
import re
import time
import shutil
import logging
import threading
import subprocess
from pathlib import Path
from typing import Optional, Iterator, Tuple

from config import Colors

logger = logging.getLogger("mizplex.remux")


# ═══════════════════════════════════════════════════════════════
# ⚙️ الإعدادات
# ═══════════════════════════════════════════════════════════════

class RemuxConfig:
    # ─── ffmpeg ───
    FFMPEG_BIN = "ffmpeg"
    FFPROBE_BIN = "ffprobe"

    # ─── timeout ───
    STARTUP_TIMEOUT = 15           # انتظار بدء ffmpeg
    SEEK_TIMEOUT = 5               # انتظار بعد -ss

    # ─── chunk size ───
    PIPE_CHUNK_SIZE = 256 * 1024   # 256 KB (مناسب للبث)

    # ─── الحد الأقصى للتشغيلات المتزامنة ───
    MAX_CONCURRENT = 8

    # ─── حاويات تدعم remux إلى MP4 ───
    SOURCE_CONTAINERS = {
        ".mkv", ".avi", ".mov", ".flv",
        ".wmv", ".ts", ".m2ts", ".mts",
        ".webm", ".mpg", ".mpeg", ".vob",
        ".3gp", ".ogv", ".divx",
    }

    # ─── كوديكات MP4 المدعومة للـ copy ───
    MP4_VIDEO_CODECS = {
        "h264", "hevc", "h265", "mpeg4",
        "av1", "vp9", "mjpeg",
    }

    MP4_AUDIO_CODECS = {
        "aac", "mp3", "ac3", "eac3",
        "alac", "flac",
    }


# ═══════════════════════════════════════════════════════════════
# 🔒 Semaphore للتحكم في التشغيلات المتزامنة
# ═══════════════════════════════════════════════════════════════

_remux_semaphore = threading.Semaphore(RemuxConfig.MAX_CONCURRENT)
_active_remuxes = 0
_active_lock = threading.Lock()


def get_active_remux_count() -> int:
    """عدد عمليات remux النشطة الآن."""
    with _active_lock:
        return _active_remuxes


# ═══════════════════════════════════════════════════════════════
# 🎯 الفحوصات
# ═══════════════════════════════════════════════════════════════

def can_remux(source_path: str, target_format: str = "mp4") -> Tuple[bool, str]:
    """
    فحص: هل يمكن remux هذا الملف إلى target_format؟

    Args:
        source_path: مسار الملف الأصلي
        target_format: "mp4" (افتراضي)

    Returns:
        (bool, str) — (هل ممكن، السبب)
    """
    if not source_path or not os.path.exists(source_path):
        return False, "الملف غير موجود"

    ext = Path(source_path).suffix.lower()

    if ext not in RemuxConfig.SOURCE_CONTAINERS:
        return False, f"حاوية غير مدعومة للـ remux: {ext}"

    # فحص الكوديك
    probe = _probe_streams(source_path)
    if not probe.get("success"):
        return False, probe.get("error", "فشل الفحص")

    video = probe.get("video", {})
    audio = probe.get("audio", {})

    video_codec = (video.get("codec") or "").lower()
    audio_codec = (audio.get("codec") or "").lower()

    # فحص الفيديو
    if video_codec not in RemuxConfig.MP4_VIDEO_CODECS:
        return False, f"فيديو غير مدعوم للـ MP4 remux: {video_codec}"

    # فحص الصوت (إذا موجود)
    if audio_codec and audio_codec not in RemuxConfig.MP4_AUDIO_CODECS:
        # بعض الكوديكات مثل DTS تحتاج تحويل — نرفضها هنا
        return False, f"صوت غير مدعوم للـ MP4 remux: {audio_codec}"

    return True, ""


# ═══════════════════════════════════════════════════════════════
# 🎬 Remux on-the-fly (الأساسي)
# ═══════════════════════════════════════════════════════════════

def remux_stream(
    source_path: str,
    start_seconds: float = 0,
    target_format: str = "mp4",
) -> Optional[Iterator[bytes]]:
    """
    بث remux مباشر من ffmpeg stdout.

    Args:
        source_path: مسار الملف الأصلي
        start_seconds: البدء من هذه الثانية (لـ seeking)
        target_format: "mp4"

    Yields:
        قنوات bytes (256 KB)
    """
    if not _remux_semaphore.acquire(timeout=5):
        logger.warning(
            f"{Colors.YELLOW}⚠️ Remux semaphore full — تجاهل الطلب{Colors.RESET}"
        )
        return None

    global _active_remuxes
    with _active_lock:
        _active_remuxes += 1

    try:
        cmd = _build_remux_command(
            source_path, start_seconds, target_format
        )

        logger.info(
            f"{Colors.CYAN}🎬 Remux on-the-fly: "
            f"{Path(source_path).name} "
            f"(start={start_seconds:.1f}s, fmt={target_format})"
            f"{Colors.RESET}"
        )

        # تشغيل ffmpeg
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=RemuxConfig.PIPE_CHUNK_SIZE,
        )

        # ✅ إقرأ قناة واحدة للتأكد من أن ffmpeg بدأ
        first_chunk = process.stdout.read(RemuxConfig.PIPE_CHUNK_SIZE)

        if not first_chunk:
            # ffmpeg لم يُنتج أي شيء — خطأ
            try:
                stderr = process.stderr.read(500).decode(
                    "utf-8", errors="ignore"
                )
            except Exception:
                stderr = ""

            process.kill()
            logger.error(
                f"{Colors.RED}❌ Remux فشل في البداية: "
                f"{stderr[:200]}{Colors.RESET}"
            )
            return None

        # ✅ أعطِ القناة الأولى
        yield first_chunk

        # ✅ استمر في بث الباقي
        try:
            while True:
                chunk = process.stdout.read(RemuxConfig.PIPE_CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
        finally:
            # إغلاق نظيف
            try:
                process.stdout.close()
                process.stderr.close()
                process.wait(timeout=2)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

        logger.info(
            f"{Colors.GREEN}✅ Remux اكتمل: "
            f"{Path(source_path).name}{Colors.RESET}"
        )

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ Remux خطأ: {exc}{Colors.RESET}")
        return None

    finally:
        _remux_semaphore.release()
        with _active_lock:
            _active_remuxes = max(0, _active_remuxes - 1)


def _build_remux_command(
    source_path: str,
    start_seconds: float,
    target_format: str,
) -> list:
    """بناء أمر ffmpeg للـ remux."""

    cmd = [
        RemuxConfig.FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "error",

        # ✅ الملف المصدر
        "-i", source_path,

        # ✅ بدون إعادة ترميز
        "-c:v", "copy",
        "-c:a", "copy",
        "-c:s", "copy",  # ترجمات إن وُجدت

        # ✅ تنسيق MP4 للبث
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "-f", "mp4",
    ]

    # ✅ seeking (يُوضع بعد -i، قبل الإخراج)
    if start_seconds > 0:
        # -ss قبل -i = سريع (يستخدم الفهرس)
        # -ss بعد -i = دقيق لكن أبطأ
        # نستخدم بعد -i للدقة
        cmd.insert(
            cmd.index("-c:v"),
            "-ss", str(start_seconds)
        )

    # ✅ الإخراج إلى stdout
    cmd.append("pipe:1")

    return cmd


# ═══════════════════════════════════════════════════════════════
# 🎬 Remux إلى ملف مؤقت (fallback)
# ═══════════════════════════════════════════════════════════════

def remux_to_temp_file(
    source_path: str,
    target_format: str = "mp4",
    timeout: int = 300,
) -> Optional[str]:
    """
    remux إلى ملف مؤقت (fallback إذا فشل on-the-fly).

    Returns:
        مسار الملف المؤقت أو None
    """
    if not _remux_semaphore.acquire(timeout=5):
        return None

    global _active_remuxes
    with _active_lock:
        _active_remuxes += 1

    try:
        # مجلد مؤقت
        temp_dir = Path("/tmp/mizplex_remux")
        temp_dir.mkdir(parents=True, exist_ok=True)

        # اسم فريد
        basename = Path(source_path).stem
        safe_name = re.sub(r'[^\w\-]', '_', basename)[:50]
        timestamp = int(time.time())
        temp_file = temp_dir / f"{safe_name}_{timestamp}.{target_format}"

        cmd = [
            RemuxConfig.FFMPEG_BIN,
            "-hide_banner",
            "-loglevel", "error",
            "-y",  # overwrite
            "-i", source_path,
            "-c:v", "copy",
            "-c:a", "copy",
            "-c:s", "copy",
            "-movflags", "+faststart",
            "-f", target_format,
            str(temp_file),
        ]

        logger.info(
            f"{Colors.CYAN}🎬 Remux to temp: "
            f"{Path(source_path).name} → {temp_file.name}"
            f"{Colors.RESET}"
        )

        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
        )

        if result.returncode != 0 or not temp_file.exists():
            logger.error(
                f"{Colors.RED}❌ Remux to temp فشل: "
                f"{result.stderr[:200]}{Colors.RESET}"
            )
            return None

        size_mb = temp_file.stat().st_size / (1024 * 1024)
        logger.info(
            f"{Colors.GREEN}✅ Remux to temp اكتمل: "
            f"{temp_file.name} ({size_mb:.1f} MB)"
            f"{Colors.RESET}"
        )

        return str(temp_file)

    except subprocess.TimeoutExpired:
        logger.error(f"{Colors.RED}❌ Remux to temp timeout{Colors.RESET}")
        return None

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ Remux to temp خطأ: {exc}{Colors.RESET}")
        return None

    finally:
        _remux_semaphore.release()
        with _active_lock:
            _active_remuxes = max(0, _active_remuxes - 1)


def cleanup_temp_file(temp_path: str) -> bool:
    """حذف ملف مؤقت."""
    try:
        p = Path(temp_path)
        if p.exists() and p.is_file():
            p.unlink()
            return True
    except Exception:
        pass
    return False


def cleanup_old_temp_files(max_age_seconds: int = 3600) -> int:
    """حذف ملفات remux القديمة."""
    try:
        temp_dir = Path("/tmp/mizplex_remux")
        if not temp_dir.exists():
            return 0

        now = time.time()
        deleted = 0

        for f in temp_dir.iterdir():
            if not f.is_file():
                continue
            try:
                if now - f.stat().st_mtime > max_age_seconds:
                    f.unlink()
                    deleted += 1
            except Exception:
                continue

        return deleted

    except Exception:
        return 0


# ═══════════════════════════════════════════════════════════════
# 🔍 ffprobe
# ═══════════════════════════════════════════════════════════════

def _probe_streams(file_path: str) -> dict:
    """فحص streams الملف."""
    result = {
        "success": False,
        "error": "",
        "video": {},
        "audio": {},
        "duration": 0,
    }

    try:
        import json

        cmd = [
            RemuxConfig.FFPROBE_BIN,
            "-v", "error",
            "-show_streams",
            "-show_format",
            "-of", "json",
            file_path,
        ]

        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=15
        )

        if proc.returncode != 0:
            result["error"] = f"ffprobe فشل: {proc.stderr[:200]}"
            return result

        data = json.loads(proc.stdout)
        streams = data.get("streams", [])

        for s in streams:
            if s.get("codec_type") == "video" and not result["video"]:
                result["video"] = {
                    "codec": (s.get("codec_name") or "").lower(),
                    "width": s.get("width", 0),
                    "height": s.get("height", 0),
                }
            elif s.get("codec_type") == "audio" and not result["audio"]:
                result["audio"] = {
                    "codec": (s.get("codec_name") or "").lower(),
                    "channels": s.get("channels", 2),
                }

        fmt = data.get("format", {})
        try:
            result["duration"] = int(float(fmt.get("duration", 0)))
        except (ValueError, TypeError):
            result["duration"] = 0

        result["success"] = True

    except Exception as exc:
        result["error"] = f"ffprobe خطأ: {exc}"

    return result


# ═══════════════════════════════════════════════════════════════
# 📊 إحصائيات
# ═══════════════════════════════════════════════════════════════

def get_remux_stats() -> dict:
    """إحصائيات Remux."""
    temp_dir = Path("/tmp/mizplex_remux")
    temp_files = 0
    temp_size = 0

    if temp_dir.exists():
        for f in temp_dir.iterdir():
            if f.is_file():
                try:
                    temp_files += 1
                    temp_size += f.stat().st_size
                except Exception:
                    continue

    return {
        "active": get_active_remux_count(),
        "max_concurrent": RemuxConfig.MAX_CONCURRENT,
        "available": max(0, RemuxConfig.MAX_CONCURRENT - get_active_remux_count()),
        "temp_files": temp_files,
        "temp_size_mb": round(temp_size / (1024 * 1024), 2),
        "temp_dir": str(temp_dir),
    }


# ═══════════════════════════════════════════════════════════════
# 🧪 اختبار
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار Remux Engine{Colors.RESET}\n")

    if len(sys.argv) < 2:
        print("الاستخدام: python3 core/remux.py <file_path>")
        sys.exit(1)

    path = sys.argv[1]

    print(f"📁 الملف: {path}")
    print(f"📊 الحجم: {os.path.getsize(path) / (1024*1024):.1f} MB")
    print()

    can, reason = can_remux(path)
    print(f"🎯 يمكن remux؟ {can}")
    if reason:
        print(f"   السبب: {reason}")
    print()

    if can:
        print("🧪 اختبار remux on-the-fly (أول 5 ثوان)...")
        total = 0
        count = 0
        for chunk in remux_stream(path):
            total += len(chunk)
            count += 1
            if total > 5 * 1024 * 1024:  # 5 MB
                break

        print(f"   ✅ تم بث {total / (1024*1024):.2f} MB في {count} قناة")

    print()
    print(f"{Colors.GREEN}✅ جاهز{Colors.RESET}")
