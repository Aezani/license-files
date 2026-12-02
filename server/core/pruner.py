"""
🧹 MizPlex — منظف المهملات
============================
مسؤول عن:
- فحص جدول items: إذا اختفى الملف من القرص → حذفه من DB
- فحص جدول media: إذا اختفت كل مساراته → حذفه من DB
- فحص كل مسارات المكتبة (قبل حذف ميديا)
- حذف الصور المرتبطة من الكاش المحلي
- حذف كاش المشابهات اليتيم
- إرجاع تقرير مفصل
"""

import os
import json
import logging

from core.database import get_db_connection, log_activity
from core.cache_manager import (
    delete_cached_image,
    clear_orphan_files,
)
from config import Colors

logger = logging.getLogger("mizplex.pruner")


# ============================================================
# 🧹 حذف العناصر المفقودة (items)
# ============================================================

def _prune_missing_items(cursor, library_id: int = None) -> int:
    """
    حذف العناصر التي اختفى ملفها من القرص.

    Args:
        cursor: مؤشر قاعدة البيانات
        library_id: إذا مُرر، نفحص فقط عناصر هذه المكتبة

    Returns: عدد العناصر المحذوفة
    """
    scope = f"مكتبة id={library_id}" if library_id else "كل المكتبات"
    logger.info(f"{Colors.CYAN}🔎 [items] بدء فحص ملفات العناصر ({scope})...{Colors.RESET}")

    if library_id:
        cursor.execute("""
            SELECT items.id, items.file_path
            FROM items
            JOIN media ON media.id = items.media_id
            WHERE media.library_id = ?
        """, (library_id,))
    else:
        cursor.execute("SELECT id, file_path FROM items")

    items = cursor.fetchall()
    total_items = len(items)
    deleted = 0
    existing_count = 0
    missing_path_count = 0

    logger.info(f"📋 [items] إجمالي العناصر المجدولة للفحص ({scope}): {total_items}")

    for idx, item in enumerate(items, start=1):
        item_id = item["id"]
        file_path = item["file_path"]

        if not file_path:
            missing_path_count += 1
            logger.warning(
                f"⚠️ [items] عنصر id={item_id} ({idx}/{total_items}) بدون file_path — جاري الحذف من DB"
            )
            cursor.execute("DELETE FROM items WHERE id = ?", (item_id,))
            deleted += 1
            logger.info(
                f"{Colors.YELLOW}🗑️ حذف عنصر مفقود (id={item_id}): مسار فارغ{Colors.RESET}"
            )
            continue

        if not os.path.exists(file_path):
            logger.info(
                f"🔍 [items] ({idx}/{total_items}) الملف غير موجود على القرص: id={item_id} → {file_path}"
            )
            cursor.execute("DELETE FROM items WHERE id = ?", (item_id,))
            deleted += 1
            logger.info(
                f"{Colors.YELLOW}🗑️ حذف عنصر مفقود: {file_path}{Colors.RESET}"
            )
        else:
            existing_count += 1

    logger.info(
        f"✅ [items] انتهى فحص العناصر ({scope}) — "
        f"مفحوص: {total_items}, سليم: {existing_count}, "
        f"مسار فارغ: {missing_path_count}, محذوف: {deleted}"
    )
    return deleted


# ============================================================
# 🎬 حذف الوسائط المفقودة (media)
# ============================================================

def _is_media_folder_valid(folder_path: str) -> bool:
    """
    فحص إذا كان مجلد الميديا صالحاً.
- إذا كان المجلد نفسه موجوداً → صالح
- أو إذا كان المسار داخل مكتبة (قد يكون المسار الأصلي محذوفاً)
    """
    if not folder_path:
        return False
    return os.path.exists(folder_path)


