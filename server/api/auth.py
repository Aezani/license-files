"""
🔐 MizPlex — المصادقة
========================
- `@login_required` — Session فقط (Dashboard)
- `@api_token_required` — Token فقط (خارجي)
- `@auth_required` — يقبل Session OR Token (موحّد)

✅ الإصدار 3.0:
- 🆕 فحص الحظر (DEVICE_BANNED) في @auth_required
- 🆕 رفض أي طلب من جهاز محظور

✅ الإصدار 2.0:
- 🆕 Retry على sqlite3.InterfaceError (Thread-Safe)
- 🆕 معالجة sqlite3.Error في كل الدوال
- 🆕 try/finally على كل cursor
"""

import time
import sqlite3
import logging
import threading
from functools import wraps
from datetime import datetime
from collections import defaultdict

from flask import Blueprint, request, jsonify, session, g
from werkzeug.security import check_password_hash, generate_password_hash

from core.database import get_db_connection, log_activity
from core.models import ApiTokenModel, DeviceModel
from config import Colors

logger = logging.getLogger("mizplex.api.auth")

auth_bp = Blueprint("auth", __name__, url_prefix="/api")


# ============================================================
# 🛡️ Decorators
# ============================================================

def login_required(f):
    """يتطلب جلسة Dashboard (Sessions)."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("authenticated"):
            return jsonify({
                "success": False,
                "error": "غير مصرح — الرجاء تسجيل الدخول",
                "code": "UNAUTHORIZED",
            }), 401
        return f(*args, **kwargs)
    return decorated


def admin_only(f):
    """يتطلب admin."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("authenticated"):
            return jsonify({
                "success": False,
                "error": "غير مصرح",
                "code": "UNAUTHORIZED",
            }), 401
        if session.get("username") != "admin":
            return jsonify({
                "success": False,
                "error": "ممنوع",
                "code": "FORBIDDEN",
            }), 403
        return f(*args, **kwargs)
    return decorated


# ============================================================
# Rate Limiting
# ============================================================

_rate_limit_store = defaultdict(list)
_rate_limit_lock = threading.Lock()


def is_rate_limited(key: str, max_requests: int = 10,
                     window_seconds: int = 60) -> bool:
    """فحص Rate Limit."""
    now = time.time()
    cutoff = now - window_seconds

    with _rate_limit_lock:
        _rate_limit_store[key] = [
            t for t in _rate_limit_store[key] if t > cutoff
        ]

        if len(_rate_limit_store[key]) >= max_requests:
            return True

        _rate_limit_store[key].append(now)

    return False


# ============================================================
# استخراج API Token
# ============================================================

def _extract_api_token() -> str:
    """
    استخراج API Token من الطلب.

    الأولوية:
    1. Header: X-API-Token
    2. Header: Authorization: Bearer xxx
    3. Query param: ?api_token=xxx
    4. Body JSON: {"api_token": "xxx"}
    """
    # 1. X-API-Token
    token = request.headers.get("X-API-Token")
    if token:
        return token.strip()

    # 2. Authorization: Bearer
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()

    # 3. Query param
    token = request.args.get("api_token")
    if token:
        return token.strip()

    # 4. Body JSON
    if request.is_json:
        try:
            data = request.get_json(silent=True) or {}
            token = data.get("api_token")
            if token:
                return str(token).strip()
        except Exception:
            pass

    return ""


def _extract_device_id() -> str:
    """استخراج device_id من الطلب."""
    try:
        return (
            request.headers.get("X-Device-ID") or
            request.args.get("device_id") or
            (request.get_json(silent=True) or {}).get("device_id") or
            ""
        )
    except Exception:
        return ""


# ============================================================
# ✅ v2.0: التحقق من Token مع Retry
# ============================================================

