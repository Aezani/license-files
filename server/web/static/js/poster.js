/* ============================================================
   🖼️ MizPlex — نظام اختيار البوستر
   ============================================================
   مسؤول عن:
   - فتح/إغلاق نافذة البوسترات
   - عرض كل الصور المتاحة
   - اختيار بوستر وتعيينه
   - حذف الصورة المخصصة
   ============================================================ */

'use strict';


// ============================================================
// 🌐 الحالة
// ============================================================

const PosterState = {
    mediaId: null,
    mediaTitle: '',
    posters: [],
    currentSource: 'tmdb',
    selectedSource: null,
    selectedPath: null,
};


// ============================================================
// 🪟 فتح/إغلاق النافذة
// ============================================================

function openPosterModal(mediaId, mediaTitle) {
    PosterState.mediaId = mediaId;
    PosterState.mediaTitle = mediaTitle || '';
    PosterState.posters = [];
    PosterState.selectedSource = null;
    PosterState.selectedPath = null;

    const modal = document.getElementById('poster-modal');
    if (!modal) return;

    document.getElementById('poster-modal-subtitle').textContent =
        `«${mediaTitle || 'الوسائط'}»`;

    showPosterSection('loading');

    modal.classList.remove('hidden');
    document.body.style.overflow = 'hidden';

    if (typeof refreshIcons === 'function') refreshIcons();

    loadPosters();
}


function closePosterModal() {
    const modal = document.getElementById('poster-modal');
    if (!modal) return;

    modal.classList.add('hidden');
    document.body.style.overflow = '';
}


function closePosterModalOnOverlay(event) {
    if (event.target.id === 'poster-modal') {
        closePosterModal();
    }
}


function showPosterSection(section) {
    const sections = ['loading', 'error', 'empty', 'grid'];

    sections.forEach(s => {
        const el = document.getElementById(`poster-${s}`);
        if (el) {
            el.classList.toggle('hidden', s !== section);
        }
    });

    if (typeof refreshIcons === 'function') refreshIcons();
}


// ============================================================
// 📥 تحميل البوسترات
// ============================================================

async function loadPosters() {
    if (!PosterState.mediaId) return;

    showPosterSection('loading');

    try {
        const data = await apiFetch(`/api/media/${PosterState.mediaId}/posters`);

        if (!data.success) {
            showPosterError(data.error || 'فشل تحميل البوسترات');
            return;
        }

        PosterState.posters = data.posters || [];
        PosterState.currentSource = data.current_source || 'tmdb';

        document.getElementById('poster-count').textContent = PosterState.posters.length;

        // زر حذف المخصصة
        const deleteBtn = document.getElementById('poster-delete-btn');
        if (deleteBtn) {
            const hasCustom = PosterState.posters.some(p => p.source === 'custom');
            deleteBtn.classList.toggle('hidden', !hasCustom);
        }

        if (PosterState.posters.length === 0) {
            showPosterSection('empty');
            return;
        }

        renderPosterGrid(PosterState.posters);
        showPosterSection('grid');

    } catch (err) {
        showPosterError(err.message || 'فشل الاتصال بالسيرفر');
    }
}


function showPosterError(message) {
    const el = document.getElementById('poster-error-text');
    if (el) el.textContent = message;
    showPosterSection('error');
}


// ============================================================
// 🎨 عرض الشبكة
// ============================================================

function renderPosterGrid(posters) {
    const grid = document.getElementById('poster-grid');
    if (!grid) return;

    grid.className = 'grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4';

    grid.innerHTML = posters.map((p, idx) => buildPosterCard(p, idx)).join('');

    if (typeof refreshIcons === 'function') refreshIcons();
}


