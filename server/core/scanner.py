"""
🎬 MizPlex — الماسح الذكي
===========================
- Quick Scan + Update Metadata
- يجمع الوسائط الجديدة ويُنشئ إشعارات
- ربط تلقائي لـ media المعلّقة (library_id=NULL) بالمكتبة الحالية

✅ الإصدار 4.4:
- ✅ v3.2: quick_scan_library ترجع new_media_ids (معرفات الوسائط الجديدة)
- ✅ v3.2: update_metadata_for_library تدعم media_ids (تحديث وسائط محددة)
- ✅ v3.2: حماية كاملة عند حفظ البيانات
- ✅ v3.2: ربط الملفات المباشرة (Loose Files) كـ Item فوراً
"""

import os
import re
import json
import logging
from typing import Optional

from config import (
    VIDEO_EXTENSIONS,
    SEASON_FOLDER_PREFIXES,
    TMDB_IMAGE_BASE,
    Colors,
)
from core.models import (
    LibraryModel,
    LibraryPathModel,
    MediaModel,
    ItemModel,
    ActorModel,
    NotificationModel,
)
from core.metadata import (
    fetch_metadata,
    fetch_seasons_metadata,
    apply_metadata_to_media,
)
from core.cache_manager import (
    find_local_poster,
    copy_local_image,
    download_image,
)
from core.database import log_activity, get_db_connection
from core.settings import get_setting_bool

logger = logging.getLogger("mizplex.scanner")


# ============================================================
# 🧰 أدوات
# ============================================================

def is_video_file(name: str) -> bool:
    return name.lower().endswith(VIDEO_EXTENSIONS)


def extract_season_number(folder_name: str) -> int:
    match = re.search(r"\d+", folder_name)
    return int(match.group()) if match else 1


def is_season_folder(folder_name: str) -> bool:
    lower = folder_name.lower().strip()
    if lower.isdigit():
        return True
    for prefix in SEASON_FOLDER_PREFIXES:
        if lower.startswith(prefix):
            return True
    return False


def extract_episode_number(file_name: str) -> Optional[int]:
    if not file_name:
        return None

    name_upper = file_name.upper()

    match = re.search(r"S\d+\s*E(\d+)", name_upper)
    if match:
        return int(match.group(1))

    match = re.search(r"\d+\s*X\s*(\d+)", name_upper)
    if match:
        return int(match.group(1))

    match = re.search(r"(?:^|\s|[^\w])E(?:P)?\s*(\d+)", name_upper)
    if match:
        return int(match.group(1))

    match = re.search(r"EPISODE\s*(\d+)", name_upper)
    if match:
        return int(match.group(1))

    match = re.search(r"الحلقة\s*(\d+)", file_name)
    if match:
        return int(match.group(1))

    match = re.match(r"^(\d+)(?:\s|-|\.|_|$)", file_name)
    if match:
        return int(match.group(1))

    match = re.search(r"\d+", file_name)
    if match:
        return int(match.group())

    return None


def normalize_path(path: str) -> str:
    return str(path).replace("\\", "/")


def sanitize_title(name: str) -> str:
    cleaned = re.sub(r"[._]", " ", name)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def get_file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def clean_loose_movie_title(filename: str) -> str:
    name = os.path.splitext(filename)[0]
    name = re.sub(r'[._]', ' ', name)
    name = re.sub(r'\b(19|20)\d{2}\b.*$', '', name)
    name = re.sub(r'\b(1080p|720p|480p|4K|BluRay|WEB-DL|WEBRip|HDRip|DVDRip|x264|x265|AAC|AC3|DTS)\b.*$', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def _touch_media_added_at(media_id: int) -> bool:
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE media SET added_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (media_id,)
        )
        cursor.close()
        return True
    except Exception as exc:
        logger.warning(f"⚠️ فشل تحديث added_at لـ media={media_id}: {exc}")
        return False


