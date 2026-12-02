/* ============================================================
   📂 MizPlex — JavaScript نافذة تصفح السيرفر
   ============================================================
   مسؤول عن:
   - فتح/إغلاق نافذة التصفح
   - تصفح مجلدات السيرفر
   - التنقل بين المجلدات
   - عرض الجذور المسموحة
   - اختيار مجلد وإضافة مكتبة
   - معاينة (validate) قبل الإضافة
   ============================================================ */

'use strict';

// ============================================================
// 🌐 حالة التصفح
// ============================================================
const BrowseState = {
    currentPath: '',
    parentPath: null,
    folders: [],
    allowedRoots: [],
    selectedPath: null,
    selectedType: null,
    isLoading: false,
    addFormVisible: false,
};


// ============================================================
// 🪟 فتح/إغلاق النافذة
// ============================================================

/**
 * فتح نافذة التصفح.
 */
function openBrowseModal() {
    const modal = document.getElementById('browse-modal');
    if (!modal) return;

    // إعادة تعيين الحالة
    BrowseState.currentPath = '';
    BrowseState.parentPath = null;
    BrowseState.folders = [];
    BrowseState.selectedPath = null;
    BrowseState.selectedType = null;
    BrowseState.addFormVisible = false;

    // إخفاء/إظهار العناصر
    resetBrowseUI();

    // إظهار النافذة
    modal.classList.remove('hidden');
    document.body.style.overflow = 'hidden';

    // تحميل الجذور ثم المجلد الافتراضي
    loadAllowedRoots();
    loadFolder('');

    // تفعيل الأيقونات
    if (typeof refreshIcons === 'function') {
        refreshIcons();
    }
}

/**
 * إغلاق نافذة التصفح.
 */
function closeBrowseModal() {
    const modal = document.getElementById('browse-modal');
    if (!modal) return;

    modal.classList.add('hidden');
    document.body.style.overflow = '';
}

/**
 * الإغلاق عند النقر على الـ overlay.
 */
function closeBrowseModalOnOverlay(event) {
    if (event.target.id === 'browse-modal') {
        closeBrowseModal();
    }
}

/**
 * إعادة تعيين عناصر الواجهة.
 */
function resetBrowseUI() {
    document.getElementById('browse-loading')?.classList.remove('hidden');
    document.getElementById('browse-error')?.classList.add('hidden');
    document.getElementById('browse-empty')?.classList.add('hidden');
    document.getElementById('browse-folders')?.classList.add('hidden');
    document.getElementById('browse-folder-info')?.classList.add('hidden');
    document.getElementById('browse-add-form')?.classList.add('hidden');
    document.getElementById('browse-confirm-btn')?.classList.add('hidden');
    document.getElementById('browse-add-btn')?.classList.remove('hidden');

    // مسح حقول النموذج
    const nameInput = document.getElementById('new-lib-name');
    if (nameInput) nameInput.value = '';

    document.querySelectorAll('input[name="new-lib-type"]').forEach(r => {
        r.checked = false;
    });

    const autoScan = document.getElementById('new-lib-autoscan');
    if (autoScan) autoScan.checked = true;
}


// ============================================================
// 🌳 تحميل الجذور المسموحة
// ============================================================

async function loadAllowedRoots() {
    const container = document.getElementById('browse-roots');
    if (!container) return;

    try {
        const data = await apiFetch('/api/allowed_roots');

        if (data.success && data.roots) {
            BrowseState.allowedRoots = data.roots;
            renderRoots(data.roots);
        } else {
            container.innerHTML = '<span class="text-xs text-plex-muted">لا توجد جذور</span>';
        }

    } catch (err) {
        container.innerHTML = '<span class="text-xs text-red-400">فشل التحميل</span>';
    }
}