def _validate_token(token_str: str) -> tuple:
    """
    ✅ v2.0: التحقق من Token مع retry على InterfaceError.

    Returns:
        (token_obj, error_response, status_code)
    """
    if not token_str:
        return None, {
            "success": False,
            "error": "API Token مطلوب",
            "code": "MISSING_TOKEN",
        }, 401

    max_retries = 2
    token_obj = None

    for attempt in range(max_retries):
        try:
            token_obj = ApiTokenModel.get_by_token(token_str)
            break  # نجح — اخرج من الحلقة

        except sqlite3.InterfaceError as exc:
            logger.warning(
                f"⚠️ InterfaceError (attempt {attempt + 1}/{max_retries}): {exc}"
            )

            # إعادة الاتصال
            try:
                from core.database import close_db_connection
                close_db_connection()
            except Exception:
                pass

            if attempt == max_retries - 1:
                logger.error("❌ فشلت كل المحاولات — رفض الطلب")
                return None, {
                    "success": False,
                    "error": "خطأ مؤقت في قاعدة البيانات — حاول لاحقاً",
                    "code": "DB_TEMPORARY_ERROR",
                }, 503

        except sqlite3.OperationalError as exc:
            # Database is locked
            logger.warning(f"⚠️ OperationalError: {exc}")
            if attempt == max_retries - 1:
                return None, {
                    "success": False,
                    "error": "قاعدة البيانات مشغولة — حاول لاحقاً",
                    "code": "DB_LOCKED",
                }, 503

        except sqlite3.Error as exc:
            logger.error(f"❌ SQLite error: {exc}")
            return None, {
                "success": False,
                "error": "خطأ في قاعدة البيانات",
                "code": "DB_ERROR",
            }, 500

        except Exception as exc:
            logger.error(f"❌ خطأ غير متوقع: {exc}")
            return None, {
                "success": False,
                "error": "خطأ في المصادقة",
                "code": "AUTH_ERROR",
            }, 500

    if not token_obj:
        return None, {
            "success": False,
            "error": "API Token غير صالح",
            "code": "INVALID_TOKEN",
        }, 401

    if not token_obj.get("is_active"):
        return None, {
            "success": False,
            "error": "API Token معطّل",
            "code": "TOKEN_DISABLED",
        }, 403

    return token_obj, None, None


# ============================================================
# Decorator: API Token Required
# ============================================================

def api_token_required(f):
    """يتطلب API Token (للـ APIs الخارجية)."""
    @wraps(f)
    def decorated(*args, **kwargs):
        # Rate Limiting
        client_ip = request.remote_addr or "unknown"
        if is_rate_limited(f"api:{client_ip}",
                            max_requests=120, window_seconds=60):
            return jsonify({
                "success": False,
                "error": "طلبات كثيرة — حاول لاحقاً",
                "code": "RATE_LIMITED",
            }), 429

        token_str = _extract_api_token()
        token_obj, error, status = _validate_token(token_str)

        if error:
            return jsonify(error), status

        # تحديث last_used (بدون فشل الطلب إذا حدث خطأ)
        try:
            ApiTokenModel.update_last_used(token_str)
        except Exception as exc:
            logger.debug(f"فشل تحديث last_used: {exc}")

        # تخزين في g
        g.auth_type = "token"
        g.api_token = token_obj
        g.device_id = _extract_device_id()

        return f(*args, **kwargs)
    return decorated


# ============================================================
# Decorator: Auth Required (موحّد)
# ============================================================

def auth_required(f):
    """
    يقبل:
    - Session (Dashboard)
    - OR API Token (التطبيق)

    🆕 v3.0: يرفض أي طلب من جهاز محظور (is_active = 0).

    يُخزّن معلومات في `g`:
    - g.auth_type: "session" أو "token"
    - g.username: (session فقط)
    - g.api_token: (token فقط)
    - g.device_id: (token فقط)
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        # 1. جلسة Dashboard?
        if session.get("authenticated"):
            g.auth_type = "session"
            g.username = session.get("username")
            g.device_id = _extract_device_id()
            return f(*args, **kwargs)

        # 2. API Token?
        token_str = _extract_api_token()
        if token_str:
            token_obj, error, status = _validate_token(token_str)

            if error:
                return jsonify(error), status

            # تحديث last_used
            try:
                ApiTokenModel.update_last_used(token_str)
            except Exception as exc:
                logger.debug(f"فشل تحديث last_used: {exc}")

            g.auth_type = "token"
            g.api_token = token_obj
            g.device_id = _extract_device_id()

            # 🆕 v3.0: فحص الحظر
            if g.device_id:
                try:
                    device = DeviceModel.get_by_device_id(g.device_id)
                    if device and not device.get("is_active"):
                        logger.warning(
                            f"🚫 طلب مرفوض من جهاز محظور: {g.device_id[:12]}..."
                        )
                        return jsonify({
                            "success": False,
                            "error": "هذا الجهاز محظور من قبل الإدارة",
                            "code": "DEVICE_BANNED",
                        }), 403
                except Exception as exc:
                    # لا نُفشل الطلب إذا فشل فحص الحظر (مثلاً خطأ DB)
                    logger.debug(f"فشل فحص الحظر: {exc}")

            return f(*args, **kwargs)

        # 3. لا شيء
        return jsonify({
            "success": False,
            "error": "مطلوب تسجيل دخول أو API Token",
            "code": "UNAUTHORIZED",
            "hint": "للـ Dashboard: سجّل دخول. للتطبيقات: أرسل API Token.",
        }), 401

    return decorated


# ============================================================
# ✅ v2.0: التحقق من البيانات (مع معالجة أخطاء)
# ============================================================

def _verify_credentials(username: str, password: str) -> bool:
    """✅ v2.0: التحقق من بيانات المستخدم مع معالجة أخطاء."""
    if not username or not password:
        return False

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, password_hash FROM admins WHERE username = ?",
            (username,))
        row = cursor.fetchone()

        if not row:
            logger.warning(f"🔐 محاولة دخول فاشلة: {username}")
            return False

        if not check_password_hash(row["password_hash"], password):
            logger.warning(f"🔐 كلمة مرور خاطئة: {username}")
            return False

        return True

    except sqlite3.Error as exc:
        logger.error(f"❌ فشل التحقق من البيانات: {exc}")
        return False

    except Exception as exc:
        logger.error(f"❌ خطأ غير متوقع في _verify_credentials: {exc}")
        return False

    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


def _update_last_login(username: str) -> None:
    """✅ v2.0: تحديث last_login مع try/finally."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE admins SET last_login = CURRENT_TIMESTAMP WHERE username = ?",
            (username,))
    except sqlite3.Error as exc:
        logger.warning(f"⚠️ فشل تحديث last_login: {exc}")
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