class ScanCollector:
    def __init__(self, library_id: int):
        self.library_id = library_id
        self.new_movies = []
        self.new_series = []
        self.new_episodes = {}
        self.relinked = []

    def add_movie(self, media_id: int, title: str):
        self.new_movies.append({"id": media_id, "title": title})

    def add_series(self, media_id: int, title: str):
        self.new_series.append({"id": media_id, "title": title})

    def add_episodes(self, media_id: int, title: str, count: int):
        if media_id in self.new_episodes:
            self.new_episodes[media_id]["count"] += count
        else:
            self.new_episodes[media_id] = {"id": media_id, "title": title, "count": count}

    def add_relinked(self, media_id: int, title: str, old_library_id):
        self.relinked.append({"id": media_id, "title": title, "old_library_id": old_library_id})

    def has_changes(self) -> bool:
        return bool(self.new_movies or self.new_series or self.new_episodes or self.relinked)

    def summary(self) -> dict:
        return {
            "movies": len(self.new_movies),
            "series": len(self.new_series),
            "episodes_updates": len(self.new_episodes),
            "relinked": len(self.relinked),
        }

    # ✅ v3.2: قائمة معرفات الوسائط الجديدة
    def get_new_media_ids(self) -> list:
        """
        ✅ إرجاع معرفات الوسائط التي تحتاج تحديث ميتا.
        - تشمل المسلسلات والأفلام الجديدة.
        - تشمل المسلسلات التي أُضيفت لها حلقات جديدة.
        """
        ids = set()

        # 1. الأفلام الجديدة
        for m in self.new_movies:
            if m.get("id"):
                ids.add(int(m["id"]))

        # 2. المسلسلات الجديدة
        for s in self.new_series:
            if s.get("id"):
                ids.add(int(s["id"]))

        # 3. المسلسلات التي تمت إضافة حلقات لها
        for media_id in self.new_episodes.keys():
            if media_id:
                ids.add(int(media_id))

        return list(ids)


# ============================================================
# 🎞️ منطق الأفلام
# ============================================================

def _scan_movie_entry(base_path: str, entry: str, library_id: int,
                      collector: ScanCollector) -> bool:
    """
    فحص عنصر واحد داخل مجلد مكتبة أفلام.

    يدعم حالتين:
      1. مجلد فيلم → يبحث داخله عن أول ملف فيديو
      2. ملف فيديو مباشر (Loose File) → يعامله كفيلم بمفرده

    Returns:
        True إذا أُضيف/عُثر على فيلم، False خلاف ذلك.
    """
    full_path = os.path.join(base_path, entry)

    # ─── 1. مجلد فيلم ───
    if os.path.isdir(full_path):
        try:
            subs = sorted(os.listdir(full_path))
        except OSError:
            return False

        for sub in subs:
            if is_video_file(sub):
                video_file = os.path.join(full_path, sub)
                _process_media_quick(
                    title=sanitize_title(entry),
                    media_type="movie",
                    folder_path=normalize_path(full_path),
                    library_id=library_id,
                    items=[(0, 0, sub, normalize_path(video_file),
                            get_file_size(video_file))],
                    collector=collector,
                )
                return True

        return False

    # ─── 2. ملف فيديو مباشر (Loose File) ───
    if os.path.isfile(full_path) and is_video_file(entry):
        clean_title = clean_loose_movie_title(entry)
        if not clean_title:
            clean_title = sanitize_title(os.path.splitext(entry)[0])

        _process_media_quick(
            title=clean_title,
            media_type="movie",
            folder_path=normalize_path(full_path),
            library_id=library_id,
            items=[(0, 0, entry, normalize_path(full_path),
                    get_file_size(full_path))],
            collector=collector,
        )
        return True

    return False


