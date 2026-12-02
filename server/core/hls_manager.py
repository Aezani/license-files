"""
🎬 MizPlex — HLS Manager
==========================
تحويل مؤقت للفيديو إلى HLS (HTTP Live Streaming)
لتشغيل سلس في ExoPlayer بدون تقطيع.

الاستراتيجية:
1. التحويل إلى /h/plex_transcode/hls/{item_id}/
2. استخدام -c:v copy أولاً (سريع جداً - ثوانٍ)
3. Fallback إلى إعادة ترميز عند الفشل
4. تتبع Heartbeat لكل جهاز
5. حذف تلقائي بعد 120 ثانية من آخر نبضة
6. حذف بعد 10 دقائق بدون وصول
7. حذف كل شيء عند إعادة تشغيل السيرفر

✅ الإصدار 4.0 — إصلاح Race Conditions:
- 🆕 Grace Period (30s) قبل الحذف الفعلي
- 🆕 cleanup() يتحقق من المشاهدين النشطين
- 🆕 cleanup() يتحقق من التحويل الجاري
- 🆕 _pending_cleanup لحماية ذكية
- 🆕 منع حذف مجلد يستخدمه جهاز آخر

يُستخدم من:
- api/hls.py (endpoints)
- api/devices.py (heartbeat → touch)
- api/media.py (prepare استباقي عند فتح التفاصيل)

آمن للاستخدام من Threads متعددة.
"""

import os
import re
import time
import shutil
import logging
import threading
import subprocess
import secrets
from pathlib import Path
from typing import Optional
from datetime import datetime

from config import Colors

logger = logging.getLogger("mizplex.hls")


# ============================================================
# ⚙️ الإعدادات
# ============================================================

class HLSConfig:
    """كل الإعدادات في مكان واحد"""

    # ─── المسارات ───
    BASE_DIR = Path("/h/plex_transcode")
    HLS_DIR = BASE_DIR / "hls"
    LOCKS_DIR = BASE_DIR / "_locks"
    KEYS_DIR = BASE_DIR / "keys"

    # ─── التحويل ───
    SEGMENT_DURATION = 6           # كل قطعة 6 ثوانٍ
    CONVERSION_TIMEOUT = 600       # 10 دقائق max للتحويل
    MAX_CONCURRENT = 8             # حد أقصى للتحويلات المتزامنة
    CONVERSION_QUEUE_TIMEOUT = 30  # ثوانٍ انتظار في الطابور

    # ─── ffmpeg ───
    FFMPEG_BIN = "ffmpeg"
    FFPROBE_BIN = "ffprobe"

    # ─── التنظيف العام ───
    CLEANUP_INTERVAL = 30          # فحص كل 30 ثانية
    CLEANUP_AFTER = 600            # حذف بعد 10 دقائق بدون وصول (احتياطي)

    # 🆕 ─── Grace Period ───
    CLEANUP_GRACE_PERIOD = 30      # 30 ثانية انتظار قبل الحذف الفعلي

    # ─── Heartbeat Watching ───
    HEARTBEAT_TIMEOUT = 120        # حذف بعد 120 ثانية من آخر نبضة
    HEARTBEAT_MAX_AGE = 300        # تجاهل نبضات قديمة أكثر من 5 دقائق

    # ─── الترميزات المدعومة بـ copy ───
    SAFE_VIDEO_CODECS = {"h264", "hevc", "mpeg2video", "mpeg4"}
    SAFE_AUDIO_CODECS = {"aac", "mp3", "ac3", "eac3"}


# ============================================================
# 🔒 Lock Manager — منع التحويل المتزامن لنفس item_id
# ============================================================

class _LockManager:
    """Locks لكل item_id"""

    def __init__(self):
        self._locks: dict = {}
        self._guard = threading.Lock()

    def get(self, item_id: int) -> threading.Lock:
        with self._guard:
            if item_id not in self._locks:
                self._locks[item_id] = threading.Lock()
            return self._locks[item_id]

    def release(self, item_id: int) -> None:
        with self._guard:
            self._locks.pop(item_id, None)


_locks = _LockManager()


# ============================================================
# 🎬 HLSManager — Singleton
# ============================================================

