"""
🎯 MizPlex — Client Capabilities
==================================
قدرات جهاز الأندرويد — تُخزَّن لكل جهاز في DB.

كل جهاز يُرسل:
- الحاويات المدعومة (.mp4, .mkv, ...)
- ترميزات الفيديو (h264, hevc, ...)
- ترميزات الصوت (aac, ac3, ...)
- الحد الأقصى للأبعاد
- الحد الأقصى للـ bitrate
- دعم HDR
- الحد الأقصى للـ H.264 Profile/Level
- عدد قنوات الصوت
- عمق اللون (8 / 10 bit)
- tier الجهاز (low / mid / high)

الإصدار: 1.0
"""

import json
import logging
from enum import Enum
from typing import Optional, List, Set

logger = logging.getLogger("mizplex.client_caps")


# ═══════════════════════════════════════════════════════════════
# 🏷️ Tier الجهاز
# ═══════════════════════════════════════════════════════════════

class AndroidTier(str, Enum):
    """تصنيف جهاز الأندرويد حسب القدرات."""
    LOW = "low"      # أجهزة قديمة/ضعيفة
    MID = "mid"      # الأغلبية
    HIGH = "high"    # أجهزة قوية


# ═══════════════════════════════════════════════════════════════
# 📦 ClientCapabilities
# ═══════════════════════════════════════════════════════════════