function buildPosterCard(poster, idx) {
    const isCurrent = poster.source === PosterState.currentSource;

    // أيقونة المصدر
    const sourceIcons = {
        'tmdb': 'globe',
        'local': 'folder',
        'custom': 'upload',
    };

    const sourceLabels = {
        'tmdb': 'TMDB',
        'local': 'من المجلد',
        'custom': 'مخصصة',
    };

    const sourceColors = {
        'tmdb': 'text-blue-400',
        'local': 'text-green-400',
        'custom': 'text-purple-400',
    };

    const icon = sourceIcons[poster.source] || 'image';
    const label = sourceLabels[poster.source] || poster.source;
    const color = sourceColors[poster.source] || 'text-plex-muted';

    return `
        <div class="poster-card relative bg-plex-hover/50 border-2 rounded-xl overflow-hidden transition cursor-pointer group
                    ${isCurrent ? 'border-plex-yellow' : 'border-plex-border hover:border-plex-yellow/50'}"
             onclick="selectPoster('${poster.source}', '${escapeHtml(poster.raw_path)}', this)"
             data-source="${poster.source}"
             data-path="${escapeHtml(poster.raw_path)}">

            <!-- شارة المصدر -->
            <div class="absolute top-2 right-2 z-10 bg-black/80 backdrop-blur px-2 py-1 rounded text-xs font-bold flex items-center gap-1 ${color}">
                <i data-lucide="${icon}" class="w-3 h-3"></i>
                ${label}
            </div>

            <!-- شارة "الحالي" -->
            ${isCurrent ? `
                <div class="absolute top-2 left-2 z-10 bg-plex-yellow text-black px-2 py-1 rounded text-xs font-bold flex items-center gap-1">
                    <i data-lucide="check" class="w-3 h-3"></i>
                    الحالي
                </div>
            ` : ''}

            <!-- الصورة -->
            <div class="aspect-[2/3] bg-plex-card overflow-hidden">
                <img src="${escapeHtml(poster.path)}"
                     alt="${escapeHtml(poster.filename)}"
                     class="w-full h-full object-cover group-hover:scale-105 transition duration-300"
                     loading="lazy"
                     onerror="this.src='/static/img/placeholder_poster.svg'">
            </div>

            <!-- معلومات -->
            <div class="p-2.5 bg-plex-card">
                <div class="text-xs text-plex-muted truncate mb-1" title="${escapeHtml(poster.filename)}">
                    ${escapeHtml(poster.filename)}
                </div>
                ${poster.size_mb > 0 ? `
                    <div class="text-xs text-plex-muted">${poster.size_mb} م.ب</div>
                ` : ''}
            </div>

            <!-- Overlay عند hover -->
            <div class="absolute inset-0 bg-plex-yellow/10 opacity-0 group-hover:opacity-100 transition flex items-center justify-center pointer-events-none">
                <div class="w-14 h-14 rounded-full bg-plex-yellow flex items-center justify-center shadow-2xl">
                    <i data-lucide="${isCurrent ? 'check' : 'mouse-pointer-click'}" class="w-6 h-6 text-black"></i>
                </div>
            </div>

        </div>
    `;
}


// ============================================================
// 🎯 اختيار بوستر
// ============================================================

async function selectPoster(source, path, cardEl) {
    // إذا كان نفس البوستر الحالي
    if (source === PosterState.currentSource && !path) {
        showToast('هذا هو البوستر الحالي بالفعل', 'info', null, 2000);
        return;
    }

    // تمييز البطاقة
    document.querySelectorAll('.poster-card').forEach(el => {
        el.classList.remove('border-plex-yellow', 'ring-4', 'ring-plex-yellow/30');
    });

    if (cardEl) {
        cardEl.classList.add('border-plex-yellow', 'ring-4', 'ring-plex-yellow/30');
    }

    // تأكيد
    const sourceLabel = {
        'tmdb': 'صورة TMDB',
        'local': 'صورة محلية من المجلد',
        'custom': 'صورة مخصصة',
    }[source] || source;

    if (!confirm(`تعيين «${sourceLabel}» كبوستر؟`)) {
        return;
    }

    showLoading('جاري تعيين البوستر...');

    try {
        const data = await apiFetch(`/api/media/${PosterState.mediaId}/set_poster`, {
            method: 'POST',
            body: {
                source: source,
                path: path,
            },
        });

        hideLoading();

        if (data.success) {
            showToast('تم تعيين البوستر بنجاح', 'success');
            closePosterModal();

            // إعادة تحميل الصفحة
            setTimeout(() => {
                window.location.reload();
            }, 800);
        } else {
            showToast(data.error || 'فشل التعيين', 'error');
        }

    } catch (err) {
        hideLoading();
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🗑️ حذف الصورة المخصصة
// ============================================================

async function deleteCustomPoster() {
    if (!confirm('حذف الصورة المخصصة؟\nسيتم الرجوع إلى صورة TMDB أو الصورة المحلية.')) {
        return;
    }

    // نستخدم set_poster مع tmdb
    try {
        const data = await apiFetch(`/api/media/${PosterState.mediaId}/set_poster`, {
            method: 'POST',
            body: {
                source: 'tmdb',
                path: '',
            },
        });

        if (data.success) {
            showToast('تم حذف الصورة المخصصة', 'success');
            setTimeout(() => {
                window.location.reload();
            }, 800);
        } else {
            showToast(data.error || 'فشل الحذف', 'error');
        }

    } catch (err) {
        showToast('فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🧰 أدوات
// ============================================================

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
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            const modal = document.getElementById('poster-modal');
            if (modal && !modal.classList.contains('hidden')) {
                closePosterModal();
            }
        }
    });
});


