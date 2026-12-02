"""
📊 MizPlex — النماذج (Models)
==============================
- كل عمليات CRUD
- ApiTokenModel, DeviceModel, DeviceActivityModel
- NotificationModel
- LibraryModel.get_recently_updated
- MediaModel.search (بحث محسّن)
- DeviceModel.clear_watching_state (مسح حالة المشاهدة)
- MediaModel.approve_metadata (فك التعليق بدون TMDB)

🆕 v2.2:
- ✅ v3.2: إضافة MediaModel.get_by_ids() لجلب وسائط محددة
- ✅ v3.2: get_by_statuses ترتّب بالأحدث (added_at DESC)

🆕 v2.5 (إصلاح جذري للبوسترات القديمة):
- ✅ MediaModel.update_metadata(): تنظيف تلقائي للبوسترات عند تغيير TMDB ID
  * poster_source → 'tmdb'
  * custom_poster_path → NULL
  * local_poster_path → NULL
  * حذف الملفات القديمة من cache/ على القرص
- ✅ إضافة دالة _delete_cached_images() مساعدة
"""

import json
import secrets
import sqlite3
import logging
from datetime import datetime
from typing import Optional

from core.database import get_db_connection, log_activity
from config import Colors

logger = logging.getLogger("mizplex.models")


# ============================================================
# 📚 LibraryModel
# ============================================================

class LibraryModel:

    @staticmethod
    def get_all() -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM libraries ORDER BY added_at DESC")
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        for lib in rows:
            lib["paths"] = LibraryPathModel.get_paths(lib["id"])
        return rows

    @staticmethod
    def get_by_id(library_id: int) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM libraries WHERE id = ?", (library_id,))
        row = cursor.fetchone()
        cursor.close()
        if not row:
            return None
        lib = dict(row)
        lib["paths"] = LibraryPathModel.get_paths(library_id)
        return lib

    @staticmethod
    def get_by_path(path: str) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT libraries.* FROM libraries
            LEFT JOIN library_paths ON library_paths.library_id = libraries.id
            WHERE libraries.path = ? OR library_paths.path = ?
            LIMIT 1
        """, (path, path))
        row = cursor.fetchone()
        cursor.close()
        if not row:
            return None
        lib = dict(row)
        lib["paths"] = LibraryPathModel.get_paths(lib["id"])
        return lib

    @staticmethod
    def create(name: str, path: str, lib_type: str,
               language: str = "ar", additional_paths: list = None) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "INSERT INTO libraries (name, path, type, language) VALUES (?, ?, ?, ?)",
                (name, path, lib_type, language))
            library_id = cursor.lastrowid
            cursor.execute(
                "INSERT INTO library_paths (library_id, path) VALUES (?, ?)",
                (library_id, path))
            if additional_paths:
                for extra in additional_paths:
                    if extra and extra != path:
                        cursor.execute(
                            "INSERT OR IGNORE INTO library_paths (library_id, path) VALUES (?, ?)",
                            (library_id, extra))
        finally:
            cursor.close()
        log_activity("library_create", f"{name} ({lib_type}) → {path}")
        return library_id

    @staticmethod
    def update(library_id: int, name: str = None, path: str = None,
               language: str = None) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        fields = []
        values = []
        if name is not None:
            fields.append("name = ?")
            values.append(name)
        if path is not None:
            fields.append("path = ?")
            values.append(path)
        if language is not None:
            fields.append("language = ?")
            values.append(language)
        if not fields:
            cursor.close()
            return False
        values.append(library_id)
        cursor.execute(f"UPDATE libraries SET {', '.join(fields)} WHERE id = ?", values)
        cursor.close()
        log_activity("library_update", f"id={library_id}")
        return True

    @staticmethod
    def delete(library_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM libraries WHERE id = ?", (library_id,))
        cursor.close()
        log_activity("library_delete", f"id={library_id}")
        return True

    @staticmethod
    def get_stats(library_id: int) -> dict:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute(
            "SELECT COUNT(*) AS c FROM media WHERE library_id = ? AND type = 'movie'",
            (library_id,))
        movies_count = cursor.fetchone()["c"]

        cursor.execute(
            "SELECT COUNT(*) AS c FROM media WHERE library_id = ? AND type = 'series'",
            (library_id,))
        series_count = cursor.fetchone()["c"]

        cursor.execute("""
            SELECT COUNT(DISTINCT items.season_number) AS c
            FROM items JOIN media ON media.id = items.media_id
            WHERE media.library_id = ? AND media.type = 'series'
        """, (library_id,))
        seasons_count = cursor.fetchone()["c"] or 0

        cursor.execute("""
            SELECT COUNT(*) AS c FROM items
            JOIN media ON media.id = items.media_id
            WHERE media.library_id = ?
        """, (library_id,))
        episodes_count = cursor.fetchone()["c"]

        cursor.execute(
            "SELECT COUNT(*) AS c FROM library_paths WHERE library_id = ?",
            (library_id,))
        paths_count = cursor.fetchone()["c"]

        cursor.execute("""
            SELECT 
                SUM(CASE WHEN metadata_status = 'completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN metadata_status = 'pending' THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN metadata_status = 'failed' THEN 1 ELSE 0 END) AS failed,
                COUNT(*) AS total
            FROM media WHERE library_id = ?
        """, (library_id,))
        row = cursor.fetchone()

        cursor.close()

        return {
            "movies": movies_count,
            "series": series_count,
            "seasons": seasons_count,
            "episodes": episodes_count,
            "total": movies_count + series_count,
            "paths": paths_count,
            "metadata_completed": row["completed"] or 0,
            "metadata_pending": row["pending"] or 0,
            "metadata_failed": row["failed"] or 0,
        }

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM libraries")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def get_recently_updated(limit_per_library: int = 10) -> list[dict]:
        """جلب المكتبات مرتبة حسب آخر إضافة محتوى."""
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                SELECT 
                    libraries.id,
                    libraries.name,
                    libraries.type,
                    libraries.language,
                    MAX(items.added_at) AS last_added,
                    COUNT(DISTINCT media.id) AS media_count
                FROM libraries
                LEFT JOIN media ON media.library_id = libraries.id
                LEFT JOIN items ON items.media_id = media.id
                GROUP BY libraries.id
                HAVING media_count > 0
                ORDER BY last_added DESC, libraries.id ASC
            """)

            libraries = [dict(row) for row in cursor.fetchall()]

            for lib in libraries:
                cursor.execute("""
                    SELECT 
                        media.id,
                        media.title,
                        media.user_title,
                        media.type,
                        media.year,
                        media.rating,
                        media.cover_image,
                        media.backdrop_image,
                        media.local_poster_path,
                        media.custom_poster_path,
                        media.poster_source,
                        media.summary,
                        media.tmdb_id,
                        MAX(items.added_at) AS added_at
                    FROM media
                    LEFT JOIN items ON items.media_id = media.id
                    WHERE media.library_id = ?
                    GROUP BY media.id
                    ORDER BY added_at DESC, media.id DESC
                    LIMIT ?
                """, (lib["id"], limit_per_library))

                media_list = [dict(row) for row in cursor.fetchall()]

                for media in media_list:
                    if media["type"] == "series":
                        cursor.execute("""
                            SELECT 
                                COUNT(DISTINCT season_number) AS seasons,
                                COUNT(*) AS episodes
                            FROM items
                            WHERE media_id = ?
                        """, (media["id"],))
                        row = cursor.fetchone()
                        media["seasons_count"] = row["seasons"] or 0
                        media["episodes_count"] = row["episodes"] or 0
                    else:
                        media["seasons_count"] = 0
                        media["episodes_count"] = 1

                lib["latest_media"] = media_list
                lib["last_added"] = lib.get("last_added")

            return libraries

        finally:
            cursor.close()


# ============================================================
# 📁 LibraryPathModel
# ============================================================