def _prune_missing_media(cursor, library_id: int = None) -> dict:
    """
    حذف الوسائط التي اختفى مجلدها من القرص + صورها من الكاش.

    Returns:
        {'deleted_media': int, 'deleted_images': int}
    """
    scope = f"مكتبة id={library_id}" if library_id else "كل المكتبات"
    logger.info(f"{Colors.CYAN}🔎 [media] بدء فحص مجلدات الوسائط ({scope})...{Colors.RESET}")

    if library_id:
        cursor.execute("""
            SELECT id, title, folder_path, cover_image, backdrop_image, logo_image
            FROM media
            WHERE library_id = ?
        """, (library_id,))
    else:
        cursor.execute("""
            SELECT id, title, folder_path, cover_image, backdrop_image, logo_image
            FROM media
        """)

    medias = cursor.fetchall()
    total_media = len(medias)
    deleted_media = 0
    deleted_images = 0
    valid_media = 0

    logger.info(f"📋 [media] إجمالي الوسائط المجدولة للفحص ({scope}): {total_media}")

    for idx, media in enumerate(medias, start=1):
        media_id = media["id"]
        title = media["title"]
        folder_path = media["folder_path"]

        if not _is_media_folder_valid(folder_path):
            logger.info(
                f"🔍 [media] ({idx}/{total_media}) مجلد مفقود للوسيط id={media_id} «{title}» → {folder_path}"
            )
            media_imgs_deleted = 0

            # حذف الصور من الكاش
            for img_field in ("cover_image", "backdrop_image", "logo_image"):
                img = media[img_field]
                if img:
                    logger.info(f"🖼️ [media] محاولة حذف صورة الكاش ({img_field}): {img}")
                    if delete_cached_image(img):
                        deleted_images += 1
                        media_imgs_deleted += 1
                        logger.info(f"🧹 [media] تم حذف الصورة من الكاش: {img}")
                    else:
                        logger.warning(f"⚠️ [media] تعذّر حذف الصورة أو غير موجودة: {img}")

            # حذف السجل (CASCADE يحذف items + actors)
            cursor.execute("DELETE FROM media WHERE id = ?", (media_id,))
            deleted_media += 1
            logger.info(
                f"{Colors.YELLOW}🗑️ حذف وسائط: «{title}» (id={media_id}) "
                f"({folder_path}) — صور محذوفة: {media_imgs_deleted}{Colors.RESET}"
            )
        else:
            valid_media += 1

    logger.info(
        f"✅ [media] انتهى فحص الوسائط ({scope}) — "
        f"مفحوص: {total_media}, سليم: {valid_media}, "
        f"وسائط محذوفة: {deleted_media}, صور محذوفة: {deleted_images}"
    )

    return {
        "deleted_media": deleted_media,
        "deleted_images": deleted_images,
    }


# ============================================================
# 📁 فحص مسارات المكتبات
# ============================================================

def _get_missing_library_paths(cursor) -> list[dict]:
    """
    جلب مسارات المكتبات التي لم تعد موجودة على القرص.
    (لا نحذفها تلقائياً، فقط نُبلغ عنها)
    """
    logger.info(f"{Colors.CYAN}📂 [paths] بدء فحص مسارات المكتبات المسجلة...{Colors.RESET}")

    cursor.execute("""
        SELECT library_paths.id, library_paths.path, libraries.name AS library_name
        FROM library_paths
        JOIN libraries ON libraries.id = library_paths.library_id
    """)

    rows = cursor.fetchall()
    missing = []
    valid_paths = 0

    for row in rows:
        path = row["path"]
        lib_name = row["library_name"]
        if not os.path.exists(path):
            logger.warning(
                f"⚠️ [paths] مسار مكتبة مفقود (بدون حذف تلقائي): «{lib_name}» → {path}"
            )
            missing.append({
                "path_id": row["id"],
                "path": path,
                "library_name": lib_name,
            })
        else:
            valid_paths += 1

    logger.info(
        f"✅ [paths] انتهى فحص المسارات — إجمالي: {len(rows)}, "
        f"موجود: {valid_paths}, مفقود: {len(missing)}"
    )
    return missing


# ============================================================
# 🔗 حذف كاش المشابهات اليتيم
# ============================================================

