"""
🔗 MizPlex — منطق المشابهات (محسّن)
======================================
مصدران للمشابهات:
1. TMDB (المتوفر محلياً)
2. من نفس المكتبة (نفس النوع + سنة قريبة)
"""

import logging
from typing import Optional

from core.database import get_db_connection
from core.models import SimilarCacheModel
from core.metadata import fetch_similar_tmdb_ids
from config import (
    CACHE_TTL_DAYS,
    SIMILAR_LIMIT,
    Colors,
)

logger = logging.getLogger("mizplex.similarity")


# ============================================================
# 🔍 الدالة الرئيسية
# ============================================================

def get_similar_local_media(media_id: int, limit: int = None) -> list[dict]:
    """
    جلب المشابهات بذكاء:
    1. من TMDB (المتوفر في المكتبة)
    2. من نفس المكتبة (نفس النوع)

    Args:
        media_id: معرّف الوسائط
        limit: الحد الأقصى (افتراضي SIMILAR_LIMIT)

    Returns:
        قائمة مشابهات
    """
    if limit is None:
        limit = SIMILAR_LIMIT

    media = _get_media_info(media_id)
    if not media:
        return []

    # نتائج مدموجة (بدون تكرار)
    results = []
    seen_ids = set()
    seen_ids.add(media_id)  # استبعاد نفسه

    # ─── 1. من TMDB ───
    tmdb_matches = _from_tmdb(media, limit, seen_ids)
    results.extend(tmdb_matches)
    seen_ids.update(m["id"] for m in tmdb_matches)

    logger.debug(
        f"{Colors.CYAN}🔗 TMDB: {len(tmdb_matches)} مطابقة{Colors.RESET}"
    )

    # ─── 2. من نفس المكتبة ───
    if len(results) < limit:
        remaining = limit - len(results)
        local_matches = _from_same_library(media, remaining, seen_ids)
        results.extend(local_matches)
        seen_ids.update(m["id"] for m in local_matches)

        logger.debug(
            f"{Colors.CYAN}🔗 محلي: {len(local_matches)} مطابقة{Colors.RESET}"
        )

    logger.info(
        f"{Colors.GREEN}🔗 {len(results)} مشابه لـ «{media['title']}»{Colors.RESET}"
    )

    return results[:limit]


# ============================================================
# 📥 قراءة معلومات الوسائط
# ============================================================