class LibraryPathModel:

    @staticmethod
    def get_paths(library_id: int) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM library_paths WHERE library_id = ? ORDER BY id ASC",
            (library_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_path_strings(library_id: int) -> list[str]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT path FROM library_paths WHERE library_id = ? ORDER BY id ASC",
            (library_id,))
        paths = [r["path"] for r in cursor.fetchall()]
        cursor.close()
        return paths

    @staticmethod
    def get_all_with_libraries() -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT lp.*, l.name AS library_name, l.type AS library_type
            FROM library_paths lp JOIN libraries l ON l.id = lp.library_id
        """)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def add(library_id: int, path: str) -> Optional[int]:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "INSERT OR IGNORE INTO library_paths (library_id, path) VALUES (?, ?)",
                (library_id, path))
            return cursor.lastrowid if cursor.rowcount > 0 else None
        finally:
            cursor.close()

    @staticmethod
    def remove(path_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM library_paths WHERE id = ?", (path_id,))
        cursor.close()
        return True

    @staticmethod
    def remove_by_path(library_id: int, path: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM library_paths WHERE library_id = ? AND path = ?",
            (library_id, path))
        cursor.close()
        return True

    @staticmethod
    def replace_all(library_id: int, paths: list[str]) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM library_paths WHERE library_id = ?", (library_id,))
            count = 0
            for path in paths:
                if path:
                    cursor.execute(
                        "INSERT OR IGNORE INTO library_paths (library_id, path) VALUES (?, ?)",
                        (library_id, path))
                    if cursor.rowcount > 0:
                        count += 1
            if paths:
                cursor.execute(
                    "UPDATE libraries SET path = ? WHERE id = ?",
                    (paths[0], library_id))
            return count
        finally:
            cursor.close()

    @staticmethod
    def count_by_library(library_id: int) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) AS c FROM library_paths WHERE library_id = ?",
            (library_id,))
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def update_fingerprint(path_id: int, size_bytes: int, file_count: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE library_paths
            SET size_bytes = ?, file_count = ?, last_checked = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (size_bytes, file_count, path_id))
        cursor.close()
        return True


# ============================================================
# 🧹 v2.5: أدوات مساعدة لتنظيف الكاش
# ============================================================

def _delete_cached_images(*relative_paths):
    """
    🆕 v2.5: حذف صور من cache/ (posters/backdrops/logos) بشكل آمن.

    Args:
        *relative_paths: مسارات نسبية مثل "posters/xxx.jpg"

    - لا يرفع استثناء إذا فشل الحذف (يسجّل warning فقط).
    - يتجاهل None والقيم الفارغة.
    """
    from config import CACHE_DIR
    from pathlib import Path

    for rel in relative_paths:
        if not rel:
            continue
        try:
            full = Path(CACHE_DIR) / rel
            if full.exists() and full.is_file():
                full.unlink()
                logger.debug(f"🗑️ حذف صورة قديمة: {rel}")
        except OSError as exc:
            logger.warning(f"⚠️ فشل حذف {rel}: {exc}")


# ============================================================
# 🎬 MediaModel
# ============================================================

class MediaModel:

    @staticmethod
    def search(query: str, limit: int = 30) -> list[dict]:
        """بحث محسّن في الوسائط."""
        if not query or not query.strip():
            return []

        query = query.strip()
        search_pattern = f"%{query}%"
        prefix_pattern = f"{query}%"

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                SELECT id, title, original_title, user_title,
                       type, year, rating, cover_image, backdrop_image,
                       logo_image, summary, tmdb_id, metadata_status,
                       added_at, local_poster_path, custom_poster_path,
                       poster_source, library_id
                FROM media
                WHERE title LIKE ?
                   OR original_title LIKE ?
                   OR user_title LIKE ?
                ORDER BY
                    CASE
                        WHEN title LIKE ? THEN 1
                        WHEN original_title LIKE ? THEN 2
                        ELSE 3
                    END,
                    title ASC
                LIMIT ?
            """, (
                search_pattern, search_pattern, search_pattern,
                prefix_pattern, prefix_pattern,
                limit
            ))

            rows = [dict(r) for r in cursor.fetchall()]

            logger.info(
                f"{Colors.CYAN}🔍 بحث «{query}»: "
                f"{len(rows)} نتيجة{Colors.RESET}"
            )

            return rows

        finally:
            cursor.close()

    @staticmethod
    def get_all(media_type: str = None, library_id: int = None,
                limit: int = None) -> list[dict]:
        """جلب كل الوسائط — مع latest_item_added_at."""
        conn = get_db_connection()
        cursor = conn.cursor()

        query = """
            SELECT 
                media.*,
                COALESCE(MAX(items.added_at), media.added_at) AS latest_item_added_at
            FROM media
            LEFT JOIN items ON items.media_id = media.id
            WHERE 1=1
        """
        params = []

        if media_type:
            query += " AND media.type = ?"
            params.append(media_type)
        if library_id:
            query += " AND media.library_id = ?"
            params.append(library_id)

        query += " GROUP BY media.id"
        query += " ORDER BY latest_item_added_at DESC, media.id DESC"

        if limit:
            query += " LIMIT ?"
            params.append(limit)

        cursor.execute(query, params)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_by_id(media_id: int) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM media WHERE id = ?", (media_id,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    # ═══════════════════════════════════════════════════════════
    # ✅ v3.2: جلب وسائط محددة بمعرفاتها
    # ═══════════════════════════════════════════════════════════

    @staticmethod
    def get_by_ids(media_ids: list) -> list[dict]:
        """
        ✅ v3.2: جلب وسائط محددة بمعرفاتها.

        Args:
            media_ids: قائمة معرفات (int أو str قابلة للتحويل)

        Returns:
            list[dict] — بنفس ترتيب media_ids (مع تجاهل غير الموجود)
        """
        if not media_ids:
            return []

        # تنظيف
        clean_ids = []
        for x in media_ids:
            try:
                clean_ids.append(int(x))
            except (TypeError, ValueError):
                continue

        if not clean_ids:
            return []

        # إزالة التكرار مع الحفاظ على الترتيب
        seen = set()
        unique_ids = []
        for mid in clean_ids:
            if mid not in seen:
                seen.add(mid)
                unique_ids.append(mid)

        placeholders = ",".join("?" * len(unique_ids))
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"SELECT * FROM media WHERE id IN ({placeholders})",
                unique_ids,
            )
            rows = {dict(r)["id"]: dict(r) for r in cursor.fetchall()}
            return [rows[mid] for mid in unique_ids if mid in rows]
        finally:
            cursor.close()

    @staticmethod
    def get_by_folder(folder_path: str) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM media WHERE folder_path = ?", (folder_path,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_tmdb(tmdb_id: str, media_type: str = None) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        if media_type:
            cursor.execute(
                "SELECT * FROM media WHERE tmdb_id = ? AND type = ?",
                (tmdb_id, media_type))
        else:
            cursor.execute("SELECT * FROM media WHERE tmdb_id = ?", (tmdb_id,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_metadata_status(status: str, library_id: int = None,
                                limit: int = None) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        query = "SELECT * FROM media WHERE metadata_status = ?"
        params = [status]
        if library_id:
            query += " AND library_id = ?"
            params.append(library_id)
        query += " ORDER BY added_at DESC, id DESC"
        if limit:
            query += " LIMIT ?"
            params.append(limit)
        cursor.execute(query, params)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_pending_metadata(library_id: int = None, limit: int = None) -> list[dict]:
        return MediaModel.get_by_metadata_status("pending", library_id, limit)

    @staticmethod
    def get_by_statuses(statuses: list, library_id: int = None,
                         limit: int = None) -> list[dict]:
        """
        ✅ v3.2: جلب الوسائط بحالات متعددة — مرتبة بالأحدث (added_at DESC).

        التغيير: كان ORDER BY added_at ASC (الأقدم أولاً) → الآن DESC.
        """
        if not statuses:
            return []

        conn = get_db_connection()
        cursor = conn.cursor()

        placeholders = ",".join("?" * len(statuses))
        query = f"SELECT * FROM media WHERE metadata_status IN ({placeholders})"
        params = list(statuses)

        if library_id:
            query += " AND library_id = ?"
            params.append(library_id)

        # ✅ v3.2: الأحدث أولاً (كان ASC سابقاً)
        query += " ORDER BY added_at DESC, id DESC"

        if limit:
            query += " LIMIT ?"
            params.append(limit)

        cursor.execute(query, params)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def count_by_metadata_status(library_id: int = None) -> dict:
        conn = get_db_connection()
        cursor = conn.cursor()
        if library_id:
            cursor.execute("""
                SELECT metadata_status, COUNT(*) AS c FROM media
                WHERE library_id = ? GROUP BY metadata_status
            """, (library_id,))
        else:
            cursor.execute("""
                SELECT metadata_status, COUNT(*) AS c FROM media
                GROUP BY metadata_status
            """)
        result = {"pending": 0, "completed": 0, "failed": 0,
                  "in_progress": 0, "manual": 0, "skipped": 0}
        for row in cursor.fetchall():
            status = row["metadata_status"] or "pending"
            result[status] = row["c"]
        cursor.close()
        return result

    @staticmethod
    def mark_metadata_in_progress(media_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE media SET metadata_status = 'in_progress',
                metadata_updated_at = CURRENT_TIMESTAMP WHERE id = ?
        """, (media_id,))
        cursor.close()
        return True

    @staticmethod
    def mark_metadata_failed(media_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE media SET metadata_status = 'failed',
                metadata_updated_at = CURRENT_TIMESTAMP WHERE id = ?
        """, (media_id,))
        cursor.close()
        return True

    @staticmethod
    def approve_metadata(media_id: int) -> bool:
        """اعتماد الميتا الحالية بدون TMDB."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE media
                SET metadata_status = 'completed',
                    metadata_updated_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (media_id,))

            logger.info(
                f"{Colors.GREEN}✅ اعتماد الميتا: media_id={media_id}{Colors.RESET}"
            )
            log_activity("media_approve_metadata", f"id={media_id}")
            return True
        finally:
            cursor.close()

    @staticmethod
    def set_user_title(media_id: int, user_title: str) -> bool:
        """تعيين user_title (اسم مخصص)."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            value = None
            if user_title:
                value = str(user_title).strip() or None

            cursor.execute(
                "UPDATE media SET user_title = ? WHERE id = ?",
                (value, media_id))
            return True
        finally:
            cursor.close()

    @staticmethod
    def set_local_poster(media_id: int, local_path: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE media SET local_poster_path = ? WHERE id = ?",
            (local_path, media_id))
        cursor.close()
        return True

    @staticmethod
    def set_custom_poster(media_id: int, custom_path: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE media SET custom_poster_path = ? WHERE id = ?",
            (custom_path, media_id))
        cursor.close()
        return True

    @staticmethod
    def create(title: str, media_type: str, folder_path: str,
               library_id: int = None, cover_image: str = None,
               backdrop_image: str = None, logo_image: str = None,
               local_poster_path: str = None, poster_source: str = "tmdb",
               summary: str = None, year: str = None,
               rating: str = "0.0", tmdb_id: str = None,
               metadata_status: str = "pending",
               tagline: str = None,
               runtime: int = 0,
               genres: str = None) -> int:
        import time

        conn = get_db_connection()
        cursor = conn.cursor()

        # حماية من تعارض المسارات (UNIQUE constraint)
        try:
            cursor.execute("""
                INSERT INTO media 
                (title, type, folder_path, library_id, cover_image, backdrop_image, 
                 logo_image, local_poster_path, poster_source, summary, year, rating, 
                 tmdb_id, metadata_status, tagline, runtime, genres)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (title, media_type, folder_path, library_id,
                  cover_image, backdrop_image, logo_image,
                  local_poster_path, poster_source,
                  summary, year, rating, tmdb_id, metadata_status,
                  tagline, runtime, genres))
        except Exception as e:
            if "UNIQUE constraint failed" in str(e):
                folder_path = f"{folder_path}_dup_{int(time.time())}"
                logger.warning(
                    f"⚠️ تعارض مسار — استخدام: {folder_path}"
                )
                cursor.execute("""
                    INSERT INTO media 
                    (title, type, folder_path, library_id, cover_image, backdrop_image, 
                     logo_image, local_poster_path, poster_source, summary, year, rating, 
                     tmdb_id, metadata_status, tagline, runtime, genres)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (title, media_type, folder_path, library_id,
                      cover_image, backdrop_image, logo_image,
                      local_poster_path, poster_source,
                      summary, year, rating, tmdb_id, metadata_status,
                      tagline, runtime, genres))
            else:
                cursor.close()
                raise e

        media_id = cursor.lastrowid
        cursor.close()
        return media_id

    @staticmethod
    def update(media_id: int, **kwargs) -> bool:
        if not kwargs:
            return False
        allowed = {
            "title", "original_title", "user_title",
            "cover_image", "backdrop_image", "logo_image",
            "local_poster_path", "custom_poster_path", "poster_source",
            "summary", "year", "rating", "tmdb_id",
            "library_id", "metadata_status",
            "tagline", "runtime", "genres",
        }
        fields = []
        values = []
        for key, value in kwargs.items():
            if key in allowed:
                fields.append(f"{key} = ?")
                values.append(value)
        if not fields:
            return False
        fields.append("updated_at = CURRENT_TIMESTAMP")
        values.append(media_id)
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f"UPDATE media SET {', '.join(fields)} WHERE id = ?", values)
        cursor.close()
        return True

    @staticmethod
    def update_metadata(media_id: int, title: str = None,
                         original_title: str = None,
                         cover_image: str = None,
                         backdrop_image: str = None,
                         logo_image: str = None,
                         summary: str = None, year: str = None,
                         rating: str = None, tmdb_id: str = None,
                         metadata_status: str = "completed",
                         tagline: str = None,
                         runtime: int = None,
                         genres: str = None) -> bool:
        """
        ✅ v2.5: تحديث الميتا + تنظيف البوسترات القديمة عند تغيير TMDB ID.

        التغييرات:
        - عند تغيّر tmdb_id (قيمة فعلية مختلفة):
          * إعادة ضبط poster_source = 'tmdb'
          * مسح custom_poster_path = NULL
          * مسح local_poster_path = NULL
          * حذف البوستر/الخلفية القديمة من cache/ على القرص
        - السبب: منع ظهور البوستر القديم عندما يُدخل المستخدم TMDB ID جديد.
        """
        conn = get_db_connection()
        cursor = conn.cursor()

        # ─── 🆕 v2.5: فحص تغيير TMDB ID قبل التحديث ───
        tmdb_changed = False
        old_cover = None
        old_backdrop = None
        if tmdb_id is not None:
            try:
                cursor.execute(
                    "SELECT tmdb_id, cover_image, backdrop_image "
                    "FROM media WHERE id = ?",
                    (media_id,)
                )
                row = cursor.fetchone()
                if row:
                    old_tmdb = row["tmdb_id"]
                    old_cover = row["cover_image"]
                    old_backdrop = row["backdrop_image"]
                    # تغيّر فعلي في TMDB ID (وليس مجرد تحديث نفس القيمة)
                    if old_tmdb and str(old_tmdb) != str(tmdb_id):
                        tmdb_changed = True
                        logger.info(
                            f"{Colors.CYAN}🔄 TMDB ID تغيّر: "
                            f"{old_tmdb} → {tmdb_id} "
                            f"(media_id={media_id}){Colors.RESET}"
                        )
            except sqlite3.Error as exc:
                logger.warning(f"⚠️ فشل فحص TMDB ID القديم: {exc}")

        fields = []
        values = []
        if title is not None:
            fields.append("title = ?")
            values.append(title)
        if original_title is not None:
            fields.append("original_title = ?")
            values.append(original_title)
        if cover_image is not None:
            fields.append("cover_image = ?")
            values.append(cover_image)
        if backdrop_image is not None:
            fields.append("backdrop_image = ?")
            values.append(backdrop_image)
        if logo_image is not None:
            fields.append("logo_image = ?")
            values.append(logo_image)
        if summary is not None:
            fields.append("summary = ?")
            values.append(summary)
        if year is not None:
            fields.append("year = ?")
            values.append(year)
        if rating is not None:
            fields.append("rating = ?")
            values.append(rating)
        if tmdb_id is not None:
            fields.append("tmdb_id = ?")
            values.append(tmdb_id)
        if tagline is not None:
            fields.append("tagline = ?")
            values.append(tagline)
        if runtime is not None:
            fields.append("runtime = ?")
            values.append(runtime)
        if genres is not None:
            fields.append("genres = ?")
            values.append(genres)

        # ─── 🆕 v2.5: التنظيف الجذري عند تغيير TMDB ID ───
        if tmdb_changed:
            logger.info(
                f"{Colors.YELLOW}🧹 مسح البوسترات القديمة: "
                f"poster_source='tmdb', custom_poster_path=NULL, "
                f"local_poster_path=NULL{Colors.RESET}"
            )
            fields.append("poster_source = ?")
            values.append("tmdb")
            fields.append("custom_poster_path = NULL")
            fields.append("local_poster_path = NULL")

            # 🗑️ احذف الملفات القديمة من القرص (posters/backdrops)
            _delete_cached_images(old_cover, old_backdrop)

        fields.append("metadata_status = ?")
        values.append(metadata_status)
        fields.append("metadata_updated_at = CURRENT_TIMESTAMP")
        fields.append("updated_at = CURRENT_TIMESTAMP")
        values.append(media_id)

        try:
            cursor.execute(
                f"UPDATE media SET {', '.join(fields)} WHERE id = ?",
                values
            )
            conn.commit()
            return True
        except sqlite3.Error as exc:
            logger.error(f"❌ فشل تحديث الميتا: {exc}")
            try:
                conn.rollback()
            except Exception:
                pass
            return False
        finally:
            cursor.close()

    @staticmethod
    def delete(media_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM media WHERE id = ?", (media_id,))
        cursor.close()
        log_activity("media_delete", f"id={media_id}")
        return True

    @staticmethod
    def count_by_type() -> dict:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT type, COUNT(*) AS c FROM media GROUP BY type")
        result = {"movie": 0, "series": 0}
        for row in cursor.fetchall():
            result[row["type"]] = row["c"]
        cursor.close()
        return result

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM media")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count


# ============================================================
# 🎞️ ItemModel
# ============================================================

class ItemModel:

    @staticmethod
    def get_by_media(media_id: int, season: int = None) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        if season is not None:
            cursor.execute("""
                SELECT * FROM items 
                WHERE media_id = ? AND season_number = ?
                ORDER BY episode_number ASC
            """, (media_id, season))
        else:
            cursor.execute("""
                SELECT * FROM items WHERE media_id = ?
                ORDER BY season_number ASC, episode_number ASC
            """, (media_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_by_id(item_id: int) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM items WHERE id = ?", (item_id,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_seasons(media_id: int) -> list[int]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT season_number FROM items
            WHERE media_id = ? ORDER BY season_number ASC
        """, (media_id,))
        seasons = [r["season_number"] for r in cursor.fetchall()]
        cursor.close()
        return seasons

    @staticmethod
    def create_many(media_id: int, items: list[tuple]) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        count = 0
        try:
            for item in items:
                if len(item) != 5:
                    continue
                season, episode, name, path, size = item
                cursor.execute("""
                    INSERT OR IGNORE INTO items
                    (media_id, season_number, episode_number, file_name, file_path, file_size)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (media_id, season, episode, name, path, size))
                if cursor.rowcount > 0:
                    count += 1
        finally:
            cursor.close()
        return count

    @staticmethod
    def delete(item_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM items WHERE id = ?", (item_id,))
        cursor.close()
        return True

    @staticmethod
    def get_all_paths() -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id, file_path FROM items")
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM items")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def count_by_media(media_id: int) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) AS c FROM items WHERE media_id = ?",
            (media_id,))
        count = cursor.fetchone()["c"]
        cursor.close()
        return count


# ============================================================
# 🎭 ActorModel
# ============================================================

class ActorModel:
    """
    🆕 v4.0: نموذج موسّع لدعم صفحة تفاصيل الممثل.

    كل صف في جدول actors يمثّل "دور" (actor role) في وسيط واحد.
    الممثل نفسه قد يظهر في صفوف متعددة (فيلم، مسلسل، ...).

    الدوال التي تخص "الممثل كشخص" (biography, works, stats) تعمل
    بالاسم (name) لأن الاسم هو المفتاح المنطقي الموحّد بين الصفوف.
    """

    # ────────────────────────────────────────────────────────
    # 🔍 قراءة أساسية
    # ────────────────────────────────────────────────────────

    @staticmethod
    def get_by_media(media_id: int) -> list[dict]:
        """جلب كل ممثلي وسيط معيّن مرتبين حسب sort_order."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT * FROM actors WHERE media_id = ?
                ORDER BY sort_order ASC
            """, (media_id,))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def get_by_id(actor_id: int) -> Optional[dict]:
        """
        🆕 جلب ممثل واحد بمعرّفه (صف actor واحد).

        Returns:
            dict أو None
        """
        if not actor_id:
            return None

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT * FROM actors WHERE id = ?", (actor_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            cursor.close()

    @staticmethod
    def get_unique_by_name(name: str) -> Optional[dict]:
        """
        🆕 جلب صف واحد يمثّل الممثل باسمه.

        يُستخدم لجلب biography / birthday / profile_path المخزّنة
        (لأنها مكرّرة عبر كل صفوف الممثل).

        المنطق:
            1. ابحث عن صف يملك biography غير فارغة.
            2. إن لم يوجد، أعِد أحدث صف بالاسم.

        Args:
            name: اسم الممثل (كما هو في DB)

        Returns:
            dict أو None
        """
        if not name or not name.strip():
            return None

        name = name.strip()

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            # أولاً: صف يملك biography
            cursor.execute("""
                SELECT * FROM actors
                WHERE name = ?
                  AND biography IS NOT NULL
                  AND biography != ''
                ORDER BY id ASC LIMIT 1
            """, (name,))
            row = cursor.fetchone()
            if row:
                return dict(row)

            # ثانياً: أي صف بالاسم (الأحدث)
            cursor.execute("""
                SELECT * FROM actors
                WHERE name = ?
                ORDER BY id DESC LIMIT 1
            """, (name,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            cursor.close()

    # ────────────────────────────────────────────────────────
    # 🎬 أعمال + إحصائيات
    # ────────────────────────────────────────────────────────

    @staticmethod
    def get_works(name: str) -> list[dict]:
        """
        🆕 جلب كل أعمال الممثل في السيرفر (JOIN مع media).

        كل عنصر = وسيط واحد + اسم الدور + صورة الممثل في ذلك الوسيط.

        Returns:
            list[dict] — كل dict يحتوي:
                actor_id, character_name, actor_image,
                media_id, title, original_title, user_title,
                type, year, rating, cover_image, backdrop_image,
                local_poster_path, custom_poster_path, poster_source,
                summary, tmdb_id, added_at
        """
        if not name or not name.strip():
            return []

        name = name.strip()

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT
                    a.id                AS actor_id,
                    a.character_name    AS character_name,
                    a.image_path        AS actor_image,
                    a.sort_order        AS sort_order,
                    m.id                AS media_id,
                    m.title             AS title,
                    m.original_title    AS original_title,
                    m.user_title        AS user_title,
                    m.type              AS type,
                    m.year              AS year,
                    m.rating            AS rating,
                    m.cover_image       AS cover_image,
                    m.backdrop_image    AS backdrop_image,
                    m.local_poster_path AS local_poster_path,
                    m.custom_poster_path AS custom_poster_path,
                    m.poster_source     AS poster_source,
                    m.summary           AS summary,
                    m.tmdb_id           AS tmdb_id,
                    m.added_at          AS added_at
                FROM actors a
                JOIN media m ON m.id = a.media_id
                WHERE a.name = ?
                GROUP BY m.id
                ORDER BY m.year DESC, m.added_at DESC, m.id DESC
            """, (name,))

            return [dict(r) for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def get_stats(name: str) -> dict:
        """
        🆕 إحصائيات الممثل في السيرفر.

        Returns:
            dict:
                total_works, movies, series,
                first_year, last_year,
                years_active
        """
        empty = {
            "total_works": 0,
            "movies": 0,
            "series": 0,
            "first_year": None,
            "last_year": None,
            "years_active": 0,
        }

        if not name or not name.strip():
            return empty

        name = name.strip()

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT m.id) AS total_works,
                    SUM(CASE WHEN m.type = 'movie'  THEN 1 ELSE 0 END) AS movies,
                    SUM(CASE WHEN m.type = 'series' THEN 1 ELSE 0 END) AS series
                FROM actors a
                JOIN media m ON m.id = a.media_id
                WHERE a.name = ?
            """, (name,))
            row = cursor.fetchone()

            total_works = 0
            movies = 0
            series = 0
            if row:
                # COUNT(DISTINCT) صحيحة، لكن movies/series تحسب صفوف actors
                # لذلك نستخدم DISTINCT على m.id عبر استعلام ثانٍ لضمان الدقة.
                total_works = row["total_works"] or 0

            # للحصول على أعداد دقيقة (بدون تكرار بسبب تعدد الأدوار):
            cursor.execute("""
                SELECT
                    SUM(CASE WHEN m.type = 'movie'  THEN 1 ELSE 0 END) AS movies,
                    SUM(CASE WHEN m.type = 'series' THEN 1 ELSE 0 END) AS series
                FROM (
                    SELECT DISTINCT m.id, m.type
                    FROM actors a
                    JOIN media m ON m.id = a.media_id
                    WHERE a.name = ?
                ) AS m
            """, (name,))
            row2 = cursor.fetchone()
            if row2:
                movies = row2["movies"] or 0
                series = row2["series"] or 0

            # سنوات النشاط (من حقل year في media — نص)
            cursor.execute("""
                SELECT DISTINCT m.year
                FROM actors a
                JOIN media m ON m.id = a.media_id
                WHERE a.name = ?
                  AND m.year IS NOT NULL
                  AND m.year != ''
            """, (name,))
            years = []
            for r in cursor.fetchall():
                try:
                    y = int(str(r["year"]).strip()[:4])
                    if 1900 <= y <= 2100:
                        years.append(y)
                except (TypeError, ValueError):
                    continue

            first_year = min(years) if years else None
            last_year = max(years) if years else None
            years_active = 0
            if first_year and last_year:
                years_active = last_year - first_year + 1

            return {
                "total_works": total_works,
                "movies": movies,
                "series": series,
                "first_year": first_year,
                "last_year": last_year,
                "years_active": years_active,
            }
        finally:
            cursor.close()

    # ────────────────────────────────────────────────────────
    # ✏️ كتابة
    # ────────────────────────────────────────────────────────

    @staticmethod
    def create_many(media_id: int, actors: list[dict]) -> int:
        """
        🆕 v4.0: إدراج دفعة ممثلين لوسيط.

        كل dict في actors قد يحتوي:
            name            (مطلوب)
            character       (اختياري — يُخزَّن في character_name)
            character_name  (اختياري — بديل)
            image_path      (اختياري)
            tmdb_person_id  (اختياري — 🆕)
            biography       (اختياري — 🆕)
            birthday        (اختياري — 🆕)
            place_of_birth  (اختياري — 🆕)
            profile_path    (اختياري — 🆕)

        Returns:
            عدد الصفوف المُدرجة.
        """
        if not actors:
            return 0

        conn = get_db_connection()
        cursor = conn.cursor()
        count = 0
        try:
            for idx, actor in enumerate(actors):
                name = (actor.get("name") or "").strip()
                if not name:
                    continue

                character = (
                    actor.get("character")
                    or actor.get("character_name")
                    or ""
                )

                cursor.execute("""
                    INSERT INTO actors
                    (media_id, name, character_name, image_path, sort_order,
                     tmdb_person_id, biography, birthday,
                     place_of_birth, profile_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    media_id,
                    name,
                    character,
                    actor.get("image_path"),
                    idx,
                    actor.get("tmdb_person_id"),
                    actor.get("biography"),
                    actor.get("birthday"),
                    actor.get("place_of_birth"),
                    actor.get("profile_path"),
                ))
                count += 1
        finally:
            cursor.close()
        return count

    @staticmethod
    def update_actor_details(actor_id: int, **kwargs) -> bool:
        """
        🆕 تحديث صف actor واحد.

        المسموح:
            tmdb_person_id, biography, birthday,
            place_of_birth, profile_path,
            image_path, character_name, name

        Returns:
            True إن حُدِّث صف واحد على الأقل.
        """
        if not actor_id or not kwargs:
            return False

        allowed = {
            "tmdb_person_id", "biography", "birthday",
            "place_of_birth", "profile_path",
            "image_path", "character_name", "name",
        }

        fields = []
        values = []
        for key, value in kwargs.items():
            if key in allowed:
                fields.append(f"{key} = ?")
                values.append(value)

        if not fields:
            return False

        values.append(actor_id)

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"UPDATE actors SET {', '.join(fields)} WHERE id = ?",
                values,
            )
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def update_details_by_name(name: str, **kwargs) -> int:
        """
        🆕 تحديث كل صفوف الممثل بالاسم دفعة واحدة.

        يُستخدم لحفظ biography/birthday/... لكل الصفوف التي تحمل
        نفس الاسم (لأن الممثل قد يظهر في أكثر من وسيط).

        المسموح:
            tmdb_person_id, biography, birthday,
            place_of_birth, profile_path

        Returns:
            عدد الصفوف المُحدَّثة (0 عند الفشل).
        """
        if not name or not name.strip() or not kwargs:
            return 0

        name = name.strip()

        allowed = {
            "tmdb_person_id", "biography", "birthday",
            "place_of_birth", "profile_path",
        }

        fields = []
        values = []
        for key, value in kwargs.items():
            if key in allowed:
                fields.append(f"{key} = ?")
                values.append(value)

        if not fields:
            return 0

        values.append(name)

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"UPDATE actors SET {', '.join(fields)} WHERE name = ?",
                values,
            )
            return cursor.rowcount if cursor.rowcount > 0 else 0
        finally:
            cursor.close()

    @staticmethod
    def delete_by_media(media_id: int) -> bool:
        """حذف كل ممثلي وسيط (يُستخدم قبل إعادة بناء الميتا)."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM actors WHERE media_id = ?", (media_id,))
            return True
        finally:
            cursor.close()

    # ────────────────────────────────────────────────────────
    # 🩺 فحص الحاجة للتحديث
    # ────────────────────────────────────────────────────────

    @staticmethod
    def needs_refresh(actor) -> bool:
        """
        🆕 فحص إن كان الممثل يحتاج جلب بياناته من TMDB.

        يقبل:
            - dict (صف actor من DB)
            - int  (actor_id) — سيُجلَب من DB

        المنطق:
            يحتاج تحديث إذا كان أي من التالي مفقوداً:
                biography (فارغة)
                tmdb_person_id (فارغ)
                birthday (فارغ)
                profile_path (فارغ) — حتى تُجلب صورة الملف الشخصي أيضاً

        Returns:
            True  → يجب جلب من TMDB
            False → البيانات مكتملة (أو الممثل غير موجود)
        """
        row = None

        if isinstance(actor, dict):
            row = actor
        elif isinstance(actor, int):
            row = ActorModel.get_by_id(actor)

        if not row:
            return False

        biography = row.get("biography")
        tmdb_person_id = row.get("tmdb_person_id")
        birthday = row.get("birthday")
        profile_path = row.get("profile_path")

        if not biography or not str(biography).strip():
            return True
        if not tmdb_person_id or not str(tmdb_person_id).strip():
            return True
        if not birthday or not str(birthday).strip():
            return True
        if not profile_path or not str(profile_path).strip():
            return True

        return False


# ============================================================
# 📊 ProgressModel
# ============================================================

class ProgressModel:

    @staticmethod
    def get(device_id: str, item_id: int) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM device_progress WHERE device_id = ? AND item_id = ?
        """, (device_id, item_id))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_device(device_id: str, media_id: int = None) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        if media_id:
            cursor.execute("""
                SELECT dp.*, items.media_id FROM device_progress dp
                JOIN items ON items.id = dp.item_id
                WHERE dp.device_id = ? AND items.media_id = ?
            """, (device_id, media_id))
        else:
            cursor.execute(
                "SELECT * FROM device_progress WHERE device_id = ?",
                (device_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def upsert(device_id: str, item_id: int,
                last_position: int = 0, watched: int = 0) -> bool:
        """v2.1: الثقة الكاملة بالمستدعي."""
        if watched == 1:
            last_position = 0
        if last_position < 0:
            last_position = 0

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO device_progress
            (device_id, item_id, last_position, watched, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(device_id, item_id) DO UPDATE SET
                last_position = excluded.last_position,
                watched = excluded.watched,
                updated_at = CURRENT_TIMESTAMP
        """, (device_id, item_id, last_position, watched))
        cursor.close()
        return True

    @staticmethod
    def mark_watched(device_id: str, item_id: int) -> bool:
        return ProgressModel.upsert(
            device_id=device_id,
            item_id=item_id,
            last_position=0,
            watched=1,
        )

    @staticmethod
    def get_continue_watching(device_id: str, limit: int = 10) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT dp.*, items.file_name, items.season_number,
                   items.episode_number, media.title, media.type,
                   media.cover_image, media.id AS media_id
            FROM device_progress dp
            JOIN items ON items.id = dp.item_id
            JOIN media ON media.id = items.media_id
            WHERE dp.device_id = ? AND dp.watched = 0 AND dp.last_position > 0
            ORDER BY dp.updated_at DESC LIMIT ?
        """, (device_id, limit))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows


# ============================================================
# 🔗 SimilarCacheModel
# ============================================================

class SimilarCacheModel:

    @staticmethod
    def get(tmdb_id: str, media_type: str) -> Optional[list[str]]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT similar_ids FROM similar_cache
            WHERE tmdb_id = ? AND media_type = ?
        """, (tmdb_id, media_type))
        row = cursor.fetchone()
        cursor.close()
        if not row:
            return None
        try:
            return json.loads(row["similar_ids"])
        except json.JSONDecodeError:
            return None

    @staticmethod
    def save(tmdb_id: str, media_type: str, similar_ids: list[str]) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO similar_cache (tmdb_id, media_type, similar_ids, fetched_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(tmdb_id, media_type) DO UPDATE SET
                similar_ids = excluded.similar_ids,
                fetched_at = CURRENT_TIMESTAMP
        """, (tmdb_id, media_type, json.dumps(similar_ids)))
        cursor.close()
        return True

    @staticmethod
    def is_fresh(tmdb_id: str, media_type: str, ttl_days: int = 7) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT fetched_at FROM similar_cache
            WHERE tmdb_id = ? AND media_type = ?
        """, (tmdb_id, media_type))
        row = cursor.fetchone()
        cursor.close()
        if not row:
            return False
        try:
            fetched = datetime.fromisoformat(row["fetched_at"])
            age = (datetime.now() - fetched).days
            return age < ttl_days
        except (ValueError, TypeError):
            return False


# ============================================================
# 🔑 ApiTokenModel
# ============================================================

class ApiTokenModel:

    TOKEN_PREFIX = "mzp_"
    TOKEN_LENGTH = 32

    @staticmethod
    def _generate_token() -> str:
        random_part = secrets.token_urlsafe(
            ApiTokenModel.TOKEN_LENGTH)[:ApiTokenModel.TOKEN_LENGTH]
        return f"{ApiTokenModel.TOKEN_PREFIX}{random_part}"

    @staticmethod
    def get_active() -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM api_tokens WHERE is_active = 1
            ORDER BY created_at ASC LIMIT 1
        """)
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_or_create(name: str = "Default",
                      description: str = None) -> dict:
        existing = ApiTokenModel.get_active()
        if existing:
            return existing
        return ApiTokenModel.create(name, description)

    @staticmethod
    def get_by_token(token: str) -> Optional[dict]:
        if not token:
            return None
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM api_tokens WHERE token = ?", (token,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_id(token_id: int) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM api_tokens WHERE id = ?", (token_id,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def create(name: str, description: str = None) -> dict:
        token = ApiTokenModel._generate_token()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO api_tokens (token, name, description) VALUES (?, ?, ?)
        """, (token, name, description))
        token_id = cursor.lastrowid
        cursor.close()
        log_activity("api_token_create", f"name={name}")
        return ApiTokenModel.get_by_id(token_id)

    @staticmethod
    def get_all() -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT t.*, 
                (SELECT COUNT(*) FROM connected_devices d 
                 WHERE d.api_token_id = t.id AND d.is_active = 1) AS devices_count
            FROM api_tokens t ORDER BY t.created_at DESC
        """)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def update_last_used(token: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE api_tokens 
            SET last_used = CURRENT_TIMESTAMP,
                usage_count = usage_count + 1
            WHERE token = ?
        """, (token,))
        cursor.close()
        return True

    @staticmethod
    def toggle(token_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE api_tokens 
            SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END
            WHERE id = ?
        """, (token_id,))
        cursor.close()
        return True

    @staticmethod
    def delete(token_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE connected_devices SET is_active = 0 WHERE api_token_id = ?
        """, (token_id,))
        cursor.execute("DELETE FROM api_tokens WHERE id = ?", (token_id,))
        cursor.close()
        log_activity("api_token_delete", f"id={token_id}")
        return True

    @staticmethod
    def revoke_all() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE api_tokens SET is_active = 0")
        cursor.execute("UPDATE connected_devices SET is_active = 0")
        count = cursor.rowcount
        cursor.close()
        log_activity("api_token_revoke_all", f"count={count}")
        return count

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM api_tokens WHERE is_active = 1")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count


