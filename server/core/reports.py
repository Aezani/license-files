"""
🚩 MizPlex — نظام البلاغات (Reports System)
==============================================
- جدول واحد: reports
- Model: ReportModel
- بلاغات الفيديو (بطيء، ناقص، صوت، صورة، لا يعمل، أخرى)

✅ الإصدار 1.1:
- 🆕 delete_many() للحذف الجماعي

✅ الإصدار 1.0:
- 🆕 6 أنواع بلاغ: slow / incomplete / audio / video / no_play / other
- 🆕 priority تلقائي: no_play=2, incomplete=1, الباقي=0
- 🆕 ربط بـ media_id + item_id (للمسلسل)
- 🆕 admin_notes للسيرفر فقط
- 🆕 لا يستخدم notifications (صامت)
"""

import sqlite3
import logging
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from core.database import get_db_connection, log_activity
from config import Colors

logger = logging.getLogger("mizplex.reports")


# ============================================================
# 📋 Schema
# ============================================================

REPORTS_SCHEMA_SQL = """
-- ═══════════════════════════════════════════════════════════
-- 18. 🆕 بلاغات الفيديو (Reports)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    device_name TEXT,
    device_model TEXT,
    device_os TEXT,
    app_version TEXT,
    media_id INTEGER NOT NULL,
    media_title TEXT,
    media_type TEXT NOT NULL DEFAULT 'movie'
        CHECK(media_type IN ('movie', 'series')),
    item_id INTEGER,
    season_number INTEGER,
    episode_number INTEGER,
    issue_type TEXT NOT NULL DEFAULT 'other'
        CHECK(issue_type IN ('slow', 'incomplete', 'audio', 'video', 'no_play', 'other')),
    notes TEXT,
    priority INTEGER DEFAULT 0 CHECK(priority IN (0, 1, 2)),
    status TEXT NOT NULL DEFAULT 'new'
        CHECK(status IN ('new', 'investigating', 'fixed', 'ignored')),
    admin_notes TEXT,
    is_archived INTEGER DEFAULT 0 CHECK(is_archived IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_reports_device ON reports(device_id);
CREATE INDEX IF NOT EXISTS idx_reports_media ON reports(media_id);
CREATE INDEX IF NOT EXISTS idx_reports_item ON reports(item_id);
CREATE INDEX IF NOT EXISTS idx_reports_status ON reports(status);
CREATE INDEX IF NOT EXISTS idx_reports_issue ON reports(issue_type);
CREATE INDEX IF NOT EXISTS idx_reports_created ON reports(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reports_archived ON reports(is_archived);
CREATE INDEX IF NOT EXISTS idx_reports_priority ON reports(priority DESC);
"""


# الحدود القصوى
MAX_NOTES_LENGTH = 500
MAX_DEVICE_FIELD_LENGTH = 100
MAX_APP_VERSION_LENGTH = 20
MAX_MEDIA_TITLE_LENGTH = 300

VALID_ISSUE_TYPES = ("slow", "incomplete", "audio", "video", "no_play", "other")
VALID_STATUSES = ("new", "investigating", "fixed", "ignored")


