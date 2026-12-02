"""
📂 MizPlex — API تصفح السيرفر
================================
مسؤول عن:
- عرض محتوى مجلد على السيرفر (مجلدات فقط)
- عرض الجذور المسموحة (ALLOWED_ROOTS)
- التحقق الأمني من المسار (منع Path Traversal)
- عرض معلومات إضافية: عدد الملفات، الحجم، الصلاحيات
"""

import os
import logging
from pathlib import Path

from flask import Blueprint, request, jsonify

from api.auth import login_required
from config import (
    ALLOWED_ROOTS,
    VIDEO_EXTENSIONS,
    Colors,
)

logger = logging.getLogger("mizplex.api.browse")

browse_bp = Blueprint("browse", __name__, url_prefix="/api")


# ============================================================
# 🔐 التحقق الأمني من المسار
# ============================================================

def _is_safe_path(requested_path: str) -> tuple:
    """
    التحقق من أن المسار آمن للتصفح.

    Returns:
        (is_safe: bool, error_message: str | None, real_path: str | None)
    """
    if not requested_path:
        return False, "المسار مطلوب", None

    # منع Path Traversal
    if ".." in requested_path:
        return False, "المسار يحتوي على رموز غير آمنة", None

    try:
        real_path = os.path.realpath(requested_path)
    except (OSError, ValueError) as exc:
        return False, f"مسار غير صالح: {exc}", None

    # التحقق من أنه داخل أحد الجذور المسموحة
    is_allowed = False
    for root in ALLOWED_ROOTS:
        # نحذف الشرطة الأخيرة للمقارنة المرنة
        root_clean = root.rstrip("/")

        # مطابقة تامة أو بداية بـ root/
        if real_path == root_clean or real_path.startswith(root_clean + "/"):
            is_allowed = True
            break

        # حالة خاصة: real_path = "/z" والـ root = "/z/"
        if real_path == root_clean:
            is_allowed = True
            break

    if not is_allowed:
        return False, (
            f"المسار خارج الجذور المسموحة. "
            f"الجذور المتاحة: {', '.join(ALLOWED_ROOTS)}"
        ), None

    if not os.path.exists(real_path):
        return False, "المسار غير موجود", None

    if not os.path.isdir(real_path):
        return False, "المسار ليس مجلداً", None

    return True, None, real_path


def _get_folder_info(folder_path: str) -> dict:
    """
    معلومات سريعة عن مجلد: عدد العناصر، عدد ملفات الفيديو، إلخ.
    """
    info = {
        "subfolders": 0,
        "video_files": 0,
        "other_files": 0,
    }

    try:
        for entry in os.scandir(folder_path):
            try:
                if entry.is_dir(follow_symlinks=False):
                    info["subfolders"] += 1
                elif entry.is_file(follow_symlinks=False):
                    if entry.name.lower().endswith(VIDEO_EXTENSIONS):
                        info["video_files"] += 1
                    else:
                        info["other_files"] += 1
            except OSError:
                continue
    except OSError:
        pass

    return info


# ============================================================
# 🌳 GET /api/browse_server — تصفح مجلد
# ============================================================

@browse_bp.route("/browse_server", methods=["GET"])
@login_required
def browse_server():
    """
    تصفح محتوى مجلد على السيرفر.

    Query params:
        path: مسار المجلد (افتراضي: أول جذر مسموح)
        show_files: هل نُظهر الملفات (افتراضي: false)

    Returns:
        200: {
            'success', 'current_path', 'parent_path',
            'folders', 'files', 'folder_info', 'allowed_roots'
        }
    """
    requested = request.args.get("path", "").strip()
    show_files = request.args.get("show_files", "false").lower() == "true"

    # إذا لم يُحدد مسار، ابدأ من أول جذر مسموح موجود
    if not requested:
        for root in ALLOWED_ROOTS:
            root_clean = root.rstrip("/")
            if os.path.isdir(root_clean):
                requested = root_clean
                break

        if not requested:
            return jsonify({
                "success": False,
                "error": "لا توجد جذور مسموحة موجودة على السيرفر",
                "allowed_roots": ALLOWED_ROOTS,
            }), 404

    is_safe, error, real_path = _is_safe_path(requested)

    if not is_safe:
        logger.warning(f"{Colors.YELLOW}⚠️ تصفح مرفوض: {requested} — {error}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": error,
            "code": "UNSAFE_PATH",
            "allowed_roots": ALLOWED_ROOTS,
        }), 400

    # جلب المحتوى
    try:
        folders = []
        files = []

        with os.scandir(real_path) as entries:
            for entry in entries:
                try:
                    # تجاهل الملفات المخفية
                    if entry.name.startswith("."):
                        continue

                    if entry.is_dir(follow_symlinks=False):
                        try:
                            stat = entry.stat()
                            folders.append({
                                "name": entry.name,
                                "path": entry.path.replace("\\", "/"),
                                "modified": stat.st_mtime,
                            })
                        except OSError:
                            continue

                    elif show_files and entry.is_file(follow_symlinks=False):
                        if entry.name.lower().endswith(VIDEO_EXTENSIONS):
                            try:
                                stat = entry.stat()
                                files.append({
                                    "name": entry.name,
                                    "path": entry.path.replace("\\", "/"),
                                    "size": stat.st_size,
                                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                                    "modified": stat.st_mtime,
                                })
                            except OSError:
                                continue

                except OSError:
                    continue

        folders.sort(key=lambda x: x["name"].lower())
        files.sort(key=lambda x: x["name"].lower())

    except PermissionError:
        return jsonify({
            "success": False,
            "error": "لا توجد صلاحيات لقراءة هذا المجلد",
            "code": "PERMISSION_DENIED",
        }), 403
    except OSError as exc:
        return jsonify({
            "success": False,
            "error": f"فشل قراءة المجلد: {exc}",
            "code": "READ_ERROR",
        }), 500

    # المسار الأب
    parent_path = None
    real_parent = os.path.dirname(real_path)
    if real_parent and real_parent != real_path:
        is_parent_safe, _, safe_parent = _is_safe_path(real_parent)
        if is_parent_safe:
            parent_path = safe_parent.replace("\\", "/")

    folder_info = _get_folder_info(real_path)

    logger.debug(f"{Colors.CYAN}📂 تصفح: {real_path} ({len(folders)} مجلد){Colors.RESET}")

    return jsonify({
        "success": True,
        "current_path": real_path.replace("\\", "/"),
        "parent_path": parent_path,
        "folders": folders,
        "files": files,
        "folder_info": folder_info,
        "allowed_roots": ALLOWED_ROOTS,
    }), 200


