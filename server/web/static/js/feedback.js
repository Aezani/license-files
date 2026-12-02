/**
 * 📬 MizPlex — صندوق البريد (Feedback Panel)
 * =============================================
 * - عرض الرسائل مع فلاتر
 * - تفاصيل الرسالة
 * - إرسال الرد
 * - أرشفة / حذف / أولوية / ملاحظات
 *
 * ✅ الإصدار 1.0
 */

(function () {
    'use strict';

    // ═══════════════════════════════════════════════════════════
    // 🧠 State
    // ═══════════════════════════════════════════════════════════

    const state = {
        messages: [],
        filtered: [],
        stats: {
            total: 0,
            new: 0,
            read: 0,
            replied: 0,
            archived: 0,
            urgent: 0,
        },
        statusFilter: null,       // 'new' | 'read' | 'replied' | null
        typeFilter: null,         // 'suggestion' | ... | null
        showArchived: false,
        currentMessage: null,
        loading: false,
    };


    // ═══════════════════════════════════════════════════════════
    // 🎨 Type Labels + Colors
    // ═══════════════════════════════════════════════════════════

    const TYPE_LABELS = {
        suggestion: { ar: 'اقتراح', icon: '💡', color: 'text-blue-400' },
        complaint:  { ar: 'شكوى',  icon: '😤', color: 'text-orange-400' },
        bug:        { ar: 'خطأ',   icon: '🐞', color: 'text-red-400' },
        question:   { ar: 'استفسار', icon: '❓', color: 'text-purple-400' },
        other:      { ar: 'أخرى',  icon: '📝', color: 'text-gray-400' },
    };

    const STATUS_LABELS = {
        new:      { ar: 'جديدة', color: 'bg-blue-900/40 text-blue-300' },
        read:     { ar: 'مقروءة', color: 'bg-yellow-900/40 text-yellow-300' },
        replied:  { ar: 'مردودة', color: 'bg-green-900/40 text-green-300' },
        archived: { ar: 'مؤرشفة', color: 'bg-purple-900/40 text-purple-300' },
    };


    // ═══════════════════════════════════════════════════════════
    // 🌐 API Helpers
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

    async function loadMessages() {
        if (state.loading) return;

        state.loading = true;
        showLoading();

        try {
            const params = new URLSearchParams();
            params.append('limit', '200');
            params.append('archived', state.showArchived ? '1' : '0');

            if (state.statusFilter) params.append('status', state.statusFilter);
            if (state.typeFilter) params.append('type', state.typeFilter);

            const data = await apiCall(`/api/feedback/list?${params.toString()}`);

            if (data.success) {
                state.messages = data.messages || [];
                state.stats = data.stats || state.stats;

                applyFilters();
                renderStats();
                renderList();
            } else {
                showToast('فشل تحميل الرسائل', 'error');
            }

        } catch (err) {
            console.error('❌ فشل تحميل الرسائل:', err);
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
        let list = [...state.messages];

        if (state.statusFilter) {
            list = list.filter(m => m.status === state.statusFilter);
        }

        if (state.typeFilter) {
            list = list.filter(m => m.type === state.typeFilter);
        }

        state.filtered = list;
    }

    function setStatus(status) {
        state.statusFilter = status;
        state.showArchived = false;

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
        state.showArchived = true;
        state.statusFilter = null;
        loadMessages();
    }

    function setFilter(type) {
        // 'all' → إعادة تعيين الكل
        state.statusFilter = null;
        state.typeFilter = null;
        state.showArchived = false;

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

        loadMessages();
    }


    // ═══════════════════════════════════════════════════════════
    // 📊 Render Stats
    // ═══════════════════════════════════════════════════════════

    function renderStats() {
        const set = (id, value) => {
            const el = document.getElementById(id);
            if (el) el.textContent = value ?? 0;
        };

        set('stat-total', state.stats.total);
        set('stat-new', state.stats.new);
        set('stat-read', state.stats.read);
        set('stat-replied', state.stats.replied);
        set('stat-archived', state.stats.archived);

        // Badge في sidebar
        const sidebarBadge = document.getElementById('feedback-sidebar-badge');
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
        const list = document.getElementById('feedback-list');
        const empty = document.getElementById('feedback-empty');
        const countLabel = document.getElementById('feedback-count-label');

        if (!list) return;

        if (countLabel) {
            countLabel.textContent = `${state.filtered.length} رسالة`;
        }

        if (state.filtered.length === 0) {
            list.innerHTML = '';
            if (empty) empty.classList.remove('hidden');
            return;
        }

        if (empty) empty.classList.add('hidden');

        list.innerHTML = state.filtered.map(msg => renderItem(msg)).join('');

        // Re-init Lucide icons
        if (typeof lucide !== 'undefined') {
            lucide.createIcons();
        }
    }

    function renderItem(msg) {
        const typeInfo = TYPE_LABELS[msg.type] || TYPE_LABELS.other;
        const statusInfo = STATUS_LABELS[msg.status] || STATUS_LABELS.new;

        const isUnread = msg.status === 'new';
        const isUrgent = msg.priority === 2;

        const excerpt = (msg.content || '').length > 120
            ? (msg.content || '').substring(0, 120) + '...'
            : (msg.content || '');

        const createdAt = msg.created_at_iso
            ? new Date(msg.created_at_iso).toLocaleString('ar-EG', {
                year: 'numeric', month: 'short', day: 'numeric',
                hour: '2-digit', minute: '2-digit',
            })
            : (msg.created_at || '');

        const replyBadge = msg.reply
            ? `<span class="text-xs px-2 py-0.5 rounded-full bg-green-900/40 text-green-300 inline-flex items-center gap-1">
                   <i data-lucide="check-check" class="w-3 h-3"></i>
                   تم الرد
               </span>`
            : '';

        const urgentBadge = isUrgent
            ? `<span class="text-xs px-2 py-0.5 rounded-full bg-red-900/40 text-red-300">🔥 عاجل</span>`
            : '';

        return `
            <div class="feedback-item ${isUnread ? 'unread' : ''} ${isUrgent ? 'urgent' : ''}
                        bg-plex-card border border-plex-border rounded-xl p-4 cursor-pointer"
                 onclick="Feedback.openDetail(${msg.id})">

                <div class="flex items-start gap-3">

                    <div class="w-10 h-10 rounded-lg bg-plex-hover flex items-center justify-center flex-shrink-0">
                        <span class="text-lg">${typeInfo.icon}</span>
                    </div>

                    <div class="flex-1 min-w-0">

                        <div class="flex items-center gap-2 flex-wrap mb-1">
                            <span class="text-sm font-bold">${escapeHtml(msg.device_name || 'جهاز غير معروف')}</span>
                            <span class="text-xs px-2 py-0.5 rounded-full bg-plex-hover">${typeInfo.ar}</span>
                            <span class="text-xs px-2 py-0.5 rounded-full ${statusInfo.color}">${statusInfo.ar}</span>
                            ${urgentBadge}
                            ${replyBadge}
                        </div>

                        <p class="text-sm text-plex-text/80 line-clamp-2 mb-2">
                            ${escapeHtml(excerpt)}
                        </p>

                        <div class="flex items-center gap-3 text-xs text-plex-muted">
                            <span class="flex items-center gap-1">
                                <i data-lucide="clock" class="w-3 h-3"></i>
                                ${createdAt}
                            </span>
                            <span class="flex items-center gap-1">
                                <i data-lucide="smartphone" class="w-3 h-3"></i>
                                ${escapeHtml(msg.device_model || '—')}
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

    async function openDetail(messageId) {
        try {
            const data = await apiCall(`/api/feedback/${messageId}`);

            if (!data.success) {
                showToast('فشل تحميل الرسالة', 'error');
                return;
            }

            state.currentMessage = data.message;
            renderDetail(data.message);

            const modal = document.getElementById('feedback-detail-modal');
            if (modal) modal.classList.remove('hidden');

            // حدّث القائمة (لأن الرسالة قد تكون صارت "مقروءة")
            const idx = state.messages.findIndex(m => m.id === messageId);
            if (idx !== -1 && state.messages[idx].status === 'new') {
                state.messages[idx].status = 'read';
                state.stats.new = Math.max(0, state.stats.new - 1);
                state.stats.read += 1;
                renderStats();
                applyFilters();
                renderList();
            }

            if (typeof lucide !== 'undefined') {
                lucide.createIcons();
            }

        } catch (err) {
            console.error('❌ فشل فتح الرسالة:', err);
            showToast('فشل الاتصال بالسيرفر', 'error');
        }
    }

    function renderDetail(msg) {
        const typeInfo = TYPE_LABELS[msg.type] || TYPE_LABELS.other;

        // Header
        const titleEl = document.getElementById('detail-title');
        const subtitleEl = document.getElementById('detail-subtitle');
        const iconEl = document.getElementById('detail-type-icon');

        if (titleEl) {
            titleEl.textContent = `${typeInfo.icon} ${typeInfo.ar}`;
        }
        if (subtitleEl) {
            const dt = msg.created_at_iso
                ? new Date(msg.created_at_iso).toLocaleString('ar-EG')
                : (msg.created_at || '');
            subtitleEl.textContent = dt;
        }
        if (iconEl) {
            iconEl.innerHTML = `<span class="text-xl">${typeInfo.icon}</span>`;
        }

        // بيانات المرسل
        setText('detail-device-name', msg.device_name || 'جهاز غير معروف');
        setText('detail-device-model', msg.device_model || '—');
        setText('detail-device-os', msg.device_os || '—');
        setText('detail-app-version', msg.app_version || '—');
        setText('detail-ip', msg.ip_address || '—');

        // نص الرسالة
        setText('detail-content', msg.content || '');
        setText('detail-type-badge', typeInfo.ar);

        // الرد
        const replySection = document.getElementById('detail-reply-section');
        const replyContent = document.getElementById('detail-reply-content');
        const replyMeta = document.getElementById('detail-reply-meta');

        if (msg.reply) {
            if (replySection) replySection.classList.remove('hidden');
            if (replyContent) replyContent.textContent = msg.reply.content || '';
            if (replyMeta) {
                const rt = msg.reply.created_at_iso
                    ? new Date(msg.reply.created_at_iso).toLocaleString('ar-EG')
                    : (msg.reply.created_at || '');
                replyMeta.textContent = `📅 ${rt}`;
            }
        } else {
            if (replySection) replySection.classList.add('hidden');
        }

        // ملاحظات الأدمن
        const notesEl = document.getElementById('detail-admin-notes');
        if (notesEl) notesEl.value = msg.admin_notes || '';

        // الأولوية
        document.querySelectorAll('[data-priority-btn]').forEach(btn => {
            const isActive = parseInt(btn.dataset.priorityBtn, 10) === (msg.priority || 0);
            btn.classList.toggle('active', isActive);
        });

        // عداد الرد
        const replyInput = document.getElementById('detail-reply-input');
        if (replyInput) {
            replyInput.value = '';
            updateCharCount();
        }
    }

    function closeDetail() {
        const modal = document.getElementById('feedback-detail-modal');
        if (modal) modal.classList.add('hidden');
        state.currentMessage = null;
    }


    // ═══════════════════════════════════════════════════════════
    // 💬 Send Reply
    // ═══════════════════════════════════════════════════════════

    async function sendReply() {
        if (!state.currentMessage) return;

        const input = document.getElementById('detail-reply-input');
        if (!input) return;

        const content = input.value.trim();

        if (!content) {
            showToast('اكتب نص الرد أولاً', 'warning');
            return;
        }

        if (content.length > 500) {
            showToast('الرد طويل جداً (500 حرف كحد أقصى)', 'error');
            return;
        }

        try {
            const data = await apiCall(`/api/feedback/${state.currentMessage.id}/reply`, {
                method: 'POST',
                body: JSON.stringify({ content }),
            });

            if (data.success) {
                showToast('✅ تم إرسال الرد', 'success');
                input.value = '';
                updateCharCount();

                // حدّث الحالة محلياً
                state.currentMessage.status = 'replied';
                state.currentMessage.reply = {
                    content,
                    created_at: new Date().toISOString(),
                };

                renderDetail(state.currentMessage);

                // حدّث في القائمة
                const idx = state.messages.findIndex(m => m.id === state.currentMessage.id);
                if (idx !== -1) {
                    state.messages[idx].status = 'replied';
                }

                state.stats.new = Math.max(0, state.stats.new);
                applyFilters();
                renderList();
                await loadMessages();

            } else {
                showToast(data.error || 'فشل إرسال الرد', 'error');
            }

        } catch (err) {
            console.error('❌ فشل إرسال الرد:', err);
            showToast('فشل الاتصال بالسيرفر', 'error');
        }
    }

    function updateCharCount() {
        const input = document.getElementById('detail-reply-input');
        const counter = document.getElementById('reply-char-count');
        if (input && counter) {
            counter.textContent = input.value.length;
        }
    }


    // ═══════════════════════════════════════════════════════════
    // ⚡ Priority
    // ═══════════════════════════════════════════════════════════

    async function setPriority(priority) {
        if (!state.currentMessage) return;

        try {
            const data = await apiCall(`/api/feedback/${state.currentMessage.id}/priority`, {
                method: 'POST',
                body: JSON.stringify({ priority }),
            });

            if (data.success) {
                state.currentMessage.priority = priority;

                document.querySelectorAll('[data-priority-btn]').forEach(btn => {
                    const isActive = parseInt(btn.dataset.priorityBtn, 10) === priority;
                    btn.classList.toggle('active', isActive);
                });

                const idx = state.messages.findIndex(m => m.id === state.currentMessage.id);
                if (idx !== -1) state.messages[idx].priority = priority;

                renderList();
                showToast('✅ تم تحديث الأولوية', 'success');
            }

        } catch (err) {
            console.error('❌ فشل تحديث الأولوية:', err);
            showToast('فشل الاتصال', 'error');
        }
    }


    // ═══════════════════════════════════════════════════════════
    // 📝 Save Notes
    // ═══════════════════════════════════════════════════════════

    async function saveNotes() {
        if (!state.currentMessage) return;

        const notesEl = document.getElementById('detail-admin-notes');
        if (!notesEl) return;

        const notes = notesEl.value.trim();

        try {
            const data = await apiCall(`/api/feedback/${state.currentMessage.id}/notes`, {
                method: 'POST',
                body: JSON.stringify({ notes }),
            });

            if (data.success) {
                state.currentMessage.admin_notes = notes;
                showToast('✅ تم حفظ الملاحظات', 'success');
            } else {
                showToast(data.error || 'فشل الحفظ', 'error');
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
        if (!state.currentMessage) return;

        if (!confirm('أرشفة هذه الرسالة؟')) return;

        try {
            const data = await apiCall(`/api/feedback/${state.currentMessage.id}/archive`, {
                method: 'POST',
            });

            if (data.success) {
                showToast('✅ تم الأرشفة', 'success');
                closeDetail();
                await loadMessages();
            } else {
                showToast(data.error || 'فشل الأرشفة', 'error');
            }

        } catch (err) {
            console.error('❌ فشل الأرشفة:', err);
            showToast('فشل الاتصال', 'error');
        }
    }

    async function deleteCurrent() {
        if (!state.currentMessage) return;

        if (!confirm('⚠️ حذف نهائي؟ لا يمكن التراجع!')) return;

        try {
            const data = await apiCall(`/api/feedback/${state.currentMessage.id}`, {
                method: 'DELETE',
            });

            if (data.success) {
                showToast('✅ تم الحذف', 'success');
                closeDetail();
                await loadMessages();
            } else {
                showToast(data.error || 'فشل الحذف', 'error');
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
        const el = document.getElementById('feedback-loading');
        const list = document.getElementById('feedback-list');
        const empty = document.getElementById('feedback-empty');
        if (el) el.classList.remove('hidden');
        if (list) list.innerHTML = '';
        if (empty) empty.classList.add('hidden');
    }

    function hideLoading() {
        const el = document.getElementById('feedback-loading');
        if (el) el.classList.add('hidden');
    }

    function showToast(message, type = 'info') {
        if (typeof window.showToast === 'function') {
            window.showToast(message, type);
            return;
        }
        // fallback
        console.log(`[${type}] ${message}`);
    }


    // ═══════════════════════════════════════════════════════════
    // 🌐 Public API
    // ═══════════════════════════════════════════════════════════

    window.Feedback = {
        refresh: loadMessages,
        setStatus,
        setType,
        setFilter,
        showArchived,
        openDetail,
        closeDetail,
        sendReply,
        setPriority,
        saveNotes,
        archiveCurrent,
        deleteCurrent,
        _state: state,
    };


    // ═══════════════════════════════════════════════════════════
    // 🚀 Init
    // ═══════════════════════════════════════════════════════════

    document.addEventListener('DOMContentLoaded', () => {
        // فقط في صفحة صندوق البريد
        if (!document.getElementById('feedback-list')) return;

        // فعّل زر "الكل" افتراضياً
        const allTypeBtn = document.querySelector('[data-type-btn="all"]');
        if (allTypeBtn) allTypeBtn.classList.add('bg-plex-hover');

        // عداد الرد
        const replyInput = document.getElementById('detail-reply-input');
        if (replyInput) {
            replyInput.addEventListener('input', updateCharCount);
        }

        // ESC لإغلاق النافذة
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                const modal = document.getElementById('feedback-detail-modal');
                if (modal && !modal.classList.contains('hidden')) {
                    closeDetail();
                }
            }
        });

        // إغلاق بالنقر على الخلفية
        const modal = document.getElementById('feedback-detail-modal');
        if (modal) {
            modal.addEventListener('click', (e) => {
                if (e.target === modal) closeDetail();
            });
        }

        // تحميل أولي
        loadMessages();
    });

})();
