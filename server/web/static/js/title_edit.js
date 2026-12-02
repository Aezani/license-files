/* ============================================================
   ✏️ MizPlex — Title Edit Modal
   ============================================================
   نافذة تعديل الاسم يدوياً
   - يُحفظ في user_title (DB)
   - يتقدّم على title من TMDB
   - يُحدّث العرض فوراً
   ============================================================ */

'use strict';

// ============================================================
// 🌐 الحالة
// ============================================================

const TitleEditState = {
    mediaId: null,
    currentTitle: '',
    originalTitle: '',
    userTitle: '',
    inputValue: '',
};


// ============================================================
// 🚀 الفتح
// ============================================================

function openTitleEditModal(mediaId, currentTitle, originalTitle, userTitle) {
    TitleEditState.mediaId = mediaId;
    TitleEditState.currentTitle = currentTitle || '';
    TitleEditState.originalTitle = originalTitle || '';
    TitleEditState.userTitle = userTitle || '';
    TitleEditState.inputValue = userTitle || currentTitle || '';

    const input = document.getElementById('title-edit-input');
    if (input) {
        input.value = TitleEditState.inputValue;
        updateTitleInputUI();
    }

    const currentEl = document.getElementById('title-edit-current');
    if (currentEl) {
        currentEl.textContent = currentTitle || '—';
    }

    const originalWrapper = document.getElementById('title-edit-original-wrapper');
    const originalEl = document.getElementById('title-edit-original');
    if (originalWrapper && originalEl) {
        if (originalTitle && originalTitle !== currentTitle) {
            originalEl.textContent = originalTitle;
            originalWrapper.classList.remove('hidden');
        } else {
            originalWrapper.classList.add('hidden');
        }
    }

    const resetWrapper = document.getElementById('title-edit-reset-wrapper');
    if (resetWrapper) {
        if (userTitle) {
            resetWrapper.classList.remove('hidden');
        } else {
            resetWrapper.classList.add('hidden');
        }
    }

    const modal = document.getElementById('title-edit-modal');
    if (modal) {
        modal.classList.remove('hidden');
        document.body.style.overflow = 'hidden';

        setTimeout(() => {
            if (input) {
                input.focus();
                input.select();
            }
        }, 100);
    }

    if (typeof refreshIcons === 'function') refreshIcons();
}


// ============================================================
// 🔒 الإغلاق
// ============================================================

function closeTitleEditModal() {
    const modal = document.getElementById('title-edit-modal');
    if (modal) {
        modal.classList.add('hidden');
        document.body.style.overflow = '';
    }

    TitleEditState.mediaId = null;
    TitleEditState.inputValue = '';
}


function closeTitleEditModalOnOverlay(event) {
    if (event && event.target.id === 'title-edit-modal') {
        closeTitleEditModal();
    }
}


// ============================================================
// 🎨 تحديث UI الحقل
// ============================================================

function updateTitleInputUI() {
    const input = document.getElementById('title-edit-input');
    const clearBtn = document.getElementById('title-edit-clear');
    const charCount = document.getElementById('title-edit-char-count');

    if (!input) return;

    const value = input.value;

    if (clearBtn) {
        if (value.length > 0) {
            clearBtn.classList.remove('hidden');
        } else {
            clearBtn.classList.add('hidden');
        }
    }

    if (charCount) {
        charCount.textContent = `${value.length} / 200`;
    }
}


function clearTitleInput() {
    const input = document.getElementById('title-edit-input');
    if (input) {
        input.value = '';
        input.focus();
        updateTitleInputUI();
    }
}


// ============================================================
// 💾 الحفظ
// ============================================================

