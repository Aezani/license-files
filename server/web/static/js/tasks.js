/* ============================================================
   ⚙️ MizPlex — JavaScript نظام المهام
   ============================================================
   مسؤول عن:
   - تحديث مؤشر المهام كل ثانيتين
   - فتح/إغلاق قائمة المهام
   - عرض تفاصيل المهام
   - إلغاء المهام
   - إشعارات الاكتمال
   ============================================================ */

'use strict';


// ============================================================
// 🌐 حالة المهام
// ============================================================

const TASK_NOTIFIED_STORAGE_KEY = 'mizplex_task_notifications_seen_v1';
const TASK_ACTIVE_STORAGE_KEY = 'mizplex_task_notifications_active_v1';
const TASK_LAST_POLL_STORAGE_KEY = 'mizplex_task_notifications_last_poll_v1';

function loadTaskIdSet(storageKey) {
    try {
        const value = JSON.parse(localStorage.getItem(storageKey) || '[]');
        return new Set(Array.isArray(value) ? value.map(String) : []);
    } catch (err) {
        return new Set();
    }
}

function loadTaskPollTimestamp() {
    try {
        const value = Number(localStorage.getItem(TASK_LAST_POLL_STORAGE_KEY) || 0);
        return Number.isFinite(value) ? value : 0;
    } catch (err) {
        return 0;
    }
}

const TasksState = {
    pollInterval: null,
    pollDelay: 2000,  // 2 ثانية
    lastSummary: null,
    isOpen: false,
    completedCache: loadTaskIdSet(TASK_NOTIFIED_STORAGE_KEY),
    activeCache: loadTaskIdSet(TASK_ACTIVE_STORAGE_KEY),
    hasLoadedTaskSnapshot: false,
    lastTaskPollAt: loadTaskPollTimestamp(),
};


// ============================================================
// 🚀 التهيئة
// ============================================================

function initTasks() {
    // فحص أولي
    refreshTaskSummary();

    // بدء polling
    TasksState.pollInterval = setInterval(refreshTaskSummary, TasksState.pollDelay);

    // إغلاق القائمة عند النقر خارجها
    document.addEventListener('click', (e) => {
        const menu = document.getElementById('tasks-menu');
        const btn = document.getElementById('tasks-indicator');

        if (!menu || !btn) return;

        const isInsideMenu = menu.contains(e.target);
        const isInsideBtn = btn.contains(e.target);

        if (!isInsideMenu && !isInsideBtn && TasksState.isOpen) {
            closeTasksMenu();
        }
    });

    // ESC لإغلاق القائمة
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && TasksState.isOpen) {
            closeTasksMenu();
        }
    });
}


// ============================================================
// 📊 تحديث ملخص المهام
// ============================================================

async function refreshTaskSummary() {
    try {
        const data = await apiFetch('/api/tasks/summary');
        if (!data.success) return;

        const wasActive = TasksState.lastSummary?.has_active;
        TasksState.lastSummary = data;

        updateIndicator(data);
        updateMenuContent(data);

        // 🆕 ربط شريط التقدم في library.html بحالة المهام
        syncMetadataProgressBar(data, wasActive);

        // إشعارات اكتمال جديدة
        checkCompletedNotifications(data);

    } catch (err) {
        // لا نُظهر خطأ في الـ console (polling صامت)
    }
}


// ============================================================
// 🆕 مزامنة شريط تقدم الميتا مع حالة المهمة
// ============================================================
function syncMetadataProgressBar(summary, wasActive) {
    const container = document.getElementById('metadata-progress-container');
    if (!container) return;

    // ✅ v2: إذا كانت المهمة نشطة سابقاً والآن توقفت → أخفِ الشريط
    if (wasActive && !summary.has_active) {
        console.log('✅ انتهت المهمة — إخفاء الشريط + إعادة تحميل المكتبة');

        // إخفاء فوري
        container.style.transition = 'opacity 0.5s ease';
        container.style.opacity = '0';
        setTimeout(() => {
            container.style.display = 'none';
        }, 500);

        // إعادة تحميل البيانات لضمان تزامن كل شيء
        if (typeof updateMetadataProgressFromAPI === 'function') {
            updateMetadataProgressFromAPI();
        }
        if (typeof loadLibraryMedia === 'function') {
            loadLibraryMedia();
        }
    }

    // ✅ إذا كانت المهمة نشطة الآن → تأكد أن الشريط ظاهر
    if (summary.has_active) {
        container.style.display = '';
        container.style.opacity = '1';
    }
}


// ============================================================
// 🎯 تحديث المؤشر
// ============================================================

