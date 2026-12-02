/* ============================================================
   🎨 MizPlex — JavaScript العام
   ============================================================
   مسؤول عن:
   - Toast notifications
   - Loading overlay
   - Sidebar toggle
   - دوال مساعدة (fetch, escapeHtml, formatDate)
   - نسخ للحافظة
   - Keyboard shortcuts
   - Global API wrapper
   ============================================================ */

'use strict';

// ============================================================
// 🌐 الحالة العامة
// ============================================================
const MizPlex = {
    version: (window.MIZPLEX && window.MIZPLEX.version) || '1.0.0',
    authenticated: (window.MIZPLEX && window.MIZPLEX.authenticated) || false,
    username: (window.MIZPLEX && window.MIZPLEX.username) || '',
    toastTimeout: 4000,
    maxToasts: 5,
};


// ============================================================
// 🍞 Toast Notifications
// ============================================================

/**
 * إظهار إشعار منبثق.
 * @param {string} message - النص الرئيسي
 * @param {string} type - 'success' | 'error' | 'warning' | 'info'
 * @param {string} title - عنوان اختياري
 * @param {number} duration - مدة العرض (ms)
 */
function showToast(message, type = 'info', title = null, duration = null) {
    const container = document.getElementById('toast-container');
    if (!container) {
        console.warn('Toast container غير موجود');
        return;
    }

    // حد أقصى من الإشعارات
    while (container.children.length >= MizPlex.maxToasts) {
        container.firstChild.remove();
    }

    // الأيقونات حسب النوع
    const icons = {
        success: 'check-circle',
        error: 'x-circle',
        warning: 'alert-triangle',
        info: 'info',
    };

    const titles = {
        success: 'نجاح',
        error: 'خطأ',
        warning: 'تنبيه',
        info: 'معلومة',
    };

    const iconName = icons[type] || 'info';
    const defaultTitle = titles[type] || 'معلومة';
    const finalTitle = title || defaultTitle;

    // بناء الإشعار
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.setAttribute('role', 'alert');
    toast.innerHTML = `
        <i data-lucide="${iconName}" class="toast-icon"></i>
        <div class="toast-content">
            <div class="toast-title">${escapeHtml(finalTitle)}</div>
            <div class="toast-message">${escapeHtml(message)}</div>
        </div>
        <button type="button" class="toast-close" aria-label="إغلاق">
            <i data-lucide="x" class="w-4 h-4"></i>
        </button>
    `;

    // زر الإغلاق
    toast.querySelector('.toast-close').addEventListener('click', () => {
        removeToast(toast);
    });

    container.appendChild(toast);

    // تفعيل الأيقونات
    if (typeof lucide !== 'undefined') {
        lucide.createIcons();
    }

    // إزالة تلقائية
    const timeout = duration || MizPlex.toastTimeout;
    setTimeout(() => removeToast(toast), timeout);
}

function removeToast(toast) {
    if (!toast || !toast.parentNode) return;
    toast.classList.add('removing');
    setTimeout(() => toast.remove(), 300);
}


// ============================================================
// ⏳ Loading Overlay
// ============================================================

/**
 * إظهار شاشة التحميل.
 * @param {string} text - النص المعروض
 */
function showLoading(text = 'جاري التحميل...') {
    const overlay = document.getElementById('loading-overlay');
    const textEl = document.getElementById('loading-text');

    if (overlay) {
        overlay.classList.remove('hidden');
        if (textEl) textEl.textContent = text;
    }
}

/**
 * إخفاء شاشة التحميل.
 */
function hideLoading() {
    const overlay = document.getElementById('loading-overlay');
    if (overlay) {
        overlay.classList.add('hidden');
    }
}


// ============================================================
// 🔗 Fetch Wrapper موحّد
// ============================================================

/**
 * طلب HTTP موحّد مع معالجة الأخطاء.
 *
 * ملاحظة: لا نستخدم spread على headers لتجنب فقدان Content-Type.
 *
 * @param {string} url - المسار
 * @param {object} options - خيارات fetch
 * @returns {Promise<object>} البيانات المُعادَة
 */