def _prune_orphan_similar_cache(cursor) -> int:
    """حذف صفوف similar_cache التي لم يعد لها tmdb_id في media"""
    logger.info(f"{Colors.CYAN}🔗 [similar_cache] فحص صفوف كاش المشابهات اليتيمة...{Colors.RESET}")

    cursor.execute("""
        DELETE FROM similar_cache
        WHERE tmdb_id NOT IN (
            SELECT DISTINCT tmdb_id FROM media WHERE tmdb_id IS NOT NULL
        )
    """)
    deleted = cursor.rowcount if cursor.rowcount > 0 else 0

    if deleted > 0:
        logger.info(
            f"{Colors.YELLOW}🗑️ حذف {deleted} صف مشابهات يتيم{Colors.RESET}"
        )
    else:
        logger.info("✅ [similar_cache] لا توجد صفوف مشابهات يتيمة للحذف")

    return deleted


# ============================================================
# 🎭 حذف صور الممثلين اليتيمة
# ============================================================

def _prune_orphan_actor_images(cursor) -> int:
    """حذف صور الممثلين التي لم يعد لها سجل في جدول actors"""
    logger.info(f"{Colors.CYAN}🎭 [actors_cache] بدء فحص صور الممثلين اليتيمة...{Colors.RESET}")

    cursor.execute("SELECT image_path FROM actors WHERE image_path IS NOT NULL")
    active_paths = {row["image_path"] for row in cursor.fetchall()}

    from config import CACHE_ACTORS_DIR

    if not CACHE_ACTORS_DIR.exists():
        logger.info(f"ℹ️ [actors_cache] مجلد صور الممثلين غير موجود: {CACHE_ACTORS_DIR}")
        return 0

    files = [f for f in CACHE_ACTORS_DIR.iterdir() if f.is_file()]
    logger.info(
        f"📋 [actors_cache] ملفات الصور في الكاش: {len(files)} | "
        f"المسارات النشطة في DB: {len(active_paths)}"
    )

    deleted = 0
    for file in files:
        try:
            rel = str(file.relative_to(CACHE_ACTORS_DIR.parent.parent)).replace("\\", "/")
        except ValueError:
            logger.warning(f"⚠️ [actors_cache] تعذّر حساب المسار النسبي للملف: {file}")
            continue

        if rel not in active_paths:
            if not _is_referenced_in_db(cursor, rel):
                try:
                    file.unlink()
                    deleted += 1
                    logger.info(f"🧹 [actors_cache] حُذفت صورة ممثل يتيمة: {rel}")
                except OSError as exc:
                    logger.warning(f"⚠️ [actors_cache] فشل حذف {rel}: {exc}")
                    continue

    if deleted > 0:
        logger.info(
            f"{Colors.YELLOW}🗑️ حذف {deleted} صورة ممثل يتيمة{Colors.RESET}"
        )
    else:
        logger.info("✅ [actors_cache] لا توجد صور ممثلين يتيمة للحذف")

    return deleted


def _is_referenced_in_db(cursor, relative_path: str) -> bool:
    """التحقق من أن مسار صورة مذكور في قاعدة البيانات"""
    cursor.execute(
        "SELECT 1 FROM actors WHERE image_path = ? LIMIT 1",
        (relative_path,),
    )
    return cursor.fetchone() is not None


# ============================================================
# 🧰 جمع مسارات الكاش النشطة
# ============================================================

