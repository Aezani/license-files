/**
 * 🚩 MizPlex — لوحة البلاغات (Reports Panel)
 * =============================================
 * - عرض البلاغات مع فلاتر
 * - تفاصيل البلاغ
 * - تحديث الحالة والأولوية
 * - أرشفة / حذف
 *
 * ✅ الإصدار 1.0
 */

(function () {
    'use strict';

    // ═══════════════════════════════════════════════════════════
    // 🧠 State
    // ═══════════════════════════════════════════════════════════

    const state = {
        reports: [],
        filtered: [],
        stats: {
            total: 0,
            new: 0,
            investigating: 0,
            fixed: 0,
            ignored: 0,
            archived: 0,
            urgent: 0,
        },
        statusFilter: null,
        typeFilter: null,
        showArchivedFlag: false,
        currentReport: null,
        loading: false,
    };


    // ═══════════════════════════════════════════════════════════
    // 🎨 Labels
    // ═══════════════════════════════════════════════════════════

    const ISSUE_LABELS = {
        slow:       { ar: 'بطيء / يتأخر', icon: '🐌', color: 'text-blue-400' },
        incomplete: { ar: 'ناقص', icon: '✂️', color: 'text-orange-400' },
        audio:      { ar: 'مشكلة في الصوت', icon: '🔊', color: 'text-purple-400' },
        video:      { ar: 'مشكلة في الصورة', icon: '📺', color: 'text-cyan-400' },
        no_play:    { ar: 'لا يعمل إطلاقاً', icon: '❌', color: 'text-red-400' },
        other:      { ar: 'أخرى', icon: '📝', color: 'text-gray-400' },
    };

    const STATUS_LABELS = {
        new:           { ar: 'جديدة', color: 'bg-blue-900/40 text-blue-300' },
        investigating: { ar: 'قيد الفحص', color: 'bg-yellow-900/40 text-yellow-300' },
        fixed:         { ar: 'تم الإصلاح', color: 'bg-green-900/40 text-green-300' },
        ignored:       { ar: 'متجاهلة', color: 'bg-gray-900/40 text-gray-300' },
    };


    // ═══════════════════════════════════════════════════════════
    // 🌐 API
    // ═══════════════════════════════════════════════════════════

    async function apiCall(url, options = {}) {
        const res = await fetch(url, {
            headers: { 'Content-Type': 'application/json' },
            ...options,
        });

        if (!res.ok) {
            throw new Error(`HTTP ${res.status}`);
        }

        return res.json();
    }


    // ═══════════════════════════════════════════════════════════
    // 📥 Load
    // ═══════════════════════════════════════════════════════════

    async function loadReports() {
        if (state.loading) return;

        state.loading = true;
        showLoading();

        try {
            const params = new URLSearchParams();
            params.append('limit', '200');
            params.append('archived', state.showArchivedFlag ? '1' : '0');

            if (state.statusFilter) params.append('status', state.statusFilter);
            if (state.typeFilter) params.append('issue_type', state.typeFilter);

            const data = await apiCall(`/api/reports/list?${params.toString()}`);

            if (data.success) {
                state.reports = data.reports || [];
                state.stats = data.stats || state.stats;

                applyFilters();
                renderStats();
                renderList();
            } else {
                showToast('فشل تحميل البلاغات', 'error');
            }

        } catch (err) {
            console.error('❌ فشل تحميل البلاغات:', err);
            showToast('فشل الاتصال بالسيرفر', 'error');

        } finally {
            state.loading = false;
            hideLoading();
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 🔍 Filters
    // ═══════════════════════════════════════════════════════════

    function applyFilters() {
        let list = [...state.reports];

        if (state.statusFilter) {
            list = list.filter(r => r.status === state.statusFilter);
        }

        if (state.typeFilter) {
            list = list.filter(r => r.issue_type === state.typeFilter);
        }

        state.filtered = list;
    }

    function setStatus(status) {
        state.statusFilter = status;
        state.showArchivedFlag = false;

        document.querySelectorAll('[data-status-btn]').forEach(btn => {
            const isActive = btn.dataset.statusBtn === (status || 'all');
            btn.classList.toggle('bg-plex-yellow', isActive);
            btn.classList.toggle('text-black', isActive);
            btn.classList.toggle('font-bold', isActive);
        });

        applyFilters();
        renderList();
    }

    function setType(type) {
        state.typeFilter = type;

        document.querySelectorAll('[data-type-btn]').forEach(btn => {
            const isActive = btn.dataset.typeBtn === (type || 'all');
            btn.classList.toggle('bg-plex-yellow', isActive);
            btn.classList.toggle('text-black', isActive);
            btn.classList.toggle('font-bold', isActive);
        });

        applyFilters();
        renderList();
    }

    function showArchived() {
        state.showArchivedFlag = true;
        state.statusFilter = null;
        loadReports();
    }

    function setFilter() {
        state.statusFilter = null;
        state.typeFilter = null;
        state.showArchivedFlag = false;

        document.querySelectorAll('[data-status-btn]').forEach(btn => {
            const isAll = btn.dataset.statusBtn === 'all';
            btn.classList.toggle('bg-plex-yellow', isAll);
            btn.classList.toggle('text-black', isAll);
            btn.classList.toggle('font-bold', isAll);
        });

        document.querySelectorAll('[data-type-btn]').forEach(btn => {
            const isAll = btn.dataset.typeBtn === 'all';
            btn.classList.toggle('bg-plex-yellow', isAll);
            btn.classList.toggle('text-black', isAll);
            btn.classList.toggle('font-bold', isAll);
        });

        loadReports();
    }


    // ═══════════════════════════════════════════════════════════
    // 📊 Stats
    // ═══════════════════════════════════════════════════════════

    function renderStats() {
        const set = (id, value) => {
            const el = document.getElementById(id);
            if (el) el.textContent = value ?? 0;
        };

        set('report-stat-total', state.stats.total);
        set('report-stat-new', state.stats.new);
        set('report-stat-investigating', state.stats.investigating);
        set('report-stat-fixed', state.stats.fixed);
        set('report-stat-archived', state.stats.archived);

        const sidebarBadge = document.getElementById('reports-sidebar-badge');
        if (sidebarBadge) {
            if (state.stats.new > 0) {
                sidebarBadge.textContent = state.stats.new > 99 ? '99+' : state.stats.new;
                sidebarBadge.style.display = 'flex';
            } else {
                sidebarBadge.style.display = 'none';
            }
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 📋 Render List
    // ═══════════════════════════════════════════════════════════

    function renderList() {
        const list = document.getElementById('reports-list');
        const empty = document.getElementById('reports-empty');
        const countLabel = document.getElementById('report-count-label');

        if (!list) return;

        if (countLabel) {
            countLabel.textContent = `${state.filtered.length} بلاغ`;
        }

        if (state.filtered.length === 0) {
            list.innerHTML = '';
            if (empty) empty.classList.remove('hidden');
            return;
        }

        if (empty) empty.classList.add('hidden');

        list.innerHTML = state.filtered.map(r => renderItem(r)).join('');

        if (typeof lucide !== 'undefined') {
            lucide.createIcons();
        }
    }

    function renderItem(r) {
        const issueInfo = ISSUE_LABELS[r.issue_type] || ISSUE_LABELS.other;
        const statusInfo = STATUS_LABELS[r.status] || STATUS_LABELS.new;

        const isNew = r.status === 'new';
        const isUrgent = r.priority === 2;

        const createdAt = r.created_at_iso
            ? new Date(r.created_at_iso).toLocaleString('ar-EG', {
                year: 'numeric', month: 'short', day: 'numeric',
                hour: '2-digit', minute: '2-digit',
            })
            : (r.created_at || '');

        const urgentBadge = isUrgent
            ? `<span class="text-xs px-2 py-0.5 rounded-full bg-red-900/40 text-red-300">🔥 عاجل</span>`
            : '';

        // معلومات الوسيط
        let mediaInfo = escapeHtml(r.media_title || '—');
        if (r.media_type === 'series' && r.season_number != null) {
            mediaInfo += ` — S${r.season_number}`;
            if (r.episode_number != null) {
                mediaInfo += `E${r.episode_number}`;
            }
        }

        return `
            <div class="report-item ${isNew ? 'unread' : ''} ${isUrgent ? 'urgent' : ''}
                        bg-plex-card border border-plex-border rounded-xl p-4 cursor-pointer"
                 onclick="Reports.openDetail(${r.id})">

                <div class="flex items-start gap-3">

                    <div class="w-10 h-10 rounded-lg bg-plex-hover flex items-center justify-center flex-shrink-0">
                        <span class="text-lg">${issueInfo.icon}</span>
                    </div>

                    <div class="flex-1 min-w-0">

                        <div class="flex items-center gap-2 flex-wrap mb-1">
                            <span class="text-sm font-bold">${mediaInfo}</span>
                            <span class="text-xs px-2 py-0.5 rounded-full bg-plex-hover">${issueInfo.ar}</span>
                            <span class="text-xs px-2 py-0.5 rounded-full ${statusInfo.color}">${statusInfo.ar}</span>
                            ${urgentBadge}
                        </div>

                        ${r.notes ? `<p class="text-sm text-plex-text/80 line-clamp-2 mb-2">${escapeHtml(r.notes)}</p>` : ''}

                        <div class="flex items-center gap-3 text-xs text-plex-muted">
                            <span class="flex items-center gap-1">
                                <i data-lucide="clock" class="w-3 h-3"></i>
                                ${createdAt}
                            </span>
                            <span class="flex items-center gap-1">
                                <i data-lucide="smartphone" class="w-3 h-3"></i>
                                ${escapeHtml(r.device_name || 'جهاز غير معروف')}
                            </span>
                        </div>

                    </div>

                    <i data-lucide="chevron-left" class="w-5 h-5 text-plex-muted flex-shrink-0"></i>

                </div>

            </div>
        `;
    }


    // ═══════════════════════════════════════════════════════════
    // 📄 Open Detail
    // ═══════════════════════════════════════════════════════════

    async function openDetail(reportId) {
        try {
            const data = await apiCall(`/api/reports/${reportId}`);

            if (!data.success) {
                showToast('فشل تحميل البلاغ', 'error');
                return;
            }

            state.currentReport = data.report;
            renderDetail(data.report);

            const modal = document.getElementById('report-detail-modal');
            if (modal) modal.classList.remove('hidden');

            if (typeof lucide !== 'undefined') {
                lucide.createIcons();
            }

        } catch (err) {
            console.error('❌ فشل فتح البلاغ:', err);
            showToast('فشل الاتصال', 'error');
        }
    }

    function renderDetail(r) {
        const issueInfo = ISSUE_LABELS[r.issue_type] || ISSUE_LABELS.other;

        // Header
        const titleEl = document.getElementById('detail-title');
        const subtitleEl = document.getElementById('detail-subtitle');
        const iconEl = document.getElementById('detail-issue-icon');

        if (titleEl) titleEl.textContent = `${issueInfo.icon} ${issueInfo.ar}`;
        if (subtitleEl) {
            const dt = r.created_at_iso
                ? new Date(r.created_at_iso).toLocaleString('ar-EG')
                : (r.created_at || '');
            subtitleEl.textContent = dt;
        }
        if (iconEl) iconEl.innerHTML = `<span class="text-xl">${issueInfo.icon}</span>`;

        // بيانات الفيديو
        setText('detail-media-title', r.media_title || '—');
        setText('detail-media-type', r.media_type === 'series' ? '📺 مسلسل' : '🎬 فيلم');
        setText('detail-media-id', '#' + r.media_id);

        const seasonWrapper = document.getElementById('detail-season-wrapper');
        const episodeWrapper = document.getElementById('detail-episode-wrapper');

        if (r.media_type === 'series' && r.season_number != null) {
            if (seasonWrapper) seasonWrapper.style.display = '';
            setText('detail-season', 'موسم ' + r.season_number);

            if (r.episode_number != null) {
                if (episodeWrapper) episodeWrapper.style.display = '';
                setText('detail-episode', 'حلقة ' + r.episode_number);
            } else {
                if (episodeWrapper) episodeWrapper.style.display = 'none';
            }
        } else {
            if (seasonWrapper) seasonWrapper.style.display = 'none';
            if (episodeWrapper) episodeWrapper.style.display = 'none';
        }

        // بيانات الجهاز
        setText('detail-device-name', r.device_name || 'جهاز غير معروف');
        setText('detail-device-model', r.device_model || '—');
        setText('detail-device-os', r.device_os || '—');
        setText('detail-app-version', r.app_version || '—');
        setText('detail-device-id', (r.device_id || '').substring(0, 16) + '...');

        // نوع المشكلة
        setText('detail-issue-badge', `${issueInfo.icon} ${issueInfo.ar}`);

        // ملاحظات المستخدم
        const notesSection = document.getElementById('detail-notes-section');
        if (r.notes && r.notes.trim()) {
            if (notesSection) notesSection.classList.remove('hidden');
            setText('detail-notes', r.notes);
        } else {
            if (notesSection) notesSection.classList.add('hidden');
        }

        // ملاحظات الأدمن
        const notesEl = document.getElementById('detail-admin-notes');
        if (notesEl) notesEl.value = r.admin_notes || '';

        // الأولوية
        document.querySelectorAll('[data-priority-btn]').forEach(btn => {
            const isActive = parseInt(btn.dataset.priorityBtn, 10) === (r.priority || 0);
            btn.classList.toggle('active', isActive);
        });

        // الحالة
        document.querySelectorAll('[data-status-2-btn]').forEach(btn => {
            const isActive = btn.dataset.status2Btn === r.status;
            btn.classList.toggle('active', isActive);
        });
    }

    function closeDetail() {
        const modal = document.getElementById('report-detail-modal');
        if (modal) modal.classList.add('hidden');
        state.currentReport = null;
    }


    // ═══════════════════════════════════════════════════════════
    // ⚡ Priority
    // ═══════════════════════════════════════════════════════════

    async function setPriority(priority) {
        if (!state.currentReport) return;

        try {
            const data = await apiCall(`/api/reports/${state.currentReport.id}/priority`, {
                method: 'POST',
                body: JSON.stringify({ priority }),
            });

            if (data.success) {
                state.currentReport.priority = priority;

                document.querySelectorAll('[data-priority-btn]').forEach(btn => {
                    const isActive = parseInt(btn.dataset.priorityBtn, 10) === priority;
                    btn.classList.toggle('active', isActive);
                });

                const idx = state.reports.findIndex(r => r.id === state.currentReport.id);
                if (idx !== -1) state.reports[idx].priority = priority;

                renderList();
                showToast('✅ تم تحديث الأولوية', 'success');
            }

        } catch (err) {
            console.error('❌ فشل تحديث الأولوية:', err);
            showToast('فشل الاتصال', 'error');
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 🎯 Status
    // ═══════════════════════════════════════════════════════════

    async function setStatus2(status) {
        if (!state.currentReport) return;

        try {
            const data = await apiCall(`/api/reports/${state.currentReport.id}/status`, {
                method: 'POST',
                body: JSON.stringify({ status }),
            });

            if (data.success) {
                state.currentReport.status = status;

                document.querySelectorAll('[data-status-2-btn]').forEach(btn => {
                    const isActive = btn.dataset.status2Btn === status;
                    btn.classList.toggle('active', isActive);
                });

                const idx = state.reports.findIndex(r => r.id === state.currentReport.id);
                if (idx !== -1) state.reports[idx].status = status;

                state.stats.new = state.stats.new; // لا تغيير
                renderStats();
                renderList();
                showToast('✅ تم تحديث الحالة', 'success');
            }

        } catch (err) {
            console.error('❌ فشل تحديث الحالة:', err);
            showToast('فشل الاتصال', 'error');
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 📝 Notes
    // ═══════════════════════════════════════════════════════════

    async function saveNotes() {
        if (!state.currentReport) return;

        const notesEl = document.getElementById('detail-admin-notes');
        if (!notesEl) return;

        const notes = notesEl.value.trim();

        try {
            const data = await apiCall(`/api/reports/${state.currentReport.id}/notes`, {
                method: 'POST',
                body: JSON.stringify({ notes }),
            });

            if (data.success) {
                state.currentReport.admin_notes = notes;
                showToast('✅ تم حفظ الملاحظات', 'success');
            }

        } catch (err) {
            console.error('❌ فشل حفظ الملاحظات:', err);
            showToast('فشل الاتصال', 'error');
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 📦 Archive / Delete
    // ═══════════════════════════════════════════════════════════

    async function archiveCurrent() {
        if (!state.currentReport) return;

        if (!confirm('أرشفة هذا البلاغ؟')) return;

        try {
            const data = await apiCall(`/api/reports/${state.currentReport.id}/archive`, {
                method: 'POST',
            });

            if (data.success) {
                showToast('✅ تم الأرشفة', 'success');
                closeDetail();
                await loadReports();
            }

        } catch (err) {
            console.error('❌ فشل الأرشفة:', err);
            showToast('فشل الاتصال', 'error');
        }
    }

    async function deleteCurrent() {
        if (!state.currentReport) return;

        if (!confirm('⚠️ حذف نهائي؟ لا يمكن التراجع!')) return;

        try {
            const data = await apiCall(`/api/reports/${state.currentReport.id}`, {
                method: 'DELETE',
            });

            if (data.success) {
                showToast('✅ تم الحذف', 'success');
                closeDetail();
                await loadReports();
            }

        } catch (err) {
            console.error('❌ فشل الحذف:', err);
            showToast('فشل الاتصال', 'error');
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 🧰 Helpers
    // ═══════════════════════════════════════════════════════════

    function setText(id, text) {
        const el = document.getElementById(id);
        if (el) el.textContent = text;
    }

    function escapeHtml(str) {
        if (!str) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    function showLoading() {
        const el = document.getElementById('reports-loading');
        const list = document.getElementById('reports-list');
        const empty = document.getElementById('reports-empty');
        if (el) el.classList.remove('hidden');
        if (list) list.innerHTML = '';
        if (empty) empty.classList.add('hidden');
    }

    function hideLoading() {
        const el = document.getElementById('reports-loading');
        if (el) el.classList.add('hidden');
    }

    function showToast(message, type = 'info') {
        if (typeof window.showToast === 'function') {
            window.showToast(message, type);
            return;
        }
        console.log(`[${type}] ${message}`);
    }


    // ═══════════════════════════════════════════════════════════
    // 🌐 Public API
    // ═══════════════════════════════════════════════════════════

    window.Reports = {
        refresh: loadReports,
        setStatus,
        setType,
        setFilter,
        showArchived,
        openDetail,
        closeDetail,
        setPriority,
        setStatus2,
        saveNotes,
        archiveCurrent,
        deleteCurrent,
        _state: state,
    };


    // ═══════════════════════════════════════════════════════════
    // 🚀 Init
    // ═══════════════════════════════════════════════════════════

    document.addEventListener('DOMContentLoaded', () => {
        if (!document.getElementById('reports-list')) return;

        const allTypeBtn = document.querySelector('[data-type-btn="all"]');
        if (allTypeBtn) allTypeBtn.classList.add('bg-plex-hover');

        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                const modal = document.getElementById('report-detail-modal');
                if (modal && !modal.classList.contains('hidden')) {
                    closeDetail();
                }
            }
        });

        const modal = document.getElementById('report-detail-modal');
        if (modal) {
            modal.addEventListener('click', (e) => {
                if (e.target === modal) closeDetail();
            });
        }

        loadReports();
    });

})();
