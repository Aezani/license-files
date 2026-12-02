/* ============================================================
   🔑 MizPlex — إدارة API Tokens (JS)
   ============================================================
   - تحميل قائمة Tokens
   - إنشاء Token جديد
   - تفعيل/تعطيل
   - حذف
   - إلغاء الكل
   - نسخ Token / رابط Discovery
   ============================================================ */

'use strict';


// ============================================================
// 🌐 الحالة
// ============================================================

const TokensState = {
    tokens: [],
    activeToken: null,
    isLoaded: false,
};


// ============================================================
// 📥 تحميل Tokens
// ============================================================

async function loadTokens() {
    const container = document.getElementById('tokens-list');
    if (!container) return;

    try {
        const data = await apiFetch('/api/tokens');

        if (!data.success) {
            showTokenError(container, data.error || 'فشل التحميل');
            return;
        }

        TokensState.tokens = data.tokens || [];
        TokensState.activeToken = data.active_token;
        TokensState.isLoaded = true;

        renderTokens();

    } catch (err) {
        showTokenError(container, err.message || 'فشل الاتصال');
    }
}


function showTokenError(container, message) {
    container.innerHTML = `
        <div class="text-center py-8 text-red-400">
            <i data-lucide="alert-circle" class="w-10 h-10 mx-auto mb-2 opacity-50"></i>
            <p class="text-sm">${escapeHtml(message)}</p>
        </div>
    `;
    if (typeof refreshIcons === 'function') refreshIcons();
}


// ============================================================
// 🎨 عرض Tokens
// ============================================================

function renderTokens() {
    const container = document.getElementById('tokens-list');
    if (!container) return;

    if (TokensState.tokens.length === 0) {
        container.innerHTML = `
            <div class="text-center py-8 text-plex-muted">
                <div class="w-16 h-16 mx-auto mb-3 rounded-full bg-plex-hover flex items-center justify-center">
                    <i data-lucide="key-round" class="w-8 h-8 opacity-50"></i>
                </div>
                <p class="text-sm mb-1">لا توجد Tokens بعد</p>
                <p class="text-xs mb-4">أنشئ Token للسماح للتطبيقات بالاتصال</p>
                <button onclick="openCreateTokenModal()"
                        class="inline-flex items-center gap-2 bg-plex-yellow text-black font-bold px-4 py-2 rounded-lg text-sm hover:bg-plex-yellow-hover transition">
                    <i data-lucide="plus-circle" class="w-4 h-4"></i>
                    إنشاء أول Token
                </button>
            </div>
        `;
        if (typeof refreshIcons === 'function') refreshIcons();
        return;
    }

    container.innerHTML = TokensState.tokens.map(renderTokenCard).join('');
    if (typeof refreshIcons === 'function') refreshIcons();
}


function renderTokenCard(token) {
    const isActive = token.is_active === 1;
    const isCurrentActive = TokensState.activeToken &&
                            TokensState.activeToken.id === token.id;

    const lastUsed = token.last_used
        ? formatRelativeTime(token.last_used)
        : 'لم يُستخدم بعد';

    const maskedToken = maskToken(token.token);
    const devicesCount = token.devices_count || 0;

    return `
        <div class="token-card ${isActive ? '' : 'inactive'}" data-token-id="${token.id}">

            <!-- رأس البطاقة -->
            <div class="flex items-start justify-between gap-3 mb-3">
                <div class="flex-1 min-w-0">
                    <div class="flex items-center gap-2 mb-1">
                        <h3 class="font-bold text-base truncate" title="${escapeHtml(token.name)}">
                            ${escapeHtml(token.name)}
                        </h3>
                        ${isActive ? `
                            <span class="token-badge active">
                                <i data-lucide="check-circle" class="w-3 h-3"></i>
                                مفعّل
                            </span>
                        ` : `
                            <span class="token-badge inactive">
                                <i data-lucide="x-circle" class="w-3 h-3"></i>
                                معطّل
                            </span>
                        `}
                        ${isCurrentActive ? `
                            <span class="token-badge active" title="Token الافتراضي للـ Discovery">
                                <i data-lucide="star" class="w-3 h-3"></i>
                                رئيسي
                            </span>
                        ` : ''}
                    </div>
                    ${token.description ? `
                        <p class="text-xs text-plex-muted truncate">${escapeHtml(token.description)}</p>
                    ` : ''}
                </div>
            </div>

            <!-- قيمة Token -->
            <div class="token-value mb-3"
                 onclick="copyTokenValue('${escapeHtml(token.token)}')"
                 title="اضغط للنسخ">
                <i data-lucide="copy" class="w-3 h-3 inline-block ml-1 opacity-50"></i>
                ${escapeHtml(maskedToken)}
            </div>

            <!-- معلومات -->
            <div class="grid grid-cols-3 gap-3 mb-3 text-xs">
                <div>
                    <div class="text-plex-muted mb-0.5">آخر استخدام</div>
                    <div class="text-plex-text">${escapeHtml(lastUsed)}</div>
                </div>
                <div>
                    <div class="text-plex-muted mb-0.5">عدد الاستخدامات</div>
                    <div class="text-plex-text">${token.usage_count || 0}</div>
                </div>
                <div>
                    <div class="text-plex-muted mb-0.5">الأجهزة المرتبطة</div>
                    <div class="text-plex-text">
                        <i data-lucide="smartphone" class="w-3 h-3 inline-block"></i>
                        ${devicesCount}
                    </div>
                </div>
            </div>

            <!-- أزرار -->
            <div class="flex flex-wrap gap-2">
                <button onclick="copyTokenValue('${escapeHtml(token.token)}')"
                        class="token-action-btn" title="نسخ Token">
                    <i data-lucide="copy" class="w-3.5 h-3.5"></i>
                    نسخ
                </button>

                <button onclick="toggleToken(${token.id})"
                        class="token-action-btn" title="${isActive ? 'تعطيل' : 'تفعيل'}">
                    <i data-lucide="${isActive ? 'pause' : 'play'}" class="w-3.5 h-3.5"></i>
                    ${isActive ? 'تعطيل' : 'تفعيل'}
                </button>

                <button onclick="editToken(${token.id})"
                        class="token-action-btn" title="تعديل الاسم">
                    <i data-lucide="pencil" class="w-3.5 h-3.5"></i>
                    تعديل
                </button>

                <button onclick="deleteToken(${token.id}, '${escapeHtml(token.name)}')"
                        class="token-action-btn danger" title="حذف">
                    <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                    حذف
                </button>
            </div>

        </div>
    `;
}


