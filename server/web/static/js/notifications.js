/* ============================================================
   🔔 MizPlex — الإشعارات (JS) v2.1
   ============================================================
   - تحميل الإشعارات
   - تحديث Badge
   - قائمة منسدلة
   - تعليم كمقروء
   - تحديث تلقائي

   ✅ الإصدار 2.1:
   - 🆕 clearAllNotifications() — منطق مزدوج (device/global)
   - 🆕 إصلاح 400 Bad Request في Dashboard
   - 🆕 Toast يعرض رسالة مختلفة حسب mode
   - 🆕 reload بعد الحذف للتأكد من التزامن مع DB

   ✅ الإصدار 2.0:
   - 🆕 إصلاح `formatRelativeTime` (إضافة Z → UTC)
   - 🆕 تحسين تنسيق الوقت
   - 🆕 Hover effect لزر الحذف
   ============================================================ */

'use strict';


// ============================================================
// 🌐 الحالة
// ============================================================

const NotificationsState = {
    notifications: [],
    unreadCount: 0,
    isOpen: false,
    lastLoad: null,
    refreshInterval: null,
    refreshDelay: 30000,        // 30 ثانية
    maxNotifications: 20,
};


// ============================================================
// 🚀 التهيئة
// ============================================================

function initNotifications() {
    loadNotifications();
    startAutoRefresh();

    document.addEventListener('click', (e) => {
        const btn = document.getElementById('notifications-btn');
        const container = document.getElementById('notifications-container');

        if (!container) return;

        if (NotificationsState.isOpen &&
            !container.contains(e.target)) {
            closeNotificationsMenu();
        }
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && NotificationsState.isOpen) {
            closeNotificationsMenu();
        }
    });
}


function startAutoRefresh() {
    stopAutoRefresh();
    NotificationsState.refreshInterval = setInterval(() => {
        if (!NotificationsState.isOpen) {
            loadNotifications();
        }
    }, NotificationsState.refreshDelay);
}


function stopAutoRefresh() {
    if (NotificationsState.refreshInterval) {
        clearInterval(NotificationsState.refreshInterval);
        NotificationsState.refreshInterval = null;
    }
}


// ============================================================
// 📥 تحميل الإشعارات
// ============================================================

async function loadNotifications() {
    try {
        const data = await apiFetch(
            `/api/notifications?limit=${NotificationsState.maxNotifications}`
        );

        if (!data.success) return;

        NotificationsState.notifications = data.notifications || [];
        NotificationsState.unreadCount = data.unread_count || 0;
        NotificationsState.lastLoad = new Date();

        updateBadge();
        renderMenu();

    } catch (err) {
        // silent
    }
}


// ============================================================
// 🔢 تحديث Badge
// ============================================================

function updateBadge() {
    const badge = document.getElementById('notifications-badge');
    if (!badge) return;

    const count = NotificationsState.unreadCount;

    if (count > 0) {
        badge.textContent = count > 99 ? '99+' : String(count);
        badge.classList.remove('hidden');
        badge.style.display = 'flex';
    } else {
        badge.classList.add('hidden');
        badge.style.display = 'none';
    }
}


// ============================================================
// 🎨 بناء القائمة
// ============================================================