def _collect_known_cache_paths(cursor) -> set:
    """جمع كل مسارات الصور النشطة في قاعدة البيانات"""
    logger.info(f"{Colors.CYAN}🧰 [cache] تجميع مسارات الكاش النشطة من قاعدة البيانات...{Colors.RESET}")
    known = set()

    cursor.execute("""
        SELECT cover_image, backdrop_image, logo_image FROM media
    """)
    media_rows = cursor.fetchall()
    for row in media_rows:
        for field in ("cover_image", "backdrop_image", "logo_image"):
            if row[field]:
                known.add(row[field].replace("\\", "/").lstrip("/"))

    cursor.execute("SELECT image_path FROM actors WHERE image_path IS NOT NULL")
    actor_rows = cursor.fetchall()
    for row in actor_rows:
        if row["image_path"]:
            known.add(row["image_path"].replace("\\", "/").lstrip("/"))

    season_posters_count = 0
    cursor.execute("SELECT DISTINCT season_metadata FROM items WHERE season_metadata IS NOT NULL")
    season_rows = cursor.fetchall()
    for row in season_rows:
        raw_meta = row["season_metadata"]
        if not raw_meta:
            continue
        try:
            meta_obj = json.loads(raw_meta) if isinstance(raw_meta, str) else raw_meta
            if isinstance(meta_obj, dict):
                poster = meta_obj.get("poster")
                if isinstance(poster, str) and poster.strip():
                    normalized = poster.strip().replace("\\", "/").lstrip("/")
                    if normalized not in known:
                        known.add(normalized)
                        season_posters_count += 1
        except Exception as exc:
            logger.debug(f"⚠️ [cache] تعذّر قراءة season_metadata: {exc}")

    logger.info(
        f"✅ [cache] تم تجميع {len(known)} مسار صورة نشط "
        f"(من {len(media_rows)} وسيط، {len(actor_rows)} ممثل، و {season_posters_count} بوستر موسم)"
    )
    return known


# ============================================================
# 🧹 الدالة الرئيسية (شاملة)
# ============================================================

def prune_deleted_media(clean_orphan_cache: bool = True) -> dict:
    """
    فحص قاعدة البيانات وحذف كل السجلات التي فقدت ملفاتها من القرص.

    Args:
        clean_orphan_cache: أيضاً حذف الصور اليتيمة من الكاش

    Returns:
        تقرير مفصل
    """
    logger.info(
        f"{Colors.CYAN}🧹 بدء فحص قاعدة البيانات الشامل "
        f"(clean_orphan_cache={clean_orphan_cache})...{Colors.RESET}"
    )

    conn = get_db_connection()
    cursor = conn.cursor()

    report = {
        "deleted_items": 0,
        "deleted_media": 0,
        "deleted_images": 0,
        "deleted_similar_cache": 0,
        "deleted_orphan_actor_images": 0,
        "deleted_orphan_cache_files": 0,
        "missing_library_paths": [],
        "freed_mb": 0.0,
    }

    try:
        # 1. عناصر مفقودة
        logger.info("▶️ [الخطوة 1/6] فحص وحذف العناصر المفقودة (items)...")
        report["deleted_items"] = _prune_missing_items(cursor)

        # 2. وسائط مفقودة
        logger.info("▶️ [الخطوة 2/6] فحص وحذف الوسائط المفقودة (media)...")
        media_result = _prune_missing_media(cursor)
        report["deleted_media"] = media_result["deleted_media"]
        report["deleted_images"] = media_result["deleted_images"]

        # 3. كاش مشابهات
        logger.info("▶️ [الخطوة 3/6] فحص كاش المشابهات اليتيم...")
        report["deleted_similar_cache"] = _prune_orphan_similar_cache(cursor)

        # 4. صور ممثلين يتيمة
        if clean_orphan_cache:
            logger.info("▶️ [الخطوة 4/6] فحص صور الممثلين اليتيمة...")
            report["deleted_orphan_actor_images"] = _prune_orphan_actor_images(cursor)
        else:
            logger.info("⏭️ [الخطوة 4/6] تم تجاوز فحص صور الممثلين اليتيمة (clean_orphan_cache=False)")

        # 5. ملفات كاش يتيمة
        if clean_orphan_cache:
            logger.info("▶️ [الخطوة 5/6] تنظيف ملفات الكاش اليتيمة...")
            known_paths = _collect_known_cache_paths(cursor)
            orphan_result = clear_orphan_files(known_paths)
            report["deleted_orphan_cache_files"] = orphan_result["deleted_files"]
            report["freed_mb"] = orphan_result["freed_mb"]
            logger.info(
                f"✅ [الخطوة 5/6] انتهى تنظيف ملفات الكاش اليتيمة — "
                f"ملفات محذوفة: {report['deleted_orphan_cache_files']}, "
                f"مساحة محررة: {report['freed_mb']} MB"
            )
        else:
            logger.info("⏭️ [الخطوة 5/6] تم تجاوز تنظيف ملفات الكاش اليتيمة (clean_orphan_cache=False)")

        # 6. مسارات مكتبات مفقودة (تقرير فقط)
        logger.info("▶️ [الخطوة 6/6] فحص مسارات المكتبات المفقودة...")
        report["missing_library_paths"] = _get_missing_library_paths(cursor)

        # تسجيل النشاط
        total_deleted = (
            report["deleted_items"]
            + report["deleted_media"]
            + report["deleted_images"]
            + report["deleted_similar_cache"]
            + report["deleted_orphan_actor_images"]
            + report["deleted_orphan_cache_files"]
        )
        log_activity("prune", f"محذوفات: {total_deleted}")

        logger.info(
            f"{Colors.GREEN}✅ اكتمل التنظيف الشامل — "
            f"عناصر: {report['deleted_items']}, "
            f"وسائط: {report['deleted_media']}, "
            f"صور: {report['deleted_images']}, "
            f"مشابهات: {report['deleted_similar_cache']}, "
            f"صور ممثلين: {report['deleted_orphan_actor_images']}, "
            f"يتيمة: {report['deleted_orphan_cache_files']}, "
            f"م.ب محررة: {report['freed_mb']}{Colors.RESET}"
        )

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل التنظيف الشامل: {exc}{Colors.RESET}")
        raise
    finally:
        cursor.close()
        logger.debug("🔒 تم إغلاق مؤشر قاعدة البيانات (cursor) للتنظيف الشامل")

    return report


