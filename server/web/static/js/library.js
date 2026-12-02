/* ============================================================
   📚 MizPlex — JavaScript إدارة المكتبات
   ============================================================
   ✅ v2.0:
   - 🆕 updateMissingMetadataLibrary() — تحديث الناقص فقط
*/

'use strict';


function editLibrary(libraryId) {
    window.location.href = `/library/${libraryId}/edit`;
}


// ============================================================
// ⚡ Quick Scan
// ============================================================

async function quickScanLibrary(libraryId) {
    const confirmed = confirm(
        '⚡ مسح سريع\n\n' +
        '• فحص الملفات والمجلدات\n' +
        '• استخدام الصور المحلية\n' +
        '• عرض المكتبة فوراً\n\n' +
        '✅ سريع جداً (ثوانٍ)\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    try {
        const data = await apiFetch(`/api/libraries/${libraryId}/scan`, {
            method: 'POST',
        });

        if (data.success) {
            showToast('بدأ المسح السريع في الخلفية', 'success', '⚡ Quick Scan', 3000);

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 500);
            }

            setTimeout(() => window.location.reload(), 2500);
        } else {
            showToast(data.error || 'فشل المسح', 'error');
        }

    } catch (err) {
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');
    }
}

// ============================================================
// ✅ دالة تحديث الميتا (تدعم المعلقة أو الكل)
// ============================================================
async function updateMetadataLibrary(libraryId, libraryName, force = false) {
    const msg = force 
        ? `⚠️ سيتم جلب البيانات لكل الأفلام (حتى المكتملة).\n\nهذا سيستغرق وقتاً طويلاً وقد يسبب حظر مؤقت من TMDB.\n\nهل أنت متأكد؟`
        : `سيتم جلب البيانات للأفلام المعلقة والفاشلة فقط.\n\nهل تريد المتابعة؟`;
        
    if (!confirm(msg)) return;

    showToast(force ? 'جاري بدء التحديث الشامل...' : 'جاري بدء تحديث المعلقة...', 'info');

    try {
        const data = await apiFetch(`/api/libraries/${libraryId}/update_metadata`, {
            method: 'POST',
            body: { force: force }
        });

        if (data.success) {
            showToast(force ? 'بدأ التحديث الشامل في الخلفية' : 'بدأ تحديث المعلقة في الخلفية', 'success');
            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 500);
            }
        } else {
            showToast(data.error || 'فشل بدء التحديث', 'error');
        }
    } catch (err) {
        showToast('فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🆕 🎯 تحديث الميتا الناقصة فقط
// ============================================================

async function updateMissingMetadataLibrary(libraryId, libraryName) {
    const confirmed = confirm(
        `🎯 تحديث الناقص من الميتا\n\n` +
        `المكتبة: «${libraryName}»\n\n` +
        `• جلب فقط الوسائط التي:\n` +
        `  - عندها TMDB ID\n` +
        `  - لكن tagline/runtime/genres ناقص\n\n` +
        `✅ لا يُعيد جلب الوسائط الكاملة\n` +
        `✅ سريع جداً (ثوانٍ قليلة)\n\n` +
        `هل تريد المتابعة؟`
    );

    if (!confirmed) return;

    try {
        try {
            const summary = await apiFetch('/api/tasks/summary');
            if (summary.has_active && summary.current) {
                const activeType = summary.current.type;
                if (activeType === 'update_metadata'
                    || activeType === 'update_missing_metadata'
                    || activeType === 'quick_scan') {

                    const proceed = confirm(
                        `⚠️ هناك مهمة نشطة:\n` +
                        `«${summary.current.title}» (${summary.current.progress}%)\n\n` +
                        `هل تريد إضافة مهمة جديدة؟`
                    );
                    if (!proceed) return;
                }
            }
        } catch (err) {
            console.warn('فشل فحص المهام:', err);
        }

        showToast('بدء تحديث الناقص...', 'info', '🎯', 2000);

        const data = await apiFetch(
            `/api/libraries/${libraryId}/update_missing_metadata`,
            { method: 'POST' }
        );

        if (data.success) {
            showToast(
                'بدأ تحديث الناقص في الخلفية',
                'success',
                '🎯 تحديث الناقص',
                4000
            );

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 500);
            }
            if (typeof updateMetadataProgressFromAPI === 'function') {
                setTimeout(updateMetadataProgressFromAPI, 1000);
            }
        } else {
            showToast(
                data.error || 'فشل بدء التحديث',
                'error',
                '❌',
                4000
            );
        }

    } catch (err) {
        showToast(
            err.message || 'فشل الاتصال بالسيرفر',
            'error',
            '❌',
            4000
        );
    }
}