function renderMenu() {
    const menu = document.getElementById('notifications-menu');
    if (!menu) return;

    const notifications = NotificationsState.notifications;
    const unreadCount = NotificationsState.unreadCount;

    // رأس القائمة
    let html = `
        <div class="p-4 border-b border-plex-border bg-plex-bg/40 flex items-center justify-between">
            <div class="flex items-center gap-2">
                <i data-lucide="bell" class="w-4 h-4 text-plex-yellow"></i>
                <h3 class="font-bold text-sm">الإشعارات</h3>
                ${unreadCount > 0 ? `
                    <span class="text-xs px-2 py-0.5 rounded-full bg-red-500/20 text-red-400 font-bold">
                        ${unreadCount} جديد
                    </span>
                ` : ''}
            </div>

            <div class="flex items-center gap-1">
                ${unreadCount > 0 ? `
                    <button type="button"
                            onclick="markAllAsRead(event)"
                            class="text-xs text-plex-muted hover:text-plex-yellow transition px-2 py-1 rounded"
                            title="تعليم الكل كمقروء">
                        <i data-lucide="check-check" class="w-4 h-4"></i>
                    </button>
                ` : ''}

                <button type="button"
                        onclick="closeNotificationsMenu()"
                        class="text-plex-muted hover:text-plex-text transition p-1 rounded">
                    <i data-lucide="x" class="w-4 h-4"></i>
                </button>
            </div>
        </div>
    `;

    // محتوى القائمة
    if (notifications.length === 0) {
        html += `
            <div class="py-12 text-center text-plex-muted">
                <div class="w-16 h-16 mx-auto mb-3 rounded-full bg-plex-hover flex items-center justify-center">
                    <i data-lucide="bell-off" class="w-8 h-8 opacity-50"></i>
                </div>
                <p class="text-sm mb-1">لا توجد إشعارات</p>
                <p class="text-xs">ستظهر هنا عند إضافة وسائط جديدة</p>
            </div>
        `;
    } else {
        html += `<div class="overflow-y-auto" style="max-height: 400px;">`;

        notifications.forEach((notif, idx) => {
            html += renderNotificationItem(notif, idx);
        });

        html += `</div>`;
    }

    // تذييل القائمة
    if (notifications.length > 0) {
        html += `
            <div class="p-3 border-t border-plex-border bg-plex-bg/40 text-center">
                <button type="button"
                        onclick="clearAllNotifications(event)"
                        class="text-xs text-red-400 hover:text-red-300 transition flex items-center gap-1 mx-auto px-3 py-1.5 rounded hover:bg-red-900/20">
                    <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                    حذف كل الإشعارات
                </button>
            </div>
        `;
    }

    menu.innerHTML = html;

    if (typeof refreshIcons === 'function') {
        refreshIcons();
    }
}


// ============================================================
// 🎨 بناء عنصر إشعار واحد
// ============================================================

function renderNotificationItem(notif, idx) {
    const isUnread = notif.is_read === 0;
    const time = formatRelativeTime(notif.created_at);

    const iconMap = {
        'new_movie': 'film',
        'new_series': 'tv',
        'new_episodes': 'play-circle',
        'mixed': 'sparkles',
    };

    const iconColorMap = {
        'new_movie': 'text-plex-yellow',
        'new_series': 'text-blue-400',
        'new_episodes': 'text-green-400',
        'mixed': 'text-purple-400',
    };

    const icon = iconMap[notif.notification_type] || 'bell';
    const iconColor = iconColorMap[notif.notification_type] || 'text-plex-yellow';

    const typeBadge = notif.library_type === 'movie'
        ? `<span class="text-xs px-1.5 py-0.5 rounded bg-plex-yellow/10 text-plex-yellow">أفلام</span>`
        : `<span class="text-xs px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-400">مسلسلات</span>`;

    const bodyHtml = (notif.body || '')
        .split('\n')
        .map(line => `<div class="truncate">${escapeHtml(line)}</div>`)
        .join('');

    return `
        <div class="notif-item group ${isUnread ? 'unread' : ''}"
             onclick="markAsRead(${notif.id}, event)">

            <div class="flex items-start gap-3">

                <div class="w-10 h-10 rounded-lg bg-plex-hover flex items-center justify-center flex-shrink-0 mt-0.5">
                    <i data-lucide="${icon}" class="w-5 h-5 ${iconColor}"></i>
                </div>

                <div class="flex-1 min-w-0">

                    <div class="flex items-center gap-2 mb-1">
                        <h4 class="font-bold text-sm truncate">${escapeHtml(notif.title)}</h4>
                        ${isUnread ? `
                            <span class="w-2 h-2 rounded-full bg-red-500 flex-shrink-0" title="جديد"></span>
                        ` : ''}
                    </div>

                    <div class="text-xs text-plex-muted leading-relaxed mb-2">
                        ${bodyHtml}
                    </div>

                    <div class="flex items-center gap-2 text-xs text-plex-muted">
                        <i data-lucide="clock" class="w-3 h-3"></i>
                        <span>${time}</span>

                        ${notif.library_name ? `
                            <span class="text-plex-border">•</span>
                            ${typeBadge}
                            <span class="truncate">${escapeHtml(notif.library_name)}</span>
                        ` : ''}
                    </div>

                </div>

                <button type="button"
                        onclick="deleteNotification(${notif.id}, event)"
                        class="p-1.5 rounded hover:bg-red-900/30 text-plex-muted hover:text-red-400 transition opacity-0 group-hover:opacity-100 flex-shrink-0"
                        title="حذف">
                    <i data-lucide="x" class="w-3.5 h-3.5"></i>
                </button>

            </div>
        </div>
    `;
}


