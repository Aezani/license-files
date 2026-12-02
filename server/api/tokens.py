"""
🔑 MizPlex — API Tokens
=========================
- إدارة API Tokens (CRUD)
- تفعيل/تعطيل
- إلغاء الكل
- Token الحالي (للـ setup.json)
"""

import logging

from flask import Blueprint, request, jsonify

from core.models import ApiTokenModel, DeviceModel
from core.database import log_activity
from api.auth import login_required
from config import Colors

logger = logging.getLogger("mizplex.api.tokens")

tokens_bp = Blueprint("tokens", __name__, url_prefix="/api/tokens")


# ============================================================
# 📋 GET /api/tokens — قائمة Tokens
# ============================================================

@tokens_bp.route("", methods=["GET"])
@login_required
def get_all_tokens():
    """
    عرض جميع API Tokens.
    
    Returns:
        200: {
            'success': True,
            'tokens': [...],
            'count': int,
            'active_token': {...}  # Token النشط الحالي
        }
    """
    try:
        tokens = ApiTokenModel.get_all()
        active = ApiTokenModel.get_active()

        return jsonify({
            "success": True,
            "tokens": tokens,
            "count": len(tokens),
            "active_token": active,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل جلب Tokens",
            "details": str(exc),
        }), 500


# ============================================================
# 🔍 GET /api/tokens/<id> — Token واحد
# ============================================================

@tokens_bp.route("/<int:token_id>", methods=["GET"])
@login_required
def get_token(token_id: int):
    """تفاصيل Token"""
    token = ApiTokenModel.get_by_id(token_id)

    if not token:
        return jsonify({
            "success": False,
            "error": "Token غير موجود",
        }), 404

    return jsonify({
        "success": True,
        "token": token,
    }), 200


# ============================================================
# 🆕 GET /api/tokens/current — Token النشط
# ============================================================

@tokens_bp.route("/current", methods=["GET"])
@login_required
def get_current_token():
    """
    جلب Token النشط الحالي.
    يُستخدم من التطبيقات عبر /setup.json.
    """
    token = ApiTokenModel.get_active()

    if not token:
        return jsonify({
            "success": False,
            "error": "لا يوجد Token نشط",
        }), 404

    return jsonify({
        "success": True,
        "token": token,
    }), 200


# ============================================================
# ➕ POST /api/tokens — إنشاء Token
# ============================================================

@tokens_bp.route("", methods=["POST"])
@login_required
def create_token():
    """
    إنشاء API Token جديد.

    Body (JSON):
        {
            "name": "MizPlex Android",
            "description": "..."  # اختياري
        }

    Returns:
        201: نجاح
        400: بيانات ناقصة
        409: اسم مكرر
    """
    data = request.get_json(silent=True) or {}

    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip() or None

    if not name:
        return jsonify({
            "success": False,
            "error": "اسم Token مطلوب",
            "code": "MISSING_NAME",
        }), 400

    # فحص التكرار
    existing = ApiTokenModel.get_all()
    if any(t["name"] == name for t in existing):
        return jsonify({
            "success": False,
            "error": f"يوجد Token باسم «{name}» مسبقاً",
            "code": "DUPLICATE_NAME",
        }), 409

    try:
        token = ApiTokenModel.create(name, description)

        log_activity("api_token_create", f"name={name}")

        logger.info(
            f"{Colors.GREEN}🔑 Token جديد: {name} "
            f"({token['token'][:20]}...){Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": "تم إنشاء Token",
            "token": token,
        }), 201

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل إنشاء Token",
            "details": str(exc),
        }), 500


# ============================================================
# ✏️ PUT /api/tokens/<id> — تعديل اسم/وصف
# ============================================================

@tokens_bp.route("/<int:token_id>", methods=["PUT"])
@login_required
def update_token(token_id: int):
    """
    تعديل اسم أو وصف Token.
    (لا يمكن تعديل Token نفسه)
    """
    token = ApiTokenModel.get_by_id(token_id)
    if not token:
        return jsonify({
            "success": False,
            "error": "Token غير موجود",
        }), 404

    data = request.get_json(silent=True) or {}
    new_name = (data.get("name") or "").strip()
    new_desc = (data.get("description") or "").strip()

    conn = None
    try:
        from core.database import get_db_connection
        conn = get_db_connection()
        cursor = conn.cursor()

        fields = []
        values = []
        if new_name:
            fields.append("name = ?")
            values.append(new_name)
        if new_desc is not None:
            fields.append("description = ?")
            values.append(new_desc)

        if not fields:
            cursor.close()
            return jsonify({
                "success": False,
                "error": "لا توجد تعديلات",
            }), 400

        values.append(token_id)
        cursor.execute(
            f"UPDATE api_tokens SET {', '.join(fields)} WHERE id = ?",
            values)
        cursor.close()

        log_activity("api_token_update", f"id={token_id}")

        return jsonify({
            "success": True,
            "message": "تم التحديث",
            "token": ApiTokenModel.get_by_id(token_id),
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل التحديث",
            "details": str(exc),
        }), 500