class ClientCapabilities:
    """قدرات جهاز واحد — تُخزَّن في DB"""

    SCHEMA_VERSION = 1

    def __init__(
        self,
        containers: list,
        video_codecs: list,
        audio_codecs: list,
        max_width: int = 1920,
        max_height: int = 1080,
        max_bitrate_kbps: int = 20000,
        hdr_support: bool = False,
        max_h264_profile: str = "high",
        max_h264_level: str = "4.1",
        max_audio_channels: int = 2,
        bit_depth: int = 8,
        device_tier: str = "mid",
        device_model: str = "",
        android_version: int = 0,
        exoplayer_version: str = "",
    ):
        # تنظيف المدخلات
        self.containers = self._clean_set(containers, lowercase=True)
        self.video_codecs = self._clean_set(video_codecs, lowercase=True)
        self.audio_codecs = self._clean_set(audio_codecs, lowercase=True)

        # حدود معقولة
        self.max_width = max(320, min(int(max_width), 7680))
        self.max_height = max(240, min(int(max_height), 4320))
        self.max_bitrate_kbps = max(100, min(int(max_bitrate_kbps), 500_000))
        self.max_audio_channels = max(1, min(int(max_audio_channels), 8))
        self.bit_depth = 8 if int(bit_depth) <= 8 else 10

        # HDR
        self.hdr_support = bool(hdr_support)

        # Profile/Level
        self.max_h264_profile = (max_h264_profile or "high").lower().strip()
        self.max_h264_level = (max_h264_level or "4.1").strip()

        # Tier
        try:
            self.device_tier = AndroidTier(device_tier).value
        except (ValueError, TypeError):
            self.device_tier = AndroidTier.MID.value

        # Metadata
        self.device_model = (device_model or "")[:100]
        self.android_version = max(0, min(int(android_version or 0), 99))
        self.exoplayer_version = (exoplayer_version or "")[:20]

    @staticmethod
    def _clean_set(items, lowercase: bool = False) -> set:
        """تنظيف قائمة إلى set"""
        if not items:
            return set()

        result = set()
        for item in items:
            if not item:
                continue
            s = str(item).strip()
            if lowercase:
                s = s.lower()
            if s:
                result.add(s)

        return result

    # ═══════════════════════════════════════════════════════════
    # 🏭 Factories
    # ═══════════════════════════════════════════════════════════

    @classmethod
    def default_android(cls) -> "ClientCapabilities":
        """قدرات افتراضية لأي جهاز Android (محافِظة)."""
        return cls(
            containers=[".mp4", ".m4v", ".mkv", ".webm", ".ts"],
            video_codecs=["h264", "hevc", "vp8", "vp9", "mpeg4"],
            audio_codecs=["aac", "mp3", "flac"],
            max_width=1920,
            max_height=1080,
            max_bitrate_kbps=20000,
            hdr_support=False,
            max_h264_profile="high",
            max_h264_level="4.1",
            max_audio_channels=2,
            bit_depth=8,
            device_tier=AndroidTier.MID.value,
            device_model="Unknown Android",
            android_version=0,
            exoplayer_version="",
        )

    @classmethod
    def high_end_android(cls) -> "ClientCapabilities":
        """قدرات جهاز قوي (للاختبار)."""
        return cls(
            containers=[".mp4", ".m4v", ".mkv", ".webm", ".ts", ".mov"],
            video_codecs=["h264", "hevc", "vp8", "vp9", "av1"],
            audio_codecs=["aac", "mp3", "ac3", "eac3", "flac", "opus"],
            max_width=3840,
            max_height=2160,
            max_bitrate_kbps=100_000,
            hdr_support=True,
            max_h264_profile="high",
            max_h264_level="5.1",
            max_audio_channels=8,
            bit_depth=10,
            device_tier=AndroidTier.HIGH.value,
            device_model="High-end Android",
            android_version=14,
            exoplayer_version="1.2.1",
        )

    # ═══════════════════════════════════════════════════════════
    # 📥 Serialization
    # ═══════════════════════════════════════════════════════════

    @classmethod
    def from_dict(cls, data: dict) -> "ClientCapabilities":
        """بناء من dict"""
        if not data or not isinstance(data, dict):
            return cls.default_android()

        return cls(
            containers=data.get("containers") or [],
            video_codecs=data.get("video_codecs") or [],
            audio_codecs=data.get("audio_codecs") or [],
            max_width=data.get("max_width", 1920),
            max_height=data.get("max_height", 1080),
            max_bitrate_kbps=data.get("max_bitrate_kbps", 20000),
            hdr_support=data.get("hdr_support", False),
            max_h264_profile=data.get("max_h264_profile", "high"),
            max_h264_level=data.get("max_h264_level", "4.1"),
            max_audio_channels=data.get("max_audio_channels", 2),
            bit_depth=data.get("bit_depth", 8),
            device_tier=data.get("device_tier", "mid"),
            device_model=data.get("device_model", ""),
            android_version=data.get("android_version", 0),
            exoplayer_version=data.get("exoplayer_version", ""),
        )

    @classmethod
    def from_json(cls, json_str: str) -> "ClientCapabilities":
        """بناء من JSON string"""
        try:
            data = json.loads(json_str)
            return cls.from_dict(data)
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning(f"⚠️ فشل تحليل capabilities: {exc}")
            return cls.default_android()

    def to_dict(self) -> dict:
        """تحويل إلى dict"""
        return {
            "schema_version": self.SCHEMA_VERSION,
            "containers": sorted(self.containers),
            "video_codecs": sorted(self.video_codecs),
            "audio_codecs": sorted(self.audio_codecs),
            "max_width": self.max_width,
            "max_height": self.max_height,
            "max_bitrate_kbps": self.max_bitrate_kbps,
            "hdr_support": self.hdr_support,
            "max_h264_profile": self.max_h264_profile,
            "max_h264_level": self.max_h264_level,
            "max_audio_channels": self.max_audio_channels,
            "bit_depth": self.bit_depth,
            "device_tier": self.device_tier,
            "device_model": self.device_model,
            "android_version": self.android_version,
            "exoplayer_version": self.exoplayer_version,
        }

    def to_json(self) -> str:
        """تحويل إلى JSON string"""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    # ═══════════════════════════════════════════════════════════
    # ✅ الفحوصات
    # ═══════════════════════════════════════════════════════════

    def supports_container(self, ext: str) -> bool:
        if not ext:
            return False
        return ext.lower() in self.containers

    def supports_video_codec(self, codec: str) -> bool:
        if not codec:
            return False
        return codec.lower() in self.video_codecs

    def supports_audio_codec(self, codec: str) -> bool:
        if not codec:
            return False
        return codec.lower() in self.audio_codecs

    def supports_resolution(self, width: int, height: int) -> bool:
        return width <= self.max_width and height <= self.max_height

    def supports_bitrate(self, bitrate_kbps: int) -> bool:
        if bitrate_kbps <= 0:
            return True
        return bitrate_kbps <= self.max_bitrate_kbps

    def supports_hdr(self) -> bool:
        return self.hdr_support

    def supports_bit_depth(self, depth: int) -> bool:
        return depth <= self.bit_depth

    def supports_audio_channels(self, channels: int) -> bool:
        return channels <= self.max_audio_channels

    def supports_h264_profile_level(self, profile: str, level: int) -> bool:
        """فحص H.264 Profile + Level."""
        profile_order = {
            "baseline": 1,
            "main": 2,
            "high": 3,
            "high10": 4,
            "high422": 5,
            "high444": 6,
        }

        our_profile_rank = profile_order.get(
            (profile or "").lower().strip(), 0
        )
        max_profile_rank = profile_order.get(self.max_h264_profile, 3)

        if our_profile_rank > max_profile_rank:
            return False

        try:
            max_level_int = int(self.max_h264_level.replace(".", ""))
        except (ValueError, AttributeError):
            max_level_int = 41

        if level > max_level_int:
            return False

        return True

    # ═══════════════════════════════════════════════════════════
    # 📊 Display
    # ═══════════════════════════════════════════════════════════

    def get_display_summary(self) -> str:
        tier_icons = {
            "low": "🐢",
            "mid": "⚡",
            "high": "🚀",
        }
        icon = tier_icons.get(self.device_tier, "❓")
        hdr_str = "HDR✅" if self.hdr_support else "HDR❌"

        return (
            f"{icon} {self.device_tier} | "
            f"{self.max_width}x{self.max_height} | "
            f"{self.bit_depth}-bit | "
            f"{hdr_str} | "
            f"{len(self.video_codecs)}V/{len(self.audio_codecs)}A"
        )

    def __repr__(self) -> str:
        return (
            f"ClientCapabilities(tier={self.device_tier}, "
            f"max={self.max_width}x{self.max_height}, "
            f"bit_depth={self.bit_depth}, hdr={self.hdr_support})"
        )
