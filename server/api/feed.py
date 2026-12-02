"""
🔌 MizPlex — Feed (آخر الإضافات)
====================================
بديل محلي لـ plex_feed55.py — يقرأ من DB mizplex مباشرة.

Endpoints:
- GET /api/plex_feed.json          → محمي (Session/Token) — للاستخدام الداخلي
- GET /api/plex_feed_public.json   → عام (MikroTik Hotspot) + CORS + مفتاح اختياري

الإصدار: 1.0
"""

import logging
from datetime import datetime

from flask import Blueprint, jsonify, request, make_response

from core.database import get_db_connection
from core.settings import get_setting_int, get_setting
from api.auth import auth_required, is_rate_limited
from config import Colors

logger = logging.getLogger("mizplex.api.feed")

feed_bp = Blueprint("feed", __name__, url_prefix="/api")


# ═══════════════════════════════════════════════════════════
# 🧰 Helpers
# ═══════════════════════════════════════════════════════════

def _build_thumb_url(cover_image: str) -> str:
    """cover_image نسبي من CACHE_DIR (مثل posters/xxx.jpg) → مسار /cache/"""
    if not cover_image:
        return ""
    return f"/cache/{cover_image}"


def _ts_to_unix(ts) -> int:
    """TIMESTAMP نصي من SQLite → Unix timestamp."""
    if not ts:
        return 0
    try:
        s = str(ts).replace("Z", "+00:00")
        return int(datetime.fromisoformat(s).timestamp())
    except (ValueError, TypeError):
        return 0


def _get_client_ip() -> str:
    return (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.headers.get("X-Real-IP")
        or request.remote_addr
        or "unknown"
    )


def _add_cors_headers(resp) -> None:
    """إضافة CORS headers موحّدة."""
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Max-Age"] = "86400"