def init_reports_tables() -> None:
    """يُنشئ جدول البلاغات إن لم يكن موجوداً."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.executescript(REPORTS_SCHEMA_SQL)
        logger.info(f"{Colors.GREEN}✅ جدول البلاغات جاهز{Colors.RESET}")
    except sqlite3.Error as exc:
        logger.error(f"❌ فشل إنشاء جدول البلاغات: {exc}")
        raise
    finally:
        cursor.close()


# ============================================================
# 🆕 Helper: تحويل created_at إلى ISO 8601 UTC
# ============================================================

def _to_iso_utc(created_at_str: str) -> str:
    """تحويل "2026-09-17 10:51:59" → "2026-09-17T10:51:59Z"."""
    if not created_at_str:
        return ""
    try:
        if 'T' in created_at_str and (
            created_at_str.endswith('Z') or created_at_str.endswith('+00:00')
        ):
            return created_at_str

        created_at_str = created_at_str.replace('T', ' ')
        if '.' in created_at_str:
            created_at_str = created_at_str.split('.')[0]

        dt = datetime.strptime(created_at_str, "%Y-%m-%d %H:%M:%S")
        dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return created_at_str or ""


def _truncate(value: Optional[str], max_len: int) -> Optional[str]:
    """قصّ النص إلى الحد الأقصى."""
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    if len(value) > max_len:
        return value[:max_len]
    return value


def _compute_priority(issue_type: str) -> int:
    """
    حساب الأولوية تلقائياً حسب نوع البلاغ:
    - no_play = 2 (عاجل)
    - incomplete = 1 (مهم)
    - slow / audio / video / other = 0 (عادي)
    """
    if issue_type == "no_play":
        return 2
    if issue_type == "incomplete":
        return 1
    return 0


# ============================================================
# 🚩 ReportModel
# ============================================================

class ReportModel:
    """إدارة بلاغات الفيديو."""

    @staticmethod
    def create(
        device_id: str,
        media_id: int,
        media_title: str,
        media_type: str = "movie",
        issue_type: str = "other",
        device_name: str = None,
        device_model: str = None,
        device_os: str = None,
        app_version: str = None,
        item_id: int = None,
        season_number: int = None,
        episode_number: int = None,
        notes: str = None,
    ) -> Optional[int]:
        """إنشاء بلاغ جديد. يُعيد id أو None."""
        if not device_id or not media_id:
            return None

        device_id = _truncate(device_id, 100)
        if not device_id:
            return None

        if media_type not in ("movie", "series"):
            media_type = "movie"

        if issue_type not in VALID_ISSUE_TYPES:
            issue_type = "other"

        media_title = _truncate(media_title, MAX_MEDIA_TITLE_LENGTH) or "—"
        notes = _truncate(notes, MAX_NOTES_LENGTH)
        device_name = _truncate(device_name, MAX_DEVICE_FIELD_LENGTH)
        device_model = _truncate(device_model, MAX_DEVICE_FIELD_LENGTH)
        device_os = _truncate(device_os, MAX_DEVICE_FIELD_LENGTH)
        app_version = _truncate(app_version, MAX_APP_VERSION_LENGTH)

        try:
            media_id = int(media_id)
        except (TypeError, ValueError):
            return None

        try:
            item_id = int(item_id) if item_id is not None else None
        except (TypeError, ValueError):
            item_id = None

        try:
            season_number = int(season_number) if season_number is not None else None
        except (TypeError, ValueError):
            season_number = None

        try:
            episode_number = int(episode_number) if episode_number is not None else None
        except (TypeError, ValueError):
            episode_number = None

        priority = _compute_priority(issue_type)

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            from core.time_utils import utc_datetime_str

            cursor.execute("""
                INSERT INTO reports
                (device_id, device_name, device_model, device_os, app_version,
                 media_id, media_title, media_type,
                 item_id, season_number, episode_number,
                 issue_type, notes, priority, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
            """, (
                device_id, device_name, device_model, device_os, app_version,
                media_id, media_title, media_type,
                item_id, season_number, episode_number,
                issue_type, notes, priority,
                utc_datetime_str(),
            ))
            report_id = cursor.lastrowid

            log_activity(
                "report_create",
                f"id={report_id}, media={media_id}, issue={issue_type}, "
                f"device={device_id[:12]}..."
            )

            logger.info(
                f"{Colors.GREEN}🚩 بلاغ جديد #{report_id} — "
                f"media={media_id} ({issue_type}){Colors.RESET}"
            )

            return report_id
        except sqlite3.Error as exc:
            logger.error(f"❌ فشل إنشاء بلاغ: {exc}")
            return None
        finally:
            cursor.close()

    @staticmethod
    def get_by_id(report_id: int) -> Optional[Dict[str, Any]]:
        """جلب بلاغ واحد."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT * FROM reports WHERE id = ?", (report_id,))
            row = cursor.fetchone()
            if not row:
                return None
            report = dict(row)
            report["created_at_iso"] = _to_iso_utc(str(report.get("created_at", "")))
            report["updated_at_iso"] = _to_iso_utc(str(report.get("updated_at", "")))
            return report
        finally:
            cursor.close()

    @staticmethod
    def get_all(
        limit: int = 100,
        offset: int = 0,
        status: str = None,
        issue_type: str = None,
        media_id: int = None,
        is_archived: int = 0,
    ) -> List[Dict[str, Any]]:
        """جلب البلاغات مع فلاتر."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            query = "SELECT * FROM reports WHERE is_archived = ?"
            params = [is_archived]

            if status:
                query += " AND status = ?"
                params.append(status)

            if issue_type:
                query += " AND issue_type = ?"
                params.append(issue_type)

            if media_id:
                query += " AND media_id = ?"
                params.append(media_id)

            query += " ORDER BY priority DESC, created_at DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])

            cursor.execute(query, params)
            rows = [dict(r) for r in cursor.fetchall()]

            for row in rows:
                row["created_at_iso"] = _to_iso_utc(str(row.get("created_at", "")))
                row["updated_at_iso"] = _to_iso_utc(str(row.get("updated_at", "")))

            return rows
        finally:
            cursor.close()

    @staticmethod
    def count_stats() -> Dict[str, int]:
        """إحصائيات البلاغات."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            stats = {
                "total": 0,
                "new": 0,
                "investigating": 0,
                "fixed": 0,
                "ignored": 0,
                "archived": 0,
                "urgent": 0,
            }

            cursor.execute("SELECT COUNT(*) AS c FROM reports WHERE is_archived = 0")
            stats["total"] = cursor.fetchone()["c"]

            cursor.execute("""
                SELECT status, COUNT(*) AS c FROM reports
                WHERE is_archived = 0 GROUP BY status
            """)
            for row in cursor.fetchall():
                stats[row["status"]] = row["c"]

            cursor.execute("SELECT COUNT(*) AS c FROM reports WHERE is_archived = 1")
            stats["archived"] = cursor.fetchone()["c"]

            cursor.execute("""
                SELECT COUNT(*) AS c FROM reports
                WHERE is_archived = 0 AND priority = 2
            """)
            stats["urgent"] = cursor.fetchone()["c"]

            return stats
        finally:
            cursor.close()

    @staticmethod
    def count_new() -> int:
        """عدد البلاغات الجديدة (للبادج)."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT COUNT(*) AS c FROM reports
                WHERE is_archived = 0 AND status = 'new'
            """)
            return cursor.fetchone()["c"]
        finally:
            cursor.close()

    @staticmethod
    def get_top_reported(limit: int = 10) -> List[Dict[str, Any]]:
        """
        أكثر الوسائط التي فيها بلاغات.
        يُستخدم في اللوحة (رسم بياني).
        """
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT media_id, media_title, media_type,
                       COUNT(*) AS reports_count
                FROM reports
                WHERE is_archived = 0
                GROUP BY media_id
                ORDER BY reports_count DESC
                LIMIT ?
            """, (limit,))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            cursor.close()

    @staticmethod
    def update_status(report_id: int, status: str) -> bool:
        """تحديث حالة البلاغ."""
        if status not in VALID_STATUSES:
            return False

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE reports
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (status, report_id))
            ok = cursor.rowcount > 0
            if ok:
                log_activity("report_update_status", f"id={report_id}, status={status}")
            return ok
        finally:
            cursor.close()

    @staticmethod
    def set_priority(report_id: int, priority: int) -> bool:
        """تعيين أولوية."""
        try:
            priority = int(priority)
            if priority not in (0, 1, 2):
                return False
        except (TypeError, ValueError):
            return False

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE reports
                SET priority = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (priority, report_id))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def set_admin_notes(report_id: int, notes: str) -> bool:
        """حفظ ملاحظات الأدمن."""
        notes = _truncate(notes, 2000)
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE reports
                SET admin_notes = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (notes, report_id))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def archive(report_id: int) -> bool:
        """أرشفة بلاغ."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE reports
                SET is_archived = 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (report_id,))
            ok = cursor.rowcount > 0
            if ok:
                log_activity("report_archive", f"id={report_id}")
            return ok
        finally:
            cursor.close()

    @staticmethod
    def unarchive(report_id: int) -> bool:
        """إلغاء الأرشفة."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE reports
                SET is_archived = 0, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (report_id,))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def delete(report_id: int) -> bool:
        """حذف نهائي."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            ok = cursor.rowcount > 0
            if ok:
                log_activity("report_delete", f"id={report_id}")
            return ok
        finally:
            cursor.close()

    # ═══════════════════════════════════════════════════════════
    # ✨ جديد: الحذف الجماعي
    # ═══════════════════════════════════════════════════════════

    @staticmethod
    def delete_many(ids: list) -> int:
        """
        حذف عدة بلاغات دفعة واحدة.

        Args:
            ids: قائمة معرفات البلاغات

        Returns:
            عدد البلاغات المحذوفة فعلياً
        """
        if not ids:
            return 0

        try:
            clean_ids = [int(i) for i in ids if i is not None]
        except (ValueError, TypeError):
            return 0

        if not clean_ids:
            return 0

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            placeholders = ",".join("?" * len(clean_ids))
            cursor.execute(
                f"DELETE FROM reports WHERE id IN ({placeholders})",
                clean_ids,
            )
            deleted = cursor.rowcount

            if deleted > 0:
                log_activity(
                    "report_bulk_delete",
                    f"deleted={deleted}, ids={clean_ids[:20]}"
                )
                logger.info(
                    f"{Colors.GREEN}🗑️ حذف جماعي: {deleted} بلاغ{Colors.RESET}"
                )

            return deleted

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل الحذف الجماعي للبلاغات: {exc}")
            return 0
        finally:
            cursor.close()