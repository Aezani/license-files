"""
⚙️ MizPlex — Task Manager
============================
- Queue + ThreadPoolExecutor
- Quick Scan + Update Metadata + Prune
- يُمرّر create_notification للـ scanner
- update_missing_metadata task

✅ الإصدار 2.4 (إصلاح جذري):
- ✅ v3.3: إصلاح توقيع progress_cb في _submit_update_for_media_ids
  (كان `tot` بدلاً من `total` → خطأ عند الاستدعاء كـ keyword)
- ✅ v3.2: Quick Scan يُشغّل Update Metadata فقط للوسائط الجديدة.
"""

import uuid
import time
import logging
import threading
from enum import Enum
from datetime import datetime
from typing import Optional, Callable
from concurrent.futures import ThreadPoolExecutor, Future

from config import Colors

logger = logging.getLogger("mizplex.tasks")


# ============================================================
# 📊 الأنواع والحالات
# ============================================================

class TaskType(str, Enum):
    QUICK_SCAN = "quick_scan"
    SCAN_LIBRARY = "scan_library"
    SCAN_ALL = "scan_all"
    UPDATE_METADATA = "update_metadata"
    UPDATE_MISSING_METADATA = "update_missing_metadata"
    UPDATE_SINGLE_METADATA = "update_single"
    ENRICH_ACTORS = "enrich_actors"
    REFRESH_METADATA = "refresh_metadata"
    PRUNE_LIBRARY = "prune_library"
    PRUNE_ALL = "prune_all"
    CLEAR_CACHE = "clear_cache"
    MONITOR_RUN = "monitor_run"
    CUSTOM = "custom"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


# ============================================================
# 📦 Task
# ============================================================

class Task:
    def __init__(self, task_type: str, title: str, description: str = "",
                 func: Callable = None, args: tuple = None, kwargs: dict = None):
        self.id = str(uuid.uuid4())[:8]
        self.type = task_type
        self.title = title
        self.description = description
        self.func = func
        self.args = args or ()
        self.kwargs = kwargs or {}

        self.status = TaskStatus.PENDING
        self.progress = 0
        self.current_step = ""
        self.total_steps = 0
        self.completed_steps = 0

        self.created_at = datetime.now()
        self.started_at: Optional[datetime] = None
        self.finished_at: Optional[datetime] = None

        self.result: Optional[dict] = None
        self.error: Optional[str] = None
        self.cancelled = False
        self._future: Optional[Future] = None
        self._lock = threading.Lock()

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "id": self.id,
                "type": self.type,
                "title": self.title,
                "description": self.description,
                "status": self.status.value if isinstance(self.status, TaskStatus) else self.status,
                "progress": self.progress,
                "current_step": self.current_step,
                "completed_steps": self.completed_steps,
                "total_steps": self.total_steps,
                "created_at": self.created_at.isoformat(),
                "started_at": self.started_at.isoformat() if self.started_at else None,
                "finished_at": self.finished_at.isoformat() if self.finished_at else None,
                "result": self.result,
                "error": self.error,
                "cancelled": self.cancelled,
                "duration": self._duration(),
            }

    def _duration(self) -> Optional[float]:
        if self.started_at:
            end = self.finished_at or datetime.now()
            return round((end - self.started_at).total_seconds(), 2)
        return None

    def update_progress(self, progress: int = None, current_step: str = None,
                        completed_steps: int = None, total_steps: int = None):
        with self._lock:
            if total_steps is not None and total_steps > 0:
                self.total_steps = total_steps
            if completed_steps is not None:
                self.completed_steps = completed_steps
                if self.total_steps > 0:
                    self.progress = int((self.completed_steps / self.total_steps) * 100)
            if progress is not None:
                self.progress = max(0, min(100, progress))
            if current_step is not None:
                self.current_step = current_step


# ============================================================
# 🎯 TaskManager
# ============================================================