# ============================================================
# 🔄 POST /api/tokens/<id>/toggle — تفعيل/تعطيل
# ============================================================

@tokens_bp.route("/<int:token_id>/toggle", methods=["POST"])
@login_required
def toggle_token(token_id: int):
    """
    تفعيل/تعطيل Token.
    
    عند التعطيل → كل الأجهزة المرتبطة تُرفض.
    """
    token = ApiTokenModel.get_by_id(token_id)
    if not token:
        return jsonify({
            "success": False,
            "error": "Token غير موجود",
        }), 404

    ApiTokenModel.toggle(token_id)
    updated = ApiTokenModel.get_by_id(token_id)

    status = "مفعّل" if updated["is_active"] else "معطّل"

    logger.info(
        f"{Colors.GREEN}🔄 Token {token_id}: {status}{Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": f"Token الآن: {status}",
        "token": updated,
    }), 200


# ============================================================
# 🗑️ DELETE /api/tokens/<id>
# ============================================================

@tokens_bp.route("/<int:token_id>", methods=["DELETE"])
@login_required
def delete_token(token_id: int):
    """
    حذف Token.
    عند الحذف → كل الأجهزة المرتبطة تفصل فوراً.
    """
    token = ApiTokenModel.get_by_id(token_id)
    if not token:
        return jsonify({
            "success": False,
            "error": "Token غير موجود",
        }), 404

    # احفظ عدد الأجهزة المرتبطة (قبل الحذف)
    devices_count = 0
    try:
        from core.database import get_db_connection
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT COUNT(*) AS c FROM connected_devices
            WHERE api_token_id = ? AND is_active = 1
        """, (token_id,))
        devices_count = cursor.fetchone()["c"]
        cursor.close()
    except Exception:
        pass

    ApiTokenModel.delete(token_id)

    logger.info(
        f"{Colors.YELLOW}🗑️ حذف Token: {token['name']} "
        f"({devices_count} جهاز فُصل){Colors.RESET}"
    )

    return jsonify({
        "success": True,
        "message": f"تم حذف Token — {devices_count} جهاز فُصل",
        "devices_disconnected": devices_count,
    }), 200


# ============================================================
# 🚫 POST /api/tokens/revoke-all — إلغاء الكل
# ============================================================

@tokens_bp.route("/revoke-all", methods=["POST"])
@login_required
def revoke_all_tokens():
    """
    إلغاء كل Tokens.
    كل الأجهزة تفصل فوراً.
    """
    try:
        from core.database import get_db_connection
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) AS c FROM connected_devices WHERE is_active = 1")
        devices_count = cursor.fetchone()["c"]
        cursor.close()

        tokens_count = ApiTokenModel.revoke_all()

        logger.info(
            f"{Colors.YELLOW}🚫 إلغاء كل Tokens — "
            f"{devices_count} جهاز فُصل{Colors.RESET}"
        )

        return jsonify({
            "success": True,
            "message": "تم إلغاء كل Tokens",
            "tokens_revoked": tokens_count,
            "devices_disconnected": devices_count,
        }), 200

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ {exc}{Colors.RESET}")
        return jsonify({
            "success": False,
            "error": "فشل الإلغاء",
            "details": str(exc),
        }), 500


# ============================================================
# 🔍 POST /api/tokens/verify — فحص Token يدوياً
# ============================================================

@tokens_bp.route("/verify", methods=["POST"])
@login_required
def verify_token_manual():
    """
    فحص Token معيّن يدوياً.
    
    Body (JSON):
        {"token": "mzp_xxxxx"}
    
    Returns:
        معلومات Token إذا صالح
    """
    data = request.get_json(silent=True) or {}
    token_str = (data.get("token") or "").strip()

    if not token_str:
        return jsonify({
            "success": False,
            "error": "Token مطلوب",
        }), 400

    token = ApiTokenModel.get_by_token(token_str)

    if not token:
        return jsonify({
            "success": False,
            "valid": False,
            "error": "Token غير صالح",
        }), 200

    return jsonify({
        "success": True,
        "valid": True,
        "token": token,
    }), 200


# ============================================================
# 📊 GET /api/tokens/stats
# ============================================================

@tokens_bp.route("/stats", methods=["GET"])
@login_required
def get_tokens_stats():
    """
    إحصائيات Tokens.
    """
    try:
        tokens = ApiTokenModel.get_all()
        active_tokens = [t for t in tokens if t["is_active"]]
        total_devices = DeviceModel.count(active_only=True)

        return jsonify({
            "success": True,
            "stats": {
                "total_tokens": len(tokens),
                "active_tokens": len(active_tokens),
                "inactive_tokens": len(tokens) - len(active_tokens),
                "total_devices": total_devices,
            },
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500