function updateIndicator(summary) {
    const indicator = document.getElementById('tasks-indicator');
    if (!indicator) return;

    const badge = indicator.querySelector('#tasks-badge');
    const icon = indicator.querySelector('#tasks-icon');

    if (!summary.has_active) {
        indicator.classList.add('hidden');
        return;
    }

    indicator.classList.remove('hidden');

    // تحديث العدّاد
    if (badge) {
        badge.textContent = summary.total_active;
    }

    // تدوير الأيقونة
    if (icon) {
        icon.classList.add('animate-spin');
    }

    // عنوان توضيحي
    if (summary.current) {
        indicator.setAttribute('title', summary.current.title);
    } else {
        indicator.setAttribute('title', `${summary.pending} مهمة في الانتظار`);
    }
}


// ============================================================
// 📋 تحديث محتوى القائمة
// ============================================================

function updateMenuContent(summary) {
    const menu = document.getElementById('tasks-menu');
    if (!menu) return;

    const runningSection = menu.querySelector('#tasks-running-list');
    const pendingSection = menu.querySelector('#tasks-pending-list');
    const emptyState = menu.querySelector('#tasks-empty');
    const headerInfo = menu.querySelector('#tasks-header-info');

    // الحالة الفارغة
    if (!summary.has_active) {
        if (runningSection) runningSection.innerHTML = '';
        if (pendingSection) pendingSection.innerHTML = '';
        if (emptyState) emptyState.classList.remove('hidden');
        if (headerInfo) headerInfo.textContent = 'لا توجد مهام حالياً';
        return;
    }

    if (emptyState) emptyState.classList.add('hidden');

    // رأس القائمة
    if (headerInfo) {
        headerInfo.textContent = `${summary.running} جارية، ${summary.pending} في الانتظار`;
    }

    // المهام الجارية
    if (runningSection) {
        if (summary.running_list && summary.running_list.length > 0) {
            runningSection.innerHTML = summary.running_list
                .map(t => buildTaskItem(t, 'running'))
                .join('');
        } else {
            runningSection.innerHTML = '';
        }
    }

    // المهام في الانتظار
    if (pendingSection) {
        if (summary.pending_list && summary.pending_list.length > 0) {
            pendingSection.innerHTML = summary.pending_list
                .map(t => buildTaskItem(t, 'pending'))
                .join('');
        } else {
            pendingSection.innerHTML = '';
        }
    }

    if (typeof refreshIcons === 'function') refreshIcons();
}


// ============================================================
// 🎨 بناء عنصر مهمة
// ============================================================

function buildTaskItem(task, mode) {
    const isRunning = mode === 'running';
    const iconColor = isRunning ? 'text-blue-400' : 'text-yellow-400';
    const iconName = isRunning ? 'loader-2' : 'clock';
    const iconAnim = isRunning ? 'animate-spin' : '';

    const progressBar = isRunning && task.progress > 0 ? `
        <div class="mt-2 h-1.5 bg-plex-border rounded-full overflow-hidden">
            <div class="h-full bg-plex-yellow transition-all duration-500"
                 style="width: ${task.progress}%"></div>
        </div>
        <div class="text-xs text-plex-muted mt-1 flex justify-between">
            <span>${escapeHtml(task.current_step || 'جاري...')}</span>
            <span>${task.progress}%</span>
        </div>
    ` : '';

    const cancelBtn = !isRunning ? `
        <button onclick="cancelTask('${task.id}'); event.stopPropagation();"
                class="text-xs text-red-400 hover:text-red-300 transition p-1"
                title="إلغاء">
            <i data-lucide="x" class="w-4 h-4"></i>
        </button>
    ` : '';

    return `
        <div class="task-item p-3 rounded-lg bg-plex-hover/50 border border-plex-border">
            <div class="flex items-start gap-3">
                <div class="w-8 h-8 rounded-lg ${isRunning ? 'bg-blue-500/10' : 'bg-yellow-500/10'} flex items-center justify-center flex-shrink-0 mt-0.5">
                    <i data-lucide="${iconName}" class="w-4 h-4 ${iconColor} ${iconAnim}"></i>
                </div>
                <div class="flex-1 min-w-0">
                    <div class="text-sm font-medium truncate" title="${escapeHtml(task.title)}">
                        ${escapeHtml(task.title)}
                    </div>
                    <div class="text-xs text-plex-muted truncate">
                        ${task.type === 'scan_library' ? '📚 مسح مكتبة' :
                          task.type === 'scan_all' ? '📚 مسح شامل' :
                          task.type === 'prune_library' ? '🧹 تنظيف مكتبة' :
                          task.type === 'prune_all' ? '🧹 تنظيف شامل' :
                          task.type === 'refresh_metadata' ? '🔄 تحديث ميتا' :
                          task.type === 'clear_cache' ? '🗑️ حذف كاش' :
                          task.type}
                    </div>
                    ${progressBar}
                </div>
                ${cancelBtn}
            </div>
        </div>
    `;
}


// ============================================================
// 🪟 فتح/إغلاق القائمة
// ============================================================