class TaskManager:

    def __init__(self, max_workers: int = 4, max_queue_size: int = 20):
        self.max_workers = max_workers
        self.max_queue_size = max_queue_size
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        self.tasks: dict[str, Task] = {}
        self.queue: list[str] = []
        self._lock = threading.Lock()
        self._listeners: list[Callable] = []

        logger.info(
            f"{Colors.GREEN}✅ TaskManager — workers: {max_workers}{Colors.RESET}"
        )

    def submit(self, task_type: str, title: str, func: Callable,
               description: str = "", args: tuple = None,
               kwargs: dict = None) -> Optional[Task]:
        with self._lock:
            active = sum(
                1 for t in self.tasks.values()
                if t.status in (TaskStatus.PENDING, TaskStatus.RUNNING)
            )
            if active >= self.max_queue_size:
                logger.warning(f"{Colors.YELLOW}⚠️ الطابور ممتلئ{Colors.RESET}")
                return None

            task = Task(task_type, title, description, func, args, kwargs)
            self.tasks[task.id] = task
            self.queue.append(task.id)

        task._future = self.executor.submit(self._run_task, task)
        logger.info(f"{Colors.CYAN}📥 [{task.id}] {title}{Colors.RESET}")
        return task

    def _run_task(self, task: Task):
        with task._lock:
            task.status = TaskStatus.RUNNING
            task.started_at = datetime.now()

        logger.info(f"{Colors.BLUE}▶️ [{task.id}] {task.title}{Colors.RESET}")

        try:
            if task.func:
                result = task.func(task, *task.args, **task.kwargs)
                task.result = result

            with task._lock:
                if task.cancelled:
                    task.status = TaskStatus.CANCELLED
                else:
                    task.status = TaskStatus.COMPLETED
                    task.progress = 100

            logger.info(
                f"{Colors.GREEN}✅ [{task.id}] {task.title} "
                f"({task._duration()}s){Colors.RESET}"
            )

        except Exception as exc:
            with task._lock:
                task.status = TaskStatus.FAILED
                task.error = str(exc)
            logger.error(f"{Colors.RED}❌ [{task.id}] {exc}{Colors.RESET}")

        finally:
            with task._lock:
                task.finished_at = datetime.now()
            with self._lock:
                if task.id in self.queue:
                    self.queue.remove(task.id)
            self._notify(task)

    def on_task_complete(self, callback: Callable):
        self._listeners.append(callback)

    def _notify(self, task: Task):
        for cb in self._listeners:
            try:
                cb(task)
            except Exception:
                pass

    def get_task(self, task_id: str) -> Optional[Task]:
        return self.tasks.get(task_id)

    def get_all_tasks(self) -> list[Task]:
        return sorted(self.tasks.values(), key=lambda t: t.created_at, reverse=True)

    def get_active_tasks(self) -> list[Task]:
        return [t for t in self.get_all_tasks()
                if t.status in (TaskStatus.PENDING, TaskStatus.RUNNING)]

    def get_summary(self) -> dict:
        all_tasks = self.get_all_tasks()
        active = [t for t in all_tasks
                  if t.status in (TaskStatus.PENDING, TaskStatus.RUNNING)]
        running = [t for t in active if t.status == TaskStatus.RUNNING]
        pending = [t for t in active if t.status == TaskStatus.PENDING]

        return {
            "total_active": len(active),
            "running": len(running),
            "pending": len(pending),
            "queue_size": self.max_queue_size,
            "has_active": len(active) > 0,
            "current": running[0].to_dict() if running else None,
            "running_list": [t.to_dict() for t in running],
            "pending_list": [t.to_dict() for t in pending],
        }

    def cancel_task(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if not task:
            return False
        with task._lock:
            if task.status == TaskStatus.PENDING:
                task.cancelled = True
                task.status = TaskStatus.CANCELLED
                task.finished_at = datetime.now()
                with self._lock:
                    if task.id in self.queue:
                        self.queue.remove(task.id)
                return True
            elif task.status == TaskStatus.RUNNING:
                task.cancelled = True
                return True
        return False

    def cleanup_old_tasks(self, max_age_hours: int = 24):
        cutoff = datetime.now().timestamp() - (max_age_hours * 3600)
        to_delete = []
        for tid, t in self.tasks.items():
            if t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
                if t.finished_at and t.finished_at.timestamp() < cutoff:
                    to_delete.append(tid)
        for tid in to_delete:
            del self.tasks[tid]

    def shutdown(self, wait: bool = False):
        logger.info(f"{Colors.YELLOW}🛑 إيقاف TaskManager...{Colors.RESET}")
        self.executor.shutdown(wait=wait)


# ============================================================
# 🌐 Singleton
# ============================================================

_task_manager: Optional[TaskManager] = None
_manager_lock = threading.Lock()


def get_task_manager() -> TaskManager:
    global _task_manager
    if _task_manager is None:
        with _manager_lock:
            if _task_manager is None:
                _task_manager = TaskManager(max_workers=4, max_queue_size=20)
    return _task_manager


# ============================================================
# 🎯 Task Factories
# ============================================================

def submit_quick_scan(library_id: int, library_name: str) -> Optional[Task]:
    """
    إرسال مهمة Quick Scan.
    ✅ بعد انتهاء المسح، تقوم هذه الدالة تلقائياً بإطلاق تحديث الميتا
    للوسائط الجديدة فقط (لضمان جلب المواسم واللغة العربية).
    """
    from core.scanner import quick_scan_library_by_id
    from core.settings import get_setting_bool

    def _task(task: Task):
        task.update_progress(total_steps=100, current_step="بدء المسح...")

        def progress_cb(current, total, message, current_title=None):
            task.update_progress(
                completed_steps=current,
                total_steps=total,
                current_step=message,
            )

        result = quick_scan_library_by_id(
            library_id,
            progress_callback=progress_cb,
            create_notification=True,
        )

        if result:
            added = result.get("added_media", 0)
            new_ids = result.get("new_media_ids", []) or []
            notif_id = result.get("notification_id")
            
            step = f"اكتمل — {added} وسائط جديدة"
            if notif_id:
                step += f" (إشعار #{notif_id})"
            task.update_progress(progress=100, current_step=step)

            # ✅ الإصلاح الجذري: تحديث الميتا فقط للوسائط الجديدة
            if new_ids and get_setting_bool("monitor_auto_metadata", True):
                from core.tasks import _submit_update_for_media_ids
                _submit_update_for_media_ids(
                    media_ids=new_ids,
                    library_id=library_id,
                    library_name=library_name,
                )
            elif added == 0:
                logger.debug(
                    f"⏭️ لا وسائط جديدة — تخطي update_metadata لـ «{library_name}»"
                )

        return result or {}

    manager = get_task_manager()
    return manager.submit(
        task_type=TaskType.QUICK_SCAN.value,
        title=f"مسح سريع «{library_name}»",
        description="مسح الملفات",
        func=_task,
    )

def _submit_update_for_media_ids(media_ids: list, library_id: int,
                                  library_name: str) -> Optional[Task]:
    from core.scanner import update_single_media_metadata_v2
    if not media_ids: return None
    unique_ids = list(dict.fromkeys(int(x) for x in media_ids if x))
    if not unique_ids: return None
    total = len(unique_ids)

    def _task(task: Task):
        task.update_progress(total_steps=total, current_step=f"بدء تحديث {total} وسائط...")
        updated, failed = 0, 0
        for idx, media_id in enumerate(unique_ids, start=1):
            if task.cancelled: break
            task.update_progress(completed_steps=idx - 1, current_step=f"تحديث {idx}/{total}...")
            try:
                res = update_single_media_metadata_v2(media_id=media_id, language="ar")
                if res.get("success"): updated += 1
                else: failed += 1
            except Exception as e:
                logger.error(f"❌ {e}")
                failed += 1
        task.update_progress(progress=100, current_step=f"اكتمل — نجح: {updated}, فشل: {failed}")
        # بعد حفظ طاقم العمل والصور الأساسية، اجلب بيانات الشخص الناقصة
        # في مهمة منفصلة حتى لا يتأخر المسح أو تحديث ميتا الوسائط.
        _submit_actor_enrichment(unique_ids)
        return {"updated": updated, "failed": failed}

    manager = get_task_manager()
    return manager.submit(
        task_type=TaskType.UPDATE_METADATA.value,
        title=f"تحديث ميتا {total} وسائط جديدة «{library_name}»",
        description="تحديث (مع المواسم)",
        func=_task,
    )


def _submit_actor_enrichment(media_ids: list,
                             force: bool = False) -> Optional[Task]:
    """جلب بيانات TMDB الشخصية للممثلين الجدد/الناقصين في الخلفية."""
    from core.models import ActorModel

    unique_ids = list(dict.fromkeys(int(x) for x in (media_ids or []) if x))
    if not unique_ids:
        return None

    actors_by_name = {}
    for media_id in unique_ids:
        try:
            for actor in ActorModel.get_by_media(media_id):
                name = (actor.get("name") or "").strip()
                if not name:
                    continue
                key = name.casefold()
                if key in actors_by_name:
                    continue
                canonical = ActorModel.get_unique_by_name(name) or actor
                if (force or ActorModel.needs_refresh(canonical)
                        or not (canonical.get("profile_path") or "").strip()):
                    actors_by_name[key] = canonical
        except Exception as exc:
            logger.warning(f"⚠️ تعذر قراءة طاقم الوسيط {media_id}: {exc}")

    if not actors_by_name:
        logger.info("🎭 لا توجد بيانات ممثلين ناقصة بعد تحديث الميتا")
        return None

    actors = list(actors_by_name.values())

    def _task(task: Task):
        from api.actors import _try_fetch_and_save_biography

        total = len(actors)
        task.update_progress(total_steps=total, current_step=f"إثراء بيانات {total} ممثلين...")
        updated = failed = 0
        for index, actor in enumerate(actors, start=1):
            if task.cancelled:
                break
            name = actor.get("name") or "ممثل"
            task.update_progress(
                completed_steps=index - 1,
                total_steps=total,
                current_step=f"جلب بيانات الممثل {index}/{total}: {name}",
            )
            try:
                result = _try_fetch_and_save_biography(actor)
                if result.get("saved"):
                    updated += 1
                else:
                    failed += 1
                    logger.info(f"🎭 لم تكتمل بيانات «{name}»: {result.get('error') or 'لا توجد نتيجة'}")
            except Exception as exc:
                failed += 1
                logger.warning(f"⚠️ فشل إثراء بيانات «{name}»: {exc}")

        task.update_progress(
            progress=100,
            current_step=f"اكتمل إثراء الممثلين — نجح: {updated}, تعذر: {failed}",
        )
        return {"updated": updated, "failed": failed, "total": total}

    return get_task_manager().submit(
        task_type=TaskType.ENRICH_ACTORS.value,
        title=f"جلب بيانات {len(actors)} ممثلين",
        description="صور وبيانات TMDB الشخصية",
        func=_task,
    )

def submit_update_metadata(library_id: int, library_name: str,
                             force: bool = False,
                             statuses: list = None,
                             media_id: int = None,
                             media_ids: list = None) -> Optional[Task]:
    """إرسال مهمة تحديث الميتا."""
    from core.scanner import update_metadata_for_library

    normalized_ids = None
    if media_ids:
        normalized_ids = list(dict.fromkeys(int(x) for x in media_ids if x))
    elif media_id:
        normalized_ids = [int(media_id)]

    def _task(task: Task):
        task.update_progress(total_steps=100, current_step="بدء التحديث...")

        # ✅ v3.3: توقيع متطابق
        def progress_cb(current, total, message, current_title=None):
            step = message
            if current_title:
                step = f"{message} — {current_title}"
            task.update_progress(
                completed_steps=current,
                total_steps=total,
                current_step=step,
            )

        result = update_metadata_for_library(
            library_id=library_id,
            progress_callback=progress_cb,
            only_pending=True,
            force=force,
            statuses=statuses,
            media_id=media_id,
            media_ids=normalized_ids,
        )

        if result:
            updated = result.get("updated", 0)
            failed = result.get("failed", 0)
            task.update_progress(
                progress=100,
                current_step=f"اكتمل — نجح: {updated}, فشل: {failed}",
            )

        return result or {}

    manager = get_task_manager()
    return manager.submit(
        task_type=TaskType.UPDATE_METADATA.value,
        title=f"تحديث ميتا «{library_name}»",
        description="جلب البيانات من TMDB",
        func=_task,
    )


def submit_update_missing_metadata(
    library_id: int,
    library_name: str,
) -> Optional[Task]:
    """مهمة تحديث الميتا الناقصة فقط."""
    from core.scanner import update_missing_metadata_for_library

    def _task(task: Task):
        task.update_progress(total_steps=100, current_step="بدء الفحص...")

        # ✅ v3.3: توقيع متطابق
        def progress_cb(current, total, message, current_title=None):
            step = message
            if current_title:
                step = f"{message} — {current_title}"
            task.update_progress(
                completed_steps=current,
                total_steps=total,
                current_step=step,
            )

        result = update_missing_metadata_for_library(
            library_id,
            progress_callback=progress_cb,
        )

        if result:
            total_res = result.get("total", 0)
            updated = result.get("updated", 0)
            failed = result.get("failed", 0)

            if total_res == 0:
                task.update_progress(
                    progress=100,
                    current_step="✅ لا توجد وسائط ناقصة",
                )
            else:
                task.update_progress(
                    progress=100,
                    current_step=f"اكتمل — نجح: {updated}, فشل: {failed}",
                )

        return result or {}

    manager = get_task_manager()
    return manager.submit(
        task_type=TaskType.UPDATE_MISSING_METADATA.value,
        title=f"تحديث الناقص «{library_name}»",
        description="جلب الميتا الناقصة فقط",
        func=_task,
    )


def submit_update_single_metadata(media_id: int, media_title: str,
                                    new_title: str = None,
                                    tmdb_id: str = None) -> Optional[Task]:
    """تحديث وسائط واحدة.
    ✅ PATCH_METADATA_ASYNC_V1: تستخدم _v2 (بدون تكرار fetch).
    """
    from core.scanner import update_single_media_metadata_v2  # ✅ PATCH_METADATA_ASYNC_V1

    def _task(task: Task):
        task.update_progress(total_steps=1, current_step="جاري التحديث...")

        result = update_single_media_metadata_v2(
            media_id=media_id, new_title=new_title, tmdb_id=tmdb_id)

        if result and result.get("success"):
            # التحديث اليدوي السريع يعيد جلب بيانات طاقم هذا العمل كاملة،
            # بما فيها النبذة والصورة، حتى إن كانت بعض الحقول محفوظة مسبقاً.
            actor_task = _submit_actor_enrichment([media_id], force=True)
            task.update_progress(
                completed_steps=1,
                total_steps=1,
                current_step=(
                    "تم تحديث العمل وبدأ إثراء بيانات الممثلين بالخلفية"
                    if actor_task else "تم التحديث"
                ),
            )
        else:
            task.update_progress(
                completed_steps=1, total_steps=1,
                current_step=result.get("message", "فشل"))

        return result

    manager = get_task_manager()
    return manager.submit(
        task_type=TaskType.UPDATE_SINGLE_METADATA.value,
        title=f"تحديث «{media_title}»",
        description="تحديث يدوي",
        func=_task,
    )


# ============================================================
# 🧪 اختبار
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    print(f"{Colors.BOLD}🧪 اختبار TaskManager v2.4{Colors.RESET}\n")

    manager = get_task_manager()

    def demo_task(task, seconds=3):
        task.update_progress(total_steps=10, current_step="بدء")
        for i in range(10):
            time.sleep(seconds / 10)
            task.update_progress(
                completed_steps=i + 1, current_step=f"خطوة {i + 1}/10")
        return {"done": True}

    print(f"{Colors.CYAN}📥 إضافة 3 مهام...{Colors.RESET}")
    for i in range(3):
        manager.submit(
            task_type="custom",
            title=f"مهمة {i + 1}",
            func=demo_task,
            kwargs={"seconds": 2 + i},
        )

    print(f"\n{Colors.CYAN}⏳ مراقبة...{Colors.RESET}")
    for _ in range(6):
        time.sleep(1)
        s = manager.get_summary()
        print(f"  نشطة: {s['total_active']} (جارية: {s['running']}, انتظار: {s['pending']})")
        if s["current"]:
            c = s["current"]
            print(f"    ▶️ {c['title']} — {c['progress']}%")

    print(f"\n{Colors.GREEN}✅ النتائج:{Colors.RESET}")
    for task in manager.get_all_tasks():
        icon = {"completed": "✅", "failed": "❌"}.get(task.status.value, "❓")
        print(f"  {icon} {task.title} ({task._duration()}s)")

    manager.shutdown()
