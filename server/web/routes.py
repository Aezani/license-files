"""
🛣️ MizPlex — مسارات الواجهة
==============================
- Dashboard, Library, Media, Settings
- Devices (الأجهزة والنشاط)
- Feedback (صندوق البريد)
- 🆕 Reports (البلاغات)
"""

import os
import logging
from functools import wraps
from urllib.parse import quote

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    session,
    request,
    abort,
    jsonify,
)

from core.models import (
    LibraryModel,
    MediaModel,
    ActorModel,
    ItemModel,
)
from config import Colors

logger = logging.getLogger("mizplex.web.routes")

web_bp = Blueprint(
    "web",
    __name__,
    template_folder="templates",
)


# ============================================================
# 🛡️ Decorators
# ============================================================

def page_login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("authenticated"):
            return redirect(url_for("web.login_page", next=request.path))
        return f(*args, **kwargs)
    return decorated


# ============================================================
# 🧰 دوال مساعدة
# ============================================================

def _prepare_libraries() -> list:
    libraries = LibraryModel.get_all()
    for lib in libraries:
        lib["stats"] = LibraryModel.get_stats(lib["id"])
    return libraries


def _enrich_media_for_view(media: dict) -> dict:
    """تجهيز media للعرض (URL encoding)"""
    if not media:
        return media

    result = dict(media)
    
    # ✅ display_title: user_title → title → original_title
    result["display_title"] = (
        media.get("user_title")
        or media.get("title")
        or media.get("original_title")
        or ""
    )
    source = media.get("poster_source") or "tmdb"

    effective = None
    if source == "local" and media.get("local_poster_path"):
        effective = f"/api/media/local_image?path={quote(media['local_poster_path'])}"
    elif source == "custom" and media.get("custom_poster_path"):
        effective = f"/cache/{quote(media['custom_poster_path'])}"
    else:
        if media.get("cover_image"):
            effective = f"/cache/{quote(media['cover_image'])}"

    result["effective_poster"] = effective

    if media.get("backdrop_image"):
        result["effective_backdrop"] = f"/cache/{quote(media['backdrop_image'])}"
    elif effective:
        result["effective_backdrop"] = effective
    else:
        result["effective_backdrop"] = None

    # 🆕 إصلاح عرض المسار للأفلام المباشرة (Loose Files)
    # إذا كان المسار ينتهي بامتداد فيديو، نعرض المجلد الأب فقط
    folder_path = result.get("folder_path", "")
    video_exts = ('.mp4', '.mkv', '.avi', '.mov', '.webm', '.flv', '.ts')
    if folder_path and str(folder_path).lower().endswith(video_exts):
        result["folder_path"] = os.path.dirname(folder_path)

    return result


def _enrich_actor(actor: dict) -> dict:
    """تجهيز actor مع URL encoding"""
    if not actor:
        return actor

    result = dict(actor)
    if result.get("image_path"):
        result["image_url"] = f"/cache/{quote(result['image_path'])}"
    else:
        result["image_url"] = None
    return result


def _enrich_similar_media(media: dict) -> dict:
    """تجهيز المشابهات مع URL encoding"""
    if not media:
        return media

    result = dict(media)
    source = media.get("poster_source") or "tmdb"
    effective = None

    if source == "local" and media.get("local_poster_path"):
        effective = f"/api/media/local_image?path={quote(media['local_poster_path'])}"
    elif source == "custom" and media.get("custom_poster_path"):
        effective = f"/cache/{quote(media['custom_poster_path'])}"
    else:
        if media.get("cover_image"):
            effective = f"/cache/{quote(media['cover_image'])}"

    result["effective_poster"] = effective
    return result

def _enrich_actor_work(work: dict) -> dict:
    """
    🆕 تجهيز "عمل" واحد من أعمال الممثل للعرض في actor_detail.html.

    - display_title: user_title → title → original_title
    - effective_poster: نفس منطق _enrich_media_for_view
    - type_label: "فيلم" أو "مسلسل"
    """
    if not work:
        return work

    result = dict(work)

    result["display_title"] = (
        work.get("user_title")
        or work.get("title")
        or work.get("original_title")
        or ""
    )

    source = work.get("poster_source") or "tmdb"
    effective = None
    if source == "local" and work.get("local_poster_path"):
        effective = f"/api/media/local_image?path={quote(work['local_poster_path'])}"
    elif source == "custom" and work.get("custom_poster_path"):
        effective = f"/cache/{quote(work['custom_poster_path'])}"
    else:
        if work.get("cover_image"):
            effective = f"/cache/{quote(work['cover_image'])}"

    result["effective_poster"] = effective

    if work.get("backdrop_image"):
        result["effective_backdrop"] = f"/cache/{quote(work['backdrop_image'])}"
    else:
        result["effective_backdrop"] = effective

    result["type_label"] = (
        "مسلسل" if work.get("type") == "series" else "فيلم"
    )

    return result

# ============================================================
# 🏠 GET /
# ============================================================

@web_bp.route("/", methods=["GET"])
def index():
    if session.get("authenticated"):
        return redirect(url_for("web.dashboard_page"))
    return redirect(url_for("web.login_page"))