def _scan_series_entry(base_path: str, entry: str, library_id: int,
                        collector: ScanCollector) -> bool:
    full_path = os.path.join(base_path, entry)
    if not os.path.isdir(full_path):
        return False

    items = []
    has_seasons = False

    for sub in sorted(os.listdir(full_path)):
        sub_path = os.path.join(full_path, sub)

        if os.path.isdir(sub_path) and is_season_folder(sub):
            has_seasons = True
            season_num = extract_season_number(sub)

            try:
                episodes = sorted([e for e in os.listdir(sub_path) if is_video_file(e)])
            except OSError:
                continue

            for idx, ep_file in enumerate(episodes, start=1):
                ep_path = os.path.join(sub_path, ep_file)
                ep_num = extract_episode_number(ep_file) or idx
                items.append((season_num, ep_num, ep_file, normalize_path(ep_path), get_file_size(ep_path)))

    if not has_seasons:
        try:
            videos = sorted([v for v in os.listdir(full_path) if is_video_file(v)])
        except OSError:
            return False

        for idx, v_file in enumerate(videos, start=1):
            v_path = os.path.join(full_path, v_file)
            ep_num = extract_episode_number(v_file) or idx
            items.append((1, ep_num, v_file, normalize_path(v_path), get_file_size(v_path)))

    if not items:
        return False

    _process_media_quick(
        title=sanitize_title(entry),
        media_type="series",
        folder_path=normalize_path(full_path),
        library_id=library_id,
        items=items,
        collector=collector,
    )
    return True


# ============================================================
# ⚡ حفظ سريع
# ============================================================

def _process_media_quick(title: str, media_type: str, folder_path: str,
                          library_id: int, items: list[tuple],
                          collector: ScanCollector) -> Optional[int]:
    folder_path = normalize_path(folder_path)
    existing = MediaModel.get_by_folder(folder_path)

    if existing:
        media_id = existing["id"]
        existing_library_id = existing.get("library_id")

        if existing_library_id != library_id:
            MediaModel.update(media_id, library_id=library_id)
            collector.add_relinked(
                media_id=media_id,
                title=existing["title"],
                old_library_id=existing_library_id,
            )

        before_count = ItemModel.count_by_media(media_id)
        ItemModel.create_many(media_id, items)
        after_count = ItemModel.count_by_media(media_id)

        new_episodes = after_count - before_count
        if new_episodes > 0 and media_type == "series":
            collector.add_episodes(media_id=media_id, title=existing["title"], count=new_episodes)
            _touch_media_added_at(media_id)
        return media_id

    # وسائط جديدة
    local_poster = None
    if os.path.isdir(folder_path):
        local_poster = find_local_poster(folder_path)
    else:
        local_poster = find_local_poster(os.path.dirname(folder_path))

    cover_image = None
    local_poster_path = None
    poster_source = "tmdb"

    if local_poster:
        safe_name = re.sub(r"[^\w\-]", "_", title).strip("_") or "media"
        cover_image = copy_local_image(local_poster, "poster", f"{safe_name}_local")
        local_poster_path = local_poster
        if cover_image:
            poster_source = "local"

    media_id = MediaModel.create(
        title=title,
        media_type=media_type,
        folder_path=folder_path,
        library_id=library_id,
        cover_image=cover_image,
        backdrop_image=None,
        logo_image=None,
        local_poster_path=local_poster_path,
        poster_source=poster_source,
        summary=None,
        year=None,
        rating="0.0",
        tmdb_id=None,
        metadata_status="pending",
    )

    ItemModel.create_many(media_id, items)

    if media_type == "movie":
        collector.add_movie(media_id, title)
    elif media_type == "series":
        collector.add_series(media_id, title)

    status = "📸 محلي" if local_poster_path else "⚪ بدون"
    logger.info(f"{Colors.GREEN}⚡ {title} ({status}){Colors.RESET}")

    return media_id


# ============================================================
# 🎯 مسح مسار واحد
# ============================================================

def _quick_scan_single_path(path: str, lib_type: str, library_id: int,
                              collector: ScanCollector) -> dict:
    path = normalize_path(path)
    result = {"path": path, "found": 0, "errors": 0}

    if not os.path.exists(path) or not os.path.isdir(path):
        return result

    try:
        entries = sorted(os.listdir(path))
    except OSError as exc:
        logger.error(f"{Colors.RED}❌ تعذّر قراءة {path}: {exc}{Colors.RESET}")
        return result

    for entry in entries:
        try:
            if lib_type == "movie":
                if _scan_movie_entry(path, entry, library_id, collector):
                    result["found"] += 1
            elif lib_type == "series":
                if _scan_series_entry(path, entry, library_id, collector):
                    result["found"] += 1
        except Exception as exc:
            result["errors"] += 1
            logger.error(f"{Colors.RED}❌ خطأ في «{entry}»: {exc}{Colors.RESET}")

    return result


