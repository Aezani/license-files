/* ============================================================
   🔍 MizPlex — تحديث الميتا اليدوي
   ============================================================
   - تحديث كامل (بحث بالاسم، في الخلفية)
   - ⚡ تحديث سريع (بدون بحث، في الخلفية)
   - حفظ الاسم فقط
   - ✅ فك التعليق (اعتماد الميتا بدون TMDB)

   ✅ v2.0:
   - 🆕 دعم TMDB ID (كتابة رقم مباشرة)
   - 🆕 عرض رسالة خطأ واضحة إذا لم يُوجد TMDB ID
   - 🆕 عرض "TMDB ID" في النتيجة عند الجلب المباشر
   ============================================================ */

'use strict';


// ============================================================
// 🌐 الحالة
// ============================================================

const MetadataState = {
    mediaId: null,
    mediaTitle: '',
    mediaType: 'movie',
    libraryId: null,
    tmdbId: null,
    metadataStatus: 'pending',
    currentResults: [],
    isSearching: false,
    currentInputValue: '',
    lastSearchMode: null,   // 🆕 'name' أو 'tmdb_id'
};


// ============================================================
// 🆕 أدوات TMDB ID
// ============================================================

/**
 * هل القيمة TMDB ID؟ (أرقام فقط، مع دعم الأرقام العربية)
 */
function isTmdbIdInput(value) {
    if (!value) return false;

    // تحويل الأرقام العربية إلى لاتينية
    const normalized = value.trim().replace(/[٠-٩]/g, function(d) {
        return String.fromCharCode(d.charCodeAt(0) - 0x0660 + 0x30);
    });

    // أرقام فقط؟
    if (!/^\d+$/.test(normalized)) return false;

    // طول منطقي
    if (normalized.length > 10) return false;

    const num = parseInt(normalized, 10);
    return num > 0;
}


// ============================================================
// 🪟 فتح/إغلاق نافذة البحث
// ============================================================

function openMetadataModal(mediaId, mediaTitle, mediaType, libraryId, tmdbId, metadataStatus) {
    MetadataState.mediaId = mediaId;
    MetadataState.mediaTitle = mediaTitle;
    MetadataState.mediaType = mediaType || 'movie';
    MetadataState.libraryId = libraryId || null;
    MetadataState.tmdbId = tmdbId || null;
    MetadataState.metadataStatus = metadataStatus || 'pending';
    MetadataState.currentResults = [];
    MetadataState.isSearching = false;
    MetadataState.currentInputValue = mediaTitle;
    MetadataState.lastSearchMode = null;

    const modal = document.getElementById('metadata-modal');
    if (!modal) return;

    document.getElementById('metadata-search-input').value = mediaTitle;
    document.getElementById('metadata-modal-subtitle').textContent =
        '«' + mediaTitle + '» — ' + (mediaType === 'series' ? 'مسلسل' : 'فيلم');

    resetMetadataUI();
    updateApproveButtonVisibility();
    modal.classList.remove('hidden');
    document.body.style.overflow = 'hidden';

    if (typeof refreshIcons === 'function') refreshIcons();

    setTimeout(function() {
        const input = document.getElementById('metadata-search-input');
        if (input) {
            input.focus();
            input.select();
        }
    }, 200);
}


function closeMetadataModal() {
    const modal = document.getElementById('metadata-modal');
    if (!modal) return;

    modal.classList.add('hidden');
    document.body.style.overflow = '';
}


function closeMetadataModalOnOverlay(event) {
    if (event.target.id === 'metadata-modal') {
        closeMetadataModal();
    }
}


function resetMetadataUI() {
    showMetadataSection('initial');
    document.getElementById('metadata-results-count').textContent = '0';

    const clearBtn = document.getElementById('metadata-clear-btn');
    if (clearBtn) clearBtn.classList.add('hidden');

    const saveBtn = document.getElementById('metadata-save-title-btn');
    if (saveBtn) saveBtn.classList.add('hidden');
}


function showMetadataSection(section) {
    const sections = ['initial', 'loading', 'error', 'empty', 'results'];

    sections.forEach(function(s) {
        const el = document.getElementById('metadata-' + s);
        if (el) {
            el.classList.toggle('hidden', s !== section);
        }
    });

    const saveBtn = document.getElementById('metadata-save-title-btn');
    if (saveBtn) {
        if (section === 'empty') {
            saveBtn.classList.remove('hidden');
        } else {
            saveBtn.classList.add('hidden');
        }
    }

    if (typeof refreshIcons === 'function') refreshIcons();
}


// ============================================================
// 🆕 ✅ فك التعليق (اعتماد الميتا) — إظهار/إخفاء الزر
// ============================================================

