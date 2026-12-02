"""
🎬 MizPlex — API الميديا
===========================
- عرض + تفاصيل
- بحث TMDB يدوي
- تحديث الميتا (كامل + سريع)
- إدارة البوسترات (مع نسخ محلي → cache)
- الممثلون + المشابهات
- /local_image يدعم API Token (auth_required)
- /search محسّن
- ✅ /approve_metadata — فك التعليق بدون TMDB
- 🆕 🤖 AI Resolver Integration (v4.0)
- 🆕 👥 /duplicates — البحث عن الأسماء المكررة

✅ الإصدار 4.3 (Duplicates Finder):
- 🆕 إضافة مسار GET /duplicates/<library_id> للبحث عن التكرارات.
"""

import os
import json
import shutil
import logging
import threading
from io import BytesIO
from pathlib import Path
from typing import Optional

from flask import Blueprint, request, jsonify, send_file, Response

# 🆕 patch_h5: Pillow للتصغير الفوري
try:
    from PIL import Image
    _PIL_AVAILABLE = True
except ImportError:
    _PIL_AVAILABLE = False

from core.models import (
    MediaModel,
    ItemModel,
    ActorModel,
    LibraryModel,
    ProgressModel,
)
from core.similarity import get_similar_local_media
from core.cache_manager import (
    delete_media_images,
    list_available_posters,
    copy_local_image,
)
from core.metadata import (
    search_tmdb_multi,
    apply_metadata_fast,
    lookup_by_tmdb_id,
    is_tmdb_id,
    normalize_tmdb_id,
    # 🆕 AI helpers
    _try_ai_resolve,
    _AI_AVAILABLE,
    _is_ai_enabled,
)
from core.tasks import submit_update_single_metadata
from core.database import log_activity, get_db_connection
from api.auth import login_required, auth_required
from config import (
    CACHE_DIR,
    CACHE_POSTERS_DIR,
    Colors,
)

logger = logging.getLogger("mizplex.api.media")


# ═══════════════════════════════════════════════════════════
# 🆕 patch_h8: امتدادات الصور المسموحة
# ═══════════════════════════════════════════════════════════

ALLOWED_IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif",
    ".bmp", ".tiff", ".tif", ".heic", ".heif",
}

# ═══════════════════════════════════════════════════════════
# 🆕 patch_h6b: قص ذكي إلى نسبة بوستر 2:3
# ═══════════════════════════════════════════════════════════

def _smart_crop_to_poster(img, target_w: int = 400, target_h: int = 600):
    """قص الصورة إلى نسبة 2:3 مع الحفاظ على مركز الصورة."""
    from PIL import Image

    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")

    orig_w, orig_h = img.size
    target_ratio = target_w / target_h
    orig_ratio = orig_w / orig_h

    if orig_ratio > target_ratio:
        new_h = orig_h
        new_w = int(orig_h * target_ratio)
        left = (orig_w - new_w) // 2
        top = 0
        right = left + new_w
        bottom = orig_h
    elif orig_ratio < target_ratio:
        new_w = orig_w
        new_h = int(orig_w / target_ratio)
        left = 0
        top = int((orig_h - new_h) * 0.40)
        right = orig_w
        bottom = top + new_h
    else:
        left, top, right, bottom = 0, 0, orig_w, orig_h

    cropped = img.crop((left, top, right, bottom))

    if cropped.width != target_w or cropped.height != target_h:
        from PIL import Image as _Image
        cropped = cropped.resize((target_w, target_h), _Image.LANCZOS)

    return cropped


media_bp = Blueprint("media", __name__, url_prefix="/api/media")


# ============================================================
# 🧰 دالة مساعدة
# ============================================================

def _enrich_media(media: dict) -> dict:
    """
    إضافة effective_poster + effective_backdrop + tagline + runtime + genres.
    ✅ v2.5: إضافة cache-buster (?v=timestamp) لروابط /cache/ — لكي
    يُحدِّث تطبيق Android الصورة بعد تغيير الميتا (بدل الاعتماد على MEMORY_CACHE).
    """
    if not media:
        return media

    import time
    from urllib.parse import quote

    result = dict(media)
    result["display_title"] = (
        media.get("user_title")
        or media.get("title")
        or media.get("original_title")
        or ""
    )
    source = media.get("poster_source") or "tmdb"

    # ─── 🆕 v2.5: بناء cache-buster من آخر وقت تحديث ميتا ───
    cache_buster = ""
    ts = media.get("metadata_updated_at") or media.get("updated_at")
    if ts:
        try:
            if isinstance(ts, str):
                from datetime import datetime as _dt
                dt = _dt.fromisoformat(ts.replace(" ", "T").split(".")[0])
                cache_buster = f"?v={int(dt.timestamp())}"
            else:
                cache_buster = f"?v={int(ts.timestamp())}"
        except (ValueError, TypeError, AttributeError):
            cache_buster = ""

    effective = None
    if source == "local" and media.get("local_poster_path"):
        effective = (
            f"/api/media/local_image?path={quote(media['local_poster_path'])}"
        )
        # ملاحظة: local_image لا يحتاج ?v لأن المسار فريد
    elif source == "custom" and media.get("custom_poster_path"):
        effective = f"/cache/{quote(media['custom_poster_path'])}"
    else:
        if media.get("cover_image"):
            effective = f"/cache/{quote(media['cover_image'])}"

    # ✅ v2.5: أضف cache-buster لروابط /cache/
    if effective and effective.startswith("/cache/") and cache_buster:
        effective = effective + cache_buster

    result["effective_poster"] = effective
    result["poster_source"] = source

    # ─── Backdrop (نفس المنطق) ───
    if media.get("backdrop_image"):
        bd = f"/cache/{quote(media['backdrop_image'])}"
        if cache_buster:
            bd += cache_buster
        result["effective_backdrop"] = bd
    elif effective:
        result["effective_backdrop"] = effective
    else:
        result["effective_backdrop"] = None

    genres_str = media.get("genres")
    if genres_str:
        try:
            result["genres"] = json.loads(genres_str)
        except (json.JSONDecodeError, TypeError):
            result["genres"] = []
    else:
        result["genres"] = []

    result["tagline"] = media.get("tagline", "") or ""
    result["runtime"] = media.get("runtime", 0) or 0

    return result