// ============================================================
// 🪟 فتح/إغلاق القائمة
// ============================================================

function toggleNotificationsMenu(event) {
    if (event) {
        event.stopPropagation();
    }

    if (NotificationsState.isOpen) {
        closeNotificationsMenu();
    } else {
        openNotificationsMenu();
    }
}


function openNotificationsMenu() {
    const menu = document.getElementById('notifications-menu');
    if (!menu) return;

    menu.classList.remove('hidden');
    NotificationsState.isOpen = true;

    loadNotifications();

    if (typeof refreshIcons === 'function') {
        refreshIcons();
    }
}


function closeNotificationsMenu() {
    const menu = document.getElementById('notifications-menu');
    if (!menu) return;

    menu.classList.add('hidden');
    NotificationsState.isOpen = false;
}


// ============================================================
// ✅ تعليم كمقروء
// ============================================================

async function markAsRead(notificationId, event) {
    if (event) {
        event.stopPropagation();
    }

    const notif = NotificationsState.notifications.find(n => n.id === notificationId);
    if (!notif || notif.is_read === 1) return;

    notif.is_read = 1;
    NotificationsState.unreadCount = Math.max(0, NotificationsState.unreadCount - 1);

    updateBadge();
    renderMenu();

    try {
        await apiFetch(`/api/notifications/${notificationId}/read`, {
            method: 'POST',
        });
    } catch (err) {
        // silent
    }
}


async function markAllAsRead(event) {
    if (event) {
        event.stopPropagation();
    }

    const count = NotificationsState.unreadCount;
    if (count === 0) return;

    NotificationsState.notifications.forEach(n => n.is_read = 1);
    NotificationsState.unreadCount = 0;

    updateBadge();
    renderMenu();

    if (typeof showToast === 'function') {
        showToast(`تم تعليم ${count} إشعار كمقروء`, 'success', null, 2000);
    }

    try {
        await apiFetch('/api/notifications/read-all', { method: 'POST' });
    } catch (err) {
        // silent
    }
}


// ============================================================
// 🗑️ حذف
// ============================================================

async function deleteNotification(notificationId, event) {
    if (event) {
        event.stopPropagation();
    }

    const notif = NotificationsState.notifications.find(n => n.id === notificationId);
    if (!notif) return;

    if (notif.is_read === 0) {
        NotificationsState.unreadCount = Math.max(0, NotificationsState.unreadCount - 1);
    }

    NotificationsState.notifications = NotificationsState.notifications.filter(
        n => n.id !== notificationId
    );

    updateBadge();
    renderMenu();

    try {
        await apiFetch(`/api/notifications/${notificationId}`, {
            method: 'DELETE',
        });
    } catch (err) {
        // silent
    }
}


// ============================================================
// 🆕 v2.1: حذف كل الإشعارات — منطق مزدوج
// ============================================================