# ============================================================
# 📱 DeviceModel
# ============================================================

class DeviceModel:

    @staticmethod
    def set_live_tv_allowed(device_id: str, allowed: bool) -> bool:
        """تحديث صلاحية ظهور البث المباشر لجهاز مسجل."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE connected_devices SET live_tv_allowed = ? WHERE device_id = ?",
                (1 if allowed else 0, device_id),
            )
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def set_live_tv_allowed_for_all(allowed: bool) -> int:
        """تعيين صلاحية البث لكل الأجهزة المسجلة."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE connected_devices SET live_tv_allowed = ?",
                (1 if allowed else 0,),
            )
            return cursor.rowcount
        finally:
            cursor.close()

    @staticmethod
    def register(device_id: str, device_name: str = None,
                  device_model: str = None, device_type: str = None,
                  os_version: str = None, app_version: str = None,
                  ip_address: str = None, api_token_id: int = None) -> dict:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM connected_devices WHERE device_id = ?",
            (device_id,))
        existing = cursor.fetchone()

        if existing:
            cursor.execute("""
                UPDATE connected_devices
                SET device_name = COALESCE(?, device_name),
                    device_model = COALESCE(?, device_model),
                    device_type = COALESCE(?, device_type),
                    os_version = COALESCE(?, os_version),
                    app_version = COALESCE(?, app_version),
                    ip_address = COALESCE(?, ip_address),
                    api_token_id = COALESCE(?, api_token_id),
                    last_seen = CURRENT_TIMESTAMP,
                    is_active = 1
                WHERE device_id = ?
            """, (device_name, device_model, device_type,
                  os_version, app_version, ip_address,
                  api_token_id, device_id))
        else:
            cursor.execute("""
                INSERT INTO connected_devices
                (device_id, device_name, device_model, device_type,
                 os_version, app_version, ip_address, api_token_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (device_id, device_name, device_model, device_type,
                  os_version, app_version, ip_address, api_token_id))

        cursor.close()
        log_activity("device_register", f"device_id={device_id[:8]}...")
        return DeviceModel.get_by_device_id(device_id)

    @staticmethod
    def get_by_device_id(device_id: str) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM connected_devices WHERE device_id = ?",
            (device_id,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_all(active_only: bool = False) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        if active_only:
            cursor.execute("""
                SELECT * FROM connected_devices
                WHERE is_active = 1 AND last_seen > datetime('now', '-30 days')
                ORDER BY last_seen DESC
            """)
        else:
            cursor.execute(
                "SELECT * FROM connected_devices ORDER BY last_seen DESC")
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_online(seconds: int = 60) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT * FROM connected_devices
            WHERE is_active = 1
              AND last_seen > datetime('now', '-{seconds} seconds')
            ORDER BY last_seen DESC
        """)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def update_heartbeat(device_id: str, current_media_id: int = None,
                          current_item_id: int = None,
                          current_position: int = 0,
                          current_duration: int = 0,
                          is_playing: int = 0,
                          ip_address: str = None) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE connected_devices
            SET last_seen = CURRENT_TIMESTAMP,
                current_media_id = ?,
                current_item_id = ?,
                current_position = ?,
                current_duration = ?,
                is_playing = ?,
                ip_address = COALESCE(?, ip_address)
            WHERE device_id = ?
        """, (current_media_id, current_item_id, current_position,
              current_duration, is_playing, ip_address, device_id))
        cursor.close()
        return True

    @staticmethod
    def clear_watching_state(device_id: str) -> bool:
        """مسح حالة المشاهدة لجهاز."""
        if not device_id:
            return False

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                UPDATE connected_devices
                SET current_media_id = NULL,
                    current_item_id = NULL,
                    current_position = 0,
                    current_duration = 0,
                    is_playing = 0,
                    last_seen = CURRENT_TIMESTAMP
                WHERE device_id = ?
            """, (device_id,))

            logger.debug(
                f"🧹 مسح حالة المشاهدة: {device_id[:12]}..."
            )
            return True

        except Exception as exc:
            logger.error(f"❌ فشل مسح حالة المشاهدة: {exc}")
            return False

        finally:
            cursor.close()

    @staticmethod
    def get_watching_devices(seconds: int = 60) -> list:
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute(f"""
                SELECT * FROM connected_devices
                WHERE is_active = 1
                  AND is_playing = 1
                  AND current_item_id IS NOT NULL
                  AND last_seen > datetime('now', '-{seconds} seconds')
                ORDER BY last_seen DESC
            """)

            return [dict(r) for r in cursor.fetchall()]

        finally:
            cursor.close()

    @staticmethod
    def cleanup_stale_playing(seconds: int = 90) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute(f"""
                UPDATE connected_devices
                SET is_playing = 0,
                    current_media_id = NULL,
                    current_item_id = NULL,
                    current_position = 0,
                    current_duration = 0
                WHERE is_playing = 1
                  AND last_seen < datetime('now', '-{seconds} seconds')
            """)

            cleared = cursor.rowcount if cursor.rowcount > 0 else 0

            if cleared > 0:
                logger.info(
                    f"🧹 مسح حالة مشاهدة قديمة: {cleared} جهاز"
                )

            return cleared

        except Exception as exc:
            logger.error(f"❌ فشل تنظيف الحالات القديمة: {exc}")
            return 0

        finally:
            cursor.close()

    @staticmethod
    def deactivate(device_id: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE connected_devices SET is_active = 0 WHERE device_id = ?",
            (device_id,))
        cursor.close()
        return True

    @staticmethod
    def activate(device_id: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE connected_devices SET is_active = 1 WHERE device_id = ?",
            (device_id,))
        cursor.close()
        return True

    @staticmethod
    def delete(device_id: str) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM device_activity WHERE device_id = ?", (device_id,))
            cursor.execute("DELETE FROM device_progress WHERE device_id = ?", (device_id,))
            cursor.execute("DELETE FROM connected_devices WHERE device_id = ?", (device_id,))
            conn.commit()
        finally:
            cursor.close()
        log_activity("device_delete", f"device_id={device_id[:8]}...")
        return True

    @staticmethod
    def count(active_only: bool = False) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        if active_only:
            cursor.execute("""
                SELECT COUNT(*) AS c FROM connected_devices
                WHERE is_active = 1 AND last_seen > datetime('now', '-30 days')
            """)
        else:
            cursor.execute("SELECT COUNT(*) AS c FROM connected_devices")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def count_online(seconds: int = 60) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT COUNT(*) AS c FROM connected_devices
            WHERE is_active = 1
              AND last_seen > datetime('now', '-{seconds} seconds')
        """)
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def get_status_label(device: dict) -> str:
        if not device.get("last_seen"):
            return "unknown"
        try:
            last_seen = datetime.fromisoformat(device["last_seen"])
            seconds = (datetime.now() - last_seen).total_seconds()
            if seconds < 60:
                return "online"
            elif seconds < 300:
                return "recent"
            elif seconds < 2592000:
                return "idle"
            else:
                return "inactive"
        except (ValueError, TypeError):
            return "unknown"

    # ============================================================
    # 🆕 دوال جديدة لدعم لوحة إدارة الأجهزة
    # ============================================================

    @staticmethod
    def get_device_stats(device_id: str) -> dict:
        """جلب إحصائيات الجهاز (تنزيلات، حجم، مشاهدات)."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            # 1. جلب تاريخ التصفير
            cursor.execute(
                "SELECT downloads_reset_at FROM connected_devices WHERE device_id = ?",
                (device_id,)
            )
            row = cursor.fetchone()
            reset_at = row["downloads_reset_at"] if row else None

            # 2. حساب التنزيلات من device_activity
            reset_condition = ""
            params_dl = [device_id]
            if reset_at:
                reset_condition = " AND da.timestamp > ?"
                params_dl.append(reset_at)

            # ✅ الإصلاح: حساب الحجم من جدول items (لأن device_activity.file_size قد يكون 0)
            cursor.execute(f"""
                SELECT 
                    COUNT(DISTINCT da.item_id) as count,
                    COALESCE(SUM(i.file_size), 0) as total_size
                FROM device_activity da
                LEFT JOIN items i ON i.id = da.item_id
                WHERE da.device_id = ? 
                  AND da.action = 'download_complete'
                  {reset_condition}
            """, params_dl)
            dl_stats = cursor.fetchone()

            # 3. عدد المشاهدات
            cursor.execute("""
                SELECT COUNT(*) as count
                FROM device_progress
                WHERE device_id = ?
            """, (device_id,))
            watch_stats = cursor.fetchone()

            return {
                "downloads_count": dl_stats["count"] if dl_stats else 0,
                "downloads_size": dl_stats["total_size"] if dl_stats else 0,
                "watched_count": watch_stats["count"] if watch_stats else 0,
                "reset_at": reset_at
            }
        except Exception as e:
            logger.error(f"❌ خطأ في جلب إحصائيات الجهاز {device_id}: {e}")
            return {"downloads_count": 0, "downloads_size": 0, "watched_count": 0, "reset_at": None}
        finally:
            cursor.close()

    @staticmethod
    def reset_downloads_counter(device_id: str) -> bool:
        """تصفير عداد التنزيلات للجهاز."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE connected_devices
                SET downloads_reset_at = CURRENT_TIMESTAMP
                WHERE device_id = ?
            """, (device_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"❌ فشل تصفير التنزيلات: {e}")
            conn.rollback()
            return False
        finally:
            cursor.close()

    @staticmethod
    def get_watch_history(device_id: str, limit: int = 100) -> list:
        """جلب سجل المشاهدة للجهاز."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT 
                    p.id, p.item_id, p.last_position, p.watched, p.updated_at,
                    i.file_name, i.season_number, i.episode_number,
                    m.title as media_title, m.type as media_type, m.cover_image
                FROM device_progress p
                JOIN items i ON i.id = p.item_id
                JOIN media m ON m.id = i.media_id
                WHERE p.device_id = ?
                ORDER BY p.updated_at DESC
                LIMIT ?
            """, (device_id, limit))
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            logger.error(f"❌ فشل جلب سجل المشاهدة: {e}")
            return []
        finally:
            cursor.close()

    @staticmethod
    def delete_watch_record(record_id: int) -> bool:
        """حذف سجل مشاهدة محدد."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM device_progress WHERE id = ?", (record_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"❌ فشل حذف سجل المشاهدة: {e}")
            conn.rollback()
            return False
        finally:
            cursor.close()

    @staticmethod
    def full_delete(device_id: str) -> bool:
        """حذف الجهاز نهائياً وكل ما يتعلق به."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM device_activity WHERE device_id = ?", (device_id,))
            cursor.execute("DELETE FROM device_progress WHERE device_id = ?", (device_id,))
            cursor.execute("DELETE FROM connected_devices WHERE device_id = ?", (device_id,))
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"❌ فشل الحذف النهائي للجهاز: {e}")
            conn.rollback()
            return False
        finally:
            cursor.close()