# ============================================================
# 🎯 تنظيف مكتبة محددة
# ============================================================

def prune_library(library_id: int, clean_orphan_cache: bool = True) -> dict:
    """
    تنظيف مكتبة محددة فقط (لا يمس باقي المكتبات).

    Args:
        library_id: معرّف المكتبة
        clean_orphan_cache: أيضاً حذف الصور اليتيمة من الكاش

    Returns:
        تقرير التنظيف
    """
    logger.info(
        f"{Colors.CYAN}🧹 بدء تنظيف مكتبة id={library_id} "
        f"(clean_orphan_cache={clean_orphan_cache})...{Colors.RESET}"
    )

    conn = get_db_connection()
    cursor = conn.cursor()

    report = {
        "library_id": library_id,
        "deleted_items": 0,
        "deleted_media": 0,
        "deleted_images": 0,
        "freed_mb": 0.0,
    }

    try:
        # التحقق من وجود المكتبة وتسجيل اسمها إن أمكن
        cursor.execute("SELECT name FROM libraries WHERE id = ?", (library_id,))
        lib_row = cursor.fetchone()
        if lib_row:
            logger.info(f"📚 المكتبة المستهدفة: «{lib_row['name']}» (id={library_id})")
        else:
            logger.warning(f"⚠️ لم يُعثر على سجل مكتبة بالمعرّف id={library_id} في جدول libraries")

        # 1. عناصر مفقودة في هذه المكتبة
        logger.info(f"▶️ [مكتبة id={library_id} — خطوة 1/2] فحص وحذف العناصر المفقودة...")
        report["deleted_items"] = _prune_missing_items(cursor, library_id=library_id)

        # 2. وسائط مفقودة في هذه المكتبة
        logger.info(f"▶️ [مكتبة id={library_id} — خطوة 2/2] فحص وحذف الوسائط المفقودة...")
        media_result = _prune_missing_media(cursor, library_id=library_id)
        report["deleted_media"] = media_result["deleted_media"]
        report["deleted_images"] = media_result["deleted_images"]

        if not clean_orphan_cache:
            logger.info(f"ℹ️ [مكتبة id={library_id}] clean_orphan_cache معطّل (False)")

        log_activity(
            "prune_library",
            f"library_id: {library_id}, محذوفات: "
            f"{report['deleted_items'] + report['deleted_media']}",
        )

        logger.info(
            f"{Colors.GREEN}✅ اكتمل تنظيف المكتبة id={library_id} — "
            f"عناصر: {report['deleted_items']}, "
            f"وسائط: {report['deleted_media']}, "
            f"صور: {report['deleted_images']}{Colors.RESET}"
        )

    except Exception as exc:
        logger.error(f"{Colors.RED}❌ فشل تنظيف المكتبة id={library_id}: {exc}{Colors.RESET}")
        raise
    finally:
        cursor.close()
        logger.debug(f"🔒 تم إغلاق مؤشر قاعدة البيانات (cursor) لتنظيف المكتبة id={library_id}")

    return report