async function updateAllMetadata() {
    const confirmed = confirm(
        '🔄 تحديث شامل لكل المكتبات\n\n' +
        'سيتم تحديث كل الوسائط بحالة "pending".\n\n' +
        '⏱️ قد يستغرق وقتاً طويلاً\n' +
        '✅ يعمل في الخلفية\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    try {
        const data = await apiFetch('/api/system/update_all_metadata', {
            method: 'POST',
        });

        if (data.success) {
            showToast('بدأ التحديث الشامل', 'success', '🔄 تحديث الميتا', 4000);

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 500);
            }
        } else {
            showToast(data.error || 'فشل التحديث', 'error');
        }

    } catch (err) {
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🔍 تحديث وسائط واحدة
// ============================================================

function updateSingleMedia(event, mediaId, mediaTitle, mediaType, libraryId) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }

    if (typeof openMetadataModal === 'function') {
        openMetadataModal(mediaId, mediaTitle, mediaType, libraryId);
    } else {
        showToast('نافذة البحث غير جاهزة', 'error');
    }
}


// ============================================================
// 🧹 تنظيف
// ============================================================

async function pruneLibrary(libraryId) {
    showLoading('جاري فحص المهملات...');

    try {
        // ✅ أضفنا ?library_id=${libraryId} لفحص المكتبة المحددة فقط
        const preview = await apiFetch(`/api/system/prune/preview?library_id=${libraryId}`);
        hideLoading();

        if (!preview.success) {
            showToast('فشل فحص المهملات', 'error');
            return;
        }

        const p = preview.preview || {};
        const total = (p.missing_items || 0) + (p.missing_media || 0);

        if (total === 0) {
            showToast('لا توجد مهملات لتنظيفها في هذه المكتبة', 'info');
            return;
        }

        const lines = ['🧹 تنظيف المهملات', '', 'سيتم حذف:'];
        if (p.missing_items > 0) lines.push(`• ${p.missing_items} عنصر مفقود`);
        if (p.missing_media > 0) lines.push(`• ${p.missing_media} وسائط مفقودة`);
        lines.push('');
        lines.push('هل تريد المتابعة؟');

        if (!confirm(lines.join('\n'))) return;

        showLoading('جاري التنظيف...');

        const data = await apiFetch(`/api/libraries/${libraryId}/prune`, {
            method: 'POST',
        });

        hideLoading();

        if (data.success) {
            const r = data.result || {};
            const totalDeleted =
                (r.deleted_items || 0) +
                (r.deleted_media || 0) +
                (r.deleted_images || 0);

            showToast(`تم حذف ${totalDeleted} عنصر`, 'success', '🧹 تنظيف', 3000);

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 500);
            }

            setTimeout(() => window.location.reload(), 1500);
        } else {
            showToast(data.error || 'فشل التنظيف', 'error');
        }

    } catch (err) {
        hideLoading();
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');
    }
}