async function saveTitleEdit() {
    if (!TitleEditState.mediaId) return;

    const input = document.getElementById('title-edit-input');
    if (!input) return;

    const newTitle = input.value.trim();

    if (!newTitle) {
        if (typeof showToast === 'function') {
            showToast('يرجى إدخال الاسم', 'warning', null, 2000);
        }
        input.focus();
        return;
    }

    if (newTitle.length > 200) {
        if (typeof showToast === 'function') {
            showToast('الاسم طويل جداً (200 حرف كحد أقصى)', 'warning', null, 3000);
        }
        return;
    }

    if (newTitle === TitleEditState.inputValue && TitleEditState.userTitle === newTitle) {
        closeTitleEditModal();
        return;
    }

    const saveBtn = document.getElementById('title-edit-save-btn');
    if (saveBtn) {
        saveBtn.disabled = true;
        saveBtn.innerHTML = '<i data-lucide="loader-2" class="w-5 h-5 animate-spin"></i><span>جاري الحفظ...</span>';
        if (typeof refreshIcons === 'function') refreshIcons();
    }

    try {
        const data = await apiFetch(`/api/media/${TitleEditState.mediaId}/set_title`, {
            method: 'POST',
            body: { title: newTitle },
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast('تم حفظ الاسم', 'success', '✏️', 2000);
            }

            updateDisplayedTitle(newTitle);

            setTimeout(() => {
                closeTitleEditModal();
            }, 300);

        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل الحفظ', 'error', null, 3000);
            }
        }

    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال بالسيرفر', 'error', null, 3000);
        }
    } finally {
        if (saveBtn) {
            saveBtn.disabled = false;
            saveBtn.innerHTML = '<i data-lucide="save" class="w-5 h-5"></i><span>حفظ الاسم</span>';
            if (typeof refreshIcons === 'function') refreshIcons();
        }
    }
}


// ============================================================
// 🔄 استعادة الاسم من TMDB
// ============================================================

async function resetToTmdbTitle() {
    if (!TitleEditState.mediaId) return;

    if (!confirm('استعادة الاسم من TMDB؟\n\nسيُحذف الاسم المخصص.')) {
        return;
    }

    try {
        const data = await apiFetch(`/api/media/${TitleEditState.mediaId}/set_title`, {
            method: 'POST',
            body: { title: '' },
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast('تمت الاستعادة — جاري إعادة التحميل', 'success', null, 1500);
            }
            setTimeout(() => window.location.reload(), 800);
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل الاستعادة', 'error', null, 3000);
            }
        }

    } catch (err) {
        if (typeof showToast === 'function') {
            showToast('فشل الاستعادة', 'error', null, 3000);
        }
    }
}


// ============================================================
// 🎨 تحديث العنوان المعروض
// ============================================================

function updateDisplayedTitle(newTitle) {
    const h1 = document.querySelector('.hero-content h1');
    if (h1 && !h1.querySelector('img')) {
        h1.textContent = newTitle;
    }

    const breadcrumb = document.querySelector('nav .text-plex-text.truncate');
    if (breadcrumb) {
        breadcrumb.textContent = newTitle;
    }

    document.title = newTitle + ' — MizPlex';

    if (typeof MEDIA !== 'undefined') {
        MEDIA.title = newTitle;
    }
}


// ============================================================
// ⌨️ اختصارات لوحة المفاتيح
// ============================================================

document.addEventListener('keydown', (e) => {
    const modal = document.getElementById('title-edit-modal');
    if (!modal || modal.classList.contains('hidden')) return;

    if (e.key === 'Escape') {
        closeTitleEditModal();
        return;
    }

    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        saveTitleEdit();
    }
});


// ============================================================
// 🎯 ربط الحقل
// ============================================================

document.addEventListener('DOMContentLoaded', () => {
    const input = document.getElementById('title-edit-input');
    if (input) {
        input.addEventListener('input', updateTitleInputUI);
    }
});


// ============================================================
// 📤 التصدير
// ============================================================

window.openTitleEditModal = openTitleEditModal;
window.closeTitleEditModal = closeTitleEditModal;
window.closeTitleEditModalOnOverlay = closeTitleEditModalOnOverlay;
window.saveTitleEdit = saveTitleEdit;
window.clearTitleInput = clearTitleInput;
window.resetToTmdbTitle = resetToTmdbTitle;
window.updateDisplayedTitle = updateDisplayedTitle;