// ============================================================
// 🆕 patch_h6: رفع + جلب من URL
// ============================================================

let posterFileSelected = null;


/**
 * التبديل بين تبويبي الرفع والرابط
 */
function switchPosterTab(tab) {
    const isUpload = tab === 'upload';

    // الأزرار
    const btnUpload = document.getElementById('poster-tab-upload');
    const btnUrl = document.getElementById('poster-tab-url');

    if (btnUpload) {
        btnUpload.className = isUpload
            ? 'poster-tab-btn px-4 py-2 rounded-lg bg-plex-yellow text-black font-bold text-sm flex items-center gap-2 transition'
            : 'poster-tab-btn px-4 py-2 rounded-lg bg-plex-hover border border-plex-border hover:border-plex-yellow/50 text-sm flex items-center gap-2 transition';
    }

    if (btnUrl) {
        btnUrl.className = !isUpload
            ? 'poster-tab-btn px-4 py-2 rounded-lg bg-plex-yellow text-black font-bold text-sm flex items-center gap-2 transition'
            : 'poster-tab-btn px-4 py-2 rounded-lg bg-plex-hover border border-plex-border hover:border-plex-yellow/50 text-sm flex items-center gap-2 transition';
    }

    // المحتوى
    const paneUpload = document.getElementById('poster-pane-upload');
    const paneUrl = document.getElementById('poster-pane-url');

    if (paneUpload) paneUpload.classList.toggle('hidden', !isUpload);
    if (paneUrl) paneUrl.classList.toggle('hidden', isUpload);

    if (typeof refreshIcons === 'function') refreshIcons();
}


/**
 * عندما يختار المستخدم ملفًا
 */
function onPosterFileSelected(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;

    // تحقق من النوع
    if (!file.type.startsWith('image/')) {
        showToast('❌ يجب أن يكون الملف صورة', 'error');
        return;
    }

    // تحقق من الحجم
    if (file.size > 20 * 1024 * 1024) {
        showToast('❌ الصورة كبيرة جدًا (الحد: 20 م.ب)', 'error');
        return;
    }

    posterFileSelected = file;

    // اعرض المعاينة
    const preview = document.getElementById('poster-file-preview');
    const thumb = document.getElementById('poster-file-thumb');
    const nameEl = document.getElementById('poster-file-name');
    const sizeEl = document.getElementById('poster-file-size');

    if (thumb) {
        const reader = new FileReader();
        reader.onload = (e) => { thumb.src = e.target.result; };
        reader.readAsDataURL(file);
    }

    if (nameEl) nameEl.textContent = file.name;
    if (sizeEl) {
        const mb = (file.size / (1024 * 1024)).toFixed(2);
        sizeEl.textContent = `${mb} م.ب`;
    }

    if (preview) preview.classList.remove('hidden');

    if (typeof refreshIcons === 'function') refreshIcons();
}


/**
 * إلغاء اختيار الملف
 */
function clearPosterFile() {
    posterFileSelected = null;

    const input = document.getElementById('poster-file-input');
    if (input) input.value = '';

    const preview = document.getElementById('poster-file-preview');
    if (preview) preview.classList.add('hidden');
}


/**
 * رفع الصورة المختارة
 */