# ============================================================
# POST /api/login
# ============================================================

@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    if not username or not password:
        return jsonify({
            "success": False,
            "error": "بيانات ناقصة",
            "code": "MISSING_CREDENTIALS",
        }), 400

    if not _verify_credentials(username, password):
        return jsonify({
            "success": False,
            "error": "بيانات غير صحيحة",
            "code": "INVALID_CREDENTIALS",
        }), 401

    session.permanent = True
    session["authenticated"] = True
    session["username"] = username
    session["login_time"] = datetime.now().isoformat()

    _update_last_login(username)
    log_activity("login", f"المستخدم: {username}")

    logger.info(f"{Colors.GREEN}🔓 دخول: {username}{Colors.RESET}")

    return jsonify({
        "success": True,
        "username": username,
        "message": "تم تسجيل الدخول",
    }), 200


# ============================================================
# POST /api/logout
# ============================================================

@auth_bp.route("/logout", methods=["POST"])
def logout():
    username = session.get("username", "unknown")
    session.clear()
    log_activity("logout", f"المستخدم: {username}")
    logger.info(f"{Colors.YELLOW}🔒 خروج: {username}{Colors.RESET}")
    return jsonify({
        "success": True,
        "message": "تم تسجيل الخروج",
    }), 200


# ============================================================
# GET /api/me
# ============================================================

@auth_bp.route("/me", methods=["GET"])
def me():
    if not session.get("authenticated"):
        return jsonify({
            "authenticated": False,
            "username": None,
        }), 200

    return jsonify({
        "authenticated": True,
        "username": session.get("username"),
        "login_time": session.get("login_time"),
    }), 200


# ============================================================
# GET /api/check_auth
# ============================================================

@auth_bp.route("/check_auth", methods=["GET"])
def check_auth():
    return jsonify({
        "authenticated": bool(session.get("authenticated")),
    }), 200


# ============================================================
# GET /api/verify_token
# ============================================================

@auth_bp.route("/verify_token", methods=["GET"])
@api_token_required
def verify_token():
    """التحقق من API Token."""
    token = g.api_token
    return jsonify({
        "success": True,
        "valid": True,
        "token_name": token.get("name"),
        "created_at": token.get("created_at"),
        "last_used": token.get("last_used"),
        "auth_type": "token",
    }), 200


# ============================================================
# POST /api/change_password
# ============================================================

@auth_bp.route("/change_password", methods=["POST"])
@login_required
def change_password():
    data = request.get_json(silent=True) or {}
    old_password = data.get("old_password") or ""
    new_password = data.get("new_password") or ""

    if not old_password or not new_password:
        return jsonify({
            "success": False,
            "error": "بيانات ناقصة",
        }), 400

    if len(new_password) < 6:
        return jsonify({
            "success": False,
            "error": "كلمة المرور قصيرة (6 على الأقل)",
        }), 400

    username = session.get("username")

    if not _verify_credentials(username, old_password):
        return jsonify({
            "success": False,
            "error": "كلمة المرور القديمة خاطئة",
        }), 401

    new_hash = generate_password_hash(new_password, method="pbkdf2:sha256")

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE admins SET password_hash = ? WHERE username = ?",
            (new_hash, username))

        log_activity("change_password", f"المستخدم: {username}")
        logger.info(f"{Colors.GREEN}🔑 تغيير كلمة المرور: {username}{Colors.RESET}")

        return jsonify({
            "success": True,
            "message": "تم تغيير كلمة المرور",
        }), 200

    except sqlite3.Error as exc:
        logger.error(f"❌ فشل تغيير كلمة المرور: {exc}")
        return jsonify({
            "success": False,
            "error": "فشل تغيير كلمة المرور",
        }), 500

    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass