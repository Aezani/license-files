"""
🎭 MizPlex — Actors API Blueprint
==================================
Endpoints لصفحة تفاصيل الممثل:

    GET  /api/actors/<actor_id>              — تفاصيل + أعمال + إحصائيات
    POST /api/actors/<actor_id>/refresh      — تحديث السيرة من TMDB (Login)
    GET  /api/actors/<actor_id>/works        — أعماله فقط
    GET  /api/actors/by-name/<name>          — بحث بالاسم (اختياري)

🆕 v1.0:
- Blueprint جديد مستقل
- يستخدم ActorModel الموسّع + metadata (fetch_person_details/...)
- يستخدم login_required الرسمي من api.auth
- ردود موحّدة: {"success": bool, "data": ..., "error": ...}
"""

import logging

from flask import Blueprint, jsonify, request

from api.auth import login_required
from core.models import ActorModel
from core.metadata import (
    fetch_person_details,
    fetch_person_by_name,
    download_actor_profile,
)

logger = logging.getLogger("mizplex.api.actors")


# ============================================================
# 🎯 Blueprint
# ============================================================

actors_bp = Blueprint("actors_api", __name__, url_prefix="/api/actors")


# ============================================================
# 🧰 أدوات مساعدة
# ============================================================

def _serialize_actor(actor: dict) -> dict:
    """تحويل صف actor من DB إلى JSON-friendly."""
    if not actor:
        return {}
    return {
        "id": actor.get("id"),
        "media_id": actor.get("media_id"),
        "name": actor.get("name"),
        "character_name": actor.get("character_name"),
        "image_path": actor.get("image_path"),
        "sort_order": actor.get("sort_order", 0),
        "tmdb_person_id": actor.get("tmdb_person_id"),
        "biography": actor.get("biography"),
        "birthday": actor.get("birthday"),
        "place_of_birth": actor.get("place_of_birth"),
        "profile_path": actor.get("profile_path"),
    }


def _serialize_work(work: dict) -> dict:
    """تحويل صف work (من get_works) إلى JSON-friendly."""
    if not work:
        return {}
    return {
        "actor_id": work.get("actor_id"),
        "character_name": work.get("character_name"),
        "actor_image": work.get("actor_image"),
        "media_id": work.get("media_id"),
        "title": work.get("title"),
        "original_title": work.get("original_title"),
        "user_title": work.get("user_title"),
        "type": work.get("type"),
        "year": work.get("year"),
        "rating": work.get("rating"),
        "cover_image": work.get("cover_image"),
        "backdrop_image": work.get("backdrop_image"),
        "local_poster_path": work.get("local_poster_path"),
        "custom_poster_path": work.get("custom_poster_path"),
        "poster_source": work.get("poster_source"),
        "summary": work.get("summary"),
        "tmdb_id": work.get("tmdb_id"),
        "added_at": work.get("added_at"),
    }


# ============================================================
# 🔧 منطق داخلي: جلب وحفظ السيرة من TMDB
# ============================================================

def _try_fetch_and_save_biography(actor: dict) -> dict:
    """
    محاولة جلب السيرة من TMDB وحفظها في DB.

    المنطق:
        1. إذا كان لدينا tmdb_person_id → fetch_person_details مباشرة.
        2. وإلا → fetch_person_by_name (بحث بالاسم).
        3. حفظ النتيجة في كل صفوف الممثل (update_details_by_name).
        4. تحميل الصورة الشخصية إلى cache (download_actor_profile).

    Args:
        actor: dict — صف actor من DB (يحتوي name, tmdb_person_id, ...)

    Returns:
        dict — النتيجة:
            {"saved": bool, "source": "id" | "name" | None,
             "person": {...} | None, "error": str | None}
    """
    if not actor:
        return {"saved": False, "source": None, "person": None,
                "error": "actor غير موجود"}

    name = (actor.get("name") or "").strip()
    tmdb_person_id = actor.get("tmdb_person_id")

    if not name and not tmdb_person_id:
        return {"saved": False, "source": None, "person": None,
                "error": "لا يوجد اسم ولا tmdb_person_id"}

    person_details = None
    source = None

    # ─── المحاولة 1: عبر tmdb_person_id ───
    if tmdb_person_id:
        try:
            person_details = fetch_person_details(
                str(tmdb_person_id), language="ar"
            )
            if person_details:
                source = "id"
        except Exception as exc:
            logger.warning(
                f"⚠️ fetch_person_details({tmdb_person_id}) فشل: {exc}"
            )

    # ─── المحاولة 2: عبر الاسم ───
    if not person_details and name:
        try:
            person_details = fetch_person_by_name(name, language="ar")
            if person_details:
                source = "name"
        except Exception as exc:
            logger.warning(
                f"⚠️ fetch_person_by_name(«{name}») فشل: {exc}"
            )

    if not person_details:
        return {
            "saved": False,
            "source": None,
            "person": None,
            "error": "لم يُعثر على الشخص في TMDB",
        }

    # ─── تحميل الصورة الشخصية (اختياري) ───
    profile_path = person_details.get("profile_path")
    saved_profile_path = None
    if profile_path:
        try:
            saved_profile_path = download_actor_profile(
                person_id=person_details.get("tmdb_person_id"),
                actor_name=person_details.get("name") or name,
                profile_path=profile_path,
            )
        except Exception as exc:
            logger.warning(
                f"⚠️ download_actor_profile فشل: {exc}"
            )

    # ─── الحفظ في DB لكل الصفوف بالاسم ───
    saved = False
    if name:
        try:
            updated = ActorModel.update_details_by_name(
                name,
                tmdb_person_id=person_details.get("tmdb_person_id"),
                biography=person_details.get("biography"),
                birthday=person_details.get("birthday"),
                place_of_birth=person_details.get("place_of_birth"),
                profile_path=saved_profile_path,
            )
            saved = updated > 0
            logger.info(
                f"✅ حفظ سيرة «{name}» (source={source}, rows={updated})"
            )
        except Exception as exc:
            logger.error(f"❌ فشل حفظ السيرة: {exc}")
            return {
                "saved": False,
                "source": source,
                "person": person_details,
                "error": f"فشل الحفظ: {exc}",
            }

    return {
        "saved": saved,
        "source": source,
        "person": person_details,
        "error": None,
    }


# ============================================================
# 📌 Endpoint 1: GET /api/actors/<id>
# ============================================================

@actors_bp.route("/<int:actor_id>", methods=["GET"])
def get_actor(actor_id: int):
    """
    جلب تفاصيل ممثل + أعماله + إحصائياته.

    Response:
        {
            "success": true,
            "data": {
                "actor": {...},          # صف actor نفسه
                "person": {...},         # تفاصيل TMDB (biography, birthday, ...)
                "works": [...],          # كل أعماله في السيرفر
                "stats": {...},          # إحصائيات
                "needs_refresh": bool    # هل يحتاج تحديثاً من TMDB؟
            }
        }
    """
    actor = ActorModel.get_by_id(actor_id)
    if not actor:
        return jsonify({
            "success": False,
            "error": "الممثل غير موجود",
            "code": "not_found",
        }), 404

    name = (actor.get("name") or "").strip()

    # ─── جلب "الصف الموحّد" الذي يحوي biography (إن وُجد) ───
    canonical = (
        ActorModel.get_unique_by_name(name) if name else None
    ) or actor

    # ─── الأعمال والإحصائيات ───
    works = ActorModel.get_works(name) if name else []
    stats = ActorModel.get_stats(name) if name else {
        "total_works": 0, "movies": 0, "series": 0,
        "first_year": None, "last_year": None, "years_active": 0,
    }

    return jsonify({
        "success": True,
        "data": {
            "actor": _serialize_actor(canonical),
            "person": {
                "tmdb_person_id": canonical.get("tmdb_person_id"),
                "name": canonical.get("name"),
                "biography": canonical.get("biography"),
                "birthday": canonical.get("birthday"),
                "place_of_birth": canonical.get("place_of_birth"),
                "profile_path": canonical.get("profile_path"),
            },
            "works": [_serialize_work(w) for w in works],
            "stats": stats,
            "needs_refresh": ActorModel.needs_refresh(canonical),
        },
    })


# ============================================================
# 📌 Endpoint 2: POST /api/actors/<id>/refresh
# ============================================================

@actors_bp.route("/<int:actor_id>/refresh", methods=["POST"])
@login_required
def refresh_actor(actor_id: int):
    """
    تحديث بيانات الممثل (biography/birthday/...) من TMDB.

    يتطلب تسجيل دخول Dashboard (session).

    Response:
        {
            "success": true,
            "data": {
                "actor": {...},          # actor بعد التحديث
                "source": "id" | "name", # من أين جُلبت البيانات
                "person": {...}          # تفاصيل TMDB
            }
        }
    """
    actor = ActorModel.get_by_id(actor_id)
    if not actor:
        return jsonify({
            "success": False,
            "error": "الممثل غير موجود",
            "code": "not_found",
        }), 404

    result = _try_fetch_and_save_biography(actor)

    # إعادة جلب actor من DB بعد الحفظ
    updated_actor = ActorModel.get_by_id(actor_id) or actor

    if not result["saved"]:
        return jsonify({
            "success": False,
            "error": result.get("error") or "فشل التحديث",
            "data": {
                "actor": _serialize_actor(updated_actor),
                "source": result.get("source"),
            },
        }), 200  # 200 لأن الصف موجود، العملية فشلت فقط

    return jsonify({
        "success": True,
        "data": {
            "actor": _serialize_actor(updated_actor),
            "source": result.get("source"),
            "person": result.get("person"),
        },
    })


# ============================================================
# 📌 Endpoint 3: GET /api/actors/<id>/works
# ============================================================

@actors_bp.route("/<int:actor_id>/works", methods=["GET"])
def get_actor_works(actor_id: int):
    """
    جلب أعمال الممثل فقط (بدون biography/stats).

    Response:
        {"success": true, "data": {"works": [...]}}
    """
    actor = ActorModel.get_by_id(actor_id)
    if not actor:
        return jsonify({
            "success": False,
            "error": "الممثل غير موجود",
            "code": "not_found",
        }), 404

    name = (actor.get("name") or "").strip()
    works = ActorModel.get_works(name) if name else []

    return jsonify({
        "success": True,
        "data": {
            "actor_id": actor_id,
            "name": name,
            "works": [_serialize_work(w) for w in works],
        },
    })


# ============================================================
# 📌 Endpoint 4: GET /api/actors/by-name/<name>  (اختياري)
# ============================================================

@actors_bp.route("/by-name/<path:name>", methods=["GET"])
def get_actor_by_name(name: str):
    """
    بحث بالاسم (بدون معرّف actor).

    مفيد عندما يعرف الـ frontend الاسم فقط (من media_detail).

    Response:
        {"success": true, "data": {"name":..., "person": {...}, "works": [...]}}
    """
    if not name or not name.strip():
        return jsonify({
            "success": False,
            "error": "اسم فارغ",
            "code": "bad_request",
        }), 400

    name = name.strip()

    canonical = ActorModel.get_unique_by_name(name)
    if not canonical:
        return jsonify({
            "success": False,
            "error": "الممثل غير موجود",
            "code": "not_found",
        }), 404

    works = ActorModel.get_works(name)
    stats = ActorModel.get_stats(name)

    return jsonify({
        "success": True,
        "data": {
            "name": name,
            "person": {
                "tmdb_person_id": canonical.get("tmdb_person_id"),
                "name": canonical.get("name"),
                "biography": canonical.get("biography"),
                "birthday": canonical.get("birthday"),
                "place_of_birth": canonical.get("place_of_birth"),
                "profile_path": canonical.get("profile_path"),
            },
            "works": [_serialize_work(w) for w in works],
            "stats": stats,
            "needs_refresh": ActorModel.needs_refresh(canonical),
        },
    })


# ============================================================
# 🚨 معالجة الأخطاء داخل الـ Blueprint
# ============================================================

@actors_bp.errorhandler(404)
def _handle_404(error):
    return jsonify({
        "success": False,
        "error": "المسار غير موجود",
        "code": "endpoint_not_found",
    }), 404


@actors_bp.errorhandler(500)
def _handle_500(error):
    logger.exception("❌ خطأ داخلي في actors API")
    return jsonify({
        "success": False,
        "error": "خطأ داخلي في السيرفر",
        "code": "internal_error",
    }), 500