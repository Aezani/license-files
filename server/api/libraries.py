"""
📚 MizPlex — API المكتبات
============================
مسؤول عن:
- CRUD المكتبات
- إدارة المسارات المتعددة
- تشغيل المهام في الخلفية:
  * Quick Scan (سريع، بدون TMDB)
  * Update Metadata (بطيء، مع TMDB)
  * Update Missing Metadata (🆕 الناقص فقط)
  * Prune (تنظيف)
  * Refresh (تحديث شامل)
- GET /api/libraries/recently_updated
- DELETE يحذف media المرتبطة (لمنع المكتبات الفارغة)

✅ الإصدار 2.2:
- 🔄 إزالة استدعاء update_metadata من quick_scan_endpoint
- ✅ التسلسل الآن يتم داخل core/tasks.py → submit_quick_scan
  (يُطلق update_metadata بعد انتهاء المسح الفعلي)
"""

import os
import logging

from flask import Blueprint, request, jsonify

from core.models import (
    LibraryModel,
    LibraryPathModel,
    MediaModel,
)
from core.pruner import prune_library
from core.tasks import (
    get_task_manager,
    submit_quick_scan,
    submit_update_metadata,
    submit_update_single_metadata,
    submit_update_missing_metadata,
    TaskType,
)
from core.database import log_activity
from core.cache_manager import delete_media_images
from api.auth import login_required
from config import Colors

logger = logging.getLogger("mizplex.api.libraries")

libraries_bp = Blueprint("libraries", __name__, url_prefix="/api/libraries")


# ============================================================
# 🧰 أدوات مساعدة
# ============================================================

def _validate_paths(paths: list) -> tuple:
    """التحقق من صلاحية قائمة المسارات."""
    if not paths:
        return [], "قائمة المسارات فارغة"

    valid = []
    for path in paths:
        if not path or not isinstance(path, str):
            continue

        path = path.strip()
        if not path:
            continue

        if not os.path.exists(path):
            return [], f"المسار غير موجود: {path}"

        if not os.path.isdir(path):
            return [], f"المسار ليس مجلداً: {path}"

        if path not in valid:
            valid.append(path)

    if not valid:
        return [], "لا توجد مسارات صالحة"

    return valid, None


# ============================================================
# 🎯 دوال المهام (Background Tasks)
# ============================================================

def _task_prune_library(task, library_id: int, library_name: str):
    """مهمة تنظيف مكتبة."""
    task.update_progress(current_step="فحص المهملات...")
    result = prune_library(library_id, clean_orphan_cache=True)

    total = (result.get('deleted_items', 0) +
             result.get('deleted_media', 0) +
             result.get('deleted_images', 0))

    task.update_progress(
        progress=100,
        current_step=f"اكتمل — حُذف {total} عنصر",
    )
    return result


# ============================================================
# 🆕 GET /api/libraries/recently_updated
# ⚠️ مهم: يجب أن يكون هذا الـ endpoint قبل /<int:library_id>
# ============================================================

@libraries_bp.route("/recently_updated", methods=["GET"])
def get_recently_updated_libraries():
    """
    جلب المكتبات مرتبة حسب آخر إضافة محتوى.

    Query params:
        limit: 10 — عدد الوسائط لكل مكتبة

    Returns:
        200: {'success': True, 'libraries': [...], 'count': int}
    """
    limit = request.args.get("limit", type=int, default=10)
    limit = max(1, min(limit, 50))

    try:
        libraries = LibraryModel.get_recently_updated(limit_per_library=limit)

        logger.info(
            f"{Colors.GREEN}🆕 recently_updated: "
            f"{len(libraries)} مكتبة{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "libraries": libraries,
            "count": len(libraries),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب المكتبات المحدّثة",
            "details": str(exc),
        }), 500


# ============================================================
# 📋 GET /api/libraries — عرض كل المكتبات
# ============================================================

@libraries_bp.route("", methods=["GET"])
def get_all_libraries():
    """عرض جميع المكتبات."""
    try:
        libraries = LibraryModel.get_all()

        for lib in libraries:
            lib["stats"] = LibraryModel.get_stats(lib["id"])

        return jsonify({
            "success": True,
            "libraries": libraries,
            "count": len(libraries),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ خطأ في جلب المكتبات: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب المكتبات",
            "details": str(exc),
        }), 500


# ============================================================
# 🔍 GET /api/libraries/<id> — مكتبة واحدة
# ⚠️ مهم: هذا يجب أن يكون بعد /recently_updated
# ============================================================