// ============================================================
// 🎭 أدوات
// ============================================================

function maskToken(token) {
    if (!token || token.length < 20) return token || '';
    // mzp_ + 8 أول + ... + 8 آخر
    const prefix = token.substring(0, 12);
    const suffix = token.substring(token.length - 8);
    return `${prefix}...${suffix}`;
}


function formatRelativeTime(dateValue) {
    if (!dateValue) return '—';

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
    } catch (e) {
        return dateStr;
    }
}


function escapeHtml(text) {
    if (text === null || text === undefined) return '';
    const div = document.createElement('div');
    div.textContent = String(text);
    return div.innerHTML;
}


// ============================================================
// ➕ إنشاء Token جديد
// ============================================================

function openCreateTokenModal() {
    const modal = document.getElementById('create-token-modal');
    if (!modal) return;

    // تنظيف الحقول
    document.getElementById('new-token-name').value = '';
    document.getElementById('new-token-desc').value = '';

    modal.classList.add('visible');

    if (typeof refreshIcons === 'function') refreshIcons();

    setTimeout(() => {
        document.getElementById('new-token-name').focus();
    }, 150);
}


function closeCreateTokenModal(event) {
    if (event && event.target.id !== 'create-token-modal') return;

    const modal = document.getElementById('create-token-modal');
    if (modal) modal.classList.remove('visible');
}


async function createToken() {
    const nameInput = document.getElementById('new-token-name');
    const descInput = document.getElementById('new-token-desc');
    const btn = document.getElementById('create-token-btn');

    const name = (nameInput.value || '').trim();
    const description = (descInput.value || '').trim();

    if (!name) {
        if (typeof showToast === 'function') {
            showToast('يرجى إدخال اسم Token', 'warning');
        }
        nameInput.focus();
        return;
    }

    // تعطيل الزر
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i data-lucide="loader-2" class="w-5 h-5 animate-spin"></i><span>جاري الإنشاء...</span>';
        if (typeof refreshIcons === 'function') refreshIcons();
    }

    try {
        const data = await apiFetch('/api/tokens', {
            method: 'POST',
            body: { name, description },
        });

        if (data.success) {
            closeCreateTokenModal();

            // عرض Token الجديد
            showNewToken(data.token);

            // إعادة تحميل القائمة
            loadTokens();

            if (typeof showToast === 'function') {
                showToast('تم إنشاء Token', 'success', '🔑', 2500);
            }
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل الإنشاء', 'error');
            }
        }

    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i data-lucide="check" class="w-5 h-5"></i> إنشاء';
            if (typeof refreshIcons === 'function') refreshIcons();
        }
    }
}


// ============================================================
// 🎬 عرض Token بعد الإنشاء
// ============================================================

let _newTokenFullValue = '';

function showNewToken(token) {
    _newTokenFullValue = token.token;

    const display = document.getElementById('full-token-display');
    if (display) display.textContent = token.token;

    const modal = document.getElementById('show-token-modal');
    if (modal) modal.classList.add('visible');

    if (typeof refreshIcons === 'function') refreshIcons();
}


function closeShowTokenModal(event) {
    if (event && event.target.id !== 'show-token-modal') return;

    const modal = document.getElementById('show-token-modal');
    if (modal) modal.classList.remove('visible');

    _newTokenFullValue = '';
}


async function copyFullToken() {
    if (!_newTokenFullValue) return;

    const success = await copyText(_newTokenFullValue);

    if (success && typeof showToast === 'function') {
        showToast('تم نسخ Token', 'success', null, 2000);
    }
}


// ============================================================
// 📋 نسخ Token / URL
// ============================================================

async function copyTokenValue(tokenValue) {
    if (!tokenValue) return;

    const success = await copyText(tokenValue);

    if (success && typeof showToast === 'function') {
        showToast('تم نسخ Token', 'success', null, 2000);
    }
}


async function copySetupUrl() {
    const input = document.getElementById('setup-url-input');
    if (!input) return;

    const url = input.value;
    if (!url) return;

    const success = await copyText(url);

    if (success && typeof showToast === 'function') {
        showToast('تم نسخ رابط Discovery', 'success', null, 2000);
    }
}


async function copyText(text) {
    // 1. Clipboard API الحديثة
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch (e) {
        // 2. Fallback قديم
        try {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            const ok = document.execCommand('copy');
            ta.remove();
            return ok;
        } catch (e2) {
            return false;
        }
    }
}


// ============================================================
// 🔄 تفعيل/تعطيل
// ============================================================

async function toggleToken(tokenId) {
    try {
        const data = await apiFetch(`/api/tokens/${tokenId}/toggle`, {
            method: 'POST',
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast(data.message, 'success', null, 2000);
            }
            loadTokens();
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل التعديل', 'error');
            }
        }
    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// ✏️ تعديل Token
// ============================================================

async function editToken(tokenId) {
    const token = TokensState.tokens.find(t => t.id === tokenId);
    if (!token) return;

    const newName = prompt('الاسم الجديد:', token.name);
    if (!newName || newName === token.name) return;

    const newDesc = prompt('الوصف (اتركه فارغاً للإبقاء):', token.description || '');

    try {
        const body = { name: newName.trim() };
        if (newDesc !== null) body.description = newDesc.trim();

        const data = await apiFetch(`/api/tokens/${tokenId}`, {
            method: 'PUT',
            body,
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast('تم التعديل', 'success', null, 2000);
            }
            loadTokens();
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل التعديل', 'error');
            }
        }
    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// 🗑️ حذف Token
// ============================================================

async function deleteToken(tokenId, name) {
    const confirmed = confirm(
        `⚠️ حذف Token\n\n` +
        `«${name}»\n\n` +
        `• سيتم فصل كل الأجهزة المرتبطة فوراً\n` +
        `• يمكنك إنشاء Token جديد لاحقاً\n\n` +
        `هل تريد المتابعة؟`
    );

    if (!confirmed) return;

    try {
        const data = await apiFetch(`/api/tokens/${tokenId}`, {
            method: 'DELETE',
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast(data.message || 'تم الحذف', 'success', null, 3000);
            }
            loadTokens();
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل الحذف', 'error');
            }
        }
    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// 🚫 إلغاء كل Tokens
// ============================================================

async function revokeAllTokens() {
    const confirmed = confirm(
        `🚫 إلغاء كل Tokens\n\n` +
        `• سيتم تعطيل كل Tokens\n` +
        `• كل الأجهزة ستفصل فوراً\n\n` +
        `هل أنت متأكد؟`
    );

    if (!confirmed) return;

    const confirmed2 = confirm('تأكيد نهائي: هل تريد إلغاء كل Tokens؟');
    if (!confirmed2) return;

    try {
        const data = await apiFetch('/api/tokens/revoke-all', {
            method: 'POST',
        });

        if (data.success) {
            if (typeof showToast === 'function') {
                showToast(
                    `تم إلغاء ${data.tokens_revoked} Token — ${data.devices_disconnected} جهاز فُصل`,
                    'success',
                    '🚫',
                    4000
                );
            }
            loadTokens();
        } else {
            if (typeof showToast === 'function') {
                showToast(data.error || 'فشل الإلغاء', 'error');
            }
        }
    } catch (err) {
        if (typeof showToast === 'function') {
            showToast(err.message || 'فشل الاتصال', 'error');
        }
    }
}


// ============================================================
// 🌐 رابط Discovery
// ============================================================

function updateSetupUrl() {
    const input = document.getElementById('setup-url-input');
    if (!input) return;

    const url = `${window.location.origin}/setup.json`;
    input.value = url;
}


// ============================================================
// 🎬 التهيئة
// ============================================================

document.addEventListener('DOMContentLoaded', () => {
    // تحديث رابط Discovery
    updateSetupUrl();

    // تحميل Tokens
    loadTokens();

    // ESC لإغلاق Modals
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeCreateTokenModal();
            closeShowTokenModal();
        }
    });
});


// ============================================================
// 📤 تصدير للاستخدام العام
// ============================================================

window.TokensState = TokensState;
window.loadTokens = loadTokens;
window.openCreateTokenModal = openCreateTokenModal;
window.closeCreateTokenModal = closeCreateTokenModal;
window.createToken = createToken;
window.showNewToken = showNewToken;
window.closeShowTokenModal = closeShowTokenModal;
window.copyFullToken = copyFullToken;
window.copyTokenValue = copyTokenValue;
window.copySetupUrl = copySetupUrl;
window.toggleToken = toggleToken;
window.editToken = editToken;
window.deleteToken = deleteToken;
window.revokeAllTokens = revokeAllTokens;
window.updateSetupUrl = updateSetupUrl;
