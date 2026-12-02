"""
📬 MizPlex — نظام صندوق البريد (Feedback System)
==================================================
- جدولا DB: feedback_messages + feedback_replies
- Models: FeedbackModel, FeedbackReplyModel
- لا يستخدم جدول notifications (الردود منفصلة تماماً)

✅ الإصدار 1.2:
- 🆕 delete_many() للحذف الجماعي
- 🆕 إزالة إنشاء الإشعار في notifications
- 🆕 الردود تُسلَّم عبر /api/feedback/pending فقط

✅ الإصدار 1.0:
- 🆕 5 أنواع: suggestion / complaint / bug / question / other
- 🆕 priority (0/1/2)
- 🆕 admin_notes
- 🆕 dismissed_at يُعلَّم من السيرفر
"""

import json
import sqlite3
import logging
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from core.database import get_db_connection, log_activity
from config import Colors

logger = logging.getLogger("mizplex.feedback")


# ============================================================
# 📋 Schema
# ============================================================

FEEDBACK_SCHEMA_SQL = """
-- ═══════════════════════════════════════════════════════════
-- 16. صندوق البريد (Feedback Messages)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS feedback_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    device_name TEXT,
    device_model TEXT,
    device_os TEXT,
    app_version TEXT,
    ip_address TEXT,
    type TEXT NOT NULL DEFAULT 'suggestion'
        CHECK(type IN ('suggestion', 'complaint', 'bug', 'question', 'other')),
    content TEXT NOT NULL,
    attachments TEXT,
    priority INTEGER DEFAULT 0 CHECK(priority IN (0, 1, 2)),
    status TEXT NOT NULL DEFAULT 'new'
        CHECK(status IN ('new', 'read', 'replied', 'archived')),
    is_archived INTEGER DEFAULT 0 CHECK(is_archived IN (0, 1)),
    admin_notes TEXT,
    read_at TIMESTAMP,
    replied_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_feedback_device ON feedback_messages(device_id);
CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_messages(status);
CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback_messages(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_archived ON feedback_messages(is_archived);
CREATE INDEX IF NOT EXISTS idx_feedback_type ON feedback_messages(type);
CREATE INDEX IF NOT EXISTS idx_feedback_priority ON feedback_messages(priority DESC);

-- ═══════════════════════════════════════════════════════════
-- 17. ردود السيرفر (Feedback Replies)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS feedback_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id INTEGER NOT NULL,
    device_id TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delivered_at TIMESTAMP,
    read_at TIMESTAMP,
    dismissed_at TIMESTAMP,
    FOREIGN KEY (feedback_id) REFERENCES feedback_messages(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fb_reply_feedback ON feedback_replies(feedback_id);
CREATE INDEX IF NOT EXISTS idx_fb_reply_device ON feedback_replies(device_id);
CREATE INDEX IF NOT EXISTS idx_fb_reply_delivered ON feedback_replies(delivered_at);
CREATE INDEX IF NOT EXISTS idx_fb_reply_dismissed ON feedback_replies(dismissed_at);
"""


# الحدود القصوى
MAX_MESSAGE_LENGTH = 1000
MAX_REPLY_LENGTH = 500
MAX_DEVICE_FIELD_LENGTH = 100
MAX_APP_VERSION_LENGTH = 20

VALID_TYPES = ("suggestion", "complaint", "bug", "question", "other")