class HLSManager:
    """
    مدير HLS — Singleton thread-safe.

    الحالات الممكنة لكل item_id:
    - "not_started": لم يُطلب بعد
    - "converting":  جارٍ التحويل
    - "ready":       جاهز للتشغيل
    - "failed":      فشل التحويل

    Heartbeat Watching:
    - يسجّل كل جهاز يشاهد الفيديو
    - يحذف تلقائياً بعد HEARTBEAT_TIMEOUT من آخر نبضة

    Semaphore:
    - حد أقصى للتحويلات المتزامنة
    - طابور انتظار (30s timeout)

    🆕 Grace Period:
    - قبل حذف مجلد، ننتظر 30 ثانية
    - إذا طلب أحدهم نفس item خلال الفترة → إلغاء الحذف
    """

    _instance: Optional["HLSManager"] = None
    _instance_lock = threading.Lock()

    def __init__(self):
        # ─── حالات التحويل ───
        self._states: dict = {}
        self._states_guard = threading.Lock()

        # ─── آخر وقت وصول (للتنظيف الاحتياطي) ───
        self._last_access: dict = {}
        self._access_guard = threading.Lock()

        # ─── الأجهزة التي تشاهد ───
        self._watching: dict = {}
        self._watching_guard = threading.Lock()

        # ─── Semaphore للتحويلات المتزامنة ───
        self._conversion_semaphore = threading.Semaphore(
            HLSConfig.MAX_CONCURRENT
        )
        self._active_conversions = 0
        self._conversions_lock = threading.Lock()
        self._waiting_conversions = 0
        self._waiting_lock = threading.Lock()

        # 🆕 ─── Pending Cleanups (Grace Period) ───
        # {item_id: scheduled_time}
        self._pending_cleanup: dict = {}
        self._pending_guard = threading.Lock()

        # ─── Thread التنظيف ───
        self._cleanup_thread: Optional[threading.Thread] = None
        self._shutdown_event = threading.Event()

        # ─── المجلدات ───
        self._ensure_dirs()

        # ─── تنظيف عند البدء ───
        self._cleanup_on_startup()

        # ─── بدء Thread التنظيف ───
        self._start_cleanup_thread()

        logger.info(
            f"{Colors.GREEN}✅ HLSManager جاهز — {HLSConfig.HLS_DIR}"
            f" (Heartbeat: {HLSConfig.HEARTBEAT_TIMEOUT}s)"
            f" (Max concurrent: {HLSConfig.MAX_CONCURRENT})"
            f" (Grace period: {HLSConfig.CLEANUP_GRACE_PERIOD}s)"
            f"{Colors.RESET}"
        )

    @classmethod
    def get_instance(cls) -> "HLSManager":
        """جلب Singleton"""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = HLSManager()
        return cls._instance

    # ═══════════════════════════════════════════════════════════
    # 📁 المجلدات
    # ═══════════════════════════════════════════════════════════

    def _ensure_dirs(self) -> None:
        """إنشاء المجلدات الأساسية"""
        try:
            HLSConfig.BASE_DIR.mkdir(parents=True, exist_ok=True)
            HLSConfig.HLS_DIR.mkdir(parents=True, exist_ok=True)
            HLSConfig.LOCKS_DIR.mkdir(parents=True, exist_ok=True)
            HLSConfig.KEYS_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.error(f"{Colors.RED}❌ فشل إنشاء مجلدات HLS: {exc}{Colors.RESET}")
            raise

    def _get_item_dir(self, item_id: int) -> Path:
        """مجلد item_id"""
        return HLSConfig.HLS_DIR / str(item_id)

    def _get_playlist_path(self, item_id: int) -> Path:
        """مسار playlist.m3u8"""
        return self._get_item_dir(item_id) / "playlist.m3u8"

    # ═══════════════════════════════════════════════════════════
    # 🧹 التنظيف عند البدء
    # ═══════════════════════════════════════════════════════════

    def _cleanup_on_startup(self) -> None:
        """حذف كل الملفات القديمة عند بدء السيرفر"""
        try:
            deleted = 0
            if HLSConfig.HLS_DIR.exists():
                for item_dir in HLSConfig.HLS_DIR.iterdir():
                    if item_dir.is_dir():
                        try:
                            shutil.rmtree(item_dir, ignore_errors=True)
                            deleted += 1
                        except OSError:
                            pass

            if deleted > 0:
                logger.info(
                    f"{Colors.YELLOW}🧹 حذف {deleted} مجلد HLS قديم عند البدء{Colors.RESET}"
                )

            if HLSConfig.LOCKS_DIR.exists():
                for lock_file in HLSConfig.LOCKS_DIR.iterdir():
                    try:
                        if lock_file.is_file():
                            lock_file.unlink()
                    except OSError:
                        pass

        except Exception as exc:
            logger.warning(f"⚠️ فشل التنظيف عند البدء: {exc}")

    # ═══════════════════════════════════════════════════════════
    # Heartbeat Watching — تتبع الأجهزة
    # ═══════════════════════════════════════════════════════════

    def register_watching(self, item_id: int, device_id: str) -> None:
        """تسجيل جهاز يشاهد الفيديو."""
        if not device_id:
            return

        now = time.time()

        with self._watching_guard:
            if item_id not in self._watching:
                self._watching[item_id] = {}
            self._watching[item_id][device_id] = now

        # 🆕 إلغاء أي حذف مُعلَّق (الجهاز عاد)
        self._cancel_pending_cleanup(item_id)

        logger.debug(f"👁️ watching: item={item_id}, device={device_id[:12]}...")

    def touch_watching(self, item_id: int, device_id: str) -> None:
        """تحديث Heartbeat لجهاز معيّن."""
        if not device_id or not item_id:
            return

        now = time.time()

        with self._watching_guard:
            if item_id not in self._watching:
                self._watching[item_id] = {}
            self._watching[item_id][device_id] = now

        # 🆕 إلغاء أي حذف مُعلَّق (الجهاز لا يزال يشاهد)
        self._cancel_pending_cleanup(item_id)

        logger.debug(f"💓 touch: item={item_id}, device={device_id[:12]}...")

    def unregister_watching(self, item_id: int, device_id: str = None) -> None:
        """إزالة جهاز (أو كل الأجهزة) من قائمة المشاهدة."""
        with self._watching_guard:
            if item_id not in self._watching:
                return

            if device_id is None:
                self._watching.pop(item_id, None)
            else:
                self._watching[item_id].pop(device_id, None)
                if not self._watching[item_id]:
                    self._watching.pop(item_id, None)

    def get_watchers(self, item_id: int) -> list:
        """جلب قائمة الأجهزة التي تشاهد item."""
        now = time.time()

        with self._watching_guard:
            if item_id not in self._watching:
                return []

            watchers = []
            for device_id, last_hb in self._watching[item_id].items():
                age = int(now - last_hb)
                watchers.append({
                    "device_id": device_id,
                    "last_heartbeat": last_hb,
                    "age_seconds": age,
                    "is_active": age < HLSConfig.HEARTBEAT_TIMEOUT,
                })

            return watchers

    def has_active_watchers(self, item_id: int) -> bool:
        """هل هناك جهاز نشط (نبضته حديثة)؟"""
        now = time.time()

        with self._watching_guard:
            if item_id not in self._watching:
                return False

            for device_id, last_hb in self._watching[item_id].items():
                if (now - last_hb) < HLSConfig.HEARTBEAT_TIMEOUT:
                    return True

            return False

    def _has_active_watchers(self, item_id: int) -> bool:
        """Alias للتوافق"""
        return self.has_active_watchers(item_id)

    def _cleanup_stale_watchers(self) -> None:
        """حذف الأجهزة التي انتهت نبضتها."""
        now = time.time()
        items_to_delete = []

        with self._watching_guard:
            for item_id, devices in list(self._watching.items()):
                stale_devices = [
                    dev_id for dev_id, last_hb in devices.items()
                    if (now - last_hb) > HLSConfig.HEARTBEAT_MAX_AGE
                ]
                for dev_id in stale_devices:
                    del devices[dev_id]

                if not devices:
                    items_to_delete.append(item_id)
                elif all(
                    (now - last_hb) > HLSConfig.HEARTBEAT_TIMEOUT
                    for last_hb in devices.values()
                ):
                    items_to_delete.append(item_id)

            for item_id in items_to_delete:
                self._watching.pop(item_id, None)

        for item_id in items_to_delete:
            with self._states_guard:
                state = self._states.get(item_id)
                if state and state.get("status") == "converting":
                    continue

            logger.info(
                f"{Colors.YELLOW}🧹 حذف تلقائي (heartbeat timeout): "
                f"item={item_id}{Colors.RESET}"
            )
            self.cleanup(item_id)

    # ═══════════════════════════════════════════════════════════
    # 🆕 Pending Cleanup (Grace Period)
    # ═══════════════════════════════════════════════════════════

    def _schedule_pending_cleanup(self, item_id: int) -> None:
        """جدولة حذف مُعلَّق بعد Grace Period."""
        with self._pending_guard:
            self._pending_cleanup[item_id] = time.time()

        logger.debug(f"⏱️ جدولة حذف مُعلَّق: item={item_id}")

    def _cancel_pending_cleanup(self, item_id: int) -> None:
        """إلغاء حذف مُعلَّق (الجهاز عاد أو طلب نفس item)."""
        with self._pending_guard:
            if item_id in self._pending_cleanup:
                del self._pending_cleanup[item_id]
                logger.debug(f"🔄 إلغاء حذف مُعلَّق: item={item_id}")

    def _process_pending_cleanups(self) -> None:
        """معالجة الحذف المُعلَّق (يُستدعى دورياً)."""
        now = time.time()
        grace = HLSConfig.CLEANUP_GRACE_PERIOD
        to_delete = []

        with self._pending_guard:
            for item_id, scheduled_time in list(self._pending_cleanup.items()):
                elapsed = now - scheduled_time

                if elapsed < grace:
                    # لا نزال في Grace Period
                    continue

                # انتهت Grace Period → نفّذ الحذف
                del self._pending_cleanup[item_id]
                to_delete.append(item_id)

        for item_id in to_delete:
            # تحقق أخير: هل هناك مشاهدون؟
            if self.has_active_watchers(item_id):
                logger.info(
                    f"{Colors.YELLOW}⏸️ إلغاء حذف: item={item_id} "
                    f"— يوجد مشاهدون{Colors.RESET}"
                )
                continue

            # تحقق أخير: هل التحويل جارٍ؟
            with self._states_guard:
                state = self._states.get(item_id)
                if state and state.get("status") == "converting":
                    logger.info(
                        f"{Colors.YELLOW}⏸️ إلغاء حذف: item={item_id} "
                        f"— التحويل جارٍ{Colors.RESET}"
                    )
                    continue

            logger.info(
                f"{Colors.YELLOW}🧹 تنفيذ حذف مُعلَّق: item={item_id}{Colors.RESET}"
            )
            self._do_cleanup_unsafe(item_id)

    # ═══════════════════════════════════════════════════════════
    # 🔧 فحص نوع الفيديو (ffprobe)
    # ═══════════════════════════════════════════════════════════

    def _probe_video(self, file_path: str) -> Optional[dict]:
        """فحص الفيديو بـ ffprobe."""
        try:
            cmd = [
                HLSConfig.FFPROBE_BIN,
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=codec_name",
                "-of", "default=noprint_wrappers=1:nokey=1",
                file_path
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30
            )
            video_codec = result.stdout.strip().lower()

            cmd = [
                HLSConfig.FFPROBE_BIN,
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_name",
                "-of", "default=noprint_wrappers=1:nokey=1",
                file_path
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30
            )
            audio_codec = result.stdout.strip().lower() or "unknown"

            return {
                "video": video_codec or "unknown",
                "audio": audio_codec,
            }

        except subprocess.TimeoutExpired:
            logger.warning(f"⚠️ ffprobe timeout: {file_path}")
            return None
        except Exception as exc:
            logger.warning(f"⚠️ ffprobe فشل: {exc}")
            return None

    # ═══════════════════════════════════════════════════════════
    # 🎯 prepare — بدء التحويل
    # ═══════════════════════════════════════════════════════════

    def prepare(self, item_id: int, source_path: str,
                device_id: str = None) -> dict:
        """بدء تحويل HLS في الخلفية."""
        # فحص الملف
        if not source_path or not os.path.exists(source_path):
            return {
                "status": "error",
                "message": "الملف غير موجود على القرص",
            }

        # 🆕 إلغاء أي حذف مُعلَّق (المستخدم يطلب الآن)
        self._cancel_pending_cleanup(item_id)

        # تسجيل الجهاز
        if device_id:
            self.register_watching(item_id, device_id)

        # فحص الحالة الحالية
        with self._states_guard:
            state = self._states.get(item_id)

            if state:
                current = state.get("status")
                if current == "ready":
                    self._touch(item_id)
                    return {
                        "status": "already_ready",
                        "message": "التحويل جاهز",
                    }
                if current == "converting":
                    self._touch(item_id)
                    return {
                        "status": "already_running",
                        "message": "التحويل جارٍ بالفعل",
                    }

            self._states[item_id] = {
                "status": "converting",
                "started_at": time.time(),
                "finished_at": None,
                "error": None,
                "source_path": source_path,
            }

        self._touch(item_id)

        # ─── الحصول على تصريح من Semaphore ───
        with self._waiting_lock:
            self._waiting_conversions += 1
            waiting_now = self._waiting_conversions

        logger.debug(
            f"⏳ في انتظار تصريح: item={item_id} "
            f"(نشط: {self._active_conversions}/{HLSConfig.MAX_CONCURRENT}, "
            f"منتظر: {waiting_now})"
        )

        acquired = self._conversion_semaphore.acquire(
            timeout=HLSConfig.CONVERSION_QUEUE_TIMEOUT
        )

        with self._waiting_lock:
            self._waiting_conversions = max(0, self._waiting_conversions - 1)

        if not acquired:
            with self._states_guard:
                self._states.pop(item_id, None)

            logger.warning(
                f"{Colors.YELLOW}⚠️ طابور التحويلات ممتلئ: item={item_id}{Colors.RESET}"
            )

            return {
                "status": "busy",
                "message": (
                    f"السيرفر مشغول حالياً "
                    f"({HLSConfig.MAX_CONCURRENT} تحويلات جارية). "
                    f"حاول بعد قليل."
                ),
            }

        # حصلنا على تصريح
        with self._conversions_lock:
            self._active_conversions += 1
            active_now = self._active_conversions

        logger.info(
            f"{Colors.CYAN}🎬 بدء تحويل HLS: item={item_id} "
            f"(نشط: {active_now}/{HLSConfig.MAX_CONCURRENT}) "
            f"— {os.path.basename(source_path)}{Colors.RESET}"
        )

        thread = threading.Thread(
            target=self._do_conversion,
            args=(item_id, source_path),
            daemon=True,
            name=f"HLSConv-{item_id}",
        )
        thread.start()

        return {
            "status": "started",
            "message": "بدأ التحويل في الخلفية",
        }

    # ═══════════════════════════════════════════════════════════
    # 🎬 _do_conversion — التحويل الفعلي
    # ═══════════════════════════════════════════════════════════

    def _do_conversion(self, item_id: int, source_path: str) -> None:
        """التحويل الفعلي — في Thread منفصل."""
        item_dir = self._get_item_dir(item_id)
        playlist_path = self._get_playlist_path(item_id)
        # Keep the content key outside the temporary HLS folder so a paused
        # download can resume against segments encrypted with the same key.
        key_path = HLSConfig.KEYS_DIR / f"{item_id}.key"
        key_info_path = item_dir / "hls_key_info.txt"

        try:
            # ─── 1. تجهيز المجلد ───
            if item_dir.exists():
                shutil.rmtree(item_dir, ignore_errors=True)
            item_dir.mkdir(parents=True, exist_ok=True)

            # Encrypt each HLS segment; the key is served only by the authenticated API.
            if not key_path.exists() or key_path.stat().st_size != 16:
                key_path.write_bytes(secrets.token_bytes(16))
                os.chmod(key_path, 0o600)
            key_info_path.write_text(
                f"/api/hls/{item_id}/key\n{key_path}\n",
                encoding="utf-8",
            )

            # ─── 2. فحص الكوديك ───
            codec_info = self._probe_video(source_path)
            use_copy = False

            if codec_info:
                video_codec = codec_info.get("video", "")
                audio_codec = codec_info.get("audio", "")

                if (video_codec in HLSConfig.SAFE_VIDEO_CODECS
                        and audio_codec in HLSConfig.SAFE_AUDIO_CODECS):
                    use_copy = True
                    logger.info(
                        f"{Colors.GREEN}⚡ item={item_id}: "
                        f"{video_codec}/{audio_codec} → copy{Colors.RESET}"
                    )
                else:
                    logger.info(
                        f"{Colors.YELLOW}🔄 item={item_id}: "
                        f"{video_codec}/{audio_codec} → transcode{Colors.RESET}"
                    )
            else:
                use_copy = True

            # ─── 3. بناء أمر ffmpeg ───
            segment_pattern = str(item_dir / "seg_%04d.ts")

            if use_copy:
                cmd = self._build_copy_command(
                    source_path, playlist_path, segment_pattern, key_info_path
                )
            else:
                cmd = self._build_transcode_command(
                    source_path, playlist_path, segment_pattern, key_info_path
                )

            logger.debug(f"ffmpeg cmd: {' '.join(str(c) for c in cmd)}")

            # ─── 4. تشغيل ffmpeg ───
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=HLSConfig.CONVERSION_TIMEOUT,
            )

            # ─── 5. فحص الفشل + fallback ───
            if result.returncode != 0:
                if use_copy:
                    logger.warning(
                        f"{Colors.YELLOW}⚠️ فشل copy لـ item={item_id} "
                        f"— محاولة transcode{Colors.RESET}"
                    )

                    # تحقق: هل المجلد لا يزال موجوداً؟
                    if not item_dir.exists():
                        item_dir.mkdir(parents=True, exist_ok=True)
                    else:
                        shutil.rmtree(item_dir, ignore_errors=True)
                        item_dir.mkdir(parents=True, exist_ok=True)

                    key_path = HLSConfig.KEYS_DIR / f"{item_id}.key"
                    key_info_path = item_dir / "hls_key_info.txt"
                    if not key_path.exists() or key_path.stat().st_size != 16:
                        key_path.write_bytes(secrets.token_bytes(16))
                        os.chmod(key_path, 0o600)
                    key_info_path.write_text(
                        f"/api/hls/{item_id}/key\n{key_path}\n",
                        encoding="utf-8",
                    )

                    cmd = self._build_transcode_command(
                        source_path, playlist_path, segment_pattern, key_info_path
                    )

                    result = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=HLSConfig.CONVERSION_TIMEOUT,
                    )

            if result.returncode != 0:
                error_msg = (result.stderr or "ffmpeg فشل")[-500:]
                raise RuntimeError(f"ffmpeg exit={result.returncode}: {error_msg}")

            # ─── 6. التحقق من m3u8 ───
            if not playlist_path.exists():
                raise RuntimeError("playlist.m3u8 لم يُنشأ")

            try:
                key_info_path.unlink(missing_ok=True)
            except OSError:
                pass

            # ─── 7. تحديث الحالة → ready ───
            with self._states_guard:
                if item_id in self._states:
                    self._states[item_id]["status"] = "ready"
                    self._states[item_id]["finished_at"] = time.time()
                    self._states[item_id]["error"] = None

            segment_count = len(list(item_dir.glob("seg_*.ts")))
            total_size = sum(
                f.stat().st_size for f in item_dir.iterdir() if f.is_file()
            )

            logger.info(
                f"{Colors.GREEN}✅ HLS جاهز: item={item_id} "
                f"— {segment_count} قطعة، "
                f"{total_size / (1024*1024):.1f} MB{Colors.RESET}"
            )

        except subprocess.TimeoutExpired:
            error_msg = f"انتهت المهلة ({HLSConfig.CONVERSION_TIMEOUT}s)"
            logger.error(f"{Colors.RED}❌ HLS timeout: item={item_id}{Colors.RESET}")
            self._set_failed(item_id, error_msg)

        except Exception as exc:
            logger.error(
                f"{Colors.RED}❌ HLS فشل: item={item_id} — {exc}{Colors.RESET}"
            )
            self._set_failed(item_id, str(exc))

        finally:
            # تحرير Semaphore دائماً
            try:
                self._conversion_semaphore.release()

                with self._conversions_lock:
                    self._active_conversions = max(
                        0, self._active_conversions - 1
                    )
                    active_now = self._active_conversions

                logger.debug(
                    f"🔓 تحرير تصريح: item={item_id} "
                    f"(نشط الآن: {active_now}/{HLSConfig.MAX_CONCURRENT})"
                )
            except Exception as exc:
                logger.warning(f"⚠️ فشل تحرير Semaphore: {exc}")

    def _build_copy_command(
        self, source: str, playlist: Path, seg_pattern: str, key_info: Path
    ) -> list:
        """أمر ffmpeg مع -c:v copy (سريع)"""
        return [
            HLSConfig.FFMPEG_BIN,
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-i", source,
            "-c:v", "copy",
            "-c:a", "copy",
            "-hls_time", str(HLSConfig.SEGMENT_DURATION),
            "-hls_list_size", "0",
            "-hls_flags", "independent_segments+temp_file",
            "-hls_segment_type", "mpegts",
            "-hls_segment_filename", seg_pattern,
            "-hls_key_info_file", str(key_info),
            "-f", "hls",
            str(playlist),
        ]

    def _build_transcode_command(
        self, source: str, playlist: Path, seg_pattern: str, key_info: Path
    ) -> list:
        """أمر ffmpeg مع إعادة ترميز"""
        return [
            HLSConfig.FFMPEG_BIN,
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-i", source,
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-profile:v", "main",
            "-level", "4.0",
            "-c:a", "aac",
            "-b:a", "128k",
            "-ac", "2",
            "-hls_time", str(HLSConfig.SEGMENT_DURATION),
            "-hls_list_size", "0",
            "-hls_flags", "independent_segments+temp_file",
            "-hls_segment_type", "mpegts",
            "-hls_segment_filename", seg_pattern,
            "-hls_key_info_file", str(key_info),
            "-f", "hls",
            str(playlist),
        ]

    def _set_failed(self, item_id: int, error: str) -> None:
        """تحديث الحالة → failed"""
        with self._states_guard:
            if item_id in self._states:
                self._states[item_id]["status"] = "failed"
                self._states[item_id]["finished_at"] = time.time()
                self._states[item_id]["error"] = error[:500]

    # ═══════════════════════════════════════════════════════════
    # 📊 الحالة
    # ═══════════════════════════════════════════════════════════

    def get_status(self, item_id: int) -> dict:
        """حالة التحويل"""
        with self._states_guard:
            state = self._states.get(item_id)

            if not state:
                playlist = self._get_playlist_path(item_id)
                if playlist.exists():
                    return {
                        "status": "ready",
                        "progress": 100,
                        "error": None,
                        "started_at": None,
                        "finished_at": None,
                        "watchers": self.get_watchers(item_id),
                        "pending_cleanup": item_id in self._pending_cleanup,
                    }
                return {
                    "status": "not_started",
                    "progress": 0,
                    "error": None,
                    "started_at": None,
                    "finished_at": None,
                    "watchers": [],
                    "pending_cleanup": False,
                }

            status = state.get("status", "unknown")

            progress = 0
            if status == "ready":
                progress = 100
            elif status == "converting":
                started = state.get("started_at", 0)
                elapsed = time.time() - started
                progress = min(90, int(elapsed / 1.5))

            with self._pending_guard:
                is_pending = item_id in self._pending_cleanup

            return {
                "status": status,
                "progress": progress,
                "error": state.get("error"),
                "started_at": state.get("started_at"),
                "finished_at": state.get("finished_at"),
                "watchers": self.get_watchers(item_id),
                "pending_cleanup": is_pending,
            }

    def is_ready(self, item_id: int) -> bool:
        """هل التحويل جاهز؟"""
        state = self.get_status(item_id)
        return state.get("status") == "ready"

    # ═══════════════════════════════════════════════════════════
    # 📁 الملفات
    # ═══════════════════════════════════════════════════════════

    def get_playlist_path(self, item_id: int) -> Optional[Path]:
        """مسار playlist.m3u8"""
        path = self._get_playlist_path(item_id)

        if not path.exists() or not path.is_file():
            return None

        self._touch(item_id)
        return path

    def get_segment_path(self, item_id: int, segment_name: str) -> Optional[Path]:
        """مسار قطعة .ts مع حماية من Path Traversal"""
        if not re.match(r"^seg_\d{4,}\.ts$", segment_name):
            logger.warning(f"⚠️ segment name غير صالح: {segment_name}")
            return None

        item_dir = self._get_item_dir(item_id)
        segment_path = item_dir / segment_name

        try:
            segment_path = segment_path.resolve()
            item_dir_resolved = item_dir.resolve()

            if not str(segment_path).startswith(str(item_dir_resolved)):
                logger.warning(f"⚠️ Path Traversal attempt: {segment_name}")
                return None
        except (OSError, ValueError):
            return None

        if not segment_path.exists() or not segment_path.is_file():
            return None

        self._touch(item_id)
        return segment_path

    def get_key_path(self, item_id: int) -> Optional[Path]:
        """Return the per-item AES-128 key file for authenticated delivery."""
        path = HLSConfig.KEYS_DIR / f"{item_id}.key"
        if not path.exists() or not path.is_file() or path.stat().st_size != 16:
            return None
        self._touch(item_id)
        return path

    # ═══════════════════════════════════════════════════════════
    # 🧹 التنظيف — ✅ محدَّث مع Grace Period
    # ═══════════════════════════════════════════════════════════

    def cleanup(self, item_id: int) -> bool:
        """
        🆕 طلب حذف مجلد item_id — مع حماية ذكية.

        السلوك:
        1. إذا كان هناك مشاهدون نشطون → تجاهل
        2. إذا كان التحويل جارياً → تجاهل
        3. إذا لا أحد → جدولة حذف بعد Grace Period (30s)

        Returns:
            True إذا جُدول الحذف، False إذا تم تجاهله
        """
        # ─── 1. فحص: هل هناك مشاهدون نشطون؟ ───
        if self.has_active_watchers(item_id):
            logger.info(
                f"{Colors.YELLOW}⏸️ تجاهل cleanup: item={item_id} "
                f"— يوجد مشاهدون نشطون{Colors.RESET}"
            )
            return False

        # ─── 2. فحص: هل التحويل جارٍ؟ ───
        with self._states_guard:
            state = self._states.get(item_id)
            if state and state.get("status") == "converting":
                logger.info(
                    f"{Colors.YELLOW}⏸️ تجاهل cleanup: item={item_id} "
                    f"— التحويل جارٍ{Colors.RESET}"
                )
                return False

        # ─── 3. جدولة حذف بعد Grace Period ───
        self._schedule_pending_cleanup(item_id)

        logger.info(
            f"{Colors.CYAN}⏱️ جدولة cleanup: item={item_id} "
            f"— الحذف بعد {HLSConfig.CLEANUP_GRACE_PERIOD}s{Colors.RESET}"
        )

        return True

    def _do_cleanup_unsafe(self, item_id: int) -> bool:
        """
        الحذف الفعلي — بدون فحوصات (يُستدعى من cleanup المؤمَّن).
        """
        item_dir = self._get_item_dir(item_id)

        deleted = False
        if item_dir.exists():
            try:
                shutil.rmtree(item_dir, ignore_errors=True)
                deleted = True
                logger.info(
                    f"{Colors.YELLOW}🧹 حذف HLS: item={item_id}{Colors.RESET}"
                )
            except Exception as exc:
                logger.error(f"❌ فشل حذف item={item_id}: {exc}")

        # حذف الحالة
        with self._states_guard:
            self._states.pop(item_id, None)

        with self._access_guard:
            self._last_access.pop(item_id, None)

        with self._watching_guard:
            self._watching.pop(item_id, None)

        _locks.release(item_id)

        return deleted

    def cleanup_immediate(self, item_id: int) -> bool:
        """
        🆕 حذف فوري (للمشرف — بدون Grace Period).

        ⚠️ يُستخدم فقط عند تغيير السيرفر أو إيقاف السيرفر.
        """
        logger.info(
            f"{Colors.YELLOW}🧹 حذف فوري: item={item_id}{Colors.RESET}"
        )

        # إلغاء أي cleanup معلق
        self._cancel_pending_cleanup(item_id)

        return self._do_cleanup_unsafe(item_id)

    def cleanup_all(self) -> int:
        """حذف كل مجلدات HLS (للمشرف)"""
        count = 0
        if HLSConfig.HLS_DIR.exists():
            for item_dir in list(HLSConfig.HLS_DIR.iterdir()):
                if item_dir.is_dir():
                    try:
                        shutil.rmtree(item_dir, ignore_errors=True)
                        count += 1
                    except OSError:
                        pass

        with self._states_guard:
            self._states.clear()

        with self._access_guard:
            self._last_access.clear()

        with self._watching_guard:
            self._watching.clear()

        with self._pending_guard:
            self._pending_cleanup.clear()

        logger.info(f"{Colors.YELLOW}🧹 حذف {count} مجلد HLS{Colors.RESET}")
        return count

    def cleanup_old(self) -> int:
        """حذف المجلدات القديمة (لم تُستخدم منذ CLEANUP_AFTER)"""
        now = time.time()
        threshold = now - HLSConfig.CLEANUP_AFTER

        deleted = 0

        with self._access_guard:
            to_delete = [
                item_id for item_id, last_time in self._last_access.items()
                if last_time < threshold
            ]

        for item_id in to_delete:
            with self._states_guard:
                state = self._states.get(item_id)
                if state and state.get("status") == "converting":
                    continue

            if self.has_active_watchers(item_id):
                continue

            if self._do_cleanup_unsafe(item_id):
                deleted += 1

        # حذف المجلدات اليتيمة
        if HLSConfig.HLS_DIR.exists():
            for item_dir in list(HLSConfig.HLS_DIR.iterdir()):
                if not item_dir.is_dir():
                    continue

                try:
                    item_id_str = item_dir.name
                    if not item_id_str.isdigit():
                        shutil.rmtree(item_dir, ignore_errors=True)
                        deleted += 1
                        continue

                    item_id = int(item_id_str)

                    mtime = item_dir.stat().st_mtime
                    if mtime < threshold:
                        with self._states_guard:
                            state = self._states.get(item_id)
                            if state and state.get("status") == "converting":
                                continue

                        if self.has_active_watchers(item_id):
                            continue

                        shutil.rmtree(item_dir, ignore_errors=True)
                        deleted += 1

                except (OSError, ValueError):
                    continue

        if deleted > 0:
            logger.info(
                f"{Colors.YELLOW}🧹 تنظيف احتياطي: {deleted} مجلد HLS قديم{Colors.RESET}"
            )

        return deleted

    # ═══════════════════════════════════════════════════════════
    # ⏱️ آخر وصول
    # ═══════════════════════════════════════════════════════════

    def _touch(self, item_id: int) -> None:
        """تحديث آخر وقت وصول"""
        with self._access_guard:
            self._last_access[item_id] = time.time()

    # ═══════════════════════════════════════════════════════════
    # 🔄 Thread التنظيف
    # ═══════════════════════════════════════════════════════════

    def _start_cleanup_thread(self) -> None:
        """بدء Thread التنظيف التلقائي"""
        if self._cleanup_thread and self._cleanup_thread.is_alive():
            return

        self._shutdown_event.clear()

        self._cleanup_thread = threading.Thread(
            target=self._cleanup_loop,
            daemon=True,
            name="HLS-Cleanup",
        )
        self._cleanup_thread.start()

        logger.debug("🧹 بدء Thread التنظيف التلقائي")

    def _cleanup_loop(self) -> None:
        """حلقة التنظيف."""
        while not self._shutdown_event.is_set():
            try:
                self._shutdown_event.wait(HLSConfig.CLEANUP_INTERVAL)
                if self._shutdown_event.is_set():
                    break

                # 1. فحص Heartbeat
                self._cleanup_stale_watchers()

                # 🆕 2. معالجة الحذف المُعلَّق
                self._process_pending_cleanups()

                # 3. فحص القديم (احتياطي)
                self.cleanup_old()

            except Exception as exc:
                logger.error(f"❌ خطأ في Thread التنظيف: {exc}")
                time.sleep(60)

    def shutdown(self) -> None:
        """إيقاف Thread التنظيف"""
        self._shutdown_event.set()

        if self._cleanup_thread and self._cleanup_thread.is_alive():
            self._cleanup_thread.join(timeout=5)

        logger.info(f"{Colors.YELLOW}🛑 HLSManager أُوقف{Colors.RESET}")

    # ═══════════════════════════════════════════════════════════
    # 📊 إحصائيات
    # ═══════════════════════════════════════════════════════════

    def get_stats(self) -> dict:
        """إحصائيات شاملة"""
        total_items = 0
        total_size = 0
        total_segments = 0

        if HLSConfig.HLS_DIR.exists():
            for item_dir in HLSConfig.HLS_DIR.iterdir():
                if not item_dir.is_dir():
                    continue

                total_items += 1

                for f in item_dir.iterdir():
                    if f.is_file():
                        try:
                            total_size += f.stat().st_size
                            if f.name.endswith(".ts"):
                                total_segments += 1
                        except OSError:
                            pass

        with self._states_guard:
            converting = sum(
                1 for s in self._states.values()
                if s.get("status") == "converting"
            )
            ready = sum(
                1 for s in self._states.values()
                if s.get("status") == "ready"
            )
            failed = sum(
                1 for s in self._states.values()
                if s.get("status") == "failed"
            )

        with self._watching_guard:
            watching_count = len(self._watching)
            total_watchers = sum(
                len(devices) for devices in self._watching.values()
            )

        with self._conversions_lock:
            active_conversions = self._active_conversions

        with self._waiting_lock:
            waiting_conversions = self._waiting_conversions

        with self._pending_guard:
            pending_cleanup_count = len(self._pending_cleanup)

        try:
            stat = shutil.disk_usage(HLSConfig.BASE_DIR)
            free_mb = round(stat.free / (1024 * 1024), 2)
            used_mb = round(stat.used / (1024 * 1024), 2)
            total_mb = round(stat.total / (1024 * 1024), 2)
        except Exception:
            free_mb = used_mb = total_mb = 0

        return {
            "base_dir": str(HLSConfig.BASE_DIR),
            "total_items": total_items,
            "total_segments": total_segments,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
            "converting": converting,
            "ready": ready,
            "failed": failed,
            "watching_items": watching_count,
            "total_watchers": total_watchers,
            "conversions_active": active_conversions,
            "conversions_max": HLSConfig.MAX_CONCURRENT,
            "conversions_available": max(
                0, HLSConfig.MAX_CONCURRENT - active_conversions
            ),
            "conversions_waiting": waiting_conversions,
            "pending_cleanups": pending_cleanup_count,
            "disk": {
                "total_mb": total_mb,
                "used_mb": used_mb,
                "free_mb": free_mb,
            },
            "config": {
                "segment_duration": HLSConfig.SEGMENT_DURATION,
                "cleanup_after_minutes": HLSConfig.CLEANUP_AFTER // 60,
                "cleanup_grace_period_seconds": HLSConfig.CLEANUP_GRACE_PERIOD,
                "heartbeat_timeout_seconds": HLSConfig.HEARTBEAT_TIMEOUT,
                "cleanup_interval_seconds": HLSConfig.CLEANUP_INTERVAL,
                "max_concurrent": HLSConfig.MAX_CONCURRENT,
                "queue_timeout_seconds": HLSConfig.CONVERSION_QUEUE_TIMEOUT,
            },
        }


# ============================================================
# 🌐 Helper — للاستيراد المباشر
# ============================================================

def get_hls_manager() -> HLSManager:
    """جلب HLSManager Singleton"""
    return HLSManager.get_instance()
