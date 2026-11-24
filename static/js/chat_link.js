/* Chat link page client (templates/chat_links/chat.html,
 * docs/modules/chat-links.md).
 *
 * The server keeps the conversation; this script sends only the new turn
 * and streams the reply (SSE over fetch). localStorage `oqb_chat_links`
 * remembers, per link token, the current chat id plus a short text copy so
 * the page can offer "Continue previous chat" or show the copy after the
 * server has dropped an unsaved chat.
 *
 * The live-Markdown helpers below are a deliberate copy of the ones in
 * base.html (standalone pages carry their own), plus a small sanitiser:
 * streamed HTML is transient and replaced by the server's bleach output on
 * `done`.
 */
(function () {
    'use strict';

    var cfgEl = document.getElementById('clConfig');
    if (!cfgEl) return;
    var CFG = JSON.parse(cfgEl.textContent || '{}');
    var STORE_KEY = 'oqb_chat_links';
    var MAX_LOCAL_MESSAGES = 60;
    var CLIENT_MAX_DIM = 2000;
    var MAX_FILE_BYTES = 15 * 1024 * 1024;

    var $ = function (id) { return document.getElementById(id); };
    var thread = $('clThread');
    var composer = $('clComposer');
    var input = $('clInput');
    var sendBtn = $('clSend');
    var fileInput = $('clFile');
    var attachBtn = $('clAttach');
    var staged = $('clStaged');
    var composerError = $('clComposerError');
    var remainingEl = $('clRemaining');
    var newChatBtn = $('clNewChat');
    var limitNote = $('clLimitNote');

    var state = {
        sessionId: null,
        remaining: CFG.allowedTurns,
        staged: [],
        streaming: false,
        pendingName: null,
        local: [],
    };

    // ------------------------------------------------------------ storage
    function loadStore() {
        try { return JSON.parse(localStorage.getItem(STORE_KEY) || '{}') || {}; } catch (e) { return {}; }
    }
    function saveStore(store) {
        try { localStorage.setItem(STORE_KEY, JSON.stringify(store)); } catch (e) { /* quota / private mode */ }
    }
    function entry() {
        var store = loadStore();
        return store[CFG.token] || null;
    }
    function setEntry(value) {
        var store = loadStore();
        if (value) store[CFG.token] = value; else delete store[CFG.token];
        saveStore(store);
    }
    function rememberLocal() {
        if (!state.sessionId) return;
        var e = entry() || {};
        e.session_id = state.sessionId;
        e.updated_at = new Date().toISOString();
        e.created_at = e.created_at || e.updated_at;
        e.messages = state.local.slice(-MAX_LOCAL_MESSAGES);
        setEntry(e);
    }

    // ------------------------------------------------- markdown (live copy)
    var live = (function () {
        var configured = false;
        var cache = new Map();
        function configureOnce() {
            if (configured || typeof marked === 'undefined') return;
            if (marked.setOptions) marked.setOptions({ gfm: true, breaks: false, mangle: false, headerIds: false });
            configured = true;
        }
        function renderMath(formula, display) {
            var key = (display ? 'D|' : 'I|') + formula;
            if (cache.has(key)) return cache.get(key);
            var html;
            try {
                html = katex.renderToString(formula, { displayMode: display, throwOnError: false, output: 'html' });
            } catch (e) {
                html = '<code>' + escapeHtml(formula) + '</code>';
            }
            if (cache.size > 500) cache.delete(cache.keys().next().value);
            cache.set(key, html);
            return html;
        }
        function preprocessMath(text) {
            if (!text || typeof katex === 'undefined') return text;
            text = text.replace(/\$\$([\s\S]+?)\$\$/g, function (_m, f) {
                return '\n\n<div class="katex-display-wrap">' + renderMath(f.trim(), true) + '</div>\n\n';
            });
            return text.replace(/(?<![\\$])\$[ \t]*([^\n$]*?[^\s$])[ \t]*\$(?!\d)/g, function (_m, f) {
                return renderMath(f, false);
            });
        }
        function render(text) {
            configureOnce();
            if (typeof marked === 'undefined' || !marked.parse) {
                return escapeHtml(text || '').replace(/\n/g, '<br>');
            }
            try { return sanitize(marked.parse(preprocessMath(text || ''))); } catch (e) { return escapeHtml(text || ''); }
        }
        return { render: render };
    })();

    var DROP_TAGS = 'script,style,iframe,object,embed,link,meta,form,input,button,textarea,select,base,frame,frameset';
    function sanitize(html) {
        var doc = new DOMParser().parseFromString('<body>' + html + '</body>', 'text/html');
        doc.body.querySelectorAll(DROP_TAGS).forEach(function (el) { el.remove(); });
        doc.body.querySelectorAll('*').forEach(function (el) {
            Array.prototype.slice.call(el.attributes).forEach(function (attr) {
                var name = attr.name.toLowerCase();
                var value = String(attr.value || '').trim().toLowerCase();
                if (name.indexOf('on') === 0 || name === 'srcdoc' || (name === 'style' && /url\(/.test(value))) {
                    el.removeAttribute(attr.name);
                } else if ((name === 'href' || name === 'src' || name === 'xlink:href' || name === 'action')
                           && (value.indexOf('javascript:') === 0 || value.indexOf('vbscript:') === 0
                               || (value.indexOf('data:') === 0 && value.indexOf('data:image/') !== 0))) {
                    el.removeAttribute(attr.name);
                }
            });
        });
        return doc.body.innerHTML;
    }

    function escapeHtml(s) {
        var div = document.createElement('div');
        div.textContent = s == null ? '' : String(s);
        return div.innerHTML;
    }

    function typeset(el) {
        if (!el || typeof renderMathInElement !== 'function') return;
        try {
            renderMathInElement(el, {
                delimiters: [
                    { left: '$$', right: '$$', display: true },
                    { left: '$', right: '$', display: false },
                    { left: '\\(', right: '\\)', display: false },
                    { left: '\\[', right: '\\]', display: true },
                ],
                throwOnError: false,
                trust: false,
            });
        } catch (e) { /* keep the page usable */ }
    }

    // ----------------------------------------------------------- rendering
    function scrollDown() {
        window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
    }

    function userBubble(text, images, target) {
        var div = document.createElement('div');
        div.className = 'cl-bubble cl-user';
        if (text) div.appendChild(document.createTextNode(text));
        (images || []).forEach(function (src) {
            var img = document.createElement('img');
            img.className = 'cl-thumb d-block';
            img.src = src;
            img.alt = '';
            div.appendChild(img);
        });
        (target || thread).appendChild(div);
        return div;
    }

    function assistantBubble(html, target) {
        var div = document.createElement('div');
        div.className = 'cl-bubble cl-assistant md-body';
        if (html == null) {
            div.innerHTML = '<span class="cl-typing text-muted"></span>';
        } else {
            div.innerHTML = html;
            typeset(div);
        }
        (target || thread).appendChild(div);
        return div;
    }

    function clearThread() {
        var welcome = $('clWelcome');
        thread.innerHTML = '';
        if (welcome) thread.appendChild(welcome);
    }

    function showComposerError(message) {
        composerError.textContent = message || '';
        composerError.classList.toggle('d-none', !message);
    }

    function updateRemaining() {
        var left = Math.max(0, state.remaining);
        if (CFG.limited) {
            remainingEl.textContent = OQB.t('{n} messages left', { n: left });
            remainingEl.classList.remove('d-none');
        }
        var blocked = left <= 0 || !CFG.endpointOk;
        if (input) input.disabled = blocked || state.streaming;
        if (attachBtn) attachBtn.disabled = blocked || state.streaming || !CFG.vision;
        sendBtn.disabled = blocked || state.streaming;
        limitNote.classList.toggle('d-none', left > 0);
    }

    function showComposer() {
        composer.classList.remove('d-none');
        newChatBtn.classList.remove('d-none');
        if (attachBtn && !CFG.vision) attachBtn.title = OQB.t("This chat's model cannot see images. Send text only.");
        updateRemaining();
        if (input && !input.disabled) input.focus();
    }

    // ----------------------------------------------------------- staging
    function renderStaged() {
        staged.innerHTML = '';
        state.staged.forEach(function (du, i) {
            var wrap = document.createElement('span');
            wrap.className = 'cl-staged-item';
            var img = document.createElement('img');
            img.src = du;
            img.alt = '';
            var rm = document.createElement('button');
            rm.type = 'button';
            rm.className = 'btn btn-sm btn-danger rounded-circle';
            rm.textContent = '×';
            rm.setAttribute('aria-label', OQB.t('Remove'));
            rm.addEventListener('click', function () { state.staged.splice(i, 1); renderStaged(); });
            wrap.appendChild(img);
            wrap.appendChild(rm);
            staged.appendChild(wrap);
        });
        staged.classList.toggle('d-none', state.staged.length === 0);
    }

    function downscale(file) {
        return new Promise(function (resolve, reject) {
            var url = URL.createObjectURL(file);
            var img = new Image();
            img.onload = function () {
                var w = img.naturalWidth, h = img.naturalHeight;
                var scale = Math.min(1, CLIENT_MAX_DIM / Math.max(w, h));
                var canvas = document.createElement('canvas');
                canvas.width = Math.max(1, Math.round(w * scale));
                canvas.height = Math.max(1, Math.round(h * scale));
                var ctx = canvas.getContext('2d');
                ctx.fillStyle = '#fff';
                ctx.fillRect(0, 0, canvas.width, canvas.height);
                ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
                URL.revokeObjectURL(url);
                resolve(canvas.toDataURL('image/jpeg', 0.9));
            };
            img.onerror = function () { URL.revokeObjectURL(url); reject(new Error('decode')); };
            img.src = url;
        });
    }

    function stageFiles(files) {
        if (!CFG.allowImages || !CFG.vision) return;
        var list = Array.prototype.filter.call(files || [], function (f) { return f && /^image\//.test(f.type); });
        var room = CFG.maxImagesPerTurn - state.staged.length;
        if (list.length > room) {
            showComposerError(OQB.t('Attach at most {n} images per message.', { n: CFG.maxImagesPerTurn }));
            list = list.slice(0, Math.max(0, room));
        }
        list.forEach(function (f) {
            if (f.size > MAX_FILE_BYTES) {
                showComposerError(OQB.t('The attached images are too large. Send fewer or smaller images.'));
                return;
            }
            downscale(f).then(function (du) {
                state.staged.push(du);
                renderStaged();
            }, function () {
                showComposerError(OQB.t('Could not read an attached image.'));
            });
        });
    }

    // ----------------------------------------------------------- network
    async function jsonError(resp) {
        try {
            var data = await resp.json();
            return data.error || OQB.t('Something went wrong. Try again.');
        } catch (e) {
            return OQB.t('Something went wrong. Try again.');
        }
    }

    async function startSession(name) {
        var resp = await fetch(CFG.sessionsUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name || '' }),
        });
        if (!resp.ok) throw new Error(await jsonError(resp));
        var data = await resp.json();
        state.sessionId = data.session_id;
        state.remaining = data.remaining;
        state.local = [];
        setEntry({ session_id: data.session_id, created_at: data.created_at, display_name: data.display_name, messages: [] });
        return data;
    }

    function sessionUrl(suffix) {
        return CFG.sessionsUrl + '/' + encodeURIComponent(state.sessionId) + (suffix || '');
    }

    async function readStream(resp, bubble) {
        var reader = resp.body.getReader();
        var decoder = new TextDecoder();
        var buffer = '';
        var text = '';
        var final = null;
        var renderAt = 0;
        while (true) {
            var chunk = await reader.read();
            if (chunk.done) break;
            buffer += decoder.decode(chunk.value, { stream: true });
            var blocks = buffer.split('\n\n');
            buffer = blocks.pop();
            for (var i = 0; i < blocks.length; i++) {
                var line = blocks[i].split('\n').filter(function (l) { return l.indexOf('data:') === 0; }).join('');
                if (!line) continue;
                var evt;
                try { evt = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
                if (evt.type === 'delta' && evt.content) {
                    text += evt.content;
                    var now = Date.now();
                    if (now - renderAt > 100) {
                        renderAt = now;
                        bubble.innerHTML = live.render(text);
                    }
                } else if (evt.type === 'done') {
                    final = evt;
                } else if (evt.type === 'error') {
                    throw new Error(evt.message || OQB.t('Something went wrong. Try again.'));
                }
            }
        }
        if (!final) throw new Error(OQB.t('The assistant could not reply. Try again.'));
        return final;
    }

    async function send() {
        if (state.streaming) return;
        var text = input ? input.value.trim() : '';
        var images = state.staged.slice();
        if (!text && !images.length) {
            showComposerError(OQB.t('Type a message or attach an image.'));
            return;
        }
        showComposerError('');
        state.streaming = true;
        updateRemaining();
        var userEl = null, bubble = null;
        try {
            if (!state.sessionId) await startSession(state.pendingName);
            userEl = userBubble(text, images);
            if (input) input.value = '';
            state.staged = [];
            renderStaged();
            bubble = assistantBubble(null);
            scrollDown();
            var resp = await fetch(sessionUrl('/message'), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: text, images: images }),
            });
            if (!resp.ok) throw new Error(await jsonError(resp));
            var done = await readStream(resp, bubble);
            bubble.innerHTML = done.reply_html || live.render(done.reply || '');
            typeset(bubble);
            state.remaining = done.remaining;
            state.local.push({ role: 'user', content: text, images: (done.images || []).length });
            state.local.push({ role: 'assistant', content: done.reply || '' });
            rememberLocal();
        } catch (err) {
            if (bubble) bubble.remove();
            if (userEl) userEl.remove();
            if (input && !input.value) input.value = text;
            if (images.length && !state.staged.length) { state.staged = images; renderStaged(); }
            showComposerError(err && err.message ? err.message : OQB.t('Something went wrong. Try again.'));
        } finally {
            state.streaming = false;
            updateRemaining();
            scrollDown();
        }
    }

    async function resume(sessionId) {
        state.sessionId = sessionId;
        var resp = await fetch(sessionUrl(''));
        if (!resp.ok) {
            var message = await jsonError(resp);
            state.sessionId = null;
            if (resp.status === 404 || resp.status === 410) showLocalCopy();
            else showComposerError(message);
            newChatBtn.classList.remove('d-none');
            return false;
        }
        var data = await resp.json();
        clearThread();
        state.local = [];
        (data.messages || []).forEach(function (m) {
            if (m.role === 'user') {
                userBubble(m.content, m.images);
                state.local.push({ role: 'user', content: m.content, images: (m.images || []).length });
            } else {
                assistantBubble(m.html || escapeHtml(m.content));
                state.local.push({ role: 'assistant', content: m.content });
            }
        });
        state.remaining = data.remaining;
        rememberLocal();
        showComposer();
        scrollDown();
        return true;
    }

    function showLocalCopy() {
        var e = entry();
        var box = $('clLocalCopy');
        var target = $('clLocalThread');
        target.innerHTML = '';
        ((e && e.messages) || []).forEach(function (m) {
            if (m.role === 'user') userBubble(m.content, [], target);
            else assistantBubble(live.render(m.content || ''), target);
        });
        box.classList.remove('d-none');
        setEntry(null);
    }

    function beginNew() {
        state.sessionId = null;
        state.pendingName = null;
        state.local = [];
        state.remaining = CFG.allowedTurns;
        state.staged = [];
        renderStaged();
        clearThread();
        showComposerError('');
        $('clLocalCopy').classList.add('d-none');
        $('clResume').classList.add('d-none');
        setEntry(null);
        if (CFG.askName) {
            composer.classList.add('d-none');
            $('clNameStep').classList.remove('d-none');
            var name = $('clName');
            if (!name.value && CFG.username) name.value = CFG.username;
            name.focus();
            return;
        }
        showComposer();
    }

    async function submitName() {
        var nameEl = $('clName');
        var err = $('clNameError');
        var name = nameEl.value.trim();
        if (!name) {
            err.textContent = OQB.t('Enter your name to start.');
            err.classList.remove('d-none');
            return;
        }
        err.classList.add('d-none');
        $('clNameStart').disabled = true;
        try {
            await startSession(name);
            $('clNameStep').classList.add('d-none');
            showComposer();
        } catch (e) {
            err.textContent = e.message;
            err.classList.remove('d-none');
        } finally {
            $('clNameStart').disabled = false;
        }
    }

    // -------------------------------------------------------------- wiring
    sendBtn.addEventListener('click', send);
    if (input) {
        input.addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing && window.matchMedia('(pointer: fine)').matches) {
                ev.preventDefault();
                send();
            }
        });
        input.addEventListener('paste', function (ev) {
            var files = Array.prototype.map.call((ev.clipboardData && ev.clipboardData.items) || [], function (it) {
                return it.kind === 'file' ? it.getAsFile() : null;
            }).filter(Boolean);
            if (files.length && CFG.allowImages) { ev.preventDefault(); stageFiles(files); }
        });
    }
    if (attachBtn) {
        attachBtn.addEventListener('click', function () { fileInput.click(); });
        fileInput.addEventListener('change', function () { stageFiles(fileInput.files); fileInput.value = ''; });
        document.addEventListener('dragover', function (ev) {
            if (!CFG.vision) return;
            ev.preventDefault();
            composer.classList.add('cl-drop');
        });
        document.addEventListener('dragleave', function () { composer.classList.remove('cl-drop'); });
        document.addEventListener('drop', function (ev) {
            if (!CFG.vision) return;
            ev.preventDefault();
            composer.classList.remove('cl-drop');
            stageFiles(ev.dataTransfer && ev.dataTransfer.files);
        });
    }
    newChatBtn.addEventListener('click', function () {
        if (state.streaming) return;
        if (state.sessionId && !confirm(OQB.t('Start a new chat? You will not be able to come back to this one.'))) return;
        beginNew();
    });
    $('clNameStart').addEventListener('click', submitName);
    $('clName').addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); submitName(); } });
    $('clResumeContinue').addEventListener('click', function () {
        $('clResume').classList.add('d-none');
        resume(entry().session_id);
    });
    $('clResumeNew').addEventListener('click', beginNew);

    function init() {
        var welcome = $('clWelcome');
        if (welcome) typeset(welcome);
        if (!CFG.endpointOk) return;
        var e = entry();
        if (e && e.session_id) {
            var when = e.updated_at ? new Date(e.updated_at) : null;
            var label = when && !isNaN(when.getTime()) ? when.toLocaleString() : '';
            $('clResumeText').textContent = OQB.t('You have an earlier chat here from {date}. Continue it or start a new one.', { date: label });
            $('clResume').classList.remove('d-none');
            newChatBtn.classList.remove('d-none');
            return;
        }
        beginNew();
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();