async function apiFetch(url, options = {}) {
    // بناء الإعدادات بشكل آمن (لا نستخدم spread على headers)
    const config = {
        method: options.method || 'GET',
        credentials: 'same-origin',
        headers: {
            'Accept': 'application/json',
        },
    };

    // دمج headers إضافية إن وُجدت
    if (options.headers) {
        Object.assign(config.headers, options.headers);
    }

    // معالجة body
    if (options.body !== undefined && options.body !== null) {
        if (typeof options.body === 'object' && !(options.body instanceof FormData)) {
            config.headers['Content-Type'] = 'application/json';
            config.body = JSON.stringify(options.body);
        } else {
            config.body = options.body;
        }
    }

    try {
        const response = await fetch(url, config);

        // معالجة 401
        if (response.status === 401) {
            showToast('انتهت الجلسة — يرجى تسجيل الدخول مجدداً', 'warning');
            setTimeout(() => {
                window.location.href = '/login';
            }, 1500);
            throw new Error('UNAUTHORIZED');
        }

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || `HTTP ${response.status}`);
        }

        return data;

    } catch (err) {
        if (err.message !== 'UNAUTHORIZED') {
            console.error(`API Error [${url}]:`, err);
        }
        throw err;
    }
}


// ============================================================
// 📱 Sidebar Toggle (للجوال)
// ============================================================

function toggleSidebar() {
    const sidebar = document.getElementById('sidebar');
    if (!sidebar) return;

    sidebar.classList.toggle('open');
}

function closeSidebar() {
    const sidebar = document.getElementById('sidebar');
    if (sidebar) sidebar.classList.remove('open');
}

// إغلاق القائمة عند النقر خارجها (جوال)
document.addEventListener('click', (e) => {
    if (window.innerWidth > 768) return;

    const sidebar = document.getElementById('sidebar');
    if (!sidebar || !sidebar.classList.contains('open')) return;

    const isClickInsideSidebar = sidebar.contains(e.target);
    const isClickOnToggle = e.target.closest('button[onclick*="toggleSidebar"]');

    if (!isClickInsideSidebar && !isClickOnToggle) {
        closeSidebar();
    }
});


// ============================================================
// 📚 قائمة المكتبة المنسدلة
// ============================================================

/**
 * فتح/إغلاق قائمة مكتبة.
 * @param {HTMLElement} btn - الزر المضغوط
 * @param {number} libraryId - معرّف المكتبة
 */
function toggleLibraryMenu(btn, libraryId) {
    const menu = document.getElementById(`library-menu-${libraryId}`);
    if (!menu) return;

    // إغلاق كل القوائم الأخرى
    document.querySelectorAll('[id^="library-menu-"]').forEach(m => {
        if (m.id !== `library-menu-${libraryId}`) {
            m.classList.add('hidden');
        }
    });

    // تبديل القائمة الحالية
    menu.classList.toggle('hidden');

    // تفعيل الأيقونات
    if (typeof lucide !== 'undefined') {
        lucide.createIcons();
    }
}

// إغلاق القوائم عند النقر خارجها
document.addEventListener('click', (e) => {
    const isMenuClick = e.target.closest('[id^="library-menu-"]');
    const isButtonClick = e.target.closest('button[onclick*="toggleLibraryMenu"]');

    if (!isMenuClick && !isButtonClick) {
        document.querySelectorAll('[id^="library-menu-"]').forEach(m => {
            m.classList.add('hidden');
        });
    }
});


// ============================================================
// 🔄 مسح كل المكتبات
// ============================================================