# ============================================================
# 📜 DeviceActivityModel
# ============================================================

class DeviceActivityModel:

    @staticmethod
    def log(device_id: str, action: str, media_id: int = None,
             item_id: int = None, media_title: str = None,
             position: int = 0, percentage: float = 0.0,
             ip_address: str = None) -> int:
        from core.time_utils import utc_datetime_str

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO device_activity
            (device_id, media_id, item_id, media_title, action,
             position, percentage, ip_address, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (device_id, media_id, item_id, media_title, action,
              position, percentage, ip_address, utc_datetime_str()))
        activity_id = cursor.lastrowid
        cursor.close()
        return activity_id

    @staticmethod
    def get_by_device(device_id: str, limit: int = 50) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM device_activity WHERE device_id = ?
            ORDER BY timestamp DESC LIMIT ?
        """, (device_id, limit))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_all(limit: int = 100, action: str = None) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        if action:
            cursor.execute("""
                SELECT * FROM device_activity WHERE action = ?
                ORDER BY timestamp DESC LIMIT ?
            """, (action, limit))
        else:
            cursor.execute("""
                SELECT * FROM device_activity
                ORDER BY timestamp DESC LIMIT ?
            """, (limit,))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_peak_hours(days: int = 7) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT strftime('%H', timestamp) AS hour, COUNT(*) AS count
            FROM device_activity
            WHERE timestamp > datetime('now', '-{days} days')
              AND action IN ('play', 'stop')
            GROUP BY hour ORDER BY hour ASC
        """)
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_stats(days: int = 7) -> dict:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT COUNT(*) AS c FROM device_activity
            WHERE timestamp > datetime('now', '-{days} days')
        """)
        total_events = cursor.fetchone()["c"]
        cursor.execute(f"""
            SELECT COUNT(DISTINCT device_id) AS c FROM device_activity
            WHERE timestamp > datetime('now', '-{days} days')
        """)
        unique_devices = cursor.fetchone()["c"]
        cursor.execute(f"""
            SELECT COUNT(*) AS c FROM device_activity
            WHERE timestamp > datetime('now', '-{days} days') AND action = 'play'
        """)
        play_events = cursor.fetchone()["c"]
        cursor.close()
        return {
            "total_events": total_events,
            "unique_devices": unique_devices,
            "play_events": play_events,
            "period_days": days,
        }

    @staticmethod
    def cleanup(days: int = 30) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            DELETE FROM device_activity
            WHERE timestamp < datetime('now', '-{days} days')
        """)
        deleted = cursor.rowcount if cursor.rowcount > 0 else 0
        cursor.close()
        if deleted > 0:
            logger.info(f"🧹 حذف {deleted} سجل قديم")
        return deleted

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM device_activity")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count