async function submitPosterUpload() {
    if (!posterFileSelected) {
        showToast('❌ اختر صورة أولاً', 'error');
        return;
    }

    if (!PosterState.mediaId) return;

    const btn = document.getElementById('poster-upload-btn');
    const originalHTML = btn ? btn.innerHTML : '';

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<div class="spinner-sm"></div> جاري الرفع...';
    }

    try {
        const formData = new FormData();
        formData.append('file', posterFileSelected);

        const token = (window.Prefs && Prefs.getApiToken && Prefs.getApiToken())
            || localStorage.getItem('mizplex_api_token')
            || '';

        const response = await fetch(
            `/api/media/${PosterState.mediaId}/upload_poster`,
            {
                method: 'POST',
                headers: {
                    'X-API-Token': token,
                },
                body: formData,
            }
        );

        const data = await response.json();

        if (data.success) {
            showToast('✅ تم رفع البوستر بنجاح', 'success');
            closePosterModal();

            setTimeout(() => window.location.reload(), 900);
        } else {
            showToast('❌ ' + (data.error || 'فشل الرفع'), 'error');

            if (btn) {
                btn.disabled = false;
                btn.innerHTML = originalHTML;
                if (typeof refreshIcons === 'function') refreshIcons();
            }
        }

    } catch (err) {
        showToast('❌ ' + (err.message || 'فشل الاتصال'), 'error');

        if (btn) {
            btn.disabled = false;
            btn.innerHTML = originalHTML;
            if (typeof refreshIcons === 'function') refreshIcons();
        }
    }
}


/**
 * جلب الصورة من رابط URL
 */
async function submitPosterUrl() {
    const input = document.getElementById('poster-url-input');
    const url = input ? input.value.trim() : '';

    if (!url) {
        showToast('❌ ألصق رابط الصورة أولاً', 'error');
        return;
    }

    if (!url.startsWith('http://') && !url.startsWith('https://')) {
        showToast('❌ الرابط يجب أن يبدأ بـ http:// أو https://', 'error');
        return;
    }

    if (!PosterState.mediaId) return;

    // معاينة أولاً (قبل الجلب الفعلي)
    const preview = document.getElementById('poster-url-preview');
    const thumb = document.getElementById('poster-url-thumb');
    const info = document.getElementById('poster-url-info');

    if (preview && thumb) {
        thumb.src = url;
        if (info) info.textContent = 'جاري الجلب...';
        preview.classList.remove('hidden');
    }

    const btn = document.getElementById('poster-url-btn');
    const originalHTML = btn ? btn.innerHTML : '';

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<div class="spinner-sm"></div> جاري الجلب...';
    }

    try {
        const token = (window.Prefs && Prefs.getApiToken && Prefs.getApiToken())
            || localStorage.getItem('mizplex_api_token')
            || '';

        const response = await fetch(
            `/api/media/${PosterState.mediaId}/upload_poster`,
            {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-API-Token': token,
                },
                body: JSON.stringify({ url: url }),
            }
        );

        const data = await response.json();

        if (data.success) {
            if (info) {
                info.innerHTML =
                    `✅ تم الجلب<br>` +
                    `<span class="text-plex-muted">` +
                    `${(data.size_bytes / 1024).toFixed(1)} ك.ب` +
                    `</span>`;
            }

            showToast('✅ تم جلب البوستر بنجاح', 'success');
            closePosterModal();

            setTimeout(() => window.location.reload(), 900);
        } else {
            showToast('❌ ' + (data.error || 'فشل الجلب'), 'error');

            if (btn) {
                btn.disabled = false;
                btn.innerHTML = originalHTML;
                if (typeof refreshIcons === 'function') refreshIcons();
            }
        }

    } catch (err) {
        showToast('❌ ' + (err.message || 'فشل الاتصال'), 'error');

        if (btn) {
            btn.disabled = false;
            btn.innerHTML = originalHTML;
            if (typeof refreshIcons === 'function') refreshIcons();
        }
    }
}


// ============================================================
// 📤 تصدير
// ============================================================

window.PosterState = PosterState;
window.openPosterModal = openPosterModal;
window.switchPosterTab = switchPosterTab;
window.onPosterFileSelected = onPosterFileSelected;
window.clearPosterFile = clearPosterFile;
window.submitPosterUpload = submitPosterUpload;
window.submitPosterUrl = submitPosterUrl;
window.closePosterModal = closePosterModal;
window.closePosterModalOnOverlay = closePosterModalOnOverlay;
window.selectPoster = selectPoster;
window.deleteCustomPoster = deleteCustomPoster;
window.loadPosters = loadPosters;