function updateApproveButtonVisibility() {
    const approveBtn = document.getElementById('metadata-approve-btn');
    if (!approveBtn) return;

    if (MetadataState.metadataStatus && MetadataState.metadataStatus !== 'completed') {
        approveBtn.classList.remove('hidden');
    } else {
        approveBtn.classList.add('hidden');
    }
}


async function approveCurrentMetadata() {
    if (!MetadataState.mediaId) return;

    if (!confirm('اعتماد الميتا الحالية؟\n\nسيُزال وسم "معلّق" بدون جلب من TMDB.')) {
        return;
    }

    try {
        const data = await apiFetch(`/api/media/${MetadataState.mediaId}/approve_metadata`, {
            method: 'POST',
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast('تم فك التعليق', 'success', '✅', 2000);
            }
            closeMetadataModal();
            setTimeout(() => window.location.reload(), 700);
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل فك التعليق', 'error');
            }
        }
    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// ⚡ التحديث السريع (في الخلفية)
// ============================================================

async function refreshMetadataOnly(mediaId, mediaTitle) {
    const confirmed = confirm(
        '⚡ تحديث سريع\n\n' +
        '«' + mediaTitle + '»\n\n' +
        '• يستخدم TMDB ID الموجود\n' +
        '• يحدّث: الممثلين، الصور، القصة\n' +
        '• يحتفظ بالعنوان الحالي\n\n' +
        '⚡ يعمل في الخلفية — يمكنك التنقل\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    try {
        const data = await apiFetch('/api/media/' + mediaId + '/refresh_only', {
            method: 'POST',
            body: { async: false },
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast(
                    'بدأ التحديث السريع في الخلفية',
                    'success',
                    '⚡ تحديث سريع',
                    3500
                );
            }

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 300);
            }

            watchMetadataTask(mediaId, '⚡ تحديث سريع');

        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل التحديث', 'error');
            }

            if (data.code === 'NO_TMDB_ID') {
                const openFull = confirm(
                    'لا يوجد TMDB ID لهذا العنوان.\n\n' +
                    'هل تريد فتح نافذة البحث الكامل؟'
                );

                if (openFull) {
                    openMetadataModal(mediaId, mediaTitle);
                }
            }
        }

    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// 🔍 البحث (v2.0 — يدعم TMDB ID)
// ============================================================

async function searchMetadata() {
    if (MetadataState.isSearching) return;

    const input = document.getElementById('metadata-search-input');
    const query = (input && input.value || '').trim();

    if (!query) {
        if (typeof showToast === 'function') {
            showToast('يرجى كتابة اسم أو TMDB ID', 'warning');
        }
        if (input) input.focus();
        return;
    }

    // 🆕 كشف TMDB ID
    const isId = isTmdbIdInput(query);
    MetadataState.lastSearchMode = isId ? 'tmdb_id' : 'name';

    MetadataState.isSearching = true;
    showMetadataSection('loading');

    const btn = document.getElementById('metadata-search-btn');
    const icon = document.getElementById('metadata-search-icon');
    const text = document.getElementById('metadata-search-text');

    if (btn) btn.disabled = true;
    if (text) {
        text.textContent = isId ? 'جاري الجلب...' : 'جاري البحث...';
    }
    if (icon) {
        icon.setAttribute('data-lucide', 'loader-2');
        icon.classList.add('animate-spin');
    }
    if (typeof refreshIcons === 'function') refreshIcons();

    try {
        const data = await apiFetch('/api/media/search_tmdb', {
            method: 'POST',
            body: {
                query: query,
                media_type: MetadataState.mediaType,
                language: 'ar',
                limit: 15,
            },
        });

        if (!data.success) {
            showMetadataError(data.error || 'فشل البحث');
            return;
        }

        // 🆕 إذا وضع TMDB ID وفشل
        if (data.mode === 'tmdb_id' && data.error) {
            showMetadataError(data.error || 'TMDB ID غير موجود');
            MetadataState.currentResults = [];
            document.getElementById('metadata-results-count').textContent = '0';
            return;
        }

        MetadataState.currentResults = data.results || [];

        if (MetadataState.currentResults.length === 0) {
            showMetadataSection('empty');
        } else {
            renderMetadataResults(MetadataState.currentResults);
            showMetadataSection('results');
        }

        document.getElementById('metadata-results-count').textContent =
            MetadataState.currentResults.length;

    } catch (err) {
        showMetadataError(err.message || 'فشل الاتصال');
    } finally {
        MetadataState.isSearching = false;

        if (btn) btn.disabled = false;
        if (text) text.textContent = 'بحث';
        if (icon) {
            icon.setAttribute('data-lucide', 'search');
            icon.classList.remove('animate-spin');
        }
        if (typeof refreshIcons === 'function') refreshIcons();
    }
}