function renderRoots(roots) {
    const container = document.getElementById('browse-roots');
    if (!container) return;

    if (!roots || roots.length === 0) {
        container.innerHTML = '<span class="text-xs text-plex-muted">لا توجد جذور</span>';
        return;
    }

    const html = roots.map(root => {
        // عرض آخر جزء فقط من المسار كاسم مختصر
        const shortName = root.path.split('/').filter(Boolean).pop() || root.path;

        return `
            <button type="button"
                    onclick="navigateTo('${escapeHtml(root.path)}')"
                    class="px-3 py-1.5 rounded-lg bg-plex-hover border border-plex-border hover:border-plex-yellow/50 hover:text-plex-yellow transition text-xs flex items-center gap-1.5 flex-shrink-0"
                    title="${escapeHtml(root.path)}">
                <i data-lucide="folder" class="w-3 h-3"></i>
                <span dir="ltr">${escapeHtml(shortName)}</span>
            </button>
        `;
    }).join('');

    container.innerHTML = html;

    if (typeof refreshIcons === 'function') {
        refreshIcons();
    }
}


// ============================================================
// 📂 تحميل محتوى مجلد
// ============================================================

async function loadFolder(path) {
    if (BrowseState.isLoading) return;
    BrowseState.isLoading = true;

    // عرض حالة التحميل
    showBrowseLoading();

    try {
        const url = `/api/browse_server?path=${encodeURIComponent(path)}`;
        const data = await apiFetch(url);

        if (data.success) {
            BrowseState.currentPath = data.current_path;
            BrowseState.parentPath = data.parent_path;
            BrowseState.folders = data.folders || [];

            renderCurrentPath();
            renderFolderInfo(data.folder_info);
            renderFolders(data.folders);

            // التحقق من النوع تلقائياً
            autoDetectAndApply(data.current_path);

        } else {
            showBrowseError(data.error || 'فشل التصفح');
        }

    } catch (err) {
        showBrowseError(err.message || 'فشل الاتصال بالسيرفر');

    } finally {
        BrowseState.isLoading = false;
    }
}

/**
 * التنقل إلى مسار معيّن.
 */
function navigateTo(path) {
    loadFolder(path);
}

/**
 * الرجوع للمجلد الأب.
 */
function browseUp() {
    if (BrowseState.parentPath) {
        loadFolder(BrowseState.parentPath);
    }
}

/**
 * إعادة تحميل المجلد الحالي.
 */
function reloadCurrentFolder() {
    if (BrowseState.currentPath) {
        loadFolder(BrowseState.currentPath);
    }
}


// ============================================================
// 🎨 عرض عناصر الواجهة
// ============================================================

function showBrowseLoading() {
    document.getElementById('browse-loading')?.classList.remove('hidden');
    document.getElementById('browse-error')?.classList.add('hidden');
    document.getElementById('browse-empty')?.classList.add('hidden');
    document.getElementById('browse-folders')?.classList.add('hidden');
}

function showBrowseError(message, hint = '') {
    document.getElementById('browse-loading')?.classList.add('hidden');
    document.getElementById('browse-folders')?.classList.add('hidden');
    document.getElementById('browse-empty')?.classList.add('hidden');

    const errorEl = document.getElementById('browse-error');
    const textEl = document.getElementById('browse-error-text');
    const hintEl = document.getElementById('browse-error-hint');

    if (errorEl) errorEl.classList.remove('hidden');
    if (textEl) textEl.textContent = message;
    if (hintEl) {
        hintEl.textContent = hint || '';
        hintEl.classList.toggle('hidden', !hint);
    }

    if (typeof refreshIcons === 'function') refreshIcons();
}

function renderCurrentPath() {
    const input = document.getElementById('browse-current-path');
    if (input) input.value = BrowseState.currentPath || '';

    const backBtn = document.getElementById('browse-back-btn');
    if (backBtn) backBtn.disabled = !BrowseState.parentPath;
}

function renderFolderInfo(info) {
    if (!info) return;

    const container = document.getElementById('browse-folder-info');
    if (!container) return;

    const subEl = document.getElementById('info-subfolders');
    const vidEl = document.getElementById('info-videos');

    if (subEl) subEl.textContent = info.subfolders || 0;
    if (vidEl) vidEl.textContent = info.video_files || 0;

    container.classList.remove('hidden');
}