def _query_recent_items(limit: int) -> list[dict]:
    """
    آخر العناصر المضافة (movies + series) مرتبة بالأحدث.
    - limit: 1..50
    - يعتمد على MAX(items.added_at) للمسلسلات (آخر حلقة مضافة = الأحدث)
    - يستبعد الوسائط بدون صور (لا فائدة من عرضها)
    - يستبعد غير المكتملة الميتا (metadata_status != completed)
    """
    limit = max(1, min(limit, 50))

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            SELECT
                m.id             AS media_id,
                m.type           AS type,
                COALESCE(m.user_title, m.title) AS title,
                m.cover_image    AS cover_image,
                m.backdrop_image AS backdrop_image,
                m.year           AS year,
                m.tmdb_id        AS tmdb_id,
                l.name           AS library_name,
                COALESCE(
                    (SELECT MAX(i.added_at) FROM items i WHERE i.media_id = m.id),
                    m.added_at
                ) AS last_added_at,
                (SELECT MAX(i.episode_number)
                   FROM items i
                   WHERE i.media_id = m.id
                     AND i.added_at = (
                         SELECT MAX(i2.added_at)
                         FROM items i2
                         WHERE i2.media_id = m.id
                     )
                ) AS latest_episode
            FROM media m
            LEFT JOIN libraries l ON l.id = m.library_id
            WHERE m.metadata_status = 'completed'
              AND (m.cover_image IS NOT NULL OR m.backdrop_image IS NOT NULL)
            ORDER BY last_added_at DESC
            LIMIT ?
        """, (limit,))

        rows = cursor.fetchall()
    finally:
        cursor.close()

    items = []
    for r in rows:
        cover = r["cover_image"] or r["backdrop_image"] or ""
        uid = (
            f"series::{r['media_id']}"
            if r["type"] == "series"
            else f"movie::{r['media_id']}"
        )

        items.append({
            "uid": uid,
            "type": r["type"],
            "title": r["title"] or "بدون عنوان",
            "library": r["library_name"] or "",
            "addedAt": _ts_to_unix(r["last_added_at"]),
            "year": r["year"] or "",
            "tmdb_id": r["tmdb_id"] or "",
            "thumb_local": _build_thumb_url(cover),
            "plex_url": None,  # توافق خلفي فقط
            "media_url": f"/api/media/{r['media_id']}",
            "episode": (
                r["latest_episode"]
                if r["type"] == "series"
                else None
            ),
        })

    return items


# ═══════════════════════════════════════════════════════════
# 🔒 GET /api/plex_feed.json — محمي (Session أو Token)
# ═══════════════════════════════════════════════════════════

@feed_bp.route("/plex_feed.json", methods=["GET"])
@auth_required
def plex_feed_private():
    """آخر الإضافات — للاستخدام الداخلي (Dashboard / تطبيق Android)."""
    default_limit = get_setting_int("recently_added_limit", 10)
    limit = request.args.get("limit", type=int, default=default_limit)

    try:
        items = _query_recent_items(limit)
        logger.info(
            f"{Colors.CYAN}📡 plex_feed (private): "
            f"{len(items)} عنصر{Colors.RESET}"
        )
        return jsonify(items), 200
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ plex_feed: {exc}{Colors.RESET}")
        return jsonify({
            "error": "فشل جلب آخر الإضافات",
            "details": str(exc),
        }), 500


# ═══════════════════════════════════════════════════════════
# 🌐 GET /api/plex_feed_public.json — عام (MikroTik Hotspot)
# ═══════════════════════════════════════════════════════════
# ملاحظات أمنية:
# - لا يكشف بيانات حساسة (عناوين + بوسترات فقط).
# - Rate limited: 60 طلب/دقيقة لكل IP.
# - CORS مفتوح (قابل للتقييد عبر setting لاحقاً).
# - مفتاح اختياري عبر ?key=... — يُضبط في الإعدادات.
# ═══════════════════════════════════════════════════════════

@feed_bp.route("/plex_feed_public.json", methods=["GET", "OPTIONS"])
def plex_feed_public():
    # ─── CORS preflight ───
    if request.method == "OPTIONS":
        resp = make_response("", 204)
        _add_cors_headers(resp)
        return resp

    # ─── Rate Limit ───
    client_ip = _get_client_ip()
    if is_rate_limited(
        f"feed_public:{client_ip}",
        max_requests=60,
        window_seconds=60,
    ):
        resp = jsonify({
            "error": "طلبات كثيرة — حاول لاحقاً",
            "code": "RATE_LIMITED",
        })
        resp.status_code = 429
        _add_cors_headers(resp)
        return resp

    # ─── مفتاح اختياري ───
    required_key = (get_setting("plex_feed_public_key", "") or "").strip()
    if required_key:
        provided = (request.args.get("key") or "").strip()
        if provided != required_key:
            logger.warning(
                f"🔐 plex_feed_public: مفتاح خاطئ من {client_ip}"
            )
            resp = jsonify({
                "error": "مفتاح غير صالح",
                "code": "INVALID_KEY",
            })
            resp.status_code = 403
            _add_cors_headers(resp)
            return resp

    # ─── Limit ───
    default_limit = get_setting_int("plex_feed_public_limit", 20)
    limit = request.args.get("limit", type=int, default=default_limit)

    # ─── البيانات ───
    try:
        items = _query_recent_items(limit)
        logger.info(
            f"{Colors.CYAN}🌐 plex_feed (public): "
            f"{len(items)} عنصر — IP: {client_ip}{Colors.RESET}"
        )
        resp = jsonify(items)
        resp.headers["Cache-Control"] = "public, max-age=60"
    except Exception as exc:
        logger.error(
            f"{Colors.RED}❌ plex_feed_public: {exc}{Colors.RESET}"
        )
        resp = jsonify({
            "error": "فشل جلب آخر الإضافات",
            "details": str(exc),
        })
        resp.status_code = 500

    _add_cors_headers(resp)
    return resp