# ============================================================
# 🔐 GET /login
# ============================================================

@web_bp.route("/login", methods=["GET"])
def login_page():
    if session.get("authenticated"):
        return redirect(url_for("web.dashboard_page"))

    next_url = request.args.get("next", "/dashboard")
    return render_template("login.html", next_url=next_url)


# ============================================================
# 🚪 GET /logout
# ============================================================

@web_bp.route("/logout", methods=["GET"])
def logout_page():
    session.clear()
    return redirect(url_for("web.login_page"))


# ============================================================
# 📊 GET /dashboard
# ============================================================

@web_bp.route("/dashboard", methods=["GET"])
@page_login_required
def dashboard_page():
    libraries = _prepare_libraries()

    return render_template(
        "dashboard.html",
        libraries=libraries,
        active_page="dashboard",
    )


# ============================================================
# ➕ GET /library/add
# ============================================================

@web_bp.route("/library/add", methods=["GET"])
@page_login_required
def library_add_page():
    libraries = _prepare_libraries()

    return render_template(
        "library_add.html",
        libraries=libraries,
        active_page="library_add",
    )


# ============================================================
# 📚 GET /library/<id>
# ============================================================

@web_bp.route("/library/<int:library_id>", methods=["GET"])
@page_login_required
def library_page(library_id: int):
    library = LibraryModel.get_by_id(library_id)
    if not library:
        abort(404)

    library["stats"] = LibraryModel.get_stats(library_id)
    libraries = _prepare_libraries()

    return render_template(
        "library.html",
        library=library,
        libraries=libraries,
        active_page="library",
        active_library_id=library_id,
    )


# ============================================================
# ✏️ GET /library/<id>/edit
# ============================================================

@web_bp.route("/library/<int:library_id>/edit", methods=["GET"])
@page_login_required
def library_edit_page(library_id: int):
    library = LibraryModel.get_by_id(library_id)
    if not library:
        abort(404)

    library["stats"] = LibraryModel.get_stats(library_id)
    libraries = _prepare_libraries()

    return render_template(
        "library_edit.html",
        library=library,
        libraries=libraries,
        active_page="library",
        active_library_id=library_id,
    )


# ============================================================
# 🎬 GET /media/<id>
# ============================================================

@web_bp.route("/media/<int:media_id>", methods=["GET"])
@page_login_required
def media_detail_page(media_id: int):
    media = MediaModel.get_by_id(media_id)
    if not media:
        abort(404)

    media = _enrich_media_for_view(media)

    actors_raw = ActorModel.get_by_media(media_id)
    media["actors"] = [_enrich_actor(a) for a in actors_raw]

    try:
        from core.similarity import get_similar_local_media
        similar_raw = get_similar_local_media(media_id, limit=12)
        media["similar"] = [_enrich_similar_media(m) for m in similar_raw]
    except Exception as exc:
        logger.warning(f"فشل جلب المشابهات: {exc}")
        media["similar"] = []

    if media.get("type") == "series":
        try:
            from core.models import ItemModel
            seasons = []
            season_numbers = ItemModel.get_seasons(media_id)
            for season_num in season_numbers:
                episodes = ItemModel.get_by_media(media_id, season=season_num)
                seasons.append({
                    "season_number": season_num,
                    "episodes_count": len(episodes),
                    "episodes": [dict(ep) for ep in episodes],
                })
            media["seasons"] = seasons
            media["seasons_count"] = len(seasons)
            media["episodes_count"] = sum(s["episodes_count"] for s in seasons)
        except Exception as exc:
            logger.warning(f"فشل جلب المواسم: {exc}")
            media["seasons"] = []
    else:
        media["seasons"] = []
        media["seasons_count"] = 0
        media["episodes_count"] = 1

    libraries = _prepare_libraries()

    logger.info(
        f"{Colors.CYAN}🎬 /media/{media_id}: "
        f"{len(media['actors'])} ممثلين، "
        f"{len(media['similar'])} مشابه{Colors.RESET}"
    )

    return render_template(
        "media_detail.html",
        media=media,
        libraries=libraries,
        active_page="media",
        active_library_id=media.get("library_id"),
    )


# ============================================================
# ▶️ GET /player/<item_id> — مشغّل الويب للحلقات والأفلام
# ============================================================

@web_bp.route("/player/<int:item_id>", methods=["GET"])
@page_login_required
def video_player_page(item_id: int):
    item = ItemModel.get_by_id(item_id)
    if not item:
        abort(404)

    media = MediaModel.get_by_id(item.get("media_id"))
    if not os.path.isfile(item.get("file_path") or ""):
        abort(404)

    return render_template(
        "video_player.html",
        item=item,
        media=media or {},
        title=(media or {}).get("user_title") or (media or {}).get("title") or item.get("file_name") or "تشغيل الفيديو",
    )

# ============================================================
# 🎭 GET /actor/<id>  — صفحة تفاصيل الممثل
# ============================================================