def _copy_poster_to_cache(source_path: str, media_id: int) -> Optional[str]:
    """نسخ صورة بوستر من مسار محلي إلى مجلد الكاش."""
    if not source_path or not os.path.exists(source_path):
        logger.warning(f"⚠️ ملف البوستر غير موجود: {source_path}")
        return None

    if not os.path.isfile(source_path):
        logger.warning(f"⚠️ المسار ليس ملفاً: {source_path}")
        return None

    ext = Path(source_path).suffix.lower()
    allowed = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
    if ext not in allowed:
        logger.warning(f"⚠️ امتداد غير مدعوم: {ext}")
        return None

    import time
    timestamp = int(time.time())
    safe_name = f"local_{media_id}_{timestamp}{ext}"

    CACHE_POSTERS_DIR.mkdir(parents=True, exist_ok=True)
    dest_path = CACHE_POSTERS_DIR / safe_name

    try:
        shutil.copy2(source_path, dest_path)

        if not dest_path.exists() or dest_path.stat().st_size == 0:
            dest_path.unlink(missing_ok=True)
            logger.error(f"❌ فشل النسخ (ملف فارغ): {dest_path}")
            return None

        relative = f"posters/{safe_name}"
        logger.info(
            f"{Colors.GREEN}📸 نسخ بوستر محلي: "
            f"{Path(source_path).name} → {relative}{Colors.RESET}"
        )
        return relative

    except (OSError, shutil.Error) as exc:
        logger.error(f"❌ فشل نسخ البوستر: {exc}")
        return None


# ============================================================
# 🆕 👥 المسارات الجديدة: البحث عن المكررات
# ============================================================