@libraries_bp.route("/<int:library_id>", methods=["GET"])
def get_library(library_id: int):
    """عرض تفاصيل مكتبة."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
            "code": "LIBRARY_NOT_FOUND",
        }), 404

    lib["stats"] = LibraryModel.get_stats(library_id)

    return jsonify({
        "success": True,
        "library": lib,
    }), 200


# ============================================================
# ➕ POST /api/libraries — إضافة مكتبة
# ============================================================

@libraries_bp.route("", methods=["POST"])
@login_required
def create_library():
    """إضافة مكتبة جديدة."""
    data = request.get_json(silent=True) or {}

    name = (data.get("name") or "").strip()
    lib_type = (data.get("type") or "").strip().lower()
    language = (data.get("language") or "ar").strip()
    auto_scan = bool(data.get("auto_scan", False))

    paths = data.get("paths")
    if paths is None:
        single_path = data.get("path")
        if single_path:
            paths = [single_path]
        else:
            paths = []

    if not isinstance(paths, list):
        return jsonify({
            "success": False,
            "error": "paths يجب أن يكون مصفوفة",
        }), 400

    if not name:
        return jsonify({
            "success": False,
            "error": "اسم المكتبة مطلوب",
        }), 400

    if lib_type not in ("movie", "series"):
        return jsonify({
            "success": False,
            "error": "نوع المكتبة يجب أن يكون 'movie' أو 'series'",
        }), 400

    valid_paths, error = _validate_paths(paths)
    if error:
        return jsonify({
            "success": False,
            "error": error,
        }), 400

    for path in valid_paths:
        existing = LibraryModel.get_by_path(path)
        if existing:
            return jsonify({
                "success": False,
                "error": f"المسار مسجل مسبقاً في مكتبة «{existing['name']}»: {path}",
            }), 409

    try:
        main_path = valid_paths[0]
        additional = valid_paths[1:]

        library_id = LibraryModel.create(
            name=name,
            path=main_path,
            lib_type=lib_type,
            language=language,
            additional_paths=additional,
        )

        logger.info(
            f"{Colors.GREEN}📚 مكتبة جديدة: {name} (id={library_id}) — "
            f"{len(valid_paths)} مسار{Colors.RESET}"
        )

        task_info = None
        if auto_scan:
            task = submit_quick_scan(library_id, name)
            if task:
                task_info = task.to_dict()
                logger.info(
                    f"{Colors.CYAN}⚡ مهمة Quick Scan: [{task.id}]{Colors.RESET}"
                )

        library = LibraryModel.get_by_id(library_id)
        library["stats"] = LibraryModel.get_stats(library_id)

        return jsonify({
            "success": True,
            "message": "تمت إضافة المكتبة بنجاح",
            "library": library,
            "task": task_info,
        }), 201

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل إنشاء مكتبة: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل إنشاء المكتبة",
            "details": str(exc),
        }), 500


# ============================================================
# ✏️ PUT /api/libraries/<id> — تعديل مكتبة
# ============================================================

@libraries_bp.route("/<int:library_id>", methods=["PUT"])
@login_required
def update_library(library_id: int):
    """تعديل مكتبة."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    data = request.get_json(silent=True) or {}

    name = data.get("name")
    language = data.get("language")
    paths = data.get("paths")

    if name is not None or language is not None:
        LibraryModel.update(
            library_id,
            name=name.strip() if name else None,
            language=language.strip() if language else None,
        )

    if paths is not None:
        if not isinstance(paths, list):
            return jsonify({
                "success": False,
                "error": "paths يجب أن يكون مصفوفة",
            }), 400

        valid_paths, error = _validate_paths(paths)
        if error:
            return jsonify({
                "success": False,
                "error": error,
            }), 400

        for path in valid_paths:
            existing = LibraryModel.get_by_path(path)
            if existing and existing["id"] != library_id:
                return jsonify({
                    "success": False,
                    "error": f"المسار مسجل في مكتبة أخرى: {path}",
                }), 409

        LibraryPathModel.replace_all(library_id, valid_paths)

    library = LibraryModel.get_by_id(library_id)
    library["stats"] = LibraryModel.get_stats(library_id)

    log_activity("library_update", f"id={library_id}")

    return jsonify({
        "success": True,
        "message": "تم تحديث المكتبة",
        "library": library,
    }), 200