def _get_media_info(media_id: int) -> Optional[dict]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, title, type, tmdb_id, year, library_id
        FROM media
        WHERE id = ?
    """, (media_id,))
    row = cursor.fetchone()
    cursor.close()
    return dict(row) if row else None


# ============================================================
# 1️⃣ المشابهات من TMDB (المتوفر محلياً)
# ============================================================

def _from_tmdb(media: dict, limit: int, exclude_ids: set) -> list[dict]:
    """TMDB recommendations + similar → فلترة محلية"""
    tmdb_id = media.get("tmdb_id")
    media_type = media.get("type")

    if not tmdb_id:
        return []

    # جلب من الكاش أو TMDB
    similar_ids = _get_similar_ids(tmdb_id, media_type)

    if not similar_ids:
        return []

    # فلترة محلية
    matches = _filter_local(similar_ids, exclude_ids=exclude_ids)

    if not matches:
        return []

    # ترتيب حسب ترتيب TMDB
    id_order = {str(sid): idx for idx, sid in enumerate(similar_ids)}
    matches.sort(key=lambda m: id_order.get(str(m.get("tmdb_id")), 9999))

    return matches[:limit]


def _get_similar_ids(tmdb_id: str, media_type: str) -> list[str]:
    """جلب من الكاش أو TMDB"""
    if SimilarCacheModel.is_fresh(tmdb_id, media_type, CACHE_TTL_DAYS):
        cached = SimilarCacheModel.get(tmdb_id, media_type)
        if cached:
            return cached

    similar_ids = fetch_similar_tmdb_ids(tmdb_id, media_type)

    if similar_ids:
        SimilarCacheModel.save(tmdb_id, media_type, similar_ids)

    return similar_ids


def _filter_local(similar_ids: list[str], exclude_ids: set) -> list[dict]:
    """فلترة محلية"""
    if not similar_ids:
        return []

    placeholders = ",".join("?" * len(similar_ids))
    str_ids = [str(sid) for sid in similar_ids]

    conn = get_db_connection()
    cursor = conn.cursor()

    query = f"""
        SELECT id, title, original_title, user_title, type, year, rating,
               cover_image, backdrop_image, logo_image, summary,
               tmdb_id, poster_source, local_poster_path, custom_poster_path,
               added_at
        FROM media
        WHERE tmdb_id IN ({placeholders})
    """
    params = list(str_ids)

    if exclude_ids:
        excl_placeholders = ",".join("?" * len(exclude_ids))
        query += f" AND id NOT IN ({excl_placeholders})"
        params.extend(list(exclude_ids))

    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    cursor.close()

    return rows


# ============================================================
# 2️⃣ المشابهات من نفس المكتبة
# ============================================================

def _from_same_library(media: dict, limit: int, exclude_ids: set) -> list[dict]:
    """
    مشابهات من نفس المكتبة:
    - نفس النوع (movie/series)
    - ترتيب حسب قرب السنة
    - فقط الوسائط المكتملة الميتا
    """
    library_id = media.get("library_id")
    media_type = media.get("type")

    if not library_id:
        return []

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # استعلام أساسي
        query = """
            SELECT id, title, original_title, user_title, type, year, rating,
                   cover_image, backdrop_image, logo_image, summary,
                   tmdb_id, poster_source, local_poster_path, custom_poster_path,
                   added_at
            FROM media
            WHERE library_id = ?
              AND type = ?
              AND metadata_status IN ('completed', 'manual')
              AND cover_image IS NOT NULL
        """
        params = [library_id, media_type]

        if exclude_ids:
            excl_placeholders = ",".join("?" * len(exclude_ids))
            query += f" AND id NOT IN ({excl_placeholders})"
            params.extend(list(exclude_ids))

        # ترتيب مبدئي حسب التقييم
        query += " ORDER BY CAST(rating AS REAL) DESC LIMIT ?"
        params.append(limit * 4)  # احصل على أكثر للفرز

        cursor.execute(query, params)
        candidates = [dict(r) for r in cursor.fetchall()]

        if not candidates:
            return []

        # ترتيب حسب قرب السنة
        current_year = _safe_year(media.get("year"))

        if current_year:
            def year_distance(m):
                m_year = _safe_year(m.get("year"))
                if not m_year:
                    return 999
                return abs(m_year - current_year)

            candidates.sort(key=year_distance)

        return candidates[:limit]

    finally:
        cursor.close()


def _safe_year(year_value) -> Optional[int]:
    """تحويل السنة إلى int بأمان"""
    if not year_value:
        return None
    try:
        return int(str(year_value).strip()[:4])
    except (ValueError, TypeError):
        return None


# ============================================================
# 📊 إحصائيات
# ============================================================

def get_similar_stats() -> dict:
    conn = get_db_connection()
    cursor = conn.cursor()

    stats = {"total_cached": 0, "unique_tmdb_ids": 0, "avg_similar_count": 0.0}

    try:
        cursor.execute("SELECT COUNT(*) AS c FROM similar_cache")
        row = cursor.fetchone()
        stats["total_cached"] = row["c"] if row else 0

        cursor.execute("SELECT COUNT(DISTINCT tmdb_id) AS c FROM similar_cache")
        row = cursor.fetchone()
        stats["unique_tmdb_ids"] = row["c"] if row else 0

        if stats["total_cached"] > 0:
            cursor.execute("""
                SELECT AVG(json_array_length(similar_ids)) AS avg_count
                FROM similar_cache
            """)
            row = cursor.fetchone()
            if row and row["avg_count"]:
                stats["avg_similar_count"] = round(row["avg_count"], 2)
    except Exception:
        pass
    finally:
        cursor.close()

    return stats


def clear_similar_cache() -> int:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM similar_cache")
    deleted = cursor.rowcount if cursor.rowcount > 0 else 0
    cursor.close()
    return deleted


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    import logging as _logging
    _logging.basicConfig(level=_logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار المشابهات{Colors.RESET}\n")

    # جرّب 3 أفلام
    for media_id in [237, 238, 239]:
        similar = get_similar_local_media(media_id, limit=8)
        print(f"\n🎬 media_id={media_id}: {len(similar)} مشابه")
        for s in similar[:8]:
            print(f"   • {s['title']} ({s.get('year', '')})")