@media_bp.route("/duplicates/<int:library_id>", methods=["GET"])
@login_required
def get_duplicates(library_id: int):
    """
    جلب الوسائط التي لها نفس الاسم في مكتبة معينة.
    يُستخدم للبحث عن المكررات.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # البحث عن الأسماء التي تتكرر أكثر من مرة في نفس المكتبة
        cursor.execute("""
            SELECT title, COUNT(*) as count
            FROM media
            WHERE library_id = ?
            GROUP BY title
            HAVING count > 1
        """, (library_id,))
        
        duplicates_titles = [row["title"] for row in cursor.fetchall()]
        cursor.close()

        if not duplicates_titles:
            return jsonify({
                "success": True,
                "media": [],
                "count": 0,
                "message": "لا توجد أسماء مكررة"
            }), 200

        # جلب تفاصيل هذه الوسائط المكررة
        placeholders = ",".join("?" * len(duplicates_titles))
        query = f"""
            SELECT * FROM media 
            WHERE library_id = ? AND title IN ({placeholders})
            ORDER BY title ASC, added_at DESC
        """
        params = [library_id] + duplicates_titles

        cursor = conn.cursor()
        cursor.execute(query, params)
        media_list = [dict(r) for r in cursor.fetchall()]
        cursor.close()

        enriched = []
        for media in media_list:
            if media["type"] == "series":
                media["seasons_count"] = len(ItemModel.get_seasons(media["id"]))
                media["episodes_count"] = len(ItemModel.get_by_media(media["id"]))
            else:
                media["seasons_count"] = 0
                media["episodes_count"] = 1
            enriched.append(_enrich_media(media))

        return jsonify({
            "success": True,
            "media": enriched,
            "count": len(enriched)
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل جلب المكررات: {exc}{Colors.RESET}")
        return jsonify({
            "success": False, 
            "error": "فشل جلب المكررات", 
            "details": str(exc)
        }), 500


# ============================================================
# 🆕 🤖 AI ENDPOINTS (v4.0)
# ============================================================

@media_bp.route("/ai_status", methods=["GET"])
@login_required
def ai_status_endpoint():
    """🆕 حالة AI (فحص سريع)."""
    try:
        enabled = False
        stats = None

        if _AI_AVAILABLE:
            try:
                enabled = _is_ai_enabled()
            except Exception:
                enabled = False

            if enabled:
                try:
                    from core.ai_resolver import get_ai_stats
                    stats = get_ai_stats()
                except Exception:
                    pass

        return jsonify({
            "success": True,
            "available": _AI_AVAILABLE,
            "enabled": enabled,
            "stats": stats,
        }), 200

    except Exception as exc:
        logger.error(f"❌ ai_status: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


@media_bp.route("/resolve_ai", methods=["POST"])
@login_required
def resolve_ai_endpoint():
    """🆕 يحوّل اسم واحد إلى TMDB ID عبر AI."""
    try:
        data = request.get_json(silent=True) or {}
        title = (data.get("title") or "").strip()
        media_type = (data.get("media_type") or "movie").strip().lower()

        if not title:
            return jsonify({"success": False, "error": "title مطلوب", "code": "MISSING_TITLE"}), 400
        if media_type not in ("movie", "series"):
            return jsonify({"success": False, "error": "media_type يجب أن يكون 'movie' أو 'series'", "code": "INVALID_TYPE"}), 400
        if not _AI_AVAILABLE:
            return jsonify({"success": False, "error": "AI Resolver غير متوفر", "code": "AI_NOT_AVAILABLE"}), 503
        if not _is_ai_enabled():
            return jsonify({"success": False, "error": "AI معطّل — فعّله من الإعدادات", "code": "AI_DISABLED"}), 400

        logger.info(f"{Colors.CYAN}🤖 /resolve_ai: «{title}» ({media_type}){Colors.RESET}")

        tmdb_id = _try_ai_resolve(title, media_type)

        if not tmdb_id:
            return jsonify({
                "success": True, "resolved": False, "tmdb_id": None,
                "title_en": None, "confidence": 0, "source": None,
                "message": "لم يتمكن AI من حل الاسم",
            }), 200

        try:
            from core.ai_resolver import _get_cached
            cached = _get_cached(title, media_type)
        except Exception:
            cached = None

        return jsonify({
            "success": True, "resolved": True, "tmdb_id": tmdb_id,
            "title_en": (cached or {}).get("title_en"),
            "title_original": (cached or {}).get("title_original"),
            "year": (cached or {}).get("year"),
            "confidence": (cached or {}).get("confidence", 0),
            "source": (cached or {}).get("source", "ai"),
        }), 200

    except Exception as exc:
        logger.error(f"❌ resolve_ai: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


@media_bp.route("/batch_resolve_ai", methods=["POST"])
@login_required
def batch_resolve_ai_endpoint():
    """🆕 يحلّ عدة أسماء دفعة واحدة عبر AI."""
    try:
        data = request.get_json(silent=True) or {}
        titles = data.get("titles") or []

        if not isinstance(titles, list):
            return jsonify({"success": False, "error": "titles يجب أن يكون مصفوفة", "code": "INVALID_TITLES"}), 400
        if not titles:
            return jsonify({"success": False, "error": "titles فارغة", "code": "EMPTY_TITLES"}), 400

        MAX_BATCH = 50
        if len(titles) > MAX_BATCH:
            return jsonify({"success": False, "error": f"الحد الأقصى {MAX_BATCH} اسم في الدفعة", "code": "BATCH_TOO_LARGE"}), 400
        if not _AI_AVAILABLE:
            return jsonify({"success": False, "error": "AI Resolver غير متوفر", "code": "AI_NOT_AVAILABLE"}), 503
        if not _is_ai_enabled():
            return jsonify({"success": False, "error": "AI معطّل", "code": "AI_DISABLED"}), 400

        results = []
        success_count = 0

        for entry in titles:
            if not isinstance(entry, dict):
                results.append({"title": None, "tmdb_id": None, "resolved": False, "error": "عنصر غير صالح"})
                continue

            item_title = (entry.get("title") or "").strip()
            item_type = (entry.get("media_type") or "movie").strip().lower()

            if item_type not in ("movie", "series"):
                item_type = "movie"
            if not item_title:
                results.append({"title": None, "tmdb_id": None, "resolved": False, "error": "title فارغ"})
                continue

            try:
                tmdb_id = _try_ai_resolve(item_title, item_type)
                if tmdb_id:
                    success_count += 1
                results.append({
                    "title": item_title, "media_type": item_type,
                    "tmdb_id": tmdb_id, "resolved": tmdb_id is not None,
                })
            except Exception as exc:
                results.append({
                    "title": item_title, "media_type": item_type, "tmdb_id": None,
                    "resolved": False, "error": str(exc)[:100],
                })

        logger.info(f"{Colors.GREEN}🤖 batch_resolve: {success_count}/{len(titles)} نجح{Colors.RESET}")

        return jsonify({
            "success": True, "resolved": results,
            "total": len(titles), "success_count": success_count,
            "failed_count": len(titles) - success_count,
        }), 200

    except Exception as exc:
        logger.error(f"❌ batch_resolve_ai: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


# ============================================================
# 📋 GET /api/media
# ============================================================

@media_bp.route("", methods=["GET"])
def get_all_media():
    media_type = request.args.get("type", "").strip() or None
    library_id = request.args.get("library_id", type=int)
    metadata_status = request.args.get("metadata_status", "").strip() or None
    limit = request.args.get("limit", type=int)
    offset = request.args.get("offset", type=int, default=0)

    if media_type and media_type not in ("movie", "series"):
        return jsonify({"success": False, "error": "نوع غير صالح"}), 400

    try:
        if metadata_status:
            all_media = MediaModel.get_by_metadata_status(
                metadata_status, library_id=library_id, limit=limit,
            )
        else:
            all_media = MediaModel.get_all(
                media_type=media_type, library_id=library_id, limit=limit,
            )

        total = len(all_media)
        sliced = all_media[offset:]
        if limit:
            sliced = sliced[:limit]

        enriched = []
        for media in sliced:
            if media["type"] == "series":
                seasons = ItemModel.get_seasons(media["id"])
                media["seasons_count"] = len(seasons)
                media["episodes_count"] = len(ItemModel.get_by_media(media["id"]))
            else:
                media["seasons_count"] = 0
                media["episodes_count"] = 1

            enriched.append(_enrich_media(media))

        return jsonify({
            "success": True, "media": enriched, "count": len(enriched),
            "total": total, "offset": offset, "limit": limit,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": "فشل جلب الميديا", "details": str(exc)}), 500


# ============================================================
# 🔍 GET /api/media/<id>
# ============================================================

@media_bp.route("/<int:media_id>", methods=["GET"])
def get_media_details(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404

    device_id = request.args.get("device_id", "").strip()
    library = None
    if media.get("library_id"):
        library = LibraryModel.get_by_id(media["library_id"])

    seasons = []
    total_episodes = 0

    if media["type"] == "series":
        season_numbers = ItemModel.get_seasons(media_id)
        for season_num in season_numbers:
            episodes = ItemModel.get_by_media(media_id, season=season_num)
            total_episodes += len(episodes)

            # 🆕 استخراج بيانات الموسم من أول حلقة
            season_meta = None
            if episodes and episodes[0].get("season_metadata"):
                try:
                    season_meta = json.loads(episodes[0]["season_metadata"])
                except Exception:
                    pass

            season_info = {
                "season_number": season_num,
                "episodes_count": len(episodes),
                "episodes": [],
                "meta": season_meta,
            }

            for ep in episodes:
                ep_data = {
                    "id": ep["id"], "episode_number": ep["episode_number"],
                    "file_name": ep["file_name"],
                    "file_size_mb": round(ep.get("file_size", 0) / (1024 * 1024), 2),
                }
                if device_id:
                    progress = ProgressModel.get(device_id, ep["id"])
                    if progress:
                        ep_data["progress"] = {
                            "last_position": progress["last_position"],
                            "watched": bool(progress["watched"]),
                        }
                season_info["episodes"].append(ep_data)
            seasons.append(season_info)
    else:
        items = ItemModel.get_by_media(media_id)
        if items:
            item = items[0]
            item_data = {
                "id": item["id"], "file_name": item["file_name"],
                "file_size_mb": round(item.get("file_size", 0) / (1024 * 1024), 2),
            }
            if device_id:
                progress = ProgressModel.get(device_id, item["id"])
                if progress:
                    item_data["progress"] = {
                        "last_position": progress["last_position"],
                        "watched": bool(progress["watched"]),
                    }
            seasons.append({"season_number": 0, "episodes_count": 1, "episodes": [item_data]})
            total_episodes = 1

    actors = ActorModel.get_by_media(media_id)
    similar = get_similar_local_media(media_id, limit=12)

    result = _enrich_media(media)
    result["library"] = library
    result["seasons"] = seasons
    result["seasons_count"] = len(seasons)
    result["episodes_count"] = total_episodes
    result["actors"] = actors
    result["similar"] = [_enrich_media(s) for s in similar]

    return jsonify({"success": True, "media": result}), 200


# ============================================================
# 🔍 POST /api/media/search_tmdb (v4.0)
# ============================================================

@media_bp.route("/search_tmdb", methods=["POST"])
@login_required
def search_tmdb():
    """
    ✅ v4.0: يدعم 3 أوضاع:
    1. TMDB ID مباشر (query أرقام)
    2. AI Resolution (query نصي + AI مفعّل)
    3. البحث التقليدي (fallback)
    """
    data = request.get_json(silent=True) or {}

    query = (data.get("query") or "").strip()
    media_type = (data.get("media_type") or "movie").strip().lower()
    language = (data.get("language") or "ar").strip()
    limit = int(data.get("limit") or 15)
    use_ai = data.get("use_ai", True)

    if not query:
        return jsonify({"success": False, "error": "نص البحث مطلوب"}), 400
    if media_type not in ("movie", "series"):
        return jsonify({"success": False, "error": "نوع غير صالح"}), 400

    limit = max(1, min(limit, 20))

    # 🆕 v4.2: Log البحث
    logger.info(
        f"{Colors.CYAN}🔍 [API] طلب بحث TMDB يدوي: «{query}» "
        f"(type={media_type}, lang={language}, ai={use_ai}){Colors.RESET}"
    )

    try:
        # ═══════════════════════════════════════════════════
        # 1. TMDB ID مباشر (أرقام)
        # ═══════════════════════════════════════════════════
        if is_tmdb_id(query):
            tmdb_id = normalize_tmdb_id(query)

            # 🆕 v4.2: Log
            logger.info(f"{Colors.GREEN}🔢 [API] اكتشاف TMDB ID مباشر: {tmdb_id}{Colors.RESET}")

            result = lookup_by_tmdb_id(tmdb_id=tmdb_id, media_type=media_type, language=language)

            if not result:
                logger.warning(f"{Colors.YELLOW}❌ [API] TMDB ID {tmdb_id} غير موجود ({media_type}){Colors.RESET}")
                return jsonify({
                    "success": True, "results": [], "count": 0,
                    "mode": "tmdb_id", "ai_used": False,
                    "error": f"TMDB ID {tmdb_id} غير موجود ({media_type})",
                    "tmdb_id": tmdb_id,
                }), 200

            result["ai_resolved"] = False
            logger.info(f"{Colors.GREEN}✅ [API] نجح جلب TMDB ID: «{result.get('title')}»{Colors.RESET}")

            return jsonify({
                "success": True, "results": [result], "count": 1,
                "mode": "tmdb_id", "ai_used": False, "tmdb_id": tmdb_id,
            }), 200

        # ═══════════════════════════════════════════════════
        # 🆕 2. AI Resolution
        # ═══════════════════════════════════════════════════
        if use_ai and _AI_AVAILABLE and _is_ai_enabled():
            logger.info(f"{Colors.CYAN}🤖 [API] تجربة AI Resolution للبحث...{Colors.RESET}")
            ai_tmdb_id = _try_ai_resolve(query, media_type)

            if ai_tmdb_id:
                logger.info(f"{Colors.GREEN}🤖 [API] AI وجد ID: {ai_tmdb_id}، جاري جلب التفاصيل...{Colors.RESET}")
                details = lookup_by_tmdb_id(tmdb_id=ai_tmdb_id, media_type=media_type, language=language)

                if details:
                    details["ai_resolved"] = True
                    logger.info(f"{Colors.GREEN}✅ [API] نجح AI Resolution: «{details.get('title')}»{Colors.RESET}")
                    return jsonify({
                        "success": True, "results": [details], "count": 1,
                        "mode": "ai", "ai_used": True, "tmdb_id": ai_tmdb_id,
                    }), 200

                logger.warning(f"⚠️ [API] AI أعطى TMDB {ai_tmdb_id} لكن التفاصيل فشلت — fallback للبحث التقليدي")

        # ═══════════════════════════════════════════════════
        # 3. البحث التقليدي (fallback)
        # ═══════════════════════════════════════════════════
        logger.info(f"{Colors.CYAN}🔍 [API] البحث التقليدي (name) عن «{query}»...{Colors.RESET}")
        results = search_tmdb_multi(query=query, media_type=media_type, language=language, limit=limit)

        for r in results:
            if "ai_resolved" not in r:
                r["ai_resolved"] = False

        if results:
            logger.info(f"{Colors.GREEN}✅ [API] البحث التقليدي أعاد {len(results)} نتيجة{Colors.RESET}")
        else:
            logger.warning(f"{Colors.YELLOW}⚠️ [API] البحث التقليدي لم يجد نتائج لـ «{query}»{Colors.RESET}")

        return jsonify({
            "success": True, "results": results,
            "count": len(results), "mode": "name", "ai_used": False,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ [API] فشل البحث: {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": "فشل البحث", "details": str(exc)}), 500


# ============================================================
# 🔄 POST /api/media/<id>/update_metadata (كامل)
# ============================================================

@media_bp.route("/<int:media_id>/update_metadata", methods=["POST"])
@login_required
def update_media_metadata(media_id: int):
    """تحديث كامل: يبحث بالاسم + قد يُغيّر العنوان
    ✅ PATCH_METADATA_ASYNC_V1: دائماً عبر TaskManager (يظهر في مؤشر المهام).
    """
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404

    data = request.get_json(silent=True) or {}
    tmdb_id = (data.get("tmdb_id") or "").strip() or None
    new_title = (data.get("new_title") or "").strip() or None

    logger.info(
        f"{Colors.CYAN}🔄 [API] طلب تحديث ميتا: media_id={media_id} «{media.get('title')}» "
        f"(tmdb_id={tmdb_id or 'auto'}, new_title={new_title or 'none'})"
        f"{Colors.RESET}"
    )

    if new_title:
        MediaModel.set_user_title(media_id, new_title)
        logger.info(f"✏️ [API] تعديل الاسم المخصص إلى: «{new_title}»")

    task = submit_update_single_metadata(
        media_id=media_id,
        media_title=media["title"],
        new_title=new_title,
        tmdb_id=tmdb_id,
    )
    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
            "code": "QUEUE_FULL",
        }), 503

    logger.info(
        f"{Colors.GREEN}✅ [API] أُرسل التحديث للخلفية: {task.id}{Colors.RESET}"
    )
    return jsonify({
        "success": True,
        "message": "بدأ التحديث في الخلفية",
        "task": task.to_dict(),
    }), 202

@media_bp.route("/<int:media_id>/refresh_only", methods=["POST"])
@login_required
def refresh_metadata_only(media_id: int):
    """⚡ تحديث سريع: يستخدم tmdb_id الموجود
    ✅ PATCH_METADATA_ASYNC_V1: دائماً عبر TaskManager.
    """
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404

    if not media.get("tmdb_id"):
        return jsonify({
            "success": False,
            "error": "لا يوجد TMDB ID",
            "code": "NO_TMDB_ID",
        }), 400

    logger.info(
        f"{Colors.CYAN}⚡ [API] طلب تحديث سريع (refresh_only): "
        f"media_id={media_id}, tmdb_id={media['tmdb_id']}{Colors.RESET}"
    )

    task = submit_update_single_metadata(
        media_id=media_id,
        media_title=media["title"],
        new_title=None,
        tmdb_id=str(media["tmdb_id"]),
    )
    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
            "code": "QUEUE_FULL",
        }), 503

    logger.info(
        f"{Colors.CYAN}⚡ [API] أُرسل التحديث السريع للخلفية: {task.id}{Colors.RESET}"
    )
    return jsonify({
        "success": True,
        "message": "بدأ التحديث السريع في الخلفية",
        "task": task.to_dict(),
    }), 202

@media_bp.route("/<int:media_id>/approve_metadata", methods=["POST"])
@login_required
def approve_metadata_endpoint(media_id: int):
    """✅ فك التعليق — اعتماد الميتا الحالية بدون TMDB."""
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة", "code": "MEDIA_NOT_FOUND"}), 404

    # 🆕 v4.2: Log
    logger.info(f"{Colors.CYAN}✅ [API] طلب فك تعليق (approve): media_id={media_id} «{media.get('title')}»{Colors.RESET}")

    try:
        MediaModel.approve_metadata(media_id)
        updated = MediaModel.get_by_id(media_id)
        logger.info(f"{Colors.GREEN}✅ [API] تم فك التعليق بنجاح لـ media_id={media_id}{Colors.RESET}")
        return jsonify({
            "success": True, "message": "تم اعتماد الميتا — أُزيل وسم المعلّق",
            "media_id": media_id, "media": _enrich_media(updated) if updated else None,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ [API] فشل فك التعليق: media_id={media_id} — {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": "فشل اعتماد الميتا", "details": str(exc)}), 500


# ============================================================
# ✏️ POST /api/media/<id>/set_title
# ============================================================

@media_bp.route("/<int:media_id>/set_title", methods=["POST"])
@login_required
def set_media_title(media_id: int):
    """✏️ v2.0: تعديل الاسم يدوياً."""
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة", "code": "MEDIA_NOT_FOUND"}), 404

    data = request.get_json(silent=True) or {}
    title_raw = data.get("title")

    if title_raw is None:
        return jsonify({"success": False, "error": "title مطلوب (فارغ للاستعادة)"}), 400

    title = str(title_raw).strip()

    # 🆕 v4.2: Log
    logger.info(f"{Colors.CYAN}✏️ [API] طلب تعديل الاسم: media_id={media_id}, new_title=«{title or '(فارغ)'}»{Colors.RESET}")

    if not title:
        MediaModel.set_user_title(media_id, None)
        log_activity("media_reset_user_title", f"id={media_id}, restored to TMDB")
        logger.info(f"{Colors.YELLOW}🔄 [API] استعادة الاسم من TMDB لـ media_id={media_id}{Colors.RESET}")
        return jsonify({
            "success": True, "message": "تم استعادة الاسم من TMDB",
            "media_id": media_id, "user_title": None, "display_title": media.get("title"),
        }), 200

    if len(title) > 200:
        return jsonify({"success": False, "error": "الاسم طويل جداً (200 حرف كحد أقصى)"}), 400

    MediaModel.set_user_title(media_id, title)
    log_activity("media_set_user_title", f"id={media_id}, title={title[:50]}")
    logger.info(f"{Colors.GREEN}✅ [API] حفظ الاسم المخصص: «{title}» لـ media_id={media_id}{Colors.RESET}")

    return jsonify({
        "success": True, "message": "تم حفظ الاسم",
        "media_id": media_id, "user_title": title, "display_title": title,
    }), 200


# ============================================================
# 🖼️ GET /api/media/<id>/posters
# ============================================================

@media_bp.route("/<int:media_id>/posters", methods=["GET"])
def get_available_posters(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404

    posters = list_available_posters(
        folder_path=media.get("folder_path"),
        tmdb_poster_path=media.get("cover_image"),
        custom_poster_path=media.get("custom_poster_path"),
    )

    return jsonify({
        "success": True, "media_id": media_id, "title": media["title"],
        "current_source": media.get("poster_source") or "tmdb",
        "current_poster": media.get("cover_image"),
        "posters": posters, "count": len(posters),
    }), 200


# ============================================================
# 🖼️ POST /api/media/<id>/set_poster
# ============================================================

@media_bp.route("/<int:media_id>/set_poster", methods=["POST"])
@login_required
def set_media_poster(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404

    data = request.get_json(silent=True) or {}
    source = (data.get("source") or "").strip().lower()
    path = (data.get("path") or "").strip()

    # 🆕 v4.2: Log
    logger.info(f"{Colors.CYAN}🖼️ [API] طلب تعديل بوستر: media_id={media_id}, source={source}{Colors.RESET}")

    if source not in ("tmdb", "local", "custom"):
        return jsonify({"success": False, "error": "مصدر غير صالح"}), 400

    try:
        if source == "tmdb":
            # ✅ v2.5: تنظيف شامل — ليس poster_source فقط
            old_custom = media.get("custom_poster_path")
            old_local = media.get("local_poster_path")

            MediaModel.update(
                media_id,
                poster_source="tmdb",
                custom_poster_path=None,
                local_poster_path=None,
            )

            # 🗑️ احذف الملف المخصص القديم إن وُجد
            if old_custom:
                try:
                    from config import CACHE_DIR
                    old_file = Path(CACHE_DIR) / old_custom
                    if old_file.exists() and old_file.is_file():
                        old_file.unlink()
                        logger.info(f"🗑️ حذف بوستر مخصص قديم: {old_custom}")
                except OSError as exc:
                    logger.warning(f"⚠️ فشل حذف {old_custom}: {exc}")

            log_activity("media_set_poster", f"id={media_id}, source=tmdb")
            updated = MediaModel.get_by_id(media_id)
            enriched = _enrich_media(updated)
            logger.info(
                f"{Colors.GREEN}✅ [API] عودة لبوستر TMDB + تنظيف "
                f"(custom={old_custom}, local={old_local}){Colors.RESET}"
            )
            return jsonify({
                "success": True,
                "message": "تم العودة إلى TMDB + تنظيف البوسترات القديمة",
                "media": enriched,
                "effective_poster": enriched.get("effective_poster"),
            }), 200

        elif source == "local":
            if not path:
                return jsonify({"success": False, "error": "المسار مطلوب", "code": "MISSING_PATH"}), 400
            if not os.path.exists(path):
                return jsonify({"success": False, "error": f"الصورة غير موجودة: {path}", "code": "FILE_NOT_FOUND"}), 400

            cached_path = _copy_poster_to_cache(path, media_id)
            if not cached_path:
                return jsonify({"success": False, "error": "فشل نسخ الصورة إلى cache", "code": "COPY_FAILED"}), 500

            old_cover = media.get("cover_image")
            if old_cover and old_cover != cached_path:
                try:
                    old_file = CACHE_DIR / old_cover
                    if old_file.exists() and old_file.is_file():
                        old_file.unlink()
                except OSError as exc:
                    logger.warning(f"⚠️ فشل حذف البوستر القديم: {exc}")

            MediaModel.update(media_id, cover_image=cached_path, local_poster_path=path, poster_source="tmdb")
            log_activity("media_set_poster", f"id={media_id}, source=local (cached), path={path}")
            logger.info(f"{Colors.GREEN}✅ [API] تم حفظ البوستر المحلي: {cached_path}{Colors.RESET}")

            updated = MediaModel.get_by_id(media_id)
            enriched = _enrich_media(updated)

            return jsonify({
                "success": True, "message": "تم نسخ الصورة المحلية إلى cache",
                "media": enriched, "effective_poster": enriched.get("effective_poster"),
                "cached_path": cached_path,
            }), 200

        elif source == "custom":
            if not path:
                return jsonify({"success": False, "error": "المسار مطلوب"}), 400
            MediaModel.set_custom_poster(media_id, path)
            MediaModel.update(media_id, poster_source="custom")
            log_activity("media_set_poster", f"id={media_id}, source=custom")
            logger.info(f"{Colors.GREEN}✅ [API] تم حفظ البوستر المخصص: {path}{Colors.RESET}")

            updated = MediaModel.get_by_id(media_id)
            enriched = _enrich_media(updated)

            return jsonify({
                "success": True, "message": "تم تعيين البوستر المخصص",
                "media": enriched, "effective_poster": enriched.get("effective_poster"),
            }), 200

        return jsonify({"success": False, "error": "مصدر غير معروف"}), 400

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ [API] فشل تعديل البوستر: {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": str(exc)}), 500


# ============================================================
# 🖼️ GET /api/media/local_image
# ============================================================

_THUMB_CACHE: dict = {}
_THUMB_CACHE_LOCK = threading.Lock()
_THUMB_CACHE_MAX = 800
_THUMB_CACHE_EVICT = 160
_THUMB_DEFAULT_W = 400
_THUMB_DEFAULT_H = 600
_THUMB_QUALITY = 82
_THUMB_MAX_AGE = 604800


def _make_thumbnail(full_path: str, w: int, h: int) -> Optional[bytes]:
    """يُنشئ نسخة مُصغَّرة من الصورة مع cache في الذاكرة."""
    if not _PIL_AVAILABLE:
        return None

    try:
        mtime = os.path.getmtime(full_path)
    except OSError:
        mtime = 0

    cache_key = f"{full_path}:{w}x{h}:{mtime:.0f}"

    with _THUMB_CACHE_LOCK:
        cached = _THUMB_CACHE.get(cache_key)
        if cached is not None:
            return cached

    try:
        img = Image.open(full_path)
        if img.width > w or img.height > h:
            img.thumbnail((w, h), Image.LANCZOS)

        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")

        buf = BytesIO()
        img.save(buf, "JPEG", quality=_THUMB_QUALITY, optimize=True)
        data = buf.getvalue()

    except Exception as exc:
        logger.warning(f"⚠️ فشل تصغير {full_path}: {exc}")
        return None

    with _THUMB_CACHE_LOCK:
        if len(_THUMB_CACHE) >= _THUMB_CACHE_MAX:
            to_evict = list(_THUMB_CACHE.keys())[:_THUMB_CACHE_EVICT]
            for k in to_evict:
                _THUMB_CACHE.pop(k, None)
        _THUMB_CACHE[cache_key] = data

    return data


@media_bp.route("/local_image", methods=["GET"])
@auth_required
def serve_local_image():
    """خدمة صورة محلية من مجلدات الأفلام."""
    from config import ALLOWED_ROOTS

    path = request.args.get("path", "").strip()
    if not path:
        return jsonify({"error": "المسار مطلوب"}), 400
    if ".." in path:
        return jsonify({"error": "مسار غير صالح"}), 400

    try:
        real_path = os.path.realpath(path)
    except (OSError, ValueError):
        return jsonify({"error": "مسار غير صالح"}), 400

    is_allowed = any(
        real_path == root.rstrip("/") or real_path.startswith(root)
        for root in ALLOWED_ROOTS
    )
    if not is_allowed:
        return jsonify({"error": "المسار خارج الجذور المسموحة"}), 403
    if not os.path.exists(real_path) or not os.path.isfile(real_path):
        return jsonify({"error": "الصورة غير موجودة"}), 404

    ext = Path(real_path).suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return jsonify({"error": "امتداد غير مدعوم"}), 400

    mime = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif",
    }.get(ext, "application/octet-stream")

    req_w = request.args.get("w", type=int) or _THUMB_DEFAULT_W
    req_h = request.args.get("h", type=int) or _THUMB_DEFAULT_H
    req_w = max(64, min(req_w, 2000))
    req_h = max(64, min(req_h, 2000))

    if _PIL_AVAILABLE and ext in (".jpg", ".jpeg", ".png", ".webp"):
        data = _make_thumbnail(real_path, req_w, req_h)
        if data is not None:
            resp = Response(data, mimetype="image/jpeg")
            resp.headers["Cache-Control"] = f"public, max-age={_THUMB_MAX_AGE}, immutable"
            resp.headers["Content-Length"] = str(len(data))
            resp.headers["X-MizPlex-Thumb"] = f"{req_w}x{req_h}"
            resp.headers["Vary"] = "Accept"
            return resp
        logger.debug(f"⚠️ fallback للصورة الأصلية: {real_path}")

    try:
        return send_file(real_path, mimetype=mime, max_age=_THUMB_MAX_AGE)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ============================================================
# 🆕 patch_h6: POST /api/media/<id>/upload_poster
# ============================================================

@media_bp.route("/<int:media_id>/upload_poster", methods=["POST"])
@login_required
def upload_media_poster(media_id: int):
    """
    رفع صورة بوستر جديدة. يدعم:
    1. ملف مرفوع (multipart/form-data، حقل "file")
    2. رابط URL (JSON: {"url": "https://..."})
    """
    from PIL import Image
    from io import BytesIO
    import requests as _requests

    allowed_extensions = ALLOWED_IMAGE_EXTENSIONS
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "الوسائط غير موجودة"}), 404

    # 🆕 v4.2: Log
    logger.info(f"{Colors.CYAN}📸 [API] طلب رفع بوستر: media_id={media_id}{Colors.RESET}")

    img = None
    source_type = None
    original_name = "uploaded"

    # 1) ملف مرفوع
    if "file" in request.files:
        file = request.files["file"]
        if not file or not file.filename:
            return jsonify({"success": False, "error": "لم تُختر صورة"}), 400

        ext = Path(file.filename).suffix.lower()
        if ext not in allowed_extensions:
            return jsonify({
                "success": False,
                "error": f"صيغة غير مدعومة ({ext})",
            }), 400

        try:
            img = Image.open(file.stream)
            img.load()
            source_type = "upload"
            original_name = file.filename
        except Exception as e:
            return jsonify({"success": False, "error": f"فشل قراءة الملف: {e}"}), 400

    # 2) رابط URL
    else:
        data = request.get_json(silent=True) or {}
        url = (data.get("url") or "").strip()

        if not url:
            return jsonify({"success": False, "error": "أرسل ملفًا أو رابط URL"}), 400
        if not url.startswith(("http://", "https://")):
            return jsonify({"success": False, "error": "الرابط يجب أن يبدأ بـ http:// أو https://"}), 400

        try:
            logger.info(f"🌐 [API] جلب بوستر من URL: {url}")
            headers = {"User-Agent": "MizPlex/1.0 (Poster Fetch)", "Accept": "image/*"}
            response = _requests.get(url, timeout=30, headers=headers, stream=True)
            response.raise_for_status()

            content = response.content
            if len(content) > 20 * 1024 * 1024:
                return jsonify({"success": False, "error": "الصورة كبيرة جدًا (الحد: 20 MB)"}), 400

            img = Image.open(BytesIO(content))
            img.load()
            source_type = "url"
            original_name = Path(url.split("?")[0]).name or "from_url"
        except _requests.RequestException as e:
            return jsonify({"success": False, "error": f"فشل جلب الصورة: {e}"}), 400
        except Exception as e:
            return jsonify({"success": False, "error": f"فشل معالجة الصورة: {e}"}), 400

    # 3) قص + حفظ
    try:
        original_size = img.size
        POSTER_W, POSTER_H = 400, 600

        img = _smart_crop_to_poster(img, POSTER_W, POSTER_H)
        final_size = img.size

        filename = f"custom_{media_id}_poster.jpg"
        target = CACHE_POSTERS_DIR / filename

        img.save(target, "JPEG", quality=85, optimize=True)
        relative = f"posters/{filename}"

        old_cover = media.get("cover_image")
        MediaModel.update(media_id, cover_image=relative, custom_poster_path=relative, poster_source="custom")

        if old_cover and old_cover != relative:
            try:
                old_file = CACHE_DIR / old_cover
                if old_file.exists() and old_file.is_file():
                    old_file.unlink()
            except OSError:
                pass

        log_activity("media_upload_poster", f"id={media_id}, source={source_type}, name={original_name}")
        logger.info(f"{Colors.GREEN}✅ [API] تم حفظ البوستر: {relative}{Colors.RESET}")

        return jsonify({
            "success": True, "message": "تم رفع البوستر بنجاح",
            "source": source_type, "path": relative,
            "url": f"/cache/{relative}", "size_bytes": target.stat().st_size,
            "original_dimensions": list(original_size),
            "final_dimensions": list(final_size),
            "poster_ratio": "2:3",
        }), 200

    except Exception as e:
        logger.exception(f"❌ فشل حفظ البوستر: {e}")
        return jsonify({"success": False, "error": f"فشل حفظ البوستر: {e}"}), 500


# ============================================================
# 🎬 GET /api/media/<id>/items
# ============================================================

@media_bp.route("/<int:media_id>/items", methods=["GET"])
def get_media_items(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404
    season = request.args.get("season", type=int)
    items = ItemModel.get_by_media(media_id, season=season)
    return jsonify({"success": True, "items": items, "count": len(items)}), 200


# ============================================================
# 📺 GET /api/media/<id>/seasons
# ============================================================

@media_bp.route("/<int:media_id>/seasons", methods=["GET"])
def get_media_seasons(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404
    if media["type"] != "series":
        return jsonify({"success": False, "error": "ليست مسلسلاً"}), 400

    season_numbers = ItemModel.get_seasons(media_id)
    seasons = []
    for num in season_numbers:
        episodes = ItemModel.get_by_media(media_id, season=num)
        seasons.append({"season_number": num, "episodes_count": len(episodes)})

    return jsonify({"success": True, "seasons": seasons, "count": len(seasons)}), 200


# ============================================================
# 🎭 GET /api/media/<id>/actors
# ============================================================

@media_bp.route("/<int:media_id>/actors", methods=["GET"])
def get_media_actors(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404
    actors = ActorModel.get_by_media(media_id)
    return jsonify({"success": True, "actors": actors, "count": len(actors)}), 200


# ============================================================
# 🔗 GET /api/media/<id>/similar
# ============================================================

@media_bp.route("/<int:media_id>/similar", methods=["GET"])
def get_media_similar(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404
    limit = request.args.get("limit", type=int, default=12)
    similar = get_similar_local_media(media_id, limit=limit)
    similar_enriched = [_enrich_media(s) for s in similar]
    return jsonify({"success": True, "similar": similar_enriched, "count": len(similar_enriched)}), 200


# ============================================================
# 🔍 GET /api/media/search
# ============================================================

@media_bp.route("/search", methods=["GET"])
def search_media():
    """بحث محسّن — يستخدم Indexes + ترتيب ذكي."""
    query = (request.args.get("q") or "").strip()
    media_type = request.args.get("type", "").strip() or None
    limit = request.args.get("limit", type=int, default=30)

    if not query:
        return jsonify({"success": True, "results": [], "count": 0}), 200

    limit = max(1, min(limit, 100))

    # 🆕 v4.2: Log
    logger.debug(f"{Colors.CYAN}🔍 [API] بحث محلي: «{query}» (limit={limit}){Colors.RESET}")

    try:
        results = MediaModel.search(query, limit=limit)
        if media_type:
            results = [m for m in results if m.get("type") == media_type]
        enriched = [_enrich_media(m) for m in results]
        return jsonify({"success": True, "results": enriched, "count": len(enriched)}), 200
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل البحث: {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": "فشل البحث", "details": str(exc)}), 500


# ============================================================
# 📭 GET /api/media/pending
# ============================================================

@media_bp.route("/pending", methods=["GET"])
def get_pending_media():
    library_id = request.args.get("library_id", type=int)
    limit = request.args.get("limit", type=int, default=50)
    pending = MediaModel.get_pending_metadata(library_id=library_id, limit=limit)
    return jsonify({"success": True, "media": [_enrich_media(m) for m in pending], "count": len(pending)}), 200


# ============================================================
# 📊 GET /api/media/stats
# ============================================================

@media_bp.route("/stats", methods=["GET"])
def get_media_stats():
    counts = MediaModel.count_by_type()
    counts["total"] = counts["movie"] + counts["series"]
    metadata_counts = MediaModel.count_by_metadata_status()
    return jsonify({"success": True, "stats": {"types": counts, "metadata": metadata_counts}}), 200


# ============================================================
# 🗑️ DELETE /api/media/<id>
# ============================================================

@media_bp.route("/<int:media_id>", methods=["DELETE"])
@login_required
def delete_media(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        return jsonify({"success": False, "error": "غير موجودة"}), 404

    delete_cache = request.args.get("delete_cache", "true").lower() == "true"

    # 🆕 v4.2: Log
    logger.info(f"{Colors.CYAN}🗑️ [API] طلب حذف وسائط: media_id={media_id} «{media.get('title')}»{Colors.RESET}")

    try:
        deleted_images = 0
        if delete_cache:
            deleted_images = delete_media_images(
                media.get("cover_image"), media.get("backdrop_image"), media.get("logo_image"),
            )
        MediaModel.delete(media_id)
        log_activity("media_delete", f"{media['title']} (id={media_id})")
        logger.info(f"{Colors.GREEN}✅ [API] تم حذف media_id={media_id} (صور: {deleted_images}){Colors.RESET}")
        return jsonify({"success": True, "message": "تم الحذف", "deleted_images": deleted_images}), 200
    except Exception as exc:
        logger.error(f"{Colors.RED}❌ [API] فشل حذف media_id={media_id}: {exc}{Colors.RESET}")
        return jsonify({"success": False, "error": str(exc)}), 500