@web_bp.route("/actor/<int:actor_id>", methods=["GET"])
@page_login_required
def actor_detail_page(actor_id: int):
    """
    🆕 صفحة تفاصيل الممثل:
    - صورة كبيرة + نبذة (biography)
    - تاريخ الميلاد + مكان الميلاد
    - إحصائيات (أفلام / مسلسلات / سنوات النشاط)
    - شبكة بكل أعماله في السيرفر
    - زر "تحديث النبذة من TMDB" (POST إلى /api/actors/<id>/refresh)

    المنطق:
        1. اجلب صف actor بمعرّفه.
        2. اجلب "الصف الموحّد" بالاسم (يحمل biography/birthday/...).
        3. إذا needs_refresh → جرّب جلب تلقائي من TMDB (صامت).
        4. اجلب أعماله + إحصائياته.
        5. جهّز كل شيء للعرض في actor_detail.html.
    """
    actor = ActorModel.get_by_id(actor_id)
    if not actor:
        abort(404)

    name = (actor.get("name") or "").strip()

    # ─── "الصف الموحّد" — يحمل بيانات الشخص (biography/...)
    canonical = (
        ActorModel.get_unique_by_name(name) if name else None
    ) or actor

    # ─── محاولة جلب تلقائي إن كانت البيانات ناقصة ───
    auto_refresh_attempted = False
    auto_refresh_ok = False
    if ActorModel.needs_refresh(canonical):
        auto_refresh_attempted = True
        try:
            from api.actors import _try_fetch_and_save_biography
            result = _try_fetch_and_save_biography(canonical)
            auto_refresh_ok = bool(result.get("saved"))
            if auto_refresh_ok:
                # أعد جلب البيانات بعد الحفظ
                refreshed = ActorModel.get_unique_by_name(name)
                if refreshed:
                    canonical = refreshed
        except Exception as exc:
            logger.warning(
                f"⚠️ فشل جلب سيرة «{name}» تلقائياً: {exc}"
            )

    # ─── الأعمال + الإحصائيات ───
    works_raw = ActorModel.get_works(name) if name else []
    works = [_enrich_actor_work(w) for w in works_raw]

    stats = ActorModel.get_stats(name) if name else {
        "total_works": 0,
        "movies": 0,
        "series": 0,
        "first_year": None,
        "last_year": None,
        "years_active": 0,
    }

    # ─── صورة الملف الشخصي (للعرض الكبير) ───
    actor_view = _enrich_actor(canonical)

    # profile_path يُخزَّن كمسار في cache/actors/ — نبني له URL
    profile_url = None
    if canonical.get("profile_path"):
        profile_url = f"/cache/{quote(canonical['profile_path'])}"
    elif actor_view.get("image_url"):
        # fallback: صورة actor من media metadata
        profile_url = actor_view["image_url"]

    actor_view["profile_url"] = profile_url

    libraries = _prepare_libraries()

    logger.info(
        f"{Colors.CYAN}🎭 /actor/{actor_id}: «{name}» — "
        f"{stats['total_works']} عمل، "
        f"needs_refresh={not auto_refresh_ok and auto_refresh_attempted}"
        f"{Colors.RESET}"
    )

    return render_template(
        "actor_detail.html",
        actor=actor_view,
        works=works,
        stats=stats,
        libraries=libraries,
        active_page="actor",
        active_library_id=None,
        auto_refresh_attempted=auto_refresh_attempted,
        auto_refresh_ok=auto_refresh_ok,
    )

# ============================================================
# ⚙️ GET /settings
# ============================================================

@web_bp.route("/settings", methods=["GET"])
@page_login_required
def settings_page():
    libraries = _prepare_libraries()

    return render_template(
        "settings.html",
        libraries=libraries,
        active_page="settings",
    )


# ============================================================
# 📱 GET /devices
# ============================================================

@web_bp.route("/devices", methods=["GET"])
@page_login_required
def devices_page():
    libraries = _prepare_libraries()

    return render_template(
        "devices.html",
        libraries=libraries,
        active_page="devices",
    )


# ============================================================
# 📬 GET /feedback
# ============================================================

@web_bp.route("/feedback", methods=["GET"])
@page_login_required
def feedback_page():
    """صفحة صندوق البريد."""
    libraries = _prepare_libraries()

    return render_template(
        "feedback.html",
        libraries=libraries,
        active_page="feedback",
    )


# ============================================================
# 🆕 🚩 GET /reports
# ============================================================

@web_bp.route("/reports", methods=["GET"])
@page_login_required
def reports_page():
    """صفحة البلاغات."""
    libraries = _prepare_libraries()

    return render_template(
        "reports.html",
        libraries=libraries,
        active_page="reports",
    )

@web_bp.route('/registered-devices')
@page_login_required
def registered_devices_page():
    """صفحة الأجهزة المسجلة."""
    libraries = _prepare_libraries()
    
    return render_template(
        'registered_devices.html',
        libraries=libraries,
        active_page='registered_devices',
    )

# ============================================================
# ❤️ GET /health
# ============================================================

@web_bp.route("/health", methods=["GET"])
def web_health():
    return jsonify({
        "success": True,
        "service": "MizPlex Web",
        "status": "healthy",
    }), 200