async function triggerFullScan(event) {
    if (event) event.preventDefault();

    if (!confirm('هل تريد بدء مسح ضوئي لكل المكتبات؟\nقد يستغرق هذا بعض الوقت.')) {
        return;
    }

    showLoading('جاري مسح كل المكتبات...');

    try {
        const data = await apiFetch('/api/system/scan', {
            method: 'POST',
            body: {},
        });

        hideLoading();

        if (data.success) {
            const total = data.result?.total_media || 0;
            showToast(`اكتمل المسح — ${total} عنصر جديد`, 'success');
            setTimeout(() => window.location.reload(), 1000);
        } else {
            showToast(data.error || 'فشل المسح', 'error');
        }

    } catch (err) {
        hideLoading();
        showToast('فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🧰 دوال مساعدة
// ============================================================

/**
 * تنظيف النص من HTML (حماية XSS).
 */
function escapeHtml(text) {
    if (text === null || text === undefined) return '';
    const div = document.createElement('div');
    div.textContent = String(text);
    return div.innerHTML;
}

/**
 * تنسيق حجم البايت.
 */
function formatSize(bytes) {
    if (!bytes || bytes === 0) return '0 ب';

    const units = ['ب', 'ك.ب', 'م.ب', 'ج.ب', 'ت.ب'];
    let size = bytes;
    let i = 0;

    while (size >= 1024 && i < units.length - 1) {
        size /= 1024;
        i++;
    }

    return `${size.toFixed(2)} ${units[i]}`;
}

/**
 * تنسيق التاريخ بشكل نسبي.
 */
function formatRelativeDate(dateValue) {
    if (!dateValue) return '';

    try {
        const dt = new Date(String(dateValue).replace(' ', 'T'));
        const now = new Date();
        const diff = Math.floor((now - dt) / 1000);

        if (diff < 60) return 'الآن';
        if (diff < 3600) return `منذ ${Math.floor(diff / 60)} دقيقة`;
        if (diff < 86400) return `منذ ${Math.floor(diff / 3600)} ساعة`;
        if (diff < 604800) return `منذ ${Math.floor(diff / 86400)} يوم`;
        if (diff < 2592000) return `منذ ${Math.floor(diff / 604800)} أسبوع`;

        return dt.toLocaleDateString('ar-EG');

    } catch {
        return String(dateValue);
    }
}

/**
 * تنسيق الرقم بفواصل الآلاف.
 */
function formatNumber(num) {
    if (num === null || num === undefined) return '0';
    return Number(num).toLocaleString('ar-EG');
}

/**
 * نسخ نص للحافظة.
 */
async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        showToast('تم النسخ', 'success', null, 2000);
        return true;
    } catch {
        // fallback
        const textarea = document.createElement('textarea');
        textarea.value = text;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        try {
            document.execCommand('copy');
            showToast('تم النسخ', 'success', null, 2000);
        } catch {
            showToast('فشل النسخ', 'error');
        }
        textarea.remove();
    }
}

/**
 * تأخير التنفيذ (Debounce).
 */
function debounce(fn, delay = 250) {
    let timer;
    return function (...args) {
        clearTimeout(timer);
        timer = setTimeout(() => fn.apply(this, args), delay);
    };
}

/**
 * إعادة تفعيل أيقونات Lucide.
 */
function refreshIcons() {
    if (typeof lucide !== 'undefined') {
        lucide.createIcons();
    }
}


// ============================================================
// ⌨️ اختصارات لوحة المفاتيح
// ============================================================

document.addEventListener('keydown', (e) => {
    // Ctrl/Cmd + K → بحث سريع
    if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        const searchInput = document.getElementById('search-input');
        if (searchInput) {
            searchInput.focus();
            searchInput.select();
        }
    }

    // ESC → إغلاق كل النوافذ المفتوحة
    if (e.key === 'Escape') {
        document.querySelectorAll('[id^="library-menu-"]').forEach(m => {
            m.classList.add('hidden');
        });

        if (typeof closeBrowseModal === 'function') {
            const modal = document.getElementById('browse-modal');
            if (modal && !modal.classList.contains('hidden')) {
                closeBrowseModal();
            }
        }
    }
});


// ============================================================
// 🖼️ معالجة أخطاء الصور
// ============================================================

document.addEventListener('error', (e) => {
    if (e.target.tagName === 'IMG') {
        const img = e.target;
        if (img.dataset.fallbackApplied) return;
        img.dataset.fallbackApplied = 'true';

        const src = img.src || '';
        if (src.includes('actor')) {
            img.src = '/static/img/placeholder_actor.svg';
        } else {
            img.src = '/static/img/placeholder_poster.svg';
        }
    }
}, true);


// ============================================================
// 🚀 التهيئة عند تحميل الصفحة
// ============================================================

document.addEventListener('DOMContentLoaded', () => {
    refreshIcons();

    // تحية ترحيبية عند أول زيارة
    if (MizPlex.authenticated && sessionStorage.getItem('mizplex_welcomed') !== '1') {
        sessionStorage.setItem('mizplex_welcomed', '1');
        setTimeout(() => {
            showToast(`مرحباً بك في MizPlex، ${MizPlex.username || 'صديقي'}`, 'info', null, 3000);
        }, 500);
    }
});


// ============================================================
// 📤 تصدير للاستخدام العام
// ============================================================

window.MizPlex = MizPlex;
window.showToast = showToast;
window.showLoading = showLoading;
window.hideLoading = hideLoading;
window.apiFetch = apiFetch;
window.toggleSidebar = toggleSidebar;
window.closeSidebar = closeSidebar;
window.toggleLibraryMenu = toggleLibraryMenu;
window.triggerFullScan = triggerFullScan;
window.escapeHtml = escapeHtml;
window.formatSize = formatSize;
window.formatRelativeDate = formatRelativeDate;
window.formatNumber = formatNumber;
window.copyToClipboard = copyToClipboard;
window.debounce = debounce;
window.refreshIcons = refreshIcons;
