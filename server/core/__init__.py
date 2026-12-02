"""
🧠 MizPlex Core Package
========================
حزمة القلب الرئيسية التي تحتوي على منطق العمل الكامل:
- قاعدة البيانات والنماذج
- الماسح الضوئي الذكي (Quick Scan + Metadata Update)
- جلب البيانات من APIs
- إدارة الكاش المحلي
- محرك البث
- منطق المشابهات
- منظف المهملات
- مدير المهام في الخلفية
"""

__version__ = "1.2.0"
__author__ = "MizPlex"


# ============================================================
# 📦 التصدير الرئيسي
# ============================================================

from core.database import (
    get_db_connection,
    init_database,
    close_db_connection,
    log_activity,
    get_database_stats,
)

from core.models import (
    MediaModel,
    LibraryModel,
    LibraryPathModel,
    ItemModel,
    ActorModel,
    ProgressModel,
    SimilarCacheModel,
)

from core.cache_manager import (
    download_image,
    copy_local_image,
    find_local_poster,
    delete_cached_image,
    delete_media_images,
    clear_cache,
    get_cache_stats,
)

from core.metadata import (
    fetch_metadata,
    search_tmdb_multi,
    fetch_tmdb_details,
    apply_metadata_to_media,
    fetch_similar_tmdb_ids,
    is_api_ready,
)

from core.scanner import (
    quick_scan_library,
    quick_scan_library_by_id,
    scan_all_libraries_quick,
    update_metadata_for_library,
    update_single_media_metadata,
    refresh_metadata_for_library,
)

from core.pruner import (
    prune_deleted_media,
    prune_library,
    get_prune_preview,
)

from core.similarity import (
    get_similar_local_media,
)

from core.streaming import (
    stream_file,
    get_stream_info,
)

from core.tasks import (
    get_task_manager,
    TaskType,
    TaskStatus,
)


# ============================================================
# 📋 قائمة التصدير
# ============================================================

__all__ = [
    # database
    "get_db_connection",
    "init_database",
    "close_db_connection",
    "log_activity",
    "get_database_stats",

    # models
    "MediaModel",
    "LibraryModel",
    "LibraryPathModel",
    "ItemModel",
    "ActorModel",
    "ProgressModel",
    "SimilarCacheModel",

    # cache
    "download_image",
    "copy_local_image",
    "find_local_poster",
    "delete_cached_image",
    "delete_media_images",
    "clear_cache",
    "get_cache_stats",

    # metadata
    "fetch_metadata",
    "search_tmdb_multi",
    "fetch_tmdb_details",
    "apply_metadata_to_media",
    "fetch_similar_tmdb_ids",
    "is_api_ready",

    # scanner
    "quick_scan_library",
    "quick_scan_library_by_id",
    "scan_all_libraries_quick",
    "update_metadata_for_library",
    "update_single_media_metadata",
    "refresh_metadata_for_library",

    # pruner
    "prune_deleted_media",
    "prune_library",
    "get_prune_preview",

    # similarity
    "get_similar_local_media",

    # streaming
    "stream_file",
    "get_stream_info",

    # tasks
    "get_task_manager",
    "TaskType",
    "TaskStatus",
]
