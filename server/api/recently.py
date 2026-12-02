"""
🆕 MizPlex — API المضاف حديثاً
================================
مسؤول عن:
- آخر 5 أفلام أُضيفت للمكتبة
- آخر 5 مسلسلات أُضيفت للمكتبة
- قائمة موحّدة (اختياري) بـ 10 عناصر
- فلترة حسب مكتبة معيّنة (اختياري)
"""

import logging

from flask import Blueprint, request, jsonify

from core.database import get_db_connection
from config import RECENTLY_ADDED_LIMIT, Colors

logger = logging.getLogger("mizplex.api.recently")

recently_bp = Blueprint("recently", __name__, url_prefix="/api")


# ============================================================
# 🎬 جلب آخر N وسائط حسب النوع
# ============================================================

def _get_recent_by_type(media_type: str, limit: int, library_id: int = None) -> list[dict]:
    """
    جلب آخر N وسائط من نوع معيّن.

    Args:
        media_type: 'movie' أو 'series'
        limit: عدد العناصر
        library_id: فلترة حسب مكتبة (اختياري)

    Returns:
        قائمة dict مع عدد المواسم/الحلقات
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        if library_id:
            cursor.execute("""
                SELECT id, title, type, year, rating,
                       cover_image, backdrop_image, logo_image,
                       summary, tmdb_id, added_at, library_id
                FROM media
                WHERE type = ? AND library_id = ?
                ORDER BY added_at DESC, id DESC
                LIMIT ?
            """, (media_type, library_id, limit))
        else:
            cursor.execute("""
                SELECT id, title, type, year, rating,
                       cover_image, backdrop_image, logo_image,
                       summary, tmdb_id, added_at, library_id
                FROM media
                WHERE type = ?
                ORDER BY added_at DESC, id DESC
                LIMIT ?
            """, (media_type, limit))

        media_list = [dict(row) for row in cursor.fetchall()]

        # إضافة عدد المواسم/الحلقات لكل وسائط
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
                cursor.execute(
                    "SELECT COUNT(*) AS c FROM items WHERE media_id = ?",
                    (media["id"],),
                )
                row = cursor.fetchone()
                media["episodes_count"] = row["c"] if row else 0

        return media_list

    finally:
        cursor.close()


# ============================================================
# 🆕 GET /api/recently_added — المضاف حديثاً
# ============================================================

@recently_bp.route("/recently_added", methods=["GET"])
def get_recently_added():
    """
    آخر الوسائط المضافة — مفصولة بين أفلام ومسلسلات.

    Query params:
        limit: عدد العناصر لكل نوع (افتراضي: 5)
        library_id: فلترة حسب مكتبة (اختياري)
        merged: true لإرجاع قائمة موحّدة مرتّبة (اختياري)

    Returns:
        200: {
            'success': true,
            'movies': [...],
            'series': [...],
            'merged': [...],       # إذا طُلب merged
            'counts': {'movies': int, 'series': int}
        }
    """
    limit = request.args.get("limit", type=int, default=RECENTLY_ADDED_LIMIT)
    library_id = request.args.get("library_id", type=int)
    merged = request.args.get("merged", "false").lower() == "true"

    # حد أقصى معقول
    limit = max(1, min(limit, 50))

    try:
        movies = _get_recent_by_type("movie", limit, library_id)
        series = _get_recent_by_type("series", limit, library_id)

        response = {
            "success": True,
            "movies": movies,
            "series": series,
            "counts": {
                "movies": len(movies),
                "series": len(series),
                "total": len(movies) + len(series),
            },
        }

        # قائمة موحّدة (اختياري)
        if merged:
            combined = movies + series
            combined.sort(
                key=lambda x: (x.get("added_at") or "", x.get("id", 0)),
                reverse=True,
            )
            response["merged"] = combined[: limit * 2]

        logger.debug(
            f"{Colors.CYAN}🆕 recently_added — أفلام: {len(movies)}, "
            f"مسلسلات: {len(series)}{Colors.RESET}"
        )

        return jsonify(response), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ خطأ في recently_added: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب المضاف حديثاً",
            "details": str(exc),
        }), 500


# ============================================================
# 🎬 GET /api/recently_added/movies — آخر الأفلام فقط
# ============================================================

@recently_bp.route("/recently_added/movies", methods=["GET"])
def get_recently_added_movies():
    """
    آخر الأفلام المضافة فقط.

    Query params:
        limit: عدد العناصر (افتراضي 5)
        library_id: فلترة (اختياري)

    Returns:
        200: {'success': true, 'movies': [...], 'count': int}
    """
    limit = request.args.get("limit", type=int, default=RECENTLY_ADDED_LIMIT)
    library_id = request.args.get("library_id", type=int)
    limit = max(1, min(limit, 50))

    movies = _get_recent_by_type("movie", limit, library_id)

    return jsonify({
        "success": True,
        "movies": movies,
        "count": len(movies),
    }), 200


# ============================================================
# 📺 GET /api/recently_added/series — آخر المسلسلات فقط
# ============================================================

@recently_bp.route("/recently_added/series", methods=["GET"])
def get_recently_added_series():
    """
    آخر المسلسلات المضافة فقط.

    Query params:
        limit: عدد العناصر (افتراضي 5)
        library_id: فلترة (اختياري)

    Returns:
        200: {'success': true, 'series': [...], 'count': int}
    """
    limit = request.args.get("limit", type=int, default=RECENTLY_ADDED_LIMIT)
    library_id = request.args.get("library_id", type=int)
    limit = max(1, min(limit, 50))

    series = _get_recent_by_type("series", limit, library_id)

    return jsonify({
        "success": True,
        "series": series,
        "count": len(series),
    }), 200


# ============================================================
# 🕐 GET /api/recently_added/all — قائمة موحّدة
# ============================================================

@recently_bp.route("/recently_added/all", methods=["GET"])
def get_recently_added_all():
    """
    قائمة موحّدة مرتّبة زمنياً (أفلام + مسلسلات).

    Query params:
        limit: عدد العناصر الكلي (افتراضي 10)
        library_id: فلترة (اختياري)

    Returns:
        200: {'success': true, 'items': [...], 'count': int}
    """
    limit = request.args.get("limit", type=int, default=RECENTLY_ADDED_LIMIT * 2)
    library_id = request.args.get("library_id", type=int)
    limit = max(1, min(limit, 100))

    # نأخذ أكثر ثم نفلتر
    per_type = max(limit, RECENTLY_ADDED_LIMIT)
    movies = _get_recent_by_type("movie", per_type, library_id)
    series = _get_recent_by_type("series", per_type, library_id)

    combined = movies + series
    combined.sort(
        key=lambda x: (x.get("added_at") or "", x.get("id", 0)),
        reverse=True,
    )
    combined = combined[:limit]

    return jsonify({
        "success": True,
        "items": combined,
        "count": len(combined),
    }), 200