def init_feedback_tables() -> None:
    """يُنشئ جداول صندوق البريد إن لم تكن موجودة."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.executescript(FEEDBACK_SCHEMA_SQL)
        logger.info(f"{Colors.GREEN}✅ جداول صندوق البريد جاهزة{Colors.RESET}")
    except sqlite3.Error as exc:
        logger.error(f"❌ فشل إنشاء جداول صندوق البريد: {exc}")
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


# ============================================================
# 📬 FeedbackModel — رسائل الأجهزة
# ============================================================

class FeedbackModel:
    """إدارة رسائل صندوق البريد."""

    @staticmethod
    def create(
        device_id: str,
        content: str,
        feedback_type: str = "suggestion",
        device_name: str = None,
        device_model: str = None,
        device_os: str = None,
        app_version: str = None,
        ip_address: str = None,
        priority: int = 0,
    ) -> Optional[int]:
        """إنشاء رسالة جديدة. يُعيد id أو None."""
        if not device_id or not content or not content.strip():
            return None

        device_id = _truncate(device_id, 100)
        if not device_id:
            return None

        if feedback_type not in VALID_TYPES:
            feedback_type = "suggestion"

        content = _truncate(content, MAX_MESSAGE_LENGTH)
        if not content:
            return None

        device_name = _truncate(device_name, MAX_DEVICE_FIELD_LENGTH)
        device_model = _truncate(device_model, MAX_DEVICE_FIELD_LENGTH)
        device_os = _truncate(device_os, MAX_DEVICE_FIELD_LENGTH)
        app_version = _truncate(app_version, MAX_APP_VERSION_LENGTH)
        ip_address = _truncate(ip_address, 45)

        try:
            priority = int(priority)
            if priority not in (0, 1, 2):
                priority = 0
        except (TypeError, ValueError):
            priority = 0

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            from core.time_utils import utc_datetime_str

            cursor.execute("""
                INSERT INTO feedback_messages
                (device_id, device_name, device_model, device_os, app_version,
                 ip_address, type, content, priority, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
            """, (
                device_id, device_name, device_model, device_os, app_version,
                ip_address, feedback_type, content, priority,
                utc_datetime_str(),
            ))
            feedback_id = cursor.lastrowid

            log_activity(
                "feedback_create",
                f"id={feedback_id}, device={device_id[:12]}..., type={feedback_type}"
            )

            logger.info(
                f"{Colors.GREEN}📬 رسالة جديدة #{feedback_id} "
                f"من {device_id[:12]}... ({feedback_type}){Colors.RESET}"
            )

            return feedback_id
        except sqlite3.Error as exc:
            logger.error(f"❌ فشل إنشاء رسالة: {exc}")
            return None
        finally:
            cursor.close()

    @staticmethod
    def get_by_id(feedback_id: int) -> Optional[Dict[str, Any]]:
        """جلب رسالة واحدة مع الرد إن وُجد."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM feedback_messages WHERE id = ?",
                (feedback_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None

            msg = dict(row)
            msg["created_at_iso"] = _to_iso_utc(str(msg.get("created_at", "")))

            cursor.execute("""
                SELECT * FROM feedback_replies
                WHERE feedback_id = ?
                ORDER BY created_at DESC LIMIT 1
            """, (feedback_id,))
            reply_row = cursor.fetchone()
            if reply_row:
                reply = dict(reply_row)
                reply["created_at_iso"] = _to_iso_utc(str(reply.get("created_at", "")))
                msg["reply"] = reply
            else:
                msg["reply"] = None

            return msg
        finally:
            cursor.close()

    @staticmethod
    def get_all(
        limit: int = 100,
        offset: int = 0,
        status: str = None,
        feedback_type: str = None,
        is_archived: int = 0,
    ) -> List[Dict[str, Any]]:
        """جلب الرسائل مع فلاتر."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            query = "SELECT * FROM feedback_messages WHERE is_archived = ?"
            params = [is_archived]

            if status:
                query += " AND status = ?"
                params.append(status)

            if feedback_type:
                query += " AND type = ?"
                params.append(feedback_type)

            query += " ORDER BY priority DESC, created_at DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])

            cursor.execute(query, params)
            rows = [dict(r) for r in cursor.fetchall()]

            for row in rows:
                row["created_at_iso"] = _to_iso_utc(str(row.get("created_at", "")))

            return rows
        finally:
            cursor.close()

    @staticmethod
    def get_by_device(device_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        """جلب رسائل جهاز معيّن."""
        if not device_id:
            return []
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT * FROM feedback_messages
                WHERE device_id = ?
                ORDER BY created_at DESC LIMIT ?
            """, (device_id, limit))
            rows = [dict(r) for r in cursor.fetchall()]
            for row in rows:
                row["created_at_iso"] = _to_iso_utc(str(row.get("created_at", "")))
            return rows
        finally:
            cursor.close()

    @staticmethod
    def count_stats() -> Dict[str, int]:
        """إحصائيات صندوق البريد."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            stats = {
                "total": 0,
                "new": 0,
                "read": 0,
                "replied": 0,
                "archived": 0,
                "urgent": 0,
            }

            cursor.execute(
                "SELECT COUNT(*) AS c FROM feedback_messages WHERE is_archived = 0"
            )
            stats["total"] = cursor.fetchone()["c"]

            cursor.execute("""
                SELECT status, COUNT(*) AS c FROM feedback_messages
                WHERE is_archived = 0 GROUP BY status
            """)
            for row in cursor.fetchall():
                stats[row["status"]] = row["c"]

            cursor.execute(
                "SELECT COUNT(*) AS c FROM feedback_messages WHERE is_archived = 1"
            )
            stats["archived"] = cursor.fetchone()["c"]

            cursor.execute("""
                SELECT COUNT(*) AS c FROM feedback_messages
                WHERE is_archived = 0 AND priority = 2
            """)
            stats["urgent"] = cursor.fetchone()["c"]

            return stats
        finally:
            cursor.close()

    @staticmethod
    def count_unread() -> int:
        """عدد الرسائل الجديدة (غير المقروءة)."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT COUNT(*) AS c FROM feedback_messages
                WHERE is_archived = 0 AND status = 'new'
            """)
            return cursor.fetchone()["c"]
        finally:
            cursor.close()

    @staticmethod
    def mark_read(feedback_id: int) -> bool:
        """تعليم كمقروء."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE feedback_messages
                SET status = CASE
                        WHEN status = 'new' THEN 'read'
                        ELSE status
                    END,
                    read_at = COALESCE(read_at, CURRENT_TIMESTAMP)
                WHERE id = ?
            """, (feedback_id,))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def archive(feedback_id: int) -> bool:
        """أرشفة رسالة."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE feedback_messages
                SET is_archived = 1, status = 'archived'
                WHERE id = ?
            """, (feedback_id,))
            ok = cursor.rowcount > 0
            if ok:
                log_activity("feedback_archive", f"id={feedback_id}")
            return ok
        finally:
            cursor.close()

    @staticmethod
    def unarchive(feedback_id: int) -> bool:
        """إلغاء الأرشفة."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE feedback_messages
                SET is_archived = 0,
                    status = CASE
                        WHEN status = 'archived' THEN 'read'
                        ELSE status
                    END
                WHERE id = ?
            """, (feedback_id,))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def set_priority(feedback_id: int, priority: int) -> bool:
        """تعيين أولوية (0/1/2)."""
        try:
            priority = int(priority)
            if priority not in (0, 1, 2):
                return False
        except (TypeError, ValueError):
            return False

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE feedback_messages SET priority = ? WHERE id = ?",
                (priority, feedback_id),
            )
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def set_admin_notes(feedback_id: int, notes: str) -> bool:
        """حفظ ملاحظات الأدمن."""
        notes = _truncate(notes, 2000)
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE feedback_messages SET admin_notes = ? WHERE id = ?",
                (notes, feedback_id),
            )
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def delete(feedback_id: int) -> bool:
        """حذف نهائي (CASCADE يحذف الردود)."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM feedback_messages WHERE id = ?", (feedback_id,))
            ok = cursor.rowcount > 0
            if ok:
                log_activity("feedback_delete", f"id={feedback_id}")
            return ok
        finally:
            cursor.close()

    # ═══════════════════════════════════════════════════════════
    # ✨ جديد: الحذف الجماعي
    # ═══════════════════════════════════════════════════════════

    @staticmethod
    def delete_many(ids: list) -> int:
        """
        حذف عدة رسائل دفعة واحدة.

        Args:
            ids: قائمة معرفات الرسائل

        Returns:
            عدد الرسائل المحذوفة فعلياً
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
                f"DELETE FROM feedback_messages WHERE id IN ({placeholders})",
                clean_ids,
            )
            deleted = cursor.rowcount

            if deleted > 0:
                log_activity(
                    "feedback_bulk_delete",
                    f"deleted={deleted}, ids={clean_ids[:20]}"
                )
                logger.info(
                    f"{Colors.GREEN}🗑️ حذف جماعي: {deleted} رسالة{Colors.RESET}"
                )

            return deleted

        except sqlite3.Error as exc:
            logger.error(f"❌ فشل الحذف الجماعي للرسائل: {exc}")
            return 0
        finally:
            cursor.close()


# ============================================================
# 💬 FeedbackReplyModel — ردود السيرفر (بدون notifications)
# ============================================================

class FeedbackReplyModel:
    """
    إدارة الردود من السيرفر.

    ✅ الإصدار 1.1: لا يُنشئ إشعاراً في جدول notifications.
    الردود تُسلَّم عبر /api/feedback/pending فقط.
    """

    @staticmethod
    def create(feedback_id: int, content: str) -> Optional[int]:
        """
        إنشاء رد (بدون إشعار في notifications).
        يُعيد id أو None.
        """
        if not content or not content.strip():
            return None

        content = _truncate(content, MAX_REPLY_LENGTH)
        if not content:
            return None

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT device_id FROM feedback_messages WHERE id = ?
            """, (feedback_id,))
            row = cursor.fetchone()
            if not row:
                return None

            device_id = row["device_id"]

            cursor.execute("""
                INSERT INTO feedback_replies
                (feedback_id, device_id, content)
                VALUES (?, ?, ?)
            """, (feedback_id, device_id, content))
            reply_id = cursor.lastrowid

            cursor.execute("""
                UPDATE feedback_messages
                SET status = 'replied',
                    replied_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (feedback_id,))

            log_activity(
                "feedback_reply",
                f"feedback_id={feedback_id}, reply_id={reply_id}"
            )

            logger.info(
                f"{Colors.GREEN}💬 رد جديد #{reply_id} على الرسالة "
                f"#{feedback_id}{Colors.RESET}"
            )

            return reply_id
        except sqlite3.Error as exc:
            logger.error(f"❌ فشل إنشاء الرد: {exc}")
            return None
        finally:
            cursor.close()

    @staticmethod
    def get_by_id(reply_id: int) -> Optional[Dict[str, Any]]:
        """جلب رد واحد."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT * FROM feedback_replies WHERE id = ?", (reply_id,))
            row = cursor.fetchone()
            if not row:
                return None
            reply = dict(row)
            reply["created_at_iso"] = _to_iso_utc(str(reply.get("created_at", "")))
            return reply
        finally:
            cursor.close()

    @staticmethod
    def get_by_feedback(feedback_id: int) -> List[Dict[str, Any]]:
        """جلب كل ردود رسالة."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT * FROM feedback_replies
                WHERE feedback_id = ?
                ORDER BY created_at ASC
            """, (feedback_id,))
            rows = [dict(r) for r in cursor.fetchall()]
            for row in rows:
                row["created_at_iso"] = _to_iso_utc(str(row.get("created_at", "")))
            return rows
        finally:
            cursor.close()

    @staticmethod
    def get_pending_for_device(device_id: str) -> List[Dict[str, Any]]:
        """
        جلب الردود غير المُسلَّمة لجهاز.
        (delivered_at IS NULL) → تُعلَّم كمُسلَّمة بعد الاستدعاء.
        """
        if not device_id:
            return []

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT r.*, m.device_name, m.type AS feedback_type,
                       m.content AS original_content
                FROM feedback_replies r
                JOIN feedback_messages m ON m.id = r.feedback_id
                WHERE r.device_id = ?
                  AND r.delivered_at IS NULL
                  AND r.dismissed_at IS NULL
                ORDER BY r.created_at ASC
            """, (device_id,))

            rows = [dict(r) for r in cursor.fetchall()]

            if rows:
                ids = [r["id"] for r in rows]
                placeholders = ",".join("?" * len(ids))
                cursor.execute(f"""
                    UPDATE feedback_replies
                    SET delivered_at = CURRENT_TIMESTAMP
                    WHERE id IN ({placeholders})
                """, ids)

            for row in rows:
                row["created_at_iso"] = _to_iso_utc(str(row.get("created_at", "")))

            return rows
        finally:
            cursor.close()

    @staticmethod
    def mark_read(reply_id: int) -> bool:
        """تعليم رد كمقروء."""
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE feedback_replies
                SET read_at = COALESCE(read_at, CURRENT_TIMESTAMP)
                WHERE id = ?
            """, (reply_id,))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def mark_dismissed(reply_id: int, device_id: str) -> bool:
        """تعليم رد كمُغلق من الجهاز."""
        if not device_id:
            return False
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                UPDATE feedback_replies
                SET dismissed_at = CURRENT_TIMESTAMP,
                    read_at = COALESCE(read_at, CURRENT_TIMESTAMP)
                WHERE id = ? AND device_id = ?
            """, (reply_id, device_id))
            return cursor.rowcount > 0
        finally:
            cursor.close()

    @staticmethod
    def count_pending(device_id: str) -> int:
        """عدد الردود غير المُسلَّمة."""
        if not device_id:
            return 0
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT COUNT(*) AS c FROM feedback_replies
                WHERE device_id = ?
                  AND delivered_at IS NULL
                  AND dismissed_at IS NULL
            """, (device_id,))
            return cursor.fetchone()["c"]
        finally:
            cursor.close()