async function clearAllNotifications(event) {
    if (event) {
        event.stopPropagation();
    }

    const confirmed = confirm(
        '🗑️ حذف كل الإشعارات\n\n' +
        'سيتم حذف جميع الإشعارات.\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    // 🆕 احفظ الحالة القديمة للـ rollback
    const oldNotifications = [...NotificationsState.notifications];
    const oldUnreadCount = NotificationsState.unreadCount;

    // تحديث متفائل (Optimistic UI)
    NotificationsState.notifications = [];
    NotificationsState.unreadCount = 0;

    updateBadge();
    renderMenu();

    try {
        // 🆕 v2.1: لا نُرسل device_id → السيرفر سيحذف نهائياً
        // (Dashboard = admin، يحتاج حذف نهائي)
        const response = await apiFetch('/api/notifications/clear', {
            method: 'DELETE',
        });

        if (response && response.success) {
            const mode = response.mode || 'global';
            const count = response.count || 0;

            let message;
            if (mode === 'global') {
                message = `تم حذف ${count} إشعار نهائياً`;
            } else {
                message = `تم إخفاء ${count} إشعار`;
            }

            if (typeof showToast === 'function') {
                showToast(message, 'success', null, 2000);
            }

            // 🆕 v2.1: أعد التحميل للتأكد من التزامن مع DB
            setTimeout(() => {
                loadNotifications();
            }, 500);

        } else {
            // فشل → rollback
            NotificationsState.notifications = oldNotifications;
            NotificationsState.unreadCount = oldUnreadCount;
            updateBadge();
            renderMenu();

            if (typeof showToast === 'function') {
                showToast(
                    (response && response.error) || 'فشل الحذف',
                    'error',
                    null,
                    3000
                );
            }
        }

    } catch (err) {
        // فشل الشبكة → rollback
        NotificationsState.notifications = oldNotifications;
        NotificationsState.unreadCount = oldUnreadCount;
        updateBadge();
        renderMenu();

        if (typeof showToast === 'function') {
            showToast('فشل الاتصال بالسيرفر', 'error', null, 3000);
        }
    }
}


// ============================================================
// 🧰 أدوات
// ============================================================

/**
 * ✅ v2.0: تنسيق الوقت النسبي — مع إصلاح UTC
 *
 * يقبل: "2026-09-17 10:51:59" (من DB، بتوقيت UTC)
 * يُعيد: "منذ 24 د" أو "منذ ساعتين" أو "منذ 3 أيام"
 */
function formatRelativeTime(dateValue) {
    if (!dateValue) return '—';

    try {
        // ✅ v2.0: أضف Z لإعلام JS أن الوقت UTC
        let isoStr = String(dateValue);

        // إذا كان "2026-09-17 10:51:59" → "2026-09-17T10:51:59Z"
        if (!isoStr.includes('T')) {
            isoStr = isoStr.replace(' ', 'T');
        }

        // إذا لم ينتهي بـ Z أو timezone → أضف Z
        if (!isoStr.endsWith('Z') &&
            !isoStr.match(/[+-]\d{2}:?\d{2}$/)) {
            isoStr += 'Z';
        }

        const dt = new Date(isoStr);
        const now = new Date();

        // ✅ إذا فشل التحويل
        if (isNaN(dt.getTime())) {
            return String(dateValue);
        }

        const diff = Math.floor((now.getTime() - dt.getTime()) / 1000);

        // ✅ مستقبلي → "الآن"
        if (diff < 0) return 'الآن';

        if (diff < 10) return 'الآن';
        if (diff < 60) return `منذ ${diff} ث`;
        if (diff < 3600) return `منذ ${Math.floor(diff / 60)} د`;
        if (diff < 86400) return `منذ ${Math.floor(diff / 3600)} س`;
        if (diff < 604800) return `منذ ${Math.floor(diff / 86400)} يوم`;
        if (diff < 2592000) return `منذ ${Math.floor(diff / 604800)} أسبوع`;
        if (diff < 31536000) return `منذ ${Math.floor(diff / 2592000)} شهر`;

        return `منذ ${Math.floor(diff / 31536000)} سنة`;

    } catch (e) {
        return String(dateValue);
    }
}


function escapeHtml(text) {
    if (text === null || text === undefined) return '';
    const div = document.createElement('div');
    div.textContent = String(text);
    return div.innerHTML;
}


// ============================================================
// 🎬 التهيئة
// ============================================================

document.addEventListener('DOMContentLoaded', () => {
    if (window.MIZPLEX && window.MIZPLEX.authenticated) {
        initNotifications();
    }
});


// ============================================================
// 📤 تصدير
// ============================================================

window.NotificationsState = NotificationsState;
window.initNotifications = initNotifications;
window.loadNotifications = loadNotifications;
window.toggleNotificationsMenu = toggleNotificationsMenu;
window.openNotificationsMenu = openNotificationsMenu;
window.closeNotificationsMenu = closeNotificationsMenu;
window.markAsRead = markAsRead;
window.markAllAsRead = markAllAsRead;
window.deleteNotification = deleteNotification;
window.clearAllNotifications = clearAllNotifications;
window.updateBadge = updateBadge;
window.renderMenu = renderMenu;
window.formatRelativeTime = formatRelativeTime;