# ============================================================
# 🗑️ DELETE /api/libraries/<id>
# ============================================================

@libraries_bp.route("/<int:library_id>", methods=["DELETE"])
@login_required
def delete_library(library_id: int):
    """
    حذف مكتبة + كل محتواها + صور الكاش.
    """
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    delete_cache = request.args.get("delete_cache", "true").lower() == "true"

    try:
        medias = MediaModel.get_all(library_id=library_id)
        total_media = len(medias)

        deleted_cache_files = 0
        deleted_media = 0
        failed_media = 0

        for media in medias:
            media_id = media["id"]

            if delete_cache:
                try:
                    deleted_cache_files += delete_media_images(
                        media.get("cover_image"),
                        media.get("backdrop_image"),
                        media.get("logo_image"),
                    )
                except Exception as exc:
                    logger.warning(f"⚠️ فشل حذف صور media {media_id}: {exc}")

            try:
                MediaModel.delete(media_id)
                deleted_media += 1
            except Exception as exc:
                failed_media += 1
                logger.error(f"❌ فشل حذف media {media_id}: {exc}")

        LibraryModel.delete(library_id)

        log_activity(
            "library_delete_full",
            f"مكتبة: {lib['name']}, "
            f"media: {deleted_media}/{total_media}, "
            f"صور: {deleted_cache_files}"
        )

        logger.info(
            f"{Colors.YELLOW}🗑️ حذف مكتبة «{lib['name']}» — "
            f"media: {deleted_media}/{total_media}, "
            f"صور: {deleted_cache_files}{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": "تم حذف المكتبة",
            "deleted_media": deleted_media,
            "failed_media": failed_media,
            "deleted_cache_images": deleted_cache_files,
            "total_media": total_media,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل حذف مكتبة: {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل حذف المكتبة",
            "details": str(exc),
        }), 500


# ============================================================
# 📁 مسارات المكتبة
# ============================================================

@libraries_bp.route("/<int:library_id>/paths", methods=["GET"])
def get_library_paths(library_id: int):
    """جلب كل مسارات مكتبة."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    paths = LibraryPathModel.get_paths(library_id)

    return jsonify({
        "success": True,
        "paths": paths,
        "count": len(paths),
    }), 200


@libraries_bp.route("/<int:library_id>/paths", methods=["POST"])
@login_required
def add_library_path(library_id: int):
    """إضافة مسار جديد."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    data = request.get_json(silent=True) or {}
    path = (data.get("path") or "").strip()

    if not path:
        return jsonify({"success": False, "error": "المسار مطلوب"}), 400

    if not os.path.exists(path):
        return jsonify({
            "success": False,
            "error": f"المسار غير موجود: {path}",
        }), 400

    if not os.path.isdir(path):
        return jsonify({
            "success": False,
            "error": f"المسار ليس مجلداً: {path}",
        }), 400

    existing = LibraryModel.get_by_path(path)
    if existing:
        return jsonify({
            "success": False,
            "error": f"المسار مسجل مسبقاً في مكتبة «{existing['name']}»",
        }), 409

    path_id = LibraryPathModel.add(library_id, path)
    if path_id is None:
        return jsonify({
            "success": False,
            "error": "المسار موجود بالفعل في هذه المكتبة",
        }), 409

    return jsonify({
        "success": True,
        "message": "تمت إضافة المسار",
        "path_id": path_id,
        "paths": LibraryPathModel.get_paths(library_id),
    }), 201


@libraries_bp.route("/<int:library_id>/paths/<int:path_id>", methods=["DELETE"])
@login_required
def remove_library_path(library_id: int, path_id: int):
    """حذف مسار."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    paths = LibraryPathModel.get_paths(library_id)
    if len(paths) <= 1:
        return jsonify({
            "success": False,
            "error": "لا يمكن حذف آخر مسار",
        }), 400

    LibraryPathModel.remove(path_id)

    return jsonify({
        "success": True,
        "message": "تم حذف المسار",
        "paths": LibraryPathModel.get_paths(library_id),
    }), 200


# ============================================================
# ⚡ POST /api/libraries/<id>/scan — Quick Scan
# ============================================================

@libraries_bp.route("/<int:library_id>/scan", methods=["POST"])
@login_required
def quick_scan_endpoint(library_id: int):
    """⚡ Quick Scan — مسح سريع بدون TMDB."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    task = submit_quick_scan(library_id, lib["name"])

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    return jsonify({
        "success": True,
        "message": "بدأ Quick Scan في الخلفية",
        "task": task.to_dict(),
    }), 202