# ============================================================
# 🔔 NotificationModel
# ============================================================

class NotificationModel:

    @staticmethod
    def create(library_id: int, library_name: str, library_type: str,
                notification_type: str, title: str, body: str = None,
                payload: dict = None) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO notifications
            (library_id, library_name, library_type, notification_type,
             title, body, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            library_id, library_name, library_type, notification_type,
            title, body, json.dumps(payload, ensure_ascii=False) if payload else None,
        ))
        notification_id = cursor.lastrowid
        cursor.close()

        logger.info(
            f"{Colors.GREEN}🔔 إشعار جديد: {title}{Colors.RESET}"
        )
        return notification_id

    @staticmethod
    def create_from_scan(library_id: int, new_movies: list = None,
                          new_series: list = None,
                          new_episodes: list = None) -> Optional[int]:
        """إنشاء إشعار ذكي من نتيجة المسح."""
        lib = LibraryModel.get_by_id(library_id)
        if not lib:
            return None

        library_name = lib["name"]
        library_type = lib["type"]

        new_movies = new_movies or []
        new_series = new_series or []
        new_episodes = new_episodes or []

        if not new_movies and not new_series and not new_episodes:
            return None

        if library_type == "movie":
            if not new_movies:
                return None

            count = len(new_movies)

            if count == 1:
                title = "🎬 فيلم جديد"
                body = f"«{new_movies[0]['title']}» في مكتبة {library_name}"

            elif count <= 5:
                title = f"🎬 {count} أفلام جديدة"
                body = "• " + "\n• ".join(m['title'] for m in new_movies)
                body += f"\nفي مكتبة {library_name}"

            else:
                title = f"🎬 {count} أفلام جديدة"
                first_3 = new_movies[:3]
                body = "• " + "\n• ".join(m['title'] for m in first_3)
                body += f"\nو {count - 3} آخرين...\nفي مكتبة {library_name}"

            return NotificationModel.create(
                library_id=library_id,
                library_name=library_name,
                library_type=library_type,
                notification_type="new_movie",
                title=title,
                body=body,
                payload={"movies": new_movies, "count": count},
            )

        elif library_type == "series":

            if new_series and not new_episodes:
                count = len(new_series)

                if count == 1:
                    title = "📺 مسلسل جديد"
                    body = f"«{new_series[0]['title']}» في مكتبة {library_name}"
                else:
                    title = f"📺 {count} مسلسلات جديدة"
                    body = "• " + "\n• ".join(s['title'] for s in new_series)
                    body += f"\nفي مكتبة {library_name}"

                return NotificationModel.create(
                    library_id=library_id,
                    library_name=library_name,
                    library_type=library_type,
                    notification_type="new_series",
                    title=title,
                    body=body,
                    payload={"series": new_series, "count": count},
                )

            elif new_episodes and not new_series:
                count = len(new_episodes)

                if count == 1:
                    s = new_episodes[0]
                    title = f"🎞️ {s['count']} حلقات جديدة"
                    body = f"«{s['title']}» في مكتبة {library_name}"
                else:
                    title = "🎞️ حلقات جديدة"
                    body = "• " + "\n• ".join(
                        f"{s['title']} — {s['count']} حلقات"
                        for s in new_episodes
                    )
                    body += f"\nفي مكتبة {library_name}"

                return NotificationModel.create(
                    library_id=library_id,
                    library_name=library_name,
                    library_type=library_type,
                    notification_type="new_episodes",
                    title=title,
                    body=body,
                    payload={"series": new_episodes, "count": count},
                )

            else:
                title = "📺 + 🎞️ إضافات جديدة"

                parts = []
                if new_series:
                    series_names = ", ".join(
                        f"«{s['title']}»" for s in new_series[:3]
                    )
                    parts.append(f"مسلسلات جديدة: {series_names}")

                if new_episodes:
                    eps_names = ", ".join(
                        f"{s['title']} ({s['count']})"
                        for s in new_episodes[:3]
                    )
                    parts.append(f"حلقات جديدة: {eps_names}")

                body = "\n".join(parts) + f"\nفي مكتبة {library_name}"

                return NotificationModel.create(
                    library_id=library_id,
                    library_name=library_name,
                    library_type=library_type,
                    notification_type="mixed",
                    title=title,
                    body=body,
                    payload={
                        "series": new_series,
                        "episodes": new_episodes,
                    },
                )

        return None

    @staticmethod
    def get_by_id(notification_id: int) -> Optional[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM notifications WHERE id = ?", (notification_id,))
        row = cursor.fetchone()
        cursor.close()
        return dict(row) if row else None

    @staticmethod
    def get_all(limit: int = 50, unread_only: bool = False) -> list[dict]:
        conn = get_db_connection()
        cursor = conn.cursor()
        if unread_only:
            cursor.execute("""
                SELECT * FROM notifications
                WHERE is_read = 0 ORDER BY created_at DESC LIMIT ?
            """, (limit,))
        else:
            cursor.execute("""
                SELECT * FROM notifications
                ORDER BY created_at DESC LIMIT ?
            """, (limit,))
        rows = [dict(r) for r in cursor.fetchall()]
        cursor.close()
        return rows

    @staticmethod
    def get_unread(limit: int = 50) -> list[dict]:
        return NotificationModel.get_all(limit=limit, unread_only=True)

    @staticmethod
    def count_unread() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM notifications WHERE is_read = 0")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM notifications")
        count = cursor.fetchone()["c"]
        cursor.close()
        return count

    @staticmethod
    def mark_read(notification_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE notifications SET is_read = 1 WHERE id = ?",
            (notification_id,))
        cursor.close()
        return True

    @staticmethod
    def mark_all_read() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")
        count = cursor.rowcount if cursor.rowcount > 0 else 0
        cursor.close()
        return count

    @staticmethod
    def delete(notification_id: int) -> bool:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM notifications WHERE id = ?", (notification_id,))
        cursor.execute(
            "DELETE FROM device_notifications WHERE notification_id = ?",
            (notification_id,))
        cursor.close()
        return True

    @staticmethod
    def delete_all() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT COUNT(*) AS c FROM notifications")
            count = cursor.fetchone()["c"]

            cursor.execute("DELETE FROM notifications")
            cursor.execute("DELETE FROM device_notifications")

            logger.info(
                f"{Colors.YELLOW}🧹 حذف نهائي لكل الإشعارات: "
                f"{count} إشعار{Colors.RESET}"
            )
            log_activity("notifications_delete_all", f"count={count}")
            return count

        except Exception as exc:
            logger.error(
                f"{Colors.RED}❌ فشل حذف كل الإشعارات: {exc}{Colors.RESET}"
            )
            return 0

        finally:
            cursor.close()

    @staticmethod
    def clear_all() -> int:
        return NotificationModel.delete_all()

    @staticmethod
    def cleanup(days: int = 30) -> int:
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute(f"""
                DELETE FROM device_notifications
                WHERE notification_id IN (
                    SELECT id FROM notifications
                    WHERE created_at < datetime('now', '-{days} days')
                )
            """)
            orphan_count = cursor.rowcount if cursor.rowcount > 0 else 0

            cursor.execute(f"""
                DELETE FROM notifications
                WHERE created_at < datetime('now', '-{days} days')
            """)
            deleted = cursor.rowcount if cursor.rowcount > 0 else 0

            if deleted > 0:
                logger.info(
                    f"{Colors.YELLOW}🧹 حذف {deleted} إشعار قديم "
                    f"(>{days} يوم) + {orphan_count} سجل جهاز{Colors.RESET}"
                )

            return deleted

        except Exception as exc:
            logger.error(
                f"{Colors.RED}❌ فشل تنظيف الإشعارات: {exc}{Colors.RESET}"
            )
            return 0

        finally:
            cursor.close()

    @staticmethod
    def cleanup_hours(hours: int = 12) -> int:
        if hours < 1:
            hours = 1
        if hours > 720:
            hours = 720

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute(f"""
                DELETE FROM device_notifications
                WHERE notification_id IN (
                    SELECT id FROM notifications
                    WHERE created_at < datetime('now', '-{hours} hours')
                )
            """)
            orphan_count = cursor.rowcount if cursor.rowcount > 0 else 0

            cursor.execute(f"""
                DELETE FROM notifications
                WHERE created_at < datetime('now', '-{hours} hours')
            """)
            deleted = cursor.rowcount if cursor.rowcount > 0 else 0

            if deleted > 0:
                logger.info(
                    f"{Colors.YELLOW}🧹 حذف {deleted} إشعار "
                    f"(>{hours} ساعة) + {orphan_count} سجل جهاز{Colors.RESET}"
                )

            return deleted

        except Exception as exc:
            logger.error(
                f"{Colors.RED}❌ فشل تنظيف الإشعارات: {exc}{Colors.RESET}"
            )
            return 0

        finally:
            cursor.close()


