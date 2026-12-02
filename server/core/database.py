"""
🗄️ MizPlex — قاعدة البيانات
============================
- 21 جدول (بما فيها notifications + AI)
- Migration تلقائي
- WAL mode
- Indexes محسّنة للبحث
- إعدادات سرعة التنزيل (KB/s)
- إعدادات احتفاظ الإشعارات
- إعداد البث المباشر
- 🆕 جداول AI Resolver (ai_title_cache, ai_usage_log)

✅ الإصدار 4.0:
- 🆕 جداول AI Agent في init_database()
- 🆕 إعدادات AI الافتراضية
- 🆕 _init_ai_settings()

✅ الإصدار 3.4:
- 🆕 عمود reason في device_activity
- 🆕 عمود file_size في device_activity
- 🆕 عمود media_type في device_activity
- 🆕 فهارس جديدة للأرشيف
"""

import os
import sqlite3
import logging
import threading

from config import (
    DB_PATH,
    ADMIN_USERNAME,
    ADMIN_PASSWORD,
    Colors,
)

logger = logging.getLogger("mizplex.database")


# ============================================================
# 📋 Schema
# ============================================================

SCHEMA_SQL = """
-- ═══════════════════════════════════════════════════════════
-- 1. المكتبات (Libraries)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS libraries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL CHECK(type IN ('movie', 'series')),
    language TEXT DEFAULT 'ar',
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ═══════════════════════════════════════════════════════════
-- 2. مسارات المكتبات (Library Paths)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS library_paths (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    size_bytes INTEGER DEFAULT 0,
    file_count INTEGER DEFAULT 0,
    last_checked TIMESTAMP,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(library_id, path),
    FOREIGN KEY (library_id) REFERENCES libraries(id) ON DELETE CASCADE
);

-- ═══════════════════════════════════════════════════════════
-- 3. الوسائط (Media)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    original_title TEXT,
    user_title TEXT,
    type TEXT NOT NULL CHECK(type IN ('movie', 'series')),
    folder_path TEXT NOT NULL UNIQUE,
    library_id INTEGER,
    cover_image TEXT,
    backdrop_image TEXT,
    logo_image TEXT,
    local_poster_path TEXT,
    custom_poster_path TEXT,
    poster_source TEXT DEFAULT 'tmdb',
    summary TEXT,
    tagline TEXT,
    year TEXT,
    rating TEXT DEFAULT '0.0',
    runtime INTEGER DEFAULT 0,
    genres TEXT,
    tmdb_id TEXT,
    metadata_status TEXT DEFAULT 'pending',
    metadata_updated_at TIMESTAMP,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (library_id) REFERENCES libraries(id) ON DELETE SET NULL
);

-- ═══════════════════════════════════════════════════════════
-- 4. الحلقات/الملفات (Items)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id INTEGER NOT NULL,
    season_number INTEGER DEFAULT 0,
    episode_number INTEGER DEFAULT 0,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    file_size INTEGER DEFAULT 0,
    duration INTEGER DEFAULT 0,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (media_id) REFERENCES media(id) ON DELETE CASCADE
);

-- ═══════════════════════════════════════════════════════════
-- 5. الممثلون (Actors)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS actors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    character_name TEXT,
    image_path TEXT,
    sort_order INTEGER DEFAULT 0,
    tmdb_person_id TEXT,
    biography TEXT,
    birthday TEXT,
    place_of_birth TEXT,
    profile_path TEXT,
    FOREIGN KEY (media_id) REFERENCES media(id) ON DELETE CASCADE
);

-- ═══════════════════════════════════════════════════════════
-- 6. تقدم المشاهدة
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS device_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    last_position INTEGER DEFAULT 0,
    watched INTEGER DEFAULT 0 CHECK(watched IN (0, 1)),
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(device_id, item_id),
    FOREIGN KEY (item_id) REFERENCES items(id) ON DELETE CASCADE
);

-- ═══════════════════════════════════════════════════════════
-- 7. كاش المشابهات
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS similar_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tmdb_id TEXT NOT NULL,
    media_type TEXT NOT NULL,
    similar_ids TEXT NOT NULL,
    fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(tmdb_id, media_type)
);

-- ═══════════════════════════════════════════════════════════
-- 8. المسؤولون
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_login TIMESTAMP
);

-- ═══════════════════════════════════════════════════════════
-- 9. سجل العمليات
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ═══════════════════════════════════════════════════════════
-- 10. الإعدادات
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ═══════════════════════════════════════════════════════════
-- 11. API Tokens
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT,
    is_active INTEGER DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_used TIMESTAMP,
    usage_count INTEGER DEFAULT 0
);

-- ═══════════════════════════════════════════════════════════
-- 12. الأجهزة المتصلة
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS connected_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL UNIQUE,
    device_name TEXT,
    device_model TEXT,
    device_type TEXT,
    os_version TEXT,
    app_version TEXT,
    ip_address TEXT,
    api_token_id INTEGER,
    current_media_id INTEGER,
    current_item_id INTEGER,
    current_position INTEGER DEFAULT 0,
    current_duration INTEGER DEFAULT 0,
    is_playing INTEGER DEFAULT 0 CHECK(is_playing IN (0, 1)),
    first_connected TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active INTEGER DEFAULT 1 CHECK(is_active IN (0, 1)),
    downloads_reset_at TIMESTAMP DEFAULT NULL,  -- 🆕 تاريخ آخر تصفير لعداد التنزيلات
    FOREIGN KEY (api_token_id) REFERENCES api_tokens(id) ON DELETE SET NULL
);

-- ═══════════════════════════════════════════════════════════
-- 13. سجل نشاط الأجهزة
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS device_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    media_id INTEGER,
    item_id INTEGER,
    media_title TEXT,
    action TEXT NOT NULL,
    position INTEGER DEFAULT 0,
    percentage REAL DEFAULT 0.0,
    speed_kbps INTEGER DEFAULT 0,
    eta_seconds INTEGER DEFAULT 0,
    total_bytes INTEGER DEFAULT 0,
    reason TEXT,
    file_size INTEGER DEFAULT 0,
    media_type TEXT,
    ip_address TEXT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ═══════════════════════════════════════════════════════════
-- 14. الإشعارات
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id INTEGER,
    library_name TEXT,
    library_type TEXT,
    notification_type TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT,
    payload TEXT,
    is_read INTEGER DEFAULT 0 CHECK(is_read IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (library_id) REFERENCES libraries(id) ON DELETE CASCADE
);

-- ═══════════════════════════════════════════════════════════
-- 15. حالة الإشعارات لكل جهاز
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS device_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    notification_id INTEGER NOT NULL,
    is_read INTEGER DEFAULT 0 CHECK(is_read IN (0, 1)),
    read_at TIMESTAMP,
    is_deleted INTEGER DEFAULT 0 CHECK(is_deleted IN (0, 1)),
    deleted_at TIMESTAMP,
    UNIQUE(device_id, notification_id),
    FOREIGN KEY (notification_id) REFERENCES notifications(id) ON DELETE CASCADE
);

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

-- ═══════════════════════════════════════════════════════════
-- 18. قدرات الأجهزة (Client Capabilities)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS client_capabilities (
    device_id TEXT PRIMARY KEY,
    capabilities TEXT NOT NULL,
    device_model TEXT,
    android_version INTEGER DEFAULT 0,
    exoplayer_version TEXT,
    device_tier TEXT DEFAULT 'mid',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ═══════════════════════════════════════════════════════════
-- 19. جلسات التشغيل (Playback Sessions)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS playback_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL UNIQUE,
    device_id TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    media_id INTEGER,
    mode TEXT NOT NULL DEFAULT 'direct_play',
    stream_url TEXT,
    start_position INTEGER DEFAULT 0,
    last_position INTEGER DEFAULT 0,
    duration INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1 CHECK(is_active IN (0, 1)),
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_heartbeat TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    stopped_at TIMESTAMP,
    stop_reason TEXT
);

-- ═══════════════════════════════════════════════════════════
-- 20. 🤖 AI Title Cache
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS ai_title_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arabic_name TEXT NOT NULL,
    media_type TEXT NOT NULL,
    tmdb_id TEXT,
    title_en TEXT,
    title_original TEXT,
    year TEXT,
    confidence REAL DEFAULT 0.0,
    source TEXT DEFAULT 'ai',
    hit_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(arabic_name, media_type)
);

-- ═══════════════════════════════════════════════════════════
-- 21. 🤖 AI Usage Log
-- ═══════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS ai_usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    provider TEXT NOT NULL,
    requests INTEGER DEFAULT 0,
    successes INTEGER DEFAULT 0,
    failures INTEGER DEFAULT 0,
    tokens_used INTEGER DEFAULT 0,
    UNIQUE(day, provider)
);
"""