# ============================================================
# 🎯 Quick Scan لمكتبة
# ============================================================

def quick_scan_library(library: dict, progress_callback=None,
                        create_notification: bool = True) -> dict:
    lib_id = library["id"]
    lib_name = library["name"]
    lib_type = library["type"]

    stats = {
        "library_id": lib_id,
        "name": lib_name,
        "type": lib_type,
        "paths_scanned": 0,
        "added_media": 0,
        "relinked_media": 0,
        "errors": 0,
        "path_details": [],
        "new_items": {},
        "new_media_ids": [],   # ✅ v3.2
    }

    paths = LibraryPathModel.get_path_strings(lib_id)
    if not paths and library.get("path"):
        paths = [library["path"]]
    if not paths:
        return stats

    logger.info(f"{Colors.BOLD}⚡ Quick Scan «{lib_name}» — {len(paths)} مسار{Colors.RESET}")

    collector = ScanCollector(lib_id)
    before_media = MediaModel.count_by_type()

    for idx, path in enumerate(paths, start=1):
        if progress_callback:
            progress_callback(current=idx - 1, total=len(paths), message=f"مسح {idx}/{len(paths)}")
        logger.info(f"{Colors.CYAN}  [{idx}/{len(paths)}] 📂 {path}{Colors.RESET}")
        path_result = _quick_scan_single_path(path, lib_type, lib_id, collector)
        stats["paths_scanned"] += 1
        stats["errors"] += path_result["errors"]
        stats["path_details"].append(path_result)

    after_media = MediaModel.count_by_type()
    stats["added_media"] = (after_media["movie"] + after_media["series"]) - (before_media["movie"] + before_media["series"])

    summary = collector.summary()
    stats["new_items"] = summary
    stats["relinked_media"] = summary["relinked"]

    # ✅ v3.2: قائمة معرفات الوسائط الجديدة
    stats["new_media_ids"] = collector.get_new_media_ids()

    logger.info(
        f"{Colors.GREEN}⚡ اكتمل «{lib_name}» — "
        f"أفلام: {summary['movies']}, "
        f"مسلسلات: {summary['series']}, "
        f"حلقات جديدة: {summary['episodes_updates']}, "
        f"إعادة ربط: {summary['relinked']}, "
        f"new_media_ids: {len(stats['new_media_ids'])}"
        f"{Colors.RESET}"
    )

    has_new_content = bool(collector.new_movies or collector.new_series or collector.new_episodes)

    if create_notification and has_new_content:
        notifications_enabled = get_setting_bool("notifications_enabled", True)
        if notifications_enabled:
            try:
                notification_id = NotificationModel.create_from_scan(
                    library_id=lib_id,
                    new_movies=collector.new_movies,
                    new_series=collector.new_series,
                    new_episodes=list(collector.new_episodes.values()),
                )
                if notification_id:
                    logger.info(f"{Colors.GREEN}🔔 إشعار جديد: {notification_id}{Colors.RESET}")
                    stats["notification_id"] = notification_id
            except Exception as exc:
                logger.error(f"{Colors.RED}❌ فشل إنشاء إشعار: {exc}{Colors.RESET}")

    try:
        from core.monitor import get_folder_fingerprint
        conn = get_db_connection()
        cursor = conn.cursor()
        for path_info in LibraryPathModel.get_paths(lib_id):
            fp = get_folder_fingerprint(path_info["path"], max_seconds=30)
            if fp["valid"]:
                cursor.execute("""
                    UPDATE library_paths
                    SET size_bytes = ?, file_count = ?, last_checked = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (fp["size_bytes"], fp["file_count"], path_info["id"]))
        cursor.close()
        logger.debug(f"✅ fingerprint محدَّث لـ «{lib_name}» بعد Quick Scan")
    except Exception as exc:
        logger.warning(f"⚠️ فشل تحديث fingerprint: {exc}")

    return stats


def quick_scan_library_by_id(library_id: int, progress_callback=None,
                               create_notification: bool = True) -> Optional[dict]:
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return None
    return quick_scan_library(lib, progress_callback=progress_callback, create_notification=create_notification)


# ============================================================
# 🎯 حفظ ميتا المواسم وتحميل صورها بأمان
# ============================================================

def _save_seasons_metadata(media_id: int, tmdb_id: str, language: str = "ar") -> None:
    if not tmdb_id:
        return

    try:
        seasons_meta = fetch_seasons_metadata(str(tmdb_id), language=language)
    except TypeError:
        seasons_meta = fetch_seasons_metadata(str(tmdb_id))

    if not seasons_meta:
        logger.info(f"ℹ️ [seasons] لا توجد بيانات مواسم من TMDB لـ media_id={media_id} (tmdb_id={tmdb_id})")
        return

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        for season_num, s_data in seasons_meta.items():
            season_poster = None
            poster_path = s_data.get("poster_path") if isinstance(s_data, dict) else None

            if poster_path:
                img_url = f"{TMDB_IMAGE_BASE}{poster_path}"
                safe_name = f"season_{media_id}_{season_num}"
                try:
                    downloaded = download_image(img_url, "poster", safe_name)
                    if downloaded:
                        expected_disk_path = os.path.join("data", "cache", downloaded)
                        if os.path.exists(expected_disk_path):
                            season_poster = downloaded
                            logger.debug(
                                f"🖼️ [seasons] تم حفظ بوستر الموسم S{season_num} لـ media_id={media_id}: {downloaded}"
                            )
                        else:
                            logger.warning(
                                f"⚠️ [seasons] download_image أعاد «{downloaded}» لكن الملف غير موجود على القرص ({expected_disk_path}) "
                                f"لـ media_id={media_id} S{season_num}"
                            )
                    else:
                        logger.warning(
                            f"⚠️ [seasons] فشل تحميل بوستر الموسم S{season_num} لـ media_id={media_id} من {img_url}"
                        )
                except Exception as exc:
                    logger.warning(
                        f"⚠️ [seasons] استثناء أثناء تحميل بوستر الموسم S{season_num} لـ media_id={media_id} ({img_url}): {exc}"
                    )
            else:
                logger.info(f"ℹ️ [seasons] لا يوجد poster_path للموسم S{season_num} (media_id={media_id})")

            season_json = json.dumps({
                "poster": season_poster,
                "overview": s_data.get("overview", "") if isinstance(s_data, dict) else "",
                "name": s_data.get("name", "") if isinstance(s_data, dict) else "",
            }, ensure_ascii=False)

            cursor.execute("""
                UPDATE items SET season_metadata = ?
                WHERE media_id = ? AND season_number = ?
            """, (season_json, media_id, season_num))
    finally:
        cursor.close()


# ============================================================
# 🎯 الحفظ الفعلي للميتا
# ============================================================

def _save_media_metadata(media_id: int, media: dict, meta: dict, language: str = "ar") -> bool:
    try:
        # ✅ إجبار مسح البوستر القديم إذا لم يجلب TMDB جديداً
        new_cover = meta.get("cover_image")
        new_poster_source = "tmdb"

        if not new_cover and meta.get("_poster_source") == "local":
            new_cover = meta.get("cover_image")
            new_poster_source = "local"

        MediaModel.update_metadata(
            media_id=media_id,
            title=meta.get("title", media.get("title")),
            original_title=meta.get("original_title", ""),
            cover_image=new_cover,
            backdrop_image=meta.get("backdrop_image"),
            logo_image=meta.get("logo_image"),
            summary=meta.get("summary", ""),
            year=meta.get("year", ""),
            rating=meta.get("rating", "0.0"),
            tmdb_id=meta.get("tmdb_id", ""),
            metadata_status="completed",
            tagline=meta.get("tagline", ""),
            runtime=meta.get("runtime", 0),
            genres=json.dumps(meta.get("genres", []), ensure_ascii=False),
        )

        try:
            MediaModel.update(media_id=media_id, poster_source=new_poster_source)
        except Exception:
            pass

        ActorModel.delete_by_media(media_id)
        if meta.get("actors"):
            ActorModel.create_many(media_id, meta["actors"])

        # حفظ المواسم مباشرة
        if media.get("type") == "series" and meta.get("tmdb_id"):
            _save_seasons_metadata(media_id=media_id, tmdb_id=meta["tmdb_id"], language=language)

        return True
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل حفظ الميتا: {exc}{Colors.RESET}")
        return False


def update_metadata_for_library(
    library_id: int,
    progress_callback=None,
    only_pending: bool = True,
    statuses: list = None,
    force: bool = False,
    media_id: int = None,
    media_ids: list = None,   # ✅ v3.2
) -> dict:
    """
    تحديث الميتا لمكتبة.

    ✅ v3.2:
    - media_ids: تحديث وسائط محددة فقط (يتجاهل force و statuses).
    - media_id: توافق خلفي.
    """
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return {"error": "مكتبة غير موجودة"}

    # ─── تحديد القائمة المستهدفة ───
    target_ids = None
    if media_ids:
        target_ids = [int(x) for x in media_ids if x]
    elif media_id:
        target_ids = [int(media_id)]

    if target_ids is not None:
        # ✅ تحديث وسائط محددة فقط — نتجاهل force/statuses
        medias = MediaModel.get_by_ids(target_ids)
        if not medias:
            # fallback يدوي
            medias = []
            for mid in target_ids:
                m = MediaModel.get_by_id(mid)
                if m:
                    medias.append(m)
    elif force:
        medias = MediaModel.get_all(library_id=library_id)
    elif statuses:
        medias = MediaModel.get_by_statuses(statuses, library_id=library_id)
    elif only_pending:
        medias = MediaModel.get_by_statuses(["pending", "failed"], library_id=library_id)
    else:
        medias = MediaModel.get_all(library_id=library_id)

    stats = {
        "library_id": library_id,
        "total": len(medias),
        "updated": 0,
        "failed": 0,
        "skipped": 0,
        "targeted": target_ids is not None,
    }

    if not medias:
        return stats

    total_count = len(medias)
    logger.info(
        f"{Colors.BOLD}🔄 تحديث «{lib['name']}» — {total_count} وسائط"
        f"{' (مستهدفة)' if target_ids is not None else ''}{Colors.RESET}"
    )

    language = lib.get("language", "ar")

    for idx, media in enumerate(medias, start=1):
        try:
            title = media["title"]
            m_id = media["id"]

            if progress_callback:
                progress_callback(
                    current=idx - 1,
                    total=total_count,
                    message=f"معالجة {idx}/{total_count}",
                    current_title=title,
                )

            logger.info(
                f"{Colors.CYAN}🎬 [{idx}/{total_count}] جاري جلب: "
                f"«{title}» (ID: {m_id}){Colors.RESET}"
            )

            MediaModel.mark_metadata_in_progress(m_id)
            meta = fetch_metadata(
                title=title,
                media_type=media["type"],
                language=language,
                folder_path=media.get("folder_path"),
            )

            if not meta["found"]:
                logger.warning(
                    f"{Colors.YELLOW}  ❌ فشل: «{title}» — "
                    f"لم يتم العثور عليه في TMDB{Colors.RESET}"
                )
                MediaModel.mark_metadata_failed(m_id)
                stats["failed"] += 1
                continue

            if _save_media_metadata(m_id, media, meta, language=language):
                logger.info(
                    f"{Colors.GREEN}  ✅ نجح: «{title}» "
                    f"(TMDB: {meta.get('tmdb_id')}){Colors.RESET}"
                )
                stats["updated"] += 1
            else:
                logger.warning(
                    f"{Colors.RED}  ❌ فشل: «{title}» — "
                    f"فشل الحفظ في قاعدة البيانات{Colors.RESET}"
                )
                stats["failed"] += 1

        except Exception as exc:
            stats["failed"] += 1
            try:
                MediaModel.mark_metadata_failed(media["id"])
            except Exception:
                pass
            logger.error(
                f"{Colors.RED}  ❌ خطأ غير متوقع في "
                f"«{media.get('title', '?')}»: {exc}{Colors.RESET}"
            )

    if progress_callback:
        progress_callback(
            current=total_count,
            total=total_count,
            message="اكتمل",
            current_title=None,
        )

    log_activity(
        "update_metadata",
        f"مكتبة: {lib['name']}, محدّث: {stats['updated']}, "
        f"فشل: {stats['failed']}, targeted={stats['targeted']}",
    )
    return stats


def update_missing_metadata_for_library(library_id: int, progress_callback=None) -> dict:
    return update_metadata_for_library(library_id, progress_callback, force=False)


def refresh_metadata_for_library(library_id: int) -> dict:
    return update_metadata_for_library(library_id, progress_callback=None, force=True)


def update_single_media_metadata(media_id: int, new_title: str = None,
                                    tmdb_id: str = None, language: str = "ar") -> dict:
    return apply_metadata_to_media(
        media_id=media_id,
        title=new_title,
        language=language,
        tmdb_id=tmdb_id,
    )


def update_single_media_metadata_v2(media_id: int, new_title: str = None,
                                      tmdb_id: str = None, language: str = None) -> dict:
    """
    ✅ PATCH_METADATA_ASYNC_V1:
    تحديث وسائط واحدة — نسخة موحّدة بدون تكرار fetch_metadata.

    - تحفظ الميتا مرة واحدة فقط.
    - تحفظ المواسم عبر helper مستقل يقرأ من نفس fetch.
    """
    media = MediaModel.get_by_id(media_id)
    if not media:
        return {"success": False, "media_id": media_id, "message": "غير موجودة"}

    # لغة المكتبة إن لم تُمرَّر
    if language is None and media.get("library_id"):
        lib = LibraryModel.get_by_id(media["library_id"])
        if lib:
            language = lib.get("language", "ar")
    if language is None:
        language = "ar"

    # لو مرّرنا tmdb_id صريح، ثبّته أولاً (حتى لا يغيّره البحث)
    if tmdb_id:
        try:
            MediaModel.update(media_id, tmdb_id=tmdb_id)
            media["tmdb_id"] = tmdb_id
        except Exception:
            pass

    # ─── الجلب الوحيد (يدعم AI + البحث) ───
    meta = fetch_metadata(
        title=new_title or media["title"],
        media_type=media["type"],
        language=language,
        folder_path=media.get("folder_path"),
        tmdb_id=tmdb_id or media.get("tmdb_id"),
    )

    if not meta.get("found"):
        MediaModel.mark_metadata_failed(media_id)
        return {
            "success": False,
            "media_id": media_id,
            "message": meta.get("error") or "لم يُعثر عليه",
        }

    # احترم user_title إن وُجد
    user_title = media.get("user_title")
    if user_title:
        meta["title"] = user_title

    # ─── الحفظ (مرة واحدة) ───
    if not _save_media_metadata(media_id, media, meta, language=language):
        MediaModel.mark_metadata_failed(media_id)
        return {
            "success": False,
            "media_id": media_id,
            "message": "فشل حفظ الميتا",
        }

    return {
        "success": True,
        "media_id": media_id,
        "message": "تم التحديث",
        "tmdb_id": meta.get("tmdb_id"),
    }


def scan_all_libraries_quick(progress_callback=None) -> dict:
    libraries = LibraryModel.get_all()
    if not libraries:
        return {"libraries": [], "total_media": 0, "total_errors": 0}

    results = []
    total_media = 0
    total_errors = 0

    for idx, lib in enumerate(libraries, start=1):
        logger.info(f"\n{Colors.CYAN}[{idx}/{len(libraries)}] «{lib['name']}»{Colors.RESET}")
        stats = quick_scan_library(lib)
        results.append(stats)
        total_media += stats["added_media"]
        total_errors += stats["errors"]

    log_activity("scan_all_quick", f"مكتبات: {len(libraries)}, وسائط: {total_media}")
    return {"libraries": results, "total_media": total_media, "total_errors": total_errors}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    print(f"{Colors.GREEN}✅ الماسح v4.4 جاهز{Colors.RESET}")