async function refreshLibrary(libraryId) {
    const confirmed = confirm(
        '🔄 تحديث شامل\n\n' +
        'سيتم إعادة جلب البيانات لكل الوسائط (حتى المحدَّثة).\n\n' +
        '⚠️ هذا تحديث كامل — يستغرق وقتاً طويلاً.\n\n' +
        'هل تريد المتابعة؟'
    );

    if (!confirmed) return;

    try {
        const data = await apiFetch(`/api/libraries/${libraryId}/refresh`, {
            method: 'POST',
        });

        if (data.success) {
            showToast('بدأ التحديث الشامل', 'success', '🔄', 4000);

            if (typeof refreshTaskSummary === 'function') {
                setTimeout(refreshTaskSummary, 500);
            }
        } else {
            showToast(data.error || 'فشل التحديث', 'error');
        }

    } catch (err) {
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 🗑️ حذف مكتبة
// ============================================================

async function deleteLibrary(libraryId, libraryName) {
    const confirmed = confirm(
        `⚠️ حذف المكتبة\n\n` +
        `هل أنت متأكد من حذف «${libraryName}»؟\n\n` +
        `• حذف كل الوسائط من DB\n` +
        `• حذف كل الصور من الكاش\n` +
        `• حذف كل المسارات\n\n` +
        `⚠️ الملفات الفعلية لن تُحذف\n\n` +
        `هل تريد المتابعة؟`
    );

    if (!confirmed) return;

    showLoading('جاري حذف المكتبة...');

    try {
        const data = await apiFetch(`/api/libraries/${libraryId}?delete_cache=true`, {
            method: 'DELETE',
        });

        hideLoading();

        if (data.success) {
            showToast(
                `تم حذف المكتبة — ${data.deleted_media || 0} وسائط`,
                'success',
                '🗑️',
                4000
            );

            setTimeout(() => {
                window.location.href = '/dashboard';
            }, 1000);
        } else {
            showToast(data.error || 'فشل الحذف', 'error');
        }

    } catch (err) {
        hideLoading();
        showToast(err.message || 'فشل الاتصال بالسيرفر', 'error');
    }
}


// ============================================================
// 📊 تقرير
// ============================================================

async function showLibraryDetails(libraryId) {
    try {
        const data = await apiFetch(`/api/libraries/${libraryId}`);

        if (!data.success) {
            showToast(data.error || 'فشل جلب البيانات', 'error');
            return;
        }

        const lib = data.library;
        const stats = lib.stats || {};
        const paths = lib.paths || [];

        const lines = [
            `📊 تقرير المكتبة: ${lib.name}`,
            '',
            `🎬 النوع: ${lib.type === 'movie' ? 'أفلام' : 'مسلسلات'}`,
            `🌐 اللغة: ${lib.language || 'ar'}`,
            '',
            `📁 المسارات (${paths.length}):`,
        ];

        paths.forEach((p, i) => {
            lines.push(`  ${i + 1}. ${p.path}`);
        });

        lines.push('');
        lines.push('📈 الإحصائيات:');
        lines.push(`• الأفلام: ${stats.movies || 0}`);
        lines.push(`• المسلسلات: ${stats.series || 0}`);
        lines.push(`• المواسم: ${stats.seasons || 0}`);
        lines.push(`• الحلقات: ${stats.episodes || 0}`);
        lines.push('');
        lines.push('📊 حالة الميتا:');
        lines.push(`• ✅ محدَّث: ${stats.metadata_completed || 0}`);
        lines.push(`• ⏳ معلَّق: ${stats.metadata_pending || 0}`);
        lines.push(`• ❌ فشل: ${stats.metadata_failed || 0}`);

        alert(lines.join('\n'));

    } catch (err) {
        showToast('فشل الاتصال بالسيرفر', 'error');
    }
}


function browseLibraryPath(libraryId, path) {
    if (!path) {
        showToast('لا يوجد مسار', 'warning');
        return;
    }

    const modal = document.createElement('div');
    modal.className = 'fixed inset-0 z-[95] bg-black/80 backdrop-blur-sm flex items-center justify-center p-4';
    modal.onclick = (e) => { if (e.target === modal) modal.remove(); };

    modal.innerHTML = `
        <div class="bg-plex-card border border-plex-border rounded-2xl p-6 max-w-lg w-full animate-scale-in"
             onclick="event.stopPropagation()">
            <h3 class="text-lg font-bold mb-3 flex items-center gap-2">
                <i data-lucide="folder" class="w-5 h-5 text-plex-yellow"></i>
                مسار المكتبة
            </h3>
            <div class="bg-plex-hover border border-plex-border rounded-lg p-4 mb-4">
                <code class="text-sm font-mono text-plex-yellow break-all" dir="ltr">${escapeHtml(path)}</code>
            </div>
            <div class="flex gap-3">
                <button onclick="copyPathAndClose('${escapeHtml(path)}', this)"
                        class="flex-1 bg-plex-yellow text-black font-bold py-2.5 rounded-lg hover:bg-plex-yellow-hover transition flex items-center justify-center gap-2">
                    <i data-lucide="copy" class="w-4 h-4"></i>
                    نسخ المسار
                </button>
                <button onclick="this.closest('.fixed').remove()"
                        class="px-6 py-2.5 rounded-lg bg-plex-hover border border-plex-border hover:border-plex-yellow/50 transition">
                    إغلاق
                </button>
            </div>
        </div>
    `;

    document.body.appendChild(modal);
    if (typeof refreshIcons === 'function') refreshIcons();
}

function copyPathAndClose(path, btn) {
    if (typeof copyToClipboard === 'function') {
        copyToClipboard(path);
    }
    setTimeout(() => btn?.closest('.fixed')?.remove(), 400);
}


// ============================================================
// 📤 تصدير
// ============================================================

window.editLibrary = editLibrary;
window.quickScanLibrary = quickScanLibrary;
window.updateMetadataLibrary = updateMetadataLibrary;
window.updateMissingMetadataLibrary = updateMissingMetadataLibrary;
window.updateAllMetadata = updateAllMetadata;
window.updateSingleMedia = updateSingleMedia;
window.pruneLibrary = pruneLibrary;
window.refreshLibrary = refreshLibrary;
window.deleteLibrary = deleteLibrary;
window.showLibraryDetails = showLibraryDetails;
window.browseLibraryPath = browseLibraryPath;
window.copyPathAndClose = copyPathAndClose;