# ============================================================
# 🌳 GET /api/allowed_roots — الجذور المسموحة
# ============================================================

@browse_bp.route("/allowed_roots", methods=["GET"])
@login_required
def get_allowed_roots():
    """
    عرض الجذور المسموحة الموجودة فعلياً على السيرفر.

    Returns:
        200: {'success', 'roots': [...], 'all_roots': [...]}
    """
    existing = []
    for root in ALLOWED_ROOTS:
        root_clean = root.rstrip("/")
        if os.path.isdir(root_clean):
            # محاولة حساب المساحة
            try:
                stat = os.statvfs(root_clean)
                total_gb = round(stat.f_frsize * stat.f_blocks / (1024 ** 3), 1)
                free_gb = round(stat.f_frsize * stat.f_bavail / (1024 ** 3), 1)
                used_percent = round(
                    ((stat.f_blocks - stat.f_bavail) / stat.f_blocks) * 100, 1
                ) if stat.f_blocks > 0 else 0
            except OSError:
                total_gb = free_gb = 0
                used_percent = 0

            existing.append({
                "path": root_clean,
                "exists": True,
                "total_gb": total_gb,
                "free_gb": free_gb,
                "used_percent": used_percent,
            })

    return jsonify({
        "success": True,
        "roots": existing,
        "all_roots": ALLOWED_ROOTS,
        "count": len(existing),
    }), 200


# ============================================================
# 🔍 POST /api/validate_path — التحقق من مسار
# ============================================================

@browse_bp.route("/validate_path", methods=["POST"])
@login_required
def validate_path():
    """
    التحقق من صلاحية مسار قبل إضافته كمكتبة.

    Body (JSON):
        {"path": "/home/user/Movies"}  أو  {"location": "..."}

    Returns:
        200: {'valid': bool, 'info': {...}}
    """
    data = request.get_json(silent=True) or {}

    # دعم عدة أسماء للحقل
    path = (
        data.get("path")
        or data.get("location")
        or data.get("folder")
        or ""
    ).strip()

    if not path:
        return jsonify({
            "success": False,
            "valid": False,
            "error": "المسار مطلوب",
            "code": "MISSING_PATH",
        }), 400

    is_safe, error, real_path = _is_safe_path(path)

    if not is_safe:
        return jsonify({
            "success": True,
            "valid": False,
            "error": error,
            "code": "UNSAFE_PATH",
        }), 200

    # معلومات المجلد
    info = _get_folder_info(real_path)

    # محاولة اكتشاف النوع تلقائياً
    detected_type = None
    if info["subfolders"] > 0:
        try:
            with os.scandir(real_path) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        name_lower = entry.name.lower()
                        if (
                            name_lower.startswith(("s", "season", "موسم"))
                            or name_lower.isdigit()
                        ):
                            detected_type = "series"
                            break
        except OSError:
            pass

        if detected_type is None and info["video_files"] == 0:
            detected_type = "movie"

    return jsonify({
        "success": True,
        "valid": True,
        "info": {
            "path": real_path.replace("\\", "/"),
            "subfolders": info["subfolders"],
            "video_files": info["video_files"],
            "other_files": info["other_files"],
            "detected_type": detected_type,
        },
    }), 200


# ============================================================
# 💾 GET /api/disk_usage — مساحة القرص
# ============================================================

@browse_bp.route("/disk_usage", methods=["GET"])
@login_required
def disk_usage():
    """
    عرض مساحة القرص لمسار معيّن.

    Query params:
        path: المسار

    Returns:
        200: {'total_gb', 'used_gb', 'free_gb', 'percent_used'}
    """
    path = request.args.get("path", "").strip()

    if not path:
        for root in ALLOWED_ROOTS:
            root_clean = root.rstrip("/")
            if os.path.isdir(root_clean):
                path = root_clean
                break

    if not path or not os.path.exists(path):
        return jsonify({
            "success": False,
            "error": "المسار غير موجود",
        }), 404

    try:
        stat = os.statvfs(path)
        total = stat.f_frsize * stat.f_blocks
        free = stat.f_frsize * stat.f_bavail
        used = total - free

        total_gb = round(total / (1024 ** 3), 2)
        used_gb = round(used / (1024 ** 3), 2)
        free_gb = round(free / (1024 ** 3), 2)
        percent = round((used / total) * 100, 1) if total > 0 else 0

        return jsonify({
            "success": True,
            "path": path,
            "total_gb": total_gb,
            "used_gb": used_gb,
            "free_gb": free_gb,
            "percent_used": percent,
        }), 200

    except OSError as exc:
        return jsonify({
            "success": False,
            "error": f"فشل قراءة مساحة القرص: {exc}",
        }), 500