function renderFolders(folders) {
    const container = document.getElementById('browse-folders');
    if (!container) return;

    const loadingEl = document.getElementById('browse-loading');
    const emptyEl = document.getElementById('browse-empty');

    loadingEl?.classList.add('hidden');

    if (!folders || folders.length === 0) {
        container.classList.add('hidden');
        emptyEl?.classList.remove('hidden');
        if (typeof refreshIcons === 'function') refreshIcons();
        return;
    }

    const html = folders.map(folder => {
        const isSelected = BrowseState.selectedPath === folder.path;

        return `
            <button type="button"
                    onclick="selectFolder('${escapeHtml(folder.path)}')"
                    class="text-right w-full flex items-center gap-3 p-3 rounded-lg bg-plex-hover border ${isSelected ? 'border-plex-yellow bg-plex-yellow/10' : 'border-plex-border'} hover:border-plex-yellow/60 transition group">

                <div class="w-10 h-10 rounded-lg bg-plex-card flex items-center justify-center flex-shrink-0 group-hover:bg-plex-yellow/20 transition">
                    <i data-lucide="${isSelected ? 'check' : 'folder'}" class="w-5 h-5 ${isSelected ? 'text-plex-yellow' : 'text-plex-muted'} group-hover:text-plex-yellow transition"></i>
                </div>

                <div class="flex-1 min-w-0">
                    <div class="text-sm font-medium truncate" dir="ltr">${escapeHtml(folder.name)}</div>
                    <div class="text-xs text-plex-muted">اضغط للدخول</div>
                </div>

                <i data-lucide="chevron-left" class="w-4 h-4 text-plex-muted group-hover:text-plex-yellow transition"></i>
            </button>
        `;
    }).join('');

    container.innerHTML = html;
    container.classList.remove('hidden');
    emptyEl?.classList.add('hidden');

    if (typeof refreshIcons === 'function') refreshIcons();
}


// ============================================================
// 🎯 اختيار مجلد
// ============================================================

/**
 * اختيار المجلد الحالي (أو التنقل إليه).
 * عند الضغط على مجلد → يدخل إليه.
 * عند الضغط على "اختيار المجلد" → يُحدد المسار الحالي.
 */
function selectFolder(path) {
    // نُحدّث الاختيار
    BrowseState.selectedPath = path;

    // نُحدّث الواجهة
    renderFolders(BrowseState.folders);

    // نُظهر المعلومات
    updateSelectionInfo(path);
}

/**
 * تحديث معلومات الاختيار.
 */
async function updateSelectionInfo(path) {
    try {
        const data = await apiFetch('/api/validate_path', {
            method: 'POST',
            body: { path },
        });

        if (data.success && data.valid) {
            BrowseState.selectedType = data.info.detected_type;

            // عرض النوع المكتشف
            const typeEl = document.getElementById('info-detected-type');
            if (typeEl && data.info.detected_type) {
                const typeLabels = { movie: '🎬 فيلم', series: '📺 مسلسل' };
                typeEl.textContent = typeLabels[data.info.detected_type] || '';
                typeEl.classList.remove('hidden');
            } else if (typeEl) {
                typeEl.classList.add('hidden');
            }

            // تحديث إحصائيات المجلد
            const subEl = document.getElementById('info-subfolders');
            const vidEl = document.getElementById('info-videos');
            if (subEl) subEl.textContent = data.info.subfolders || 0;
            if (vidEl) vidEl.textContent = data.info.video_files || 0;

            // تعبئة حقل النوع تلقائياً
            if (data.info.detected_type) {
                const radio = document.querySelector(
                    `input[name="new-lib-type"][value="${data.info.detected_type}"]`
                );
                if (radio) radio.checked = true;
            }

            // تعبئة اسم المكتبة تلقائياً
            const nameInput = document.getElementById('new-lib-name');
            if (nameInput && !nameInput.value) {
                const folderName = path.split('/').filter(Boolean).pop() || '';
                nameInput.value = folderName;
            }
        }

    } catch (err) {
        console.warn('فشل validate_path:', err);
    }
}