# ============================================================
# 📊 Indexes
# ============================================================

INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_media_type ON media(type);
CREATE INDEX IF NOT EXISTS idx_media_tmdb ON media(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_media_library ON media(library_id);
CREATE INDEX IF NOT EXISTS idx_media_added ON media(added_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_metadata_status ON media(metadata_status);
CREATE INDEX IF NOT EXISTS idx_items_media ON items(media_id);
CREATE INDEX IF NOT EXISTS idx_items_season ON items(media_id, season_number);
CREATE INDEX IF NOT EXISTS idx_actors_media ON actors(media_id);
CREATE INDEX IF NOT EXISTS idx_actors_tmdb_person ON actors(tmdb_person_id);   -- 🆕
CREATE INDEX IF NOT EXISTS idx_actors_name ON actors(name);                     -- 🆕
CREATE INDEX IF NOT EXISTS idx_progress_device ON device_progress(device_id);
CREATE INDEX IF NOT EXISTS idx_progress_item ON device_progress(item_id);
CREATE INDEX IF NOT EXISTS idx_similar_tmdb ON similar_cache(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_libraries_type ON libraries(type);
CREATE INDEX IF NOT EXISTS idx_library_paths_lib ON library_paths(library_id);
CREATE INDEX IF NOT EXISTS idx_library_paths_path ON library_paths(path);
CREATE INDEX IF NOT EXISTS idx_api_tokens_token ON api_tokens(token);
CREATE INDEX IF NOT EXISTS idx_api_tokens_active ON api_tokens(is_active);
CREATE INDEX IF NOT EXISTS idx_devices_device_id ON connected_devices(device_id);
CREATE INDEX IF NOT EXISTS idx_devices_last_seen ON connected_devices(last_seen DESC);
CREATE INDEX IF NOT EXISTS idx_devices_active ON connected_devices(is_active);
CREATE INDEX IF NOT EXISTS idx_activity_device ON device_activity(device_id);
CREATE INDEX IF NOT EXISTS idx_activity_timestamp ON device_activity(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_activity_action ON device_activity(action);
CREATE INDEX IF NOT EXISTS idx_notifications_library ON notifications(library_id);
CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_read ON notifications(is_read);
CREATE INDEX IF NOT EXISTS idx_media_title ON media(title);
CREATE INDEX IF NOT EXISTS idx_media_original_title ON media(original_title);
CREATE INDEX IF NOT EXISTS idx_media_user_title ON media(user_title);
CREATE INDEX IF NOT EXISTS idx_media_library_type ON media(library_id, type);
CREATE INDEX IF NOT EXISTS idx_media_type_added ON media(type, added_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_library_added ON media(library_id, added_at DESC);
CREATE INDEX IF NOT EXISTS idx_progress_device_updated ON device_progress(device_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_progress_device_watched ON device_progress(device_id, watched);
CREATE INDEX IF NOT EXISTS idx_media_tmdb_type ON media(tmdb_id, type);

CREATE INDEX IF NOT EXISTS idx_device_notif_device ON device_notifications(device_id);
CREATE INDEX IF NOT EXISTS idx_device_notif_notification ON device_notifications(notification_id);
CREATE INDEX IF NOT EXISTS idx_device_notif_deleted ON device_notifications(device_id, is_deleted);
CREATE INDEX IF NOT EXISTS idx_device_notif_read ON device_notifications(device_id, is_read);

-- 🆕 فهارس للتنزيلات الجارية
CREATE INDEX IF NOT EXISTS idx_activity_action_item ON device_activity(action, item_id);
CREATE INDEX IF NOT EXISTS idx_activity_action_device_item ON device_activity(action, device_id, item_id);

-- 🆕 v3.4: فهارس للأرشيف
CREATE INDEX IF NOT EXISTS idx_activity_action_timestamp ON device_activity(action, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_activity_action_reason ON device_activity(action, reason);
CREATE INDEX IF NOT EXISTS idx_activity_date ON device_activity(DATE(timestamp));

-- 🆕 Client Capabilities
CREATE INDEX IF NOT EXISTS idx_client_caps_tier
    ON client_capabilities(device_tier);
CREATE INDEX IF NOT EXISTS idx_client_caps_updated
    ON client_capabilities(updated_at DESC);

-- 🆕 Playback Sessions
CREATE INDEX IF NOT EXISTS idx_sessions_device ON playback_sessions(device_id);
CREATE INDEX IF NOT EXISTS idx_sessions_item ON playback_sessions(item_id);
CREATE INDEX IF NOT EXISTS idx_sessions_active ON playback_sessions(is_active);
CREATE INDEX IF NOT EXISTS idx_sessions_started ON playback_sessions(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_session_id ON playback_sessions(session_id);

-- 🆕 Feedback
CREATE INDEX IF NOT EXISTS idx_feedback_device ON feedback_messages(device_id);
CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_messages(status);
CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback_messages(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_archived ON feedback_messages(is_archived);
CREATE INDEX IF NOT EXISTS idx_feedback_type ON feedback_messages(type);
CREATE INDEX IF NOT EXISTS idx_feedback_priority ON feedback_messages(priority DESC);

CREATE INDEX IF NOT EXISTS idx_fb_reply_feedback ON feedback_replies(feedback_id);
CREATE INDEX IF NOT EXISTS idx_fb_reply_device ON feedback_replies(device_id);
CREATE INDEX IF NOT EXISTS idx_fb_reply_delivered ON feedback_replies(delivered_at);
CREATE INDEX IF NOT EXISTS idx_fb_reply_dismissed ON feedback_replies(dismissed_at);

-- 🆕 🤖 AI Cache
CREATE INDEX IF NOT EXISTS idx_ai_cache_name
    ON ai_title_cache(arabic_name, media_type);
CREATE INDEX IF NOT EXISTS idx_ai_cache_tmdb
    ON ai_title_cache(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_ai_cache_updated
    ON ai_title_cache(updated_at DESC);

-- 🆕 🤖 AI Usage
CREATE INDEX IF NOT EXISTS idx_ai_usage_day
    ON ai_usage_log(day DESC);
"""


# ============================================================
# ⚙️ الإعدادات الافتراضية
# ============================================================

DEFAULT_SETTINGS = {
    "monitor_enabled": "true",
    "monitor_interval_minutes": "15",
    "monitor_auto_scan": "true",
    "monitor_auto_metadata": "true",

    "tmdb_language": "ar",
    "tmdb_max_actors": "8",
    "tmdb_download_actor_images": "true",
    "tmdb_rate_limit_ms": "0",

    "cache_ttl_days": "7",

    "recently_added_limit": "10",
    "items_per_page": "60",

    "setup_rate_limit_per_minute": "10",
    "activity_log_retention_days": "30",

    "notifications_enabled": "true",
    "notifications_retention_days": "30",
    "notifications_retention_hours": "12",

    "download_speed_enabled": "true",
    "max_download_speed_kbps": "0",

    "live_tv_enabled": "false",

    "app_latest_version": "1.0.0",
    "app_min_version": "1.0.0",
    "app_force_update": "false",
    "app_update_url": "",
    "app_update_message": "يرجى تحديث التطبيق للاستمرار",
    "app_update_size_mb": "0",

    # 📱 Telegram
    "telegram_enabled": "false",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "telegram_notify_feedback": "true",
    "telegram_notify_reports": "true",
    "telegram_notify_urgent_only": "false",

    # 🆕 🤖 AI Agent
    "ai_enabled": "false",
    "ai_provider": "gemini",
    "ai_api_key": "",
    "ai_model": "",
    "ai_min_confidence": "0.75",
    "ai_daily_limit": "1400",
    "ai_auto_scan": "true",
    "ai_fallback_search": "true",
    "ai_cache_enabled": "true",
    "ai_timeout_seconds": "30",
    # 🆕 Feed للـ MikroTik Hotspot
    "plex_feed_public_limit": "20",
    "plex_feed_public_key": "mizplex-feed-2026",
}


# ============================================================
# 🔧 Migration
# ============================================================

REQUIRED_COLUMNS = {
    "libraries": {
        "language": "TEXT DEFAULT 'ar'",
    },
    "library_paths": {
        "size_bytes": "INTEGER DEFAULT 0",
        "file_count": "INTEGER DEFAULT 0",
        "last_checked": "TIMESTAMP",
    },
    "media": {
        "library_id": "INTEGER",
        "updated_at": "TIMESTAMP",
        "original_title": "TEXT",
        "user_title": "TEXT",
        "metadata_status": "TEXT DEFAULT 'pending'",
        "metadata_updated_at": "TIMESTAMP",
        "local_poster_path": "TEXT",
        "custom_poster_path": "TEXT",
        "poster_source": "TEXT DEFAULT 'tmdb'",
        "tagline": "TEXT",
        "runtime": "INTEGER DEFAULT 0",
        "genres": "TEXT",
    },
    "items": {
        "file_size": "INTEGER DEFAULT 0",
        "duration": "INTEGER DEFAULT 0",
        "season_metadata": "TEXT",
    },
    "actors": {
        "sort_order": "INTEGER DEFAULT 0",
        # 🆕 صفحة الممثل
        "tmdb_person_id": "TEXT",
        "biography": "TEXT",
        "birthday": "TEXT",
        "place_of_birth": "TEXT",
        "profile_path": "TEXT",
    },
    "connected_devices": {
        "downloads_reset_at": "TIMESTAMP DEFAULT NULL",
        "live_tv_allowed": "INTEGER NOT NULL DEFAULT 0",
    },
    "device_activity": {
        # v3.3
        "speed_kbps": "INTEGER DEFAULT 0",
        "eta_seconds": "INTEGER DEFAULT 0",
        "total_bytes": "INTEGER DEFAULT 0",
        # v3.4
        "reason": "TEXT",
        "file_size": "INTEGER DEFAULT 0",
        "media_type": "TEXT",
    },
}


def _get_existing_columns(cursor, table_name: str) -> set:
    """جلب أسماء الأعمدة الحالية لجدول."""
    cursor.execute(f"PRAGMA table_info({table_name})")
    return {row["name"] for row in cursor.fetchall()}


def _safe_migrate(cursor, name: str, func) -> bool:
    """تنفيذ migration معزول."""
    try:
        func(cursor)
        return True
    except sqlite3.Error as exc:
        logger.warning(f"⚠️ Migration فشل [{name}]: {exc}")
        return False
    except Exception as exc:
        logger.warning(f"⚠️ Migration خطأ [{name}]: {exc}")
        return False


def _migrate_missing_columns(cursor):
    """إضافة الأعمدة المفقودة."""
    migrated = []

    for table_name, columns in REQUIRED_COLUMNS.items():
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,))
        if not cursor.fetchone():
            continue

        existing = _get_existing_columns(cursor, table_name)

        for col_name, col_def in columns.items():
            if col_name not in existing:
                try:
                    cursor.execute(
                        f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
                    migrated.append(f"{table_name}.{col_name}")
                except sqlite3.Error as exc:
                    logger.warning(f"⚠️ فشل {table_name}.{col_name}: {exc}")

    if migrated:
        logger.info(f"🔄 Migration: {len(migrated)} عمود — {', '.join(migrated)}")


def _migrate_existing_libraries(cursor):
    """نقل مسارات المكتبات القديمة."""
    cursor.execute("SELECT COUNT(*) AS c FROM library_paths")
    if cursor.fetchone()["c"] > 0:
        return

    cursor.execute("SELECT id, path FROM libraries")
    count = 0
    for lib in cursor.fetchall():
        if lib["path"]:
            cursor.execute(
                "INSERT OR IGNORE INTO library_paths (library_id, path) VALUES (?, ?)",
                (lib["id"], lib["path"]))
            count += 1

    if count > 0:
        logger.info(f"🔄 Migration: {count} مسار مكتبة")


def _migrate_metadata_status(cursor):
    """تحديث metadata_status للوسائط القديمة."""
    cursor.execute("""
        UPDATE media SET metadata_status = 'completed'
        WHERE tmdb_id IS NOT NULL AND tmdb_id != ''
          AND (metadata_status IS NULL OR metadata_status = 'pending')
    """)
    if cursor.rowcount > 0:
        logger.info(f"🔄 Migration: {cursor.rowcount} وسيط → completed")


def _migrate_poster_source(cursor):
    """تحديث poster_source للصور المحلية القديمة فقط."""
    cursor.execute("""
        UPDATE media SET poster_source = 'local'
        WHERE local_poster_path IS NOT NULL
          AND local_poster_path != ''
          AND (poster_source IS NULL OR poster_source = 'tmdb')
          AND (
              cover_image IS NULL
              OR cover_image = ''
              OR cover_image NOT LIKE 'posters/%'
          )
    """)
    if cursor.rowcount > 0:
        logger.info(f"🔄 Migration: {cursor.rowcount} صورة → local")


def _migrate_fix_stuck_in_progress(cursor):
    """إصلاح الوسائط العالقة في in_progress."""
    cursor.execute("""
        UPDATE media
        SET metadata_status = 'pending'
        WHERE metadata_status = 'in_progress'
          AND (
            metadata_updated_at IS NULL
            OR metadata_updated_at < datetime('now', '-1 hour')
          )
    """)
    if cursor.rowcount > 0:
        logger.info(f"🔄 Migration: {cursor.rowcount} وسيط عالق → pending")


def _migrate_download_cancel_reasons(cursor):
    """تنظيف أسباب الإلغاء في السجلات القديمة."""
    try:
        cursor.execute("""
            UPDATE device_activity
            SET reason = 'user_cancelled'
            WHERE action = 'download_cancel'
              AND (reason IS NULL OR reason = '')
        """)
        if cursor.rowcount > 0:
            logger.info(
                f"🔄 Migration: {cursor.rowcount} سجل cancel → reason='user_cancelled'"
            )
    except sqlite3.Error as exc:
        logger.warning(f"⚠️ فشل migration cancel_reasons: {exc}")


def _ensure_default_settings(cursor):
    """إضافة الإعدادات الافتراضية المفقودة."""
    for key, value in DEFAULT_SETTINGS.items():
        cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            (key, value))


def _ensure_default_admin(cursor):
    """إنشاء المسؤول الافتراضي إن لم يكن موجوداً."""
    from werkzeug.security import generate_password_hash

    cursor.execute("SELECT id FROM admins WHERE username = ?", (ADMIN_USERNAME,))
    if cursor.fetchone():
        return

    password_hash = generate_password_hash(ADMIN_PASSWORD, method="pbkdf2:sha256")
    cursor.execute(
        "INSERT INTO admins (username, password_hash) VALUES (?, ?)",
        (ADMIN_USERNAME, password_hash))
    logger.info(f"👤 تم إنشاء المسؤول: {ADMIN_USERNAME}")


# ============================================================
# 🆕 🤖 AI Tables Init (داخلي)
# ============================================================

def _init_ai_tables(cursor):
    """
    🆕 إنشاء جداول AI ضمن init_database().

    نستدعي نفس الكود الموجود في core.ai_resolver.AI_SCHEMA_SQL
    لكن عبر cursor مفتوح مسبقاً لتجنب اتصالات متعددة.
    """
    ai_schema = """
    CREATE TABLE IF NOT EXISTS ai_title_cache (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        arabic_name TEXT NOT NULL,
        media_type TEXT NOT NULL,
        tmdb_id TEXT,
        title_en TEXT,
        title_original TEXT,
        year TEXT,
        confidence REAL DEFAULT 0.0,
        source TEXT DEFAULT 'ai',
        hit_count INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(arabic_name, media_type)
    );

    CREATE TABLE IF NOT EXISTS ai_usage_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day TEXT NOT NULL,
        provider TEXT NOT NULL,
        requests INTEGER DEFAULT 0,
        successes INTEGER DEFAULT 0,
        failures INTEGER DEFAULT 0,
        tokens_used INTEGER DEFAULT 0,
        UNIQUE(day, provider)
    );
    """
    cursor.executescript(ai_schema)
    logger.debug("✅ جداول AI جاهزة")


# ============================================================
# 🔌 الاتصال — Thread-Local
# ============================================================

_thread_local = threading.local()


def get_db_connection() -> sqlite3.Connection:
    """جلب اتصال DB (Thread-Safe)."""
    conn = getattr(_thread_local, 'connection', None)

    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        conn = sqlite3.connect(
            str(DB_PATH),
            check_same_thread=False,
            timeout=30.0,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row

        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA cache_size = -64000")
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA mmap_size = 268435456")
            conn.execute("PRAGMA busy_timeout = 30000")
            conn.execute("PRAGMA optimize")
        except sqlite3.Error as exc:
            logger.warning(f"⚠️ PRAGMA فشل: {exc}")

        _thread_local.connection = conn

        thread_name = threading.current_thread().name
        logger.debug(f"✅ DB متصل (Thread: {thread_name})")

    return conn


def close_db_connection() -> None:
    """إغلاق اتصال Thread الحالي."""
    conn = getattr(_thread_local, 'connection', None)

    if conn is not None:
        try:
            try:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except sqlite3.Error:
                pass

            conn.close()

        except sqlite3.Error as exc:
            logger.warning(f"⚠️ فشل إغلاق DB: {exc}")

        finally:
            _thread_local.connection = None
            logger.debug(
                f"✅ DB أُغلق (Thread: {threading.current_thread().name})"
            )


# ============================================================
# 🏗️ التهيئة
# ============================================================

def init_database() -> None:
    """تهيئة قاعدة البيانات + migrations."""
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        logger.info("🏗️ جاري تهيئة قاعدة البيانات...")

        _safe_migrate(cursor, "schema", lambda c: c.executescript(SCHEMA_SQL))
        _safe_migrate(cursor, "missing_columns", _migrate_missing_columns)
        _safe_migrate(cursor, "indexes", lambda c: c.executescript(INDEXES_SQL))

        _safe_migrate(cursor, "existing_libraries", _migrate_existing_libraries)
        _safe_migrate(cursor, "metadata_status", _migrate_metadata_status)
        _safe_migrate(cursor, "poster_source", _migrate_poster_source)
        _safe_migrate(cursor, "fix_stuck", _migrate_fix_stuck_in_progress)
        _safe_migrate(cursor, "cancel_reasons", _migrate_download_cancel_reasons)

        _safe_migrate(cursor, "default_settings", _ensure_default_settings)
        _safe_migrate(cursor, "default_admin", _ensure_default_admin)

        # 🆕 تهيئة جداول AI
        _safe_migrate(cursor, "ai_tables", _init_ai_tables)

        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.Error:
            pass

        logger.info("✅ تم إنشاء جميع الجداول والفهارس")

    except sqlite3.Error as exc:
        logger.error(f"❌ فشل التهيئة: {exc}")
        raise
    finally:
        cursor.close()


# ============================================================
# 🧰 أدوات
# ============================================================

def table_exists(table_name: str) -> bool:
    """فحص وجود جدول."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,))
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def column_exists(table_name: str, column_name: str) -> bool:
    """فحص وجود عمود."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(f"PRAGMA table_info({table_name})")
        columns = {row["name"] for row in cursor.fetchall()}
        return column_name in columns
    finally:
        cursor.close()


def get_database_stats() -> dict:
    """إحصائيات شاملة."""
    conn = get_db_connection()
    cursor = conn.cursor()
    stats = {}

    try:
        tables = [
            "libraries", "library_paths", "media", "items", "actors",
            "device_progress", "admins",
            "api_tokens", "connected_devices", "device_activity",
            "notifications", "device_notifications",
            # 🆕 AI
            "ai_title_cache", "ai_usage_log",
        ]

        for table in tables:
            try:
                cursor.execute(f"SELECT COUNT(*) AS count FROM {table}")
                stats[table] = cursor.fetchone()["count"]
            except sqlite3.Error:
                stats[table] = 0

        try:
            cursor.execute("""
                SELECT metadata_status, COUNT(*) AS c FROM media
                GROUP BY metadata_status
            """)
            metadata_stats = {}
            for row in cursor.fetchall():
                metadata_stats[row["metadata_status"] or "unknown"] = row["c"]
            stats["metadata_status"] = metadata_stats
        except sqlite3.Error:
            stats["metadata_status"] = {}

        try:
            stats["db_size_bytes"] = DB_PATH.stat().st_size
            stats["db_size_mb"] = round(DB_PATH.stat().st_size / (1024 * 1024), 2)
        except OSError:
            stats["db_size_bytes"] = 0
            stats["db_size_mb"] = 0.0

        return stats
    finally:
        cursor.close()


def log_activity(action: str, details: str = "") -> None:
    """تسجيل نشاط مع try/finally."""
    from core.time_utils import utc_datetime_str

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO activity_log (action, details, created_at) VALUES (?, ?, ?)",
            (action, details, utc_datetime_str()))
    except sqlite3.Error as exc:
        logger.warning(f"⚠️ فشل تسجيل النشاط: {exc}")
    finally:
        cursor.close()


# ============================================================
# 🆕 أدوات صيانة
# ============================================================

def vacuum_database() -> dict:
    """ضغط قاعدة البيانات (VACUUM)."""
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        before_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
        cursor.execute("VACUUM")
        after_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0

        freed = before_size - after_size

        logger.info(
            f"🗜️ VACUUM: {before_size / 1024 / 1024:.2f} MB → "
            f"{after_size / 1024 / 1024:.2f} MB "
            f"(-{freed / 1024 / 1024:.2f} MB)"
        )

        return {
            "success": True,
            "before_bytes": before_size,
            "after_bytes": after_size,
            "freed_bytes": freed,
            "freed_mb": round(freed / (1024 * 1024), 2),
        }

    except sqlite3.Error as exc:
        logger.error(f"❌ فشل VACUUM: {exc}")
        return {"success": False, "error": str(exc)}

    finally:
        cursor.close()


def reset_database() -> bool:
    """حذف قاعدة البيانات (للتطوير فقط!)."""
    try:
        close_db_connection()

        for path in [DB_PATH, f"{DB_PATH}-wal", f"{DB_PATH}-shm"]:
            try:
                if os.path.exists(path):
                    os.remove(path)
                    logger.warning(f"🗑️ حذف: {path}")
            except OSError as exc:
                logger.error(f"❌ فشل حذف {path}: {exc}")

        logger.warning("⚠️ قاعدة البيانات أُعيد تعيينها")
        return True

    except Exception as exc:
        logger.error(f"❌ فشل reset: {exc}")
        return False


def get_db_size_mb() -> float:
    """حجم DB بالميجابايت."""
    try:
        total = 0
        for path in [DB_PATH, f"{DB_PATH}-wal", f"{DB_PATH}-shm"]:
            if os.path.exists(path):
                total += os.path.getsize(path)
        return round(total / (1024 * 1024), 2)
    except OSError:
        return 0.0


def checkpoint_wal() -> None:
    """WAL checkpoint يدوياً."""
    try:
        conn = get_db_connection()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        logger.debug("✅ WAL checkpoint")
    except sqlite3.Error as exc:
        logger.warning(f"⚠️ فشل checkpoint: {exc}")