function showMetadataError(message) {
    const el = document.getElementById('metadata-error-text');
    if (el) el.textContent = message;
    showMetadataSection('error');
}


// ============================================================
// 🎨 النتائج
// ============================================================

function renderMetadataResults(results) {
    const container = document.getElementById('metadata-results');
    if (!container) return;

    container.innerHTML = results.map(function(r) {
        return buildResultCard(r);
    }).join('');

    if (typeof refreshIcons === 'function') refreshIcons();
}


function buildResultCard(result) {
    const posterUrl = result.poster_url || '/static/img/placeholder_poster.svg';

    const origTitle = (result.original_title && result.original_title !== result.title)
        ? '<div class="text-xs text-plex-muted mb-2 truncate" dir="auto">' + escapeHtml(result.original_title) + '</div>'
        : '';

    const yearHtml = result.year
        ? '<span class="flex items-center gap-1 text-plex-muted"><i data-lucide="calendar" class="w-3 h-3"></i>' + escapeHtml(result.year) + '</span>'
        : '';

    const ratingHtml = (result.rating && result.rating !== '0.0')
        ? '<span class="flex items-center gap-1 text-plex-yellow font-bold"><i data-lucide="star" class="w-3 h-3 fill-current"></i>' + parseFloat(result.rating).toFixed(1) + '</span>'
        : '';

    const overviewHtml = result.overview
        ? '<p class="text-xs text-plex-muted line-clamp-2">' + escapeHtml(result.overview) + '</p>'
        : '';

    // 🆕 شارة "TMDB ID مباشر" للوضع المباشر
    const idBadge = result.lookup_mode === 'tmdb_id'
        ? '<span class="text-xs px-2 py-0.5 rounded-full bg-green-900/40 text-green-300 font-bold">🔢 مباشر</span>'
        : '';

    return '<button type="button" ' +
        'onclick="applyMetadataResult(\'' + escapeHtml(result.tmdb_id) + '\')" ' +
        'class="metadata-result-card w-full flex gap-4 p-3 bg-plex-hover/50 hover:bg-plex-hover border border-plex-border hover:border-plex-yellow/50 rounded-xl transition text-right group">' +
        '<div class="w-20 h-30 flex-shrink-0 rounded-lg overflow-hidden bg-plex-card">' +
        '<img src="' + escapeHtml(posterUrl) + '" alt="' + escapeHtml(result.title) + '" class="w-full h-full object-cover" loading="lazy" onerror="this.src=\'/static/img/placeholder_poster.svg\'">' +
        '</div>' +
        '<div class="flex-1 min-w-0 text-right">' +
        '<div class="font-bold text-base mb-1 truncate group-hover:text-plex-yellow transition">' + escapeHtml(result.title) + '</div>' +
        origTitle +
        '<div class="flex flex-wrap items-center gap-3 text-xs mb-2">' +
        yearHtml +
        ratingHtml +
        '<span class="flex items-center gap-1 text-plex-muted"><i data-lucide="hash" class="w-3 h-3"></i>TMDB: ' + escapeHtml(result.tmdb_id) + '</span>' +
        idBadge +
        '</div>' +
        overviewHtml +
        '</div>' +
        '<div class="flex items-center flex-shrink-0">' +
        '<div class="w-10 h-10 rounded-full bg-plex-yellow/10 group-hover:bg-plex-yellow flex items-center justify-center transition">' +
        '<i data-lucide="check" class="w-5 h-5 text-plex-yellow group-hover:text-black transition"></i>' +
        '</div>' +
        '</div>' +
        '</button>';
}


// ============================================================
// ✅ تطبيق النتيجة (تحديث كامل — في الخلفية)
// ============================================================

async function applyMetadataResult(tmdbId) {
    if (!MetadataState.mediaId || !tmdbId) return;

    const confirmed = confirm(
        '🔄 تحديث كامل\n\n' +
        'سيتم جلب البيانات من TMDB:\n' +
        '• الاسم (قد يتغير)\n' +
        '• الصورة (البوستر)\n' +
        '• القصة والتقييم\n' +
        '• الممثلين\n\n' +
        '💡 يعمل في الخلفية — يمكنك التنقل\n' +
        '📊 راقب التقدم من 🔄 في الأعلى\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    try {
        const data = await apiFetch('/api/media/' + MetadataState.mediaId + '/update_metadata', {
            method: 'POST',
            body: {
                tmdb_id: tmdbId,
                async: false,
            },
        });

        if (data.success) {
            closeMetadataModal();

            if (typeof showToast === 'function') {
                showToast('بدأ التحديث الكامل في الخلفية', 'success', '🔄 تحديث كامل', 3500);
            }

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 300);
            }

            watchMetadataTask(MetadataState.mediaId, '🔄 تحديث كامل');
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل التحديث', 'error');
            }
        }
    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// 💾 حفظ الاسم فقط