# ============================================================
# 🆕 DeviceNotificationModel
# ============================================================

class DeviceNotificationModel:

    @staticmethod
    def mark_read(device_id: str, notification_id: int) -> bool:
        if not device_id:
            return False
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                INSERT INTO device_notifications 
                    (device_id, notification_id, is_read, read_at)
                VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(device_id, notification_id) DO UPDATE SET
                    is_read = 1,
                    read_at = CURRENT_TIMESTAMP
            """, (device_id, notification_id))
            return True
        finally:
            cursor.close()

    @staticmethod
    def delete(device_id: str, notification_id: int) -> bool:
        if not device_id:
            return False
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                INSERT INTO device_notifications 
                    (device_id, notification_id, is_deleted, deleted_at)
                VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(device_id, notification_id) DO UPDATE SET
                    is_deleted = 1,
                    deleted_at = CURRENT_TIMESTAMP
            """, (device_id, notification_id))
            return True
        finally:
            cursor.close()

    @staticmethod
    def mark_all_read(device_id: str) -> int:
        if not device_id:
            return 0
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT id FROM notifications
                WHERE id NOT IN (
                    SELECT notification_id FROM device_notifications
                    WHERE device_id = ? AND is_deleted = 1
                )
            """, (device_id,))
            ids = [r["id"] for r in cursor.fetchall()]

            count = 0
            for nid in ids:
                cursor.execute("""
                    INSERT INTO device_notifications 
                        (device_id, notification_id, is_read, read_at)
                    VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                    ON CONFLICT(device_id, notification_id) DO UPDATE SET
                        is_read = 1,
                        read_at = CURRENT_TIMESTAMP
                """, (device_id, nid))
                count += 1
            return count
        finally:
            cursor.close()

    @staticmethod
    def get_hidden_ids(device_id: str) -> list:
        if not device_id:
            return []
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT notification_id FROM device_notifications
                WHERE device_id = ? AND is_deleted = 1
            """, (device_id,))
            return [r["notification_id"] for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def get_read_ids(device_id: str) -> list:
        if not device_id:
            return []
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT notification_id FROM device_notifications
                WHERE device_id = ? AND is_read = 1
            """, (device_id,))
            return [r["notification_id"] for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def get_notifications_for_device(device_id: str,
                                       limit: int = 50,
                                       unread_only: bool = False) -> list:
        if not device_id:
            return []
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            hidden_ids = DeviceNotificationModel.get_hidden_ids(device_id)
            read_ids = DeviceNotificationModel.get_read_ids(device_id)

            query = "SELECT * FROM notifications WHERE 1=1"
            params = []

            if hidden_ids:
                placeholders = ",".join("?" * len(hidden_ids))
                query += f" AND id NOT IN ({placeholders})"
                params.extend(hidden_ids)

            if unread_only and read_ids:
                placeholders = ",".join("?" * len(read_ids))
                query += f" AND id NOT IN ({placeholders})"
                params.extend(read_ids)

            query += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)

            cursor.execute(query, params)
            rows = [dict(r) for r in cursor.fetchall()]

            for row in rows:
                row["is_read"] = 1 if row["id"] in read_ids else 0

            return rows
        finally:
            cursor.close()

    @staticmethod
    def count_unread_for_device(device_id: str) -> int:
        if not device_id:
            return 0
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            hidden_ids = DeviceNotificationModel.get_hidden_ids(device_id)
            read_ids = DeviceNotificationModel.get_read_ids(device_id)

            query = "SELECT COUNT(*) AS c FROM notifications WHERE 1=1"
            params = []

            if hidden_ids:
                placeholders = ",".join("?" * len(hidden_ids))
                query += f" AND id NOT IN ({placeholders})"
                params.extend(hidden_ids)

            if read_ids:
                placeholders = ",".join("?" * len(read_ids))
                query += f" AND id NOT IN ({placeholders})"
                params.extend(read_ids)

            cursor.execute(query, params)
            return cursor.fetchone()["c"]
        finally:
            cursor.close()

    @staticmethod
    def cleanup_orphans() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                DELETE FROM device_notifications
                WHERE notification_id NOT IN (
                    SELECT id FROM notifications
                )
            """)
            deleted = cursor.rowcount if cursor.rowcount > 0 else 0

            if deleted > 0:
                logger.info(
                    f"{Colors.YELLOW}🧹 حذف {deleted} سجل يتيم "
                    f"من device_notifications{Colors.RESET}"
                )

            return deleted

        except Exception as exc:
            logger.error(
                f"{Colors.RED}❌ فشل حذف السجلات اليتيمة: {exc}{Colors.RESET}"
            )
            return 0

        finally:
            cursor.close()

    @staticmethod
    def count() -> int:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT COUNT(*) AS c FROM device_notifications")
            return cursor.fetchone()["c"]
        finally:
            cursor.close()