# ============================================================
# 🔄 POST /api/libraries/<id>/update_metadata
# ============================================================

@libraries_bp.route("/<int:library_id>/update_metadata", methods=["POST"])
@login_required
def update_metadata_endpoint(library_id: int):
    """🔄 تحديث الميتا في الخلفية.

    Body (اختياري):
        {
            "force": true,
            "statuses": ["pending"]
        }
    """
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    data = request.get_json(silent=True) or {}
    force = bool(data.get("force", False))
    statuses = data.get("statuses")

    if statuses is not None and not isinstance(statuses, list):
        return jsonify({
            "success": False,
            "error": "statuses يجب أن يكون مصفوفة",
        }), 400

    task = submit_update_metadata(
        library_id, lib["name"],
        force=force, statuses=statuses,
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    mode = "force" if force else ("statuses" if statuses else "pending")
    return jsonify({
        "success": True,
        "message": f"بدأ تحديث الميتا (mode={mode})",
        "mode": mode,
        "task": task.to_dict(),
    }), 202


# ============================================================
# 🆕 POST /api/libraries/<id>/update_missing_metadata
# ============================================================

@libraries_bp.route("/<int:library_id>/update_missing_metadata", methods=["POST"])
@login_required
def update_missing_metadata_endpoint(library_id: int):
    """
    🆕 v2.0: تحديث الميتا الناقصة فقط.

    يجلب فقط الوسائط التي:
    - عندها tmdb_id
    - لكن tagline/runtime/genres ناقص

    لا يُعيد جلب الوسائط الكاملة.

    Returns:
        202: بدأ التنفيذ
        404: مكتبة غير موجودة
        503: الطابور ممتلئ
    """
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
            "code": "LIBRARY_NOT_FOUND",
        }), 404

    task = submit_update_missing_metadata(library_id, lib["name"])

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
            "code": "QUEUE_FULL",
        }), 503

    logger.info(
        f"{Colors.GREEN}🎯 بدء تحديث الناقص «{lib['name']}» "
        f"[{task.id}]{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": "بدأ تحديث الناقص في الخلفية",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 🧹 POST /api/libraries/<id>/prune
# ============================================================

@libraries_bp.route("/<int:library_id>/prune", methods=["POST"])
@login_required
def prune_library_endpoint(library_id: int):
    """تنظيف المهملات لمكتبة."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    manager = get_task_manager()
    task = manager.submit(
        task_type=TaskType.PRUNE_LIBRARY.value,
        title=f"تنظيف «{lib['name']}»",
        description="حذف السجلات المفقودة",
        func=_task_prune_library,
        args=(library_id, lib["name"]),
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    return jsonify({
        "success": True,
        "message": "بدأ التنظيف",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 🔄 POST /api/libraries/<id>/refresh
# ============================================================

@libraries_bp.route("/<int:library_id>/refresh", methods=["POST"])
@login_required
def refresh_library_metadata(library_id: int):
    """تحديث شامل."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    from core.scanner import refresh_metadata_for_library

    def _task(task_obj):
        task_obj.update_progress(total_steps=100, current_step="بدء التحديث...")
        result = refresh_metadata_for_library(library_id)
        task_obj.update_progress(
            progress=100,
            current_step=f"اكتمل — {result.get('updated', 0)} وسائط",
        )
        return result

    manager = get_task_manager()
    task = manager.submit(
        task_type=TaskType.REFRESH_METADATA.value,
        title=f"تحديث شامل «{lib['name']}»",
        description="إعادة جلب كل البيانات",
        func=_task,
    )

    if not task:
        return jsonify({
            "success": False,
            "error": "الطابور ممتلئ",
        }), 503

    return jsonify({
        "success": True,
        "message": "بدأ التحديث الشامل",
        "task": task.to_dict(),
    }), 202


# ============================================================
# 📊 GET /api/libraries/<id>/stats
# ============================================================

@libraries_bp.route("/<int:library_id>/stats", methods=["GET"])
def get_library_stats(library_id: int):
    """إحصائيات مفصلة."""
    lib = LibraryModel.get_by_id(library_id)
    if not lib:
        return jsonify({
            "success": False,
            "error": "المكتبة غير موجودة",
        }), 404

    stats = LibraryModel.get_stats(library_id)

    return jsonify({
        "success": True,
        "stats": stats,
    }), 200