function toggleTasksMenu(event) {
    if (event) event.stopPropagation();

    if (TasksState.isOpen) {
        closeTasksMenu();
    } else {
        openTasksMenu();
    }
}

function openTasksMenu() {
    const menu = document.getElementById('tasks-menu');
    if (!menu) return;

    menu.classList.remove('hidden');
    TasksState.isOpen = true;

    // تحديث فوري
    refreshTaskSummary();

    if (typeof refreshIcons === 'function') refreshIcons();
}

function closeTasksMenu() {
    const menu = document.getElementById('tasks-menu');
    if (!menu) return;

    menu.classList.add('hidden');
    TasksState.isOpen = false;
}


// ============================================================
// 🚫 إلغاء مهمة
// ============================================================

async function cancelTask(taskId) {
    if (!confirm('هل تريد إلغاء هذه المهمة؟')) return;

    try {
        const data = await apiFetch(`/api/tasks/${taskId}/cancel`, {
            method: 'POST',
        });

        if (data.success) {
            showToast('تم إلغاء المهمة', 'success', null, 2000);
            refreshTaskSummary();
        } else {
            showToast(data.error || 'فشل الإلغاء', 'error');
        }

    } catch (err) {
        showToast('فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🔔 إشعارات الاكتمال
// ============================================================

async function checkCompletedNotifications(summary) {
    // نعرض التنبيه عند انتقال المهمة إلى حالة نهائية مرة واحدة فقط،
    // ونحفظ المعرفات عبر التنقل وإعادة تحميل الصفحة.
    try {
        const data = await apiFetch('/api/tasks?active_only=false&limit=200');
        if (!data.success) return;

        const firstSnapshot = !TasksState.hasLoadedTaskSnapshot;
        const previousPollAt = TasksState.lastTaskPollAt;

        for (const task of data.tasks) {
            const taskId = String(task.id);
            const isActive = task.status === 'pending' || task.status === 'running';
            if (isActive) {
                TasksState.activeCache.add(taskId);
                continue;
            }

            if (TasksState.completedCache.has(taskId)) {
                TasksState.activeCache.delete(taskId);
                continue;
            }

            const finished = new Date(task.finished_at);
            const finishedAt = finished.getTime();
            const wasKnownActive = TasksState.activeCache.has(taskId);
            const finishedSinceLastPoll = !firstSnapshot
                && Number.isFinite(finishedAt)
                && finishedAt >= previousPollAt;

            // عند أول تحميل: تجاهل المهام المنتهية مسبقاً، إلا إذا كنا
            // قد شاهدناها نشطة في صفحة سابقة ولم نعرض إشعار نهايتها بعد.
            if (wasKnownActive || finishedSinceLastPoll) {
                if (task.status === 'completed') {
                    showToast(task.title, 'success', '✅ اكتملت المهمة', 4000);
                } else if (task.status === 'failed') {
                    showToast(task.error || 'حدث خطأ', 'error', `❌ فشلت: ${task.title}`, 5000);
                } else if (task.status === 'cancelled') {
                    showToast(task.title, 'warning', '🚫 أُلغيت المهمة', 3000);
                }
            }

            TasksState.completedCache.add(taskId);
            TasksState.activeCache.delete(taskId);
        }

        TasksState.hasLoadedTaskSnapshot = true;
        TasksState.lastTaskPollAt = Date.now();
        try {
            localStorage.setItem(TASK_NOTIFIED_STORAGE_KEY,
                JSON.stringify(Array.from(TasksState.completedCache).slice(-500)));
            localStorage.setItem(TASK_ACTIVE_STORAGE_KEY,
                JSON.stringify(Array.from(TasksState.activeCache).slice(-200)));
            localStorage.setItem(TASK_LAST_POLL_STORAGE_KEY,
                String(TasksState.lastTaskPollAt));
        } catch (storageError) {
            // يبقى منع التكرار فعالاً ضمن الصفحة الحالية حتى لو تعذر التخزين.
        }
    } catch (err) {
        // silent
    }
}


// ============================================================
// 🎬 التهيئة عند تحميل الصفحة
// ============================================================

document.addEventListener('DOMContentLoaded', () => {
    // نُهيّئ فقط إذا كنا مسجّلين
    if (window.MIZPLEX && window.MIZPLEX.authenticated) {
        initTasks();
    }
});


// ============================================================
// 📤 تصدير
// ============================================================

window.TasksState = TasksState;
window.initTasks = initTasks;
window.refreshTaskSummary = refreshTaskSummary;
window.toggleTasksMenu = toggleTasksMenu;
window.openTasksMenu = openTasksMenu;
window.closeTasksMenu = closeTasksMenu;
window.cancelTask = cancelTask;
window.syncMetadataProgressBar = syncMetadataProgressBar;