# ============================================================
# 🎯 ClientCapabilitiesModel
# ============================================================

class ClientCapabilitiesModel:

    @staticmethod
    def save(device_id: str, capabilities) -> bool:
        if not device_id:
            return False

        from core.client_capabilities import ClientCapabilities
        if not isinstance(capabilities, ClientCapabilities):
            return False

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            from core.time_utils import utc_datetime_str

            cursor.execute("""
                INSERT INTO client_capabilities
                (device_id, capabilities, device_model, android_version,
                 exoplayer_version, device_tier, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    capabilities = excluded.capabilities,
                    device_model = excluded.device_model,
                    android_version = excluded.android_version,
                    exoplayer_version = excluded.exoplayer_version,
                    device_tier = excluded.device_tier,
                    updated_at = excluded.updated_at
            """, (
                device_id,
                capabilities.to_json(),
                capabilities.device_model,
                capabilities.android_version,
                capabilities.exoplayer_version,
                capabilities.device_tier,
                utc_datetime_str(),
            ))

            logger.info(
                f"🎯 ClientCapabilities saved: "
                f"{device_id[:12]}... [{capabilities.device_tier}]"
            )
            return True

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل حفظ capabilities: {exc}")
            return False

        finally:
            cursor.close()

    @staticmethod
    def get(device_id: str):
        if not device_id:
            return None

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                SELECT capabilities FROM client_capabilities
                WHERE device_id = ?
            """, (device_id,))

            row = cursor.fetchone()
            if not row:
                return None

            from core.client_capabilities import ClientCapabilities
            return ClientCapabilities.from_json(row["capabilities"])

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل جلب capabilities: {exc}")
            return None

        finally:
            cursor.close()

    @staticmethod
    def get_or_default(device_id: str):
        from core.client_capabilities import ClientCapabilities

        caps = ClientCapabilitiesModel.get(device_id)
        if caps:
            return caps

        return ClientCapabilities.default_android()

    @staticmethod
    def get_all() -> list:
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("""
                SELECT device_id, device_model, android_version,
                       exoplayer_version, device_tier, updated_at
                FROM client_capabilities
                ORDER BY updated_at DESC
            """)

            return [dict(r) for r in cursor.fetchall()]

        finally:
            cursor.close()

    @staticmethod
    def delete(device_id: str) -> bool:
        if not device_id:
            return False

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute(
                "DELETE FROM client_capabilities WHERE device_id = ?",
                (device_id,)
            )
            return cursor.rowcount > 0

        finally:
            cursor.close()


# ============================================================
# 🎬 PlaybackSessionModel
# ============================================================

class PlaybackSessionModel:

    @staticmethod
    def start(session_id, device_id, item_id, media_id=None,
              mode="direct_play", stream_url=None,
              start_position=0, duration=0):
        if not session_id or not device_id or not item_id:
            return False

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            from core.time_utils import utc_datetime_str

            cursor.execute("""
                INSERT INTO playback_sessions
                (session_id, device_id, item_id, media_id, mode,
                 stream_url, start_position, last_position, duration,
                 is_active, started_at, last_heartbeat)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """, (
                session_id, device_id, item_id, media_id, mode,
                stream_url, start_position, start_position, duration,
                utc_datetime_str(), utc_datetime_str(),
            ))

            logger.info(
                f"🎬 Session started: {session_id[:8]}... "
                f"device={device_id[:12]}... item={item_id} mode={mode}"
            )
            return True

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل بدء الجلسة: {exc}")
            return False
        finally:
            cursor.close()

    @staticmethod
    def heartbeat(session_id, last_position=None):
        if not session_id:
            return False

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            from core.time_utils import utc_datetime_str

            if last_position is not None:
                cursor.execute("""
                    UPDATE playback_sessions
                    SET last_heartbeat = ?, last_position = ?
                    WHERE session_id = ? AND is_active = 1
                """, (utc_datetime_str(), last_position, session_id))
            else:
                cursor.execute("""
                    UPDATE playback_sessions
                    SET last_heartbeat = ?
                    WHERE session_id = ? AND is_active = 1
                """, (utc_datetime_str(), session_id))

            return cursor.rowcount > 0

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل تحديث الجلسة: {exc}")
            return False
        finally:
            cursor.close()

    @staticmethod
    def stop(session_id, reason="user_stop"):
        if not session_id:
            return False

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            from core.time_utils import utc_datetime_str

            cursor.execute("""
                UPDATE playback_sessions
                SET is_active = 0, stopped_at = ?, stop_reason = ?
                WHERE session_id = ?
            """, (utc_datetime_str(), reason, session_id))

            ok = cursor.rowcount > 0
            if ok:
                logger.info(f"🛑 Session stopped: {session_id[:8]}... reason={reason}")
            return ok

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل إيقاف الجلسة: {exc}")
            return False
        finally:
            cursor.close()

    @staticmethod
    def get(session_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM playback_sessions WHERE session_id = ?",
                (session_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            cursor.close()

    @staticmethod
    def get_active(seconds=120):
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                SELECT ps.*,
                       cd.device_name, cd.device_model,
                       cd.os_version, cd.app_version,
                       m.title AS media_title, m.type AS media_type,
                       m.cover_image AS media_cover,
                       i.file_name, i.season_number, i.episode_number
                FROM playback_sessions ps
                LEFT JOIN connected_devices cd ON cd.device_id = ps.device_id
                LEFT JOIN media m ON m.id = ps.media_id
                LEFT JOIN items i ON i.id = ps.item_id
                WHERE ps.is_active = 1
                  AND ps.last_heartbeat > datetime('now', '-{seconds} seconds')
                ORDER BY ps.last_heartbeat DESC
            """)
            return [dict(r) for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def get_by_device(device_id, limit=20):
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT * FROM playback_sessions
                WHERE device_id = ?
                ORDER BY started_at DESC LIMIT ?
            """, (device_id, limit))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def cleanup_stale(seconds=300):
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            from core.time_utils import utc_datetime_str

            cursor.execute(f"""
                UPDATE playback_sessions
                SET is_active = 0, stopped_at = ?, stop_reason = 'stale'
                WHERE is_active = 1
                  AND last_heartbeat < datetime('now', '-{seconds} seconds')
            """, (utc_datetime_str(),))

            count = cursor.rowcount if cursor.rowcount > 0 else 0
            if count > 0:
                logger.info(f"🧹 تنظيف {count} جلسة ميتة")
            return count
        finally:
            cursor.close()

    @staticmethod
    def cleanup_old(days=7):
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                DELETE FROM playback_sessions
                WHERE is_active = 0
                  AND started_at < datetime('now', '-{days} days')
            """)
            return cursor.rowcount if cursor.rowcount > 0 else 0
        finally:
            cursor.close()

    @staticmethod
    def count_active(seconds=120):
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                SELECT COUNT(*) AS c FROM playback_sessions
                WHERE is_active = 1
                  AND last_heartbeat > datetime('now', '-{seconds} seconds')
            """)
            row = cursor.fetchone()
            return row["c"] if row else 0
        finally:
            cursor.close()