// ============================================================

async function saveTitleOnly() {
    if (!MetadataState.mediaId) return;

    const input = document.getElementById('metadata-search-input');
    const newTitle = (input && input.value || '').trim();

    if (!newTitle) {
        if (typeof showToast === 'function') {
            showToast('يرجى كتابة اسم', 'warning');
        }
        if (input) input.focus();
        return;
    }

    if (newTitle === MetadataState.mediaTitle) {
        if (typeof showToast === 'function') {
            showToast('لم تغيّر الاسم — اكتب اسماً جديداً', 'warning', null, 3000);
        }
        return;
    }

    const confirmed = confirm(
        '💾 حفظ الاسم\n\n' +
        'سيتم حفظ «' + newTitle + '» بدون جلب بيانات من TMDB.\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    if (typeof showLoading === 'function') {
        showLoading('جاري حفظ الاسم...');
    }

    try {
        const data = await apiFetch('/api/media/' + MetadataState.mediaId + '/set_title', {
            method: 'POST',
            body: { title: newTitle },
        });

        if (typeof hideLoading === 'function') {
            hideLoading();
        }

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast('تم حفظ الاسم', 'success');
            }
            closeMetadataModal();
            setTimeout(function() {
                window.location.reload();
            }, 800);
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل الحفظ', 'error');
            }
        }
    } catch (err) {
        if (typeof hideLoading === 'function') {
            hideLoading();
        }
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// 📊 متابعة المهمة
// ============================================================

function watchMetadataTask(mediaId, taskLabel) {
    let attempts = 0;
    const maxAttempts = 180;
    let lastCount = -1;

    const interval = setInterval(async function() {
        attempts++;

        try {
            const data = await apiFetch('/api/tasks/summary');

            if (!data.has_active || data.total_active === 0) {
                clearInterval(interval);

                if (typeof showToast === 'function') {
                    showToast(
                        'اكتمل التحديث — إعادة التحميل',
                        'success',
                        taskLabel || '⚡',
                        2500
                    );
                }

                setTimeout(function() {
                    window.location.reload();
                }, 1000);
                return;
            }

            if (attempts % 15 === 0) {
                if (typeof refreshTaskSummary === 'function') {
                    refreshTaskSummary();
                }
            }

        } catch (err) {
            // silent
        }

        if (attempts >= maxAttempts) {
            clearInterval(interval);
        }
    }, 2000);
}


// ============================================================
// 🧰 أدوات
// ============================================================

function clearSearchInput() {
    const input = document.getElementById('metadata-search-input');
    if (input) {
        input.value = '';
        input.focus();
    }
    updateClearButton();
    updateSaveTitleButton();
}


function updateClearButton() {
    const input = document.getElementById('metadata-search-input');
    const btn = document.getElementById('metadata-clear-btn');

    if (!input || !btn) return;

    if (input.value.length > 0) {
        btn.classList.remove('hidden');
    } else {
        btn.classList.add('hidden');
    }
}


function updateSaveTitleButton() {
    const input = document.getElementById('metadata-search-input');
    const saveBtn = document.getElementById('metadata-save-title-btn');

    if (!input || !saveBtn) return;

    const currentValue = input.value.trim();
    const isChanged = currentValue && currentValue !== MetadataState.mediaTitle;

    if (isChanged) {
        saveBtn.classList.remove('hidden');
    } else {
        saveBtn.classList.add('hidden');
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

document.addEventListener('DOMContentLoaded', function() {
    const input = document.getElementById('metadata-search-input');

    if (input) {
        input.addEventListener('input', function() {
            updateClearButton();
            updateSaveTitleButton();
        });

        input.addEventListener('keydown', function(e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                searchMetadata();
            }
        });
    }

    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') {
            const modal = document.getElementById('metadata-modal');
            if (modal && !modal.classList.contains('hidden')) {
                closeMetadataModal();
            }
        }
    });
});


// ============================================================
// 📤 تصدير
// ============================================================

window.MetadataState = MetadataState;
window.openMetadataModal = openMetadataModal;
window.closeMetadataModal = closeMetadataModal;
window.closeMetadataModalOnOverlay = closeMetadataModalOnOverlay;
window.searchMetadata = searchMetadata;
window.applyMetadataResult = applyMetadataResult;
window.refreshMetadataOnly = refreshMetadataOnly;
window.saveTitleOnly = saveTitleOnly;
window.clearSearchInput = clearSearchInput;
window.watchMetadataTask = watchMetadataTask;
window.approveCurrentMetadata = approveCurrentMetadata;
window.updateApproveButtonVisibility = updateApproveButtonVisibility;
window.isTmdbIdInput = isTmdbIdInput;   // 🆕