/**
 * كشف النوع تلقائياً للمجلد الحالي.
 */
function autoDetectAndApply(currentPath) {
    // تحديث المسار المختار ليطابق المجلد الحالي
    BrowseState.selectedPath = currentPath;
    updateSelectionInfo(currentPath);
}


// ============================================================
// 📝 نموذج الإضافة
// ============================================================

/**
 * إظهار/إخفاء نموذج الإضافة.
 */
function toggleAddForm() {
    if (!BrowseState.selectedPath) {
        showToast('يرجى اختيار مجلد أولاً', 'warning');
        return;
    }

    BrowseState.addFormVisible = !BrowseState.addFormVisible;

    const form = document.getElementById('browse-add-form');
    const addBtn = document.getElementById('browse-add-btn');
    const confirmBtn = document.getElementById('browse-confirm-btn');

    if (BrowseState.addFormVisible) {
        form?.classList.remove('hidden');
        addBtn?.classList.add('hidden');
        confirmBtn?.classList.remove('hidden');

        // تركيز على حقل الاسم
        setTimeout(() => {
            document.getElementById('new-lib-name')?.focus();
        }, 100);
    } else {
        form?.classList.add('hidden');
        addBtn?.classList.remove('hidden');
        confirmBtn?.classList.add('hidden');
    }

    if (typeof refreshIcons === 'function') refreshIcons();
}

/**
 * تأكيد إضافة المكتبة.
 */
async function confirmAddLibrary() {
    if (!BrowseState.selectedPath) {
        showToast('لم يتم اختيار مجلد', 'error');
        return;
    }

    const nameInput = document.getElementById('new-lib-name');
    const name = (nameInput?.value || '').trim();

    if (!name) {
        showToast('يرجى إدخال اسم المكتبة', 'warning');
        nameInput?.focus();
        return;
    }

    const typeRadio = document.querySelector('input[name="new-lib-type"]:checked');
    if (!typeRadio) {
        showToast('يرجى اختيار نوع المحتوى', 'warning');
        return;
    }

    const libType = typeRadio.value;
    const autoScan = document.getElementById('new-lib-autoscan')?.checked ?? true;

    // تعطيل الزر
    const confirmBtn = document.getElementById('browse-confirm-btn');
    const confirmText = document.getElementById('browse-confirm-text');

    if (confirmBtn) confirmBtn.disabled = true;
    if (confirmText) confirmText.textContent = 'جاري الإضافة...';

    try {
        const data = await apiFetch('/api/libraries', {
            method: 'POST',
            body: {
                name,
                path: BrowseState.selectedPath,
                type: libType,
                auto_scan: autoScan,
            },
        });

        if (data.success) {
            showToast('تمت إضافة المكتبة بنجاح', 'success');
            closeBrowseModal();

            // إعادة تحميل الصفحة بعد لحظات
            setTimeout(() => window.location.reload(), 800);

        } else {
            showToast(data.error || 'فشل الإضافة', 'error');

            if (confirmBtn) confirmBtn.disabled = false;
            if (confirmText) confirmText.textContent = 'تأكيد الإضافة';
        }

    } catch (err) {
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');

        if (confirmBtn) confirmBtn.disabled = false;
        if (confirmText) confirmText.textContent = 'تأكيد الإضافة';
    }
}


// ============================================================
// 🎯 تصدير للاستخدام العام
// ============================================================

window.openBrowseModal = openBrowseModal;
window.closeBrowseModal = closeBrowseModal;
window.closeBrowseModalOnOverlay = closeBrowseModalOnOverlay;
window.navigateTo = navigateTo;
window.browseUp = browseUp;
window.reloadCurrentFolder = reloadCurrentFolder;
window.selectFolder = selectFolder;
window.toggleAddForm = toggleAddForm;
window.confirmAddLibrary = confirmAddLibrary;