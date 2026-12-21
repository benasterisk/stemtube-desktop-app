/**
 * What the updates brought, told to the user.
 *
 * The update status sent by the server (/api/admin/update-status) carries the
 * entries of static/update-notes.json: `notes` (the latest ones) and
 * `unseen_notes` (those this user has not read yet). This file shows them:
 * once in a window when the app opens after an update, and at all times in
 * Settings > Updates. Closing the window records the entries as read.
 *
 * Each entry has its text in French and English ("fr", "en") and, under "texts",
 * in any other language of the interface; the language of
 * the interface (static/js/i18n.js) picks one, English when it is missing. The
 * labels around the entries are written in English here and translated by
 * i18n.js like the rest of the page.
 */
(function () {
    'use strict';

    const LANG = (window.StemTubeI18n && window.StemTubeI18n.lang)
        || (navigator.language || 'en').toLowerCase().split('-')[0];
    const LABELS = {
        windowTitle: 'StemTube was updated',
        intro: 'What this update brings:',
        close: 'OK',
        latest: 'Latest changes'
    };

    function esc(str) {
        const d = document.createElement('div');
        d.textContent = str == null ? '' : String(str);
        return d.innerHTML;
    }

    // The entry in the user's language, or in English when it is missing.
    function textOf(entry) {
        // "fr" and "en" sit on the entry itself, the other languages under "texts"
        // (a language code such as "id" would clash with the fields of the entry).
        const own = (LANG === 'fr' || LANG === 'en') ? entry[LANG] : null;
        const text = (entry.texts && entry.texts[LANG]) || own || entry.en || entry.fr;
        return (text && text.title && Array.isArray(text.items)) ? text : null;
    }

    function dateLabel(iso) {
        const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
        if (!m) return '';
        // Built from its parts: new Date('2026-12-20') is midnight UTC, which
        // is the day before in every time zone west of Greenwich.
        const d = new Date(+m[1], +m[2] - 1, +m[3]);
        try {
            return d.toLocaleDateString(LANG,
                { day: 'numeric', month: 'long', year: 'numeric' });
        } catch (e) {
            return iso;
        }
    }

    function ensureStyle() {
        if (document.getElementById('updateNotesStyle')) return;
        const style = document.createElement('style');
        style.id = 'updateNotesStyle';
        style.textContent = [
            '.update-note { margin: 0 0 14px; }',
            '.update-note:last-child { margin-bottom: 0; }',
            '.update-note-title { font-weight: 600; font-size: 0.95rem; }',
            '.update-note-date { font-weight: 400; font-size: 0.8rem; color: var(--text-secondary); margin-left: 6px; white-space: nowrap; }',
            '.update-note ul { margin: 6px 0 0; padding-left: 20px; }',
            '.update-note li { margin: 3px 0; font-size: 0.88rem; line-height: 1.4; }',
            '.update-notes-intro { margin: 0 0 12px; font-size: 0.88rem; color: var(--text-secondary); }',
            // The list scrolls between a title and an OK button that stay in view.
            '#updateNotesModal .modal-content { max-width: 560px; display: flex; flex-direction: column; overflow: hidden; }',
            '#updateNotesModal .modal-body { overflow-y: auto; scrollbar-width: thin; scrollbar-color: var(--border-color) transparent; }',
            '#updateNotesModal .modal-header, #updateNotesModal .modal-footer { flex: none; }',
            // Same look as the Save button of the settings window.
            '.update-notes-ok { padding: var(--spacing-sm, 8px) var(--spacing-md, 16px); min-width: 80px; background-color: var(--accent-color); color: white; border: none; border-radius: var(--border-radius, 6px); cursor: pointer; }',
            '.update-notes-ok:hover { background-color: var(--accent-hover, var(--accent-color)); }',
            '#updateNotes { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border-color); }',
            '#updateNotes h4 { margin: 0 0 8px; font-size: 0.9rem; font-weight: 600; }',
            '#updateNotes details { margin: 0 0 6px; }',
            '#updateNotes summary { cursor: pointer; font-size: 0.88rem; }',
            '#updateNotes details ul { margin: 6px 0 8px; padding-left: 22px; }',
            '#updateNotes details li { margin: 3px 0; font-size: 0.85rem; line-height: 1.4; color: var(--text-secondary); }'
        ].join('\n');
        document.head.appendChild(style);
    }

    function itemsHtml(text) {
        // already in the user's language: i18n.js must leave it alone
        return '<ul translate="no">' + text.items.map(i => '<li>' + esc(i) + '</li>').join('') + '</ul>';
    }

    // Entries as plain blocks: the window, and the result of "Check for updates".
    function blocksHtml(entries) {
        return (entries || []).map(entry => {
            const text = textOf(entry);
            if (!text) return '';
            return '<div class="update-note">' +
                '<div class="update-note-title" translate="no">' + esc(text.title) +
                '<span class="update-note-date">' + esc(dateLabel(entry.date)) + '</span></div>' +
                itemsHtml(text) + '</div>';
        }).join('');
    }

    // What "Check for updates" just installed, shown under its result line.
    function summaryHtml(entries) {
        const blocks = blocksHtml(entries);
        if (!blocks) return '';
        ensureStyle();
        return '<p class="update-notes-intro" style="margin-top:10px;">' + esc(LABELS.intro) + '</p>' + blocks;
    }

    // Settings > Updates: the latest entries, the newest one unfolded.
    function renderSettings(status) {
        const section = document.getElementById('updatesSection');
        if (!section) return;
        let box = document.getElementById('updateNotes');
        const entries = ((status && status.notes) || []).filter(textOf);
        if (!entries.length) {
            if (box) box.remove();
            return;
        }
        ensureStyle();
        if (!box) {
            box = document.createElement('div');
            box.id = 'updateNotes';
            section.appendChild(box);
        }
        box.innerHTML = '<h4>' + esc(LABELS.latest) + '</h4>' + entries.map((entry, i) => {
            const text = textOf(entry);
            return '<details' + (i === 0 ? ' open' : '') + '><summary translate="no">' + esc(text.title) +
                '<span class="update-note-date">' + esc(dateLabel(entry.date)) + '</span></summary>' +
                itemsHtml(text) + '</details>';
        }).join('');
    }

    function markSeen() {
        const headers = (typeof getCsrfToken === 'function') ? { 'X-CSRF-Token': getCsrfToken() } : {};
        fetch('/api/admin/update-notes-seen', { method: 'POST', headers: headers }).catch(() => {});
    }

    // The window shown once after an update. Any way of closing it counts as read.
    function showWindow(entries) {
        const blocks = blocksHtml(entries);
        if (!blocks || document.getElementById('updateNotesModal')) return;
        ensureStyle();
        const modal = document.createElement('div');
        modal.className = 'modal';
        modal.id = 'updateNotesModal';
        modal.style.display = 'flex';
        modal.innerHTML =
            '<div class="modal-content">' +
                '<div class="modal-header">' +
                    '<h2><i class="fas fa-gift"></i> ' + esc(LABELS.windowTitle) + '</h2>' +
                    '<span class="close-button" data-close>&times;</span>' +
                '</div>' +
                '<div class="modal-body">' +
                    '<p class="update-notes-intro">' + esc(LABELS.intro) + '</p>' + blocks +
                '</div>' +
                '<div class="modal-footer">' +
                    '<button type="button" class="update-notes-ok" data-close>' + esc(LABELS.close) + '</button>' +
                '</div>' +
            '</div>';
        const close = () => {
            modal.remove();
            document.removeEventListener('keydown', onKey);
            markSeen();
        };
        const onKey = (e) => { if (e.key === 'Escape') close(); };
        modal.addEventListener('click', (e) => {
            if (e.target === modal || e.target.closest('[data-close]')) close();
        });
        document.addEventListener('keydown', onKey);
        document.body.appendChild(modal);
    }

    function announce() {
        fetch('/api/admin/update-status')
            .then(r => r.json())
            .then(data => {
                if (data && data.success && data.status) showWindow(data.status.unseen_notes);
            })
            .catch(() => {});
    }

    window.UpdateNotes = { renderSettings, summaryHtml, showWindow };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', announce);
    } else {
        announce();
    }
})();