# ============================================================
# 📊 معاينة ما قبل التنظيف
# ============================================================

def get_prune_preview(library_id: int = None) -> dict:
    """
    فحص ما سيُحذف **بدون** تنفيذ الحذف فعلياً.

    Args:
        library_id: إذا مُرر، نفحص فقط هذه المكتبة

    Returns:
        معاينة مفصلة
    """
    scope = f"مكتبة id={library_id}" if library_id else "كل المكتبات"
    logger.info(f"📊 [preview] بدء معاينة ما سيُحذف ({scope}) بدون تنفيذ حذف...")

    conn = get_db_connection()
    cursor = conn.cursor()

    preview = {
        "missing_items": 0,
        "missing_media": 0,
        "orphan_similar": 0,
        "missing_library_paths": [],
    }

    try:
        # عناصر مفقودة
        if library_id:
            cursor.execute("""
                SELECT items.file_path
                FROM items
                JOIN media ON media.id = items.media_id
                WHERE media.library_id = ?
            """, (library_id,))
        else:
            cursor.execute("SELECT file_path FROM items")

        for row in cursor.fetchall():
            if not row["file_path"] or not os.path.exists(row["file_path"]):
                preview["missing_items"] += 1

        # وسائط مفقودة
        if library_id:
            cursor.execute(
                "SELECT folder_path FROM media WHERE library_id = ?",
                (library_id,),
            )
        else:
            cursor.execute("SELECT folder_path FROM media")

        for row in cursor.fetchall():
            if not row["folder_path"] or not os.path.exists(row["folder_path"]):
                preview["missing_media"] += 1

        # كاش مشابهات يتيم (فقط إذا كان المسح شاملاً)
        if not library_id:
            cursor.execute("""
                SELECT COUNT(*) AS c FROM similar_cache
                WHERE tmdb_id NOT IN (
                    SELECT DISTINCT tmdb_id FROM media WHERE tmdb_id IS NOT NULL
                )
            """)
            row = cursor.fetchone()
            preview["orphan_similar"] = row["c"] if row else 0

            # مسارات المكتبات المفقودة
            preview["missing_library_paths"] = _get_missing_library_paths(cursor)

        logger.info(
            f"✅ [preview] اكتملت المعاينة ({scope}) — "
            f"عناصر مفقودة: {preview['missing_items']}, "
            f"وسائط مفقودة: {preview['missing_media']}, "
            f"مشابهات يتيمة: {preview['orphan_similar']}"
        )

    finally:
        cursor.close()

    return preview


# ============================================================
# 🧪 اختبار مباشر
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار منظف المهملات{Colors.RESET}\n")

    preview = get_prune_preview()
    print(f"{Colors.CYAN}📊 معاينة ما سيُحذف:{Colors.RESET}")
    print(f"   عناصر مفقودة: {preview['missing_items']}")
    print(f"   وسائط مفقودة: {preview['missing_media']}")
    print(f"   مشابهات يتيمة: {preview['orphan_similar']}")

    if preview["missing_library_paths"]:
        print(f"\n{Colors.YELLOW}⚠️ مسارات مكتبات مفقودة:{Colors.RESET}")
        for p in preview["missing_library_paths"]:
            print(f"   • {p['library_name']}: {p['path']}")

    print(f"\n{Colors.GREEN}✅ المنظف جاهز{Colors.RESET}")