"""
🎬 MizPlex — Direct Play Analyzer v2
======================================
يحدد وضع التشغيل الأمثل لكل ملف — مع احترام قدرات الجهاز.

الأوضاع:
- direct_play:    بث مباشر (الأفضل — بدون أي معالجة)
- direct_stream:  إعادة تغليف (remux — بدون إعادة ترميز)
- transcode:      HLS (يحتاج إعادة ترميز)

الإصدار: 2.0
"""

import os
import subprocess
import logging
import threading
from pathlib import Path
from typing import Optional, Tuple

from config import Colors
from core.client_capabilities import ClientCapabilities

logger = logging.getLogger("mizplex.direct_play")


# ═══════════════════════════════════════════════════════════════
# 🎯 PlayMode
# ═══════════════════════════════════════════════════════════════

class PlayMode:
    DIRECT_PLAY = "direct_play"
    DIRECT_STREAM = "direct_stream"
    TRANSCODE = "transcode"
    ERROR = "error"


# ═══════════════════════════════════════════════════════════════
# 🎬 PlaybackDecision
# ═══════════════════════════════════════════════════════════════

class PlaybackDecision:
    def __init__(
        self,
        mode: str,
        reason: str,
        container: str = "",
        video_codec: str = "",
        audio_codec: str = "",
        duration: int = 0,
        file_size: int = 0,
        warnings: Optional[list] = None,
        container_supported: bool = False,
        video_supported: bool = False,
        audio_supported: bool = False,
    ):
        self.mode = mode
        self.reason = reason
        self.container = container
        self.video_codec = video_codec
        self.audio_codec = audio_codec
        self.duration = duration
        self.file_size = file_size
        self.warnings = warnings or []
        self.container_supported = container_supported
        self.video_supported = video_supported
        self.audio_supported = audio_supported

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "reason": self.reason,
            "container": self.container,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "duration": self.duration,
            "file_size": self.file_size,
            "warnings": self.warnings,
            "container_supported": self.container_supported,
            "video_supported": self.video_supported,
            "audio_supported": self.audio_supported,
        }

    def __repr__(self) -> str:
        return (
            f"PlaybackDecision(mode={self.mode}, "
            f"reason='{self.reason[:60]}', "
            f"container={self.container}, "
            f"video={self.video_codec}, "
            f"audio={self.audio_codec})"
        )


# ═══════════════════════════════════════════════════════════════
# 🎬 analyze_media
# ═══════════════════════════════════════════════════════════════

def analyze_media(
    file_path: str,
    client_caps: Optional[ClientCapabilities] = None,
) -> dict:
    """فحص الملف وتحديد وضع التشغيل الأمثل."""

    if client_caps is None:
        client_caps = ClientCapabilities.default_android()

    path = Path(file_path)

    result = {
        "success": False,
        "mode": PlayMode.ERROR,
        "reason": "",
        "container": "",
        "video_codec": "",
        "audio_codec": "",
        "duration": 0,
        "file_size": 0,
        "safe": False,
        "warnings": [],
    }

    if not path.exists():
        result["reason"] = "الملف غير موجود"
        return result

    if not path.is_file():
        result["reason"] = "المسار ليس ملفاً"
        return result

    try:
        result["file_size"] = path.stat().st_size
    except OSError:
        result["file_size"] = 0

    ext = path.suffix.lower()
    result["container"] = ext

    if not ext:
        result["reason"] = "امتداد مفقود"
        return result

    probe = _probe_video_full(str(path))

    if not probe.get("success"):
        result["reason"] = probe.get("error", "فشل ffprobe")
        return result

    video = probe.get("video", {})
    audio = probe.get("audio", {})

    result["video_codec"] = video.get("codec", "")
    result["audio_codec"] = audio.get("codec", "")
    result["duration"] = probe.get("duration", 0)

    if not result["video_codec"]:
        result["reason"] = "لا يوجد فيديو"
        return result

    decision = decide_playback(
        file_path=file_path,
        client_caps=client_caps,
        video=video,
        audio=audio,
        container=ext,
        duration=result["duration"],
        file_size=result["file_size"],
    )

    result["success"] = True
    result["mode"] = decision.mode
    result["reason"] = decision.reason
    result["safe"] = (decision.mode == PlayMode.DIRECT_PLAY)
    result["warnings"] = decision.warnings

    logger.debug(
        f"{Colors.CYAN}🎯 {path.name}: "
        f"{decision.mode} — {decision.reason}"
        f"{Colors.RESET}"
    )

    return result


# ═══════════════════════════════════════════════════════════════
# 🎯 decide_playback
# ═══════════════════════════════════════════════════════════════

def decide_playback(
    file_path: str,
    client_caps: ClientCapabilities,
    video: dict,
    audio: dict,
    container: str,
    duration: int = 0,
    file_size: int = 0,
) -> PlaybackDecision:
    """القرار النهائي."""

    container_ok = client_caps.supports_container(container)
    container_reason = "" if container_ok else f"حاوية غير مدعومة: {container}"

    video_ok, video_reason = _check_video(video, client_caps)
    audio_ok, audio_reason = _check_audio(audio, client_caps)

    warnings = []

    if video.get("hdr") and not client_caps.supports_hdr():
        warnings.append("HDR غير مدعوم على الجهاز — سيُحوَّل")

    # 1. Direct Play
    if container_ok and video_ok and audio_ok:
        return PlaybackDecision(
            mode=PlayMode.DIRECT_PLAY,
            reason=f"كل شيء مدعوم: {container}/{video.get('codec')}/{audio.get('codec')}",
            container=container,
            video_codec=video.get("codec", ""),
            audio_codec=audio.get("codec", ""),
            duration=duration,
            file_size=file_size,
            warnings=warnings,
            container_supported=True,
            video_supported=True,
            audio_supported=True,
        )

    # 2. Direct Stream
    if video_ok and audio_ok and not container_ok:
        return PlaybackDecision(
            mode=PlayMode.DIRECT_STREAM,
            reason=f"remux: {container_reason}",
            container=container,
            video_codec=video.get("codec", ""),
            audio_codec=audio.get("codec", ""),
            duration=duration,
            file_size=file_size,
            warnings=warnings,
            container_supported=False,
            video_supported=True,
            audio_supported=True,
        )

    # 3. Transcode
    reasons = []
    if not container_ok:
        reasons.append(container_reason)
    if not video_ok:
        reasons.append(video_reason)
    if not audio_ok:
        reasons.append(audio_reason)

    return PlaybackDecision(
        mode=PlayMode.TRANSCODE,
        reason=" | ".join(reasons),
        container=container,
        video_codec=video.get("codec", ""),
        audio_codec=audio.get("codec", ""),
        duration=duration,
        file_size=file_size,
        warnings=warnings,
        container_supported=container_ok,
        video_supported=video_ok,
        audio_supported=audio_ok,
    )


# ═══════════════════════════════════════════════════════════════
# 🔍 فحوصات
# ═══════════════════════════════════════════════════════════════

def _check_video(video: dict, caps: ClientCapabilities) -> Tuple[bool, str]:
    if not video:
        return False, "لا يوجد فيديو"

    codec = (video.get("codec") or "").lower()

    if not caps.supports_video_codec(codec):
        return False, f"فيديو غير مدعوم: {codec}"

    width = video.get("width", 0)
    height = video.get("height", 0)
    max_dim = max(width, height)

    if max_dim > max(caps.max_width, caps.max_height):
        return False, f"أبعاد كبيرة: {width}×{height}"

    bit_depth = video.get("bit_depth", 8)
    if not caps.supports_bit_depth(bit_depth):
        return False, f"عمق لون غير مدعوم: {bit_depth}-bit"

    if video.get("hdr") and not caps.supports_hdr():
        return False, "HDR غير مدعوم على الجهاز"

    if codec in ("h264", "avc1", "avc"):
        profile = (video.get("profile") or "").lower()
        level = video.get("level", 0)

        if not caps.supports_h264_profile_level(profile, level):
            return False, f"H.264 {profile} L{level} غير مدعوم"

    bitrate = video.get("bit_rate", 0)
    if bitrate > 0 and not caps.supports_bitrate(bitrate // 1000):
        return False, f"bitrate عالي: {bitrate // 1000} kbps"

    return True, ""


def _check_audio(audio: dict, caps: ClientCapabilities) -> Tuple[bool, str]:
    if not audio:
        return True, ""

    codec = (audio.get("codec") or "").lower()

    if not codec:
        return True, ""

    if not caps.supports_audio_codec(codec):
        return False, f"صوت غير مدعوم: {codec}"

    channels = audio.get("channels", 2)
    if not caps.supports_audio_channels(channels):
        return False, f"قنوات صوت كثيرة: {channels}"

    return True, ""


# ═══════════════════════════════════════════════════════════════
# 🔧 ffprobe
# ═══════════════════════════════════════════════════════════════

_probe_lock = threading.Lock()


def _probe_video_full(file_path: str) -> dict:
    """فحص شامل للفيديو + الصوت."""
    result = {
        "success": False,
        "error": "",
        "duration": 0,
        "video": {},
        "audio": {},
    }

    try:
        import json

        cmd = [
            "ffprobe",
            "-v", "error",
            "-show_streams",
            "-show_format",
            "-of", "json",
            file_path,
        ]

        with _probe_lock:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=20,
            )

        if proc.returncode != 0:
            result["error"] = f"ffprobe فشل: {proc.stderr[:200]}"
            return result

        data = json.loads(proc.stdout)
        streams = data.get("streams", [])

        for stream in streams:
            if stream.get("codec_type") == "video":
                result["video"] = _parse_video_stream(stream)
                break

        for stream in streams:
            if stream.get("codec_type") == "audio":
                result["audio"] = _parse_audio_stream(stream)
                break

        fmt = data.get("format", {})
        try:
            result["duration"] = int(float(fmt.get("duration", 0)))
        except (ValueError, TypeError):
            result["duration"] = 0

        if not result["video"]:
            result["error"] = "لا يوجد stream فيديو"
            return result

        result["success"] = True
        return result

    except subprocess.TimeoutExpired:
        result["error"] = "ffprobe timeout"
        return result

    except Exception as exc:
        result["error"] = f"ffprobe خطأ: {str(exc)[:200]}"
        return result


def _parse_video_stream(stream: dict) -> dict:
    color_transfer = (stream.get("color_transfer") or "").lower()

    hdr = color_transfer in ("smpte2084", "arib-std-b67")

    pix_fmt = (stream.get("pix_fmt") or "").lower()
    bit_depth = 8

    if "10le" in pix_fmt or "10be" in pix_fmt:
        bit_depth = 10
    elif "12le" in pix_fmt or "12be" in pix_fmt:
        bit_depth = 12

    try:
        bit_rate = int(stream.get("bit_rate") or 0)
    except (ValueError, TypeError):
        bit_rate = 0

    return {
        "codec": (stream.get("codec_name") or "").lower(),
        "profile": (stream.get("profile") or "").lower(),
        "level": stream.get("level", 0),
        "width": stream.get("width", 0),
        "height": stream.get("height", 0),
        "pix_fmt": pix_fmt,
        "bit_depth": bit_depth,
        "hdr": hdr,
        "color_transfer": color_transfer,
        "bit_rate": bit_rate,
    }


def _parse_audio_stream(stream: dict) -> dict:
    try:
        bit_rate = int(stream.get("bit_rate") or 0)
    except (ValueError, TypeError):
        bit_rate = 0

    return {
        "codec": (stream.get("codec_name") or "").lower(),
        "profile": (stream.get("profile") or "").lower(),
        "channels": stream.get("channels", 2),
        "sample_rate": stream.get("sample_rate", "48000"),
        "bit_rate": bit_rate,
    }


# ═══════════════════════════════════════════════════════════════
# 📊 Bulk Analysis
# ═══════════════════════════════════════════════════════════════

def analyze_bulk(
    file_paths: list,
    client_caps: Optional[ClientCapabilities] = None,
    max_workers: int = 4,
) -> dict:
    """فحص عدة ملفات بالتوازي."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    if client_caps is None:
        client_caps = ClientCapabilities.default_android()

    results = {
        "total": len(file_paths),
        "direct_play": 0,
        "direct_stream": 0,
        "transcode": 0,
        "errors": 0,
        "details": [],
    }

    def _analyze_one(path):
        return analyze_media(path, client_caps)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_analyze_one, p): p for p in file_paths}

        for future in as_completed(futures):
            path = futures[future]
            try:
                analysis = future.result(timeout=60)

                if analysis["mode"] == PlayMode.DIRECT_PLAY:
                    results["direct_play"] += 1
                elif analysis["mode"] == PlayMode.DIRECT_STREAM:
                    results["direct_stream"] += 1
                elif analysis["mode"] == PlayMode.TRANSCODE:
                    results["transcode"] += 1
                else:
                    results["errors"] += 1

                results["details"].append({
                    "path": path,
                    "mode": analysis["mode"],
                    "reason": analysis["reason"],
                })

            except Exception as exc:
                results["errors"] += 1
                results["details"].append({
                    "path": path,
                    "mode": "error",
                    "reason": str(exc),
                })

    return results


# ═══════════════════════════════════════════════════════════════
# 🧪 اختبار
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys
    import logging as _logging

    _logging.basicConfig(level=_logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 Direct Play Analyzer v2{Colors.RESET}\n")

    if len(sys.argv) < 2:
        print("الاستخدام: python3 core/direct_play.py <file_path>")
        sys.exit(1)

    file_path = sys.argv[1]

    caps = ClientCapabilities.default_android()
    print(f"📱 الجهاز: {caps.get_display_summary()}\n")

    result = analyze_media(file_path, caps)

    print(f"📁 الملف: {file_path}")
    print(f"📊 الحجم: {result['file_size'] / (1024*1024):.1f} MB")
    print(f"⏱️ المدة: {result['duration']} ثانية")
    print(f"📦 الحاوية: {result['container']}")
    print(f"🎬 الفيديو: {result['video_codec']}")
    print(f"🔊 الصوت: {result['audio_codec']}")
    print()
    print(f"🎯 الوضع: {result['mode']}")
    print(f"📝 السبب: {result['reason']}")
    if result["warnings"]:
        print(f"⚠️ تحذيرات:")
        for w in result["warnings"]:
            print(f"   • {w}")
