# Chat Links (pre-defined prompt chats)

> A super admin writes a system prompt, picks an LLM endpoint and the rules (text / images, how many replies, saved or not, password, OQB sign-in, expiry) and gets a link `/chat/<token>` plus a QR code. Anyone with the link chats with the model under that prompt on a standalone page; the browser keeps a copy so the visitor can resume or start over.

Decision: [ADR-024](../decisions/ADR-024-public-chat-links.md). The feature has little to do with question banking. It lives in OQB to reuse the LLM endpoints (`llm_configs`), `llm_client`, the Markdown / KaTeX renderer and the sign-in, and it is built so it can be removed cleanly (see **Removing this feature**).

## Files

| File | Role |
|---|---|
| `app/chat_links/__init__.py` | Blueprints `chat_links_admin_bp` (`/admin/chat-links`) and `chat_links_public_bp` (`/chat`) |
| `app/chat_links/service.py` | Constants and limits. Pure: `new_token`, `new_session_id`, `is_expired`, `link_state`, `allowed_turns`, `remaining_turns`, `parse_form`, `parse_utc`, `apply_values`, `check_password`, `system_text`, `build_messages`, `image_names`, the busy lock (`acquire_busy` / `release_busy`) and `rate_limited`. DB / files: `get_by_token`, `unique_token`, `endpoint_choices`, `load_endpoint`, `link_stats`, `messages_today`, `session_dir`, `image_path`, `read_image`, `save_images`, `remove_session_files`, `remove_link_files`, `history`, `history_for_model`, `render_reply`, `record_turn`, `delete_link`, `purge_unsaved`. `ChatLinkError(code, status, **params)` |
| `app/chat_links/messages.py` | `error_message(exc)`: every error code → a translated sentence (one literal `_t()` per code) |
| `app/chat_links/admin_routes.py` | Super-admin list / edit / toggle / new address / delete / QR / saved chats |
| `app/chat_links/public_routes.py` | The chat page, password unlock, and the JSON / SSE API |
| `templates/chat_links/admin_list.html`, `admin_edit.html`, `admin_sessions.html`, `admin_session.html`, `_qr_modal.html`, `_admin_js.html` | Admin pages (extend `base.html`); `_admin_js.html` has `chatLinkCopy`, `chatLinkShowQr`, `chatLinkCopyQr`, `chatLinkToast` |
| `templates/chat_links/chat.html`, `unavailable.html` | **Standalone** public pages (no `base.html`, no OQB nav) |
| `static/js/chat_link.js` | Public page client: local copy, resume / start new, name step, composer (attach / paste / drop images, client downscale), SSE reader, Markdown + KaTeX rendering |
| `tests/test_chat_links_service.py` | Pure tests: link state, turn limits, form parsing, passwords, message building, helpers |

## Tables

Detail: [../core/03-data-model-and-migrations.md](../core/03-data-model-and-migrations.md). Created by a `create(checkfirst=True)` boot patch over `CHAT_LINK_MODELS`. **No FK leaves the feature** (`llm_config_id`, `created_by`, `user_id` are plain ints), so dropping the three tables touches nothing else.

| Table / model | Notes |
|---|---|
| `chat_links` (`ChatLink`) | `token` (16-char `token_urlsafe(12)`, unique), `title`, `description` (admin only), `system_prompt` (MEDIUMTEXT), `welcome_message` (Markdown, shown first), `allow_text`, `allow_images`, `max_images_per_turn` (1–6, default 3), `max_followups` (NULL = unlimited up to the hard cap; 0 = one message, no reply), `save_chats`, `ask_name`, `name_label`, `llm_config_id`, `max_output_tokens`, `daily_message_cap`, `require_login`, `password_hash`, `password_version`, `expires_at` (naive UTC), `enabled`, `created_by`, timestamps |
| `chat_link_sessions` (`ChatLinkSession`) | `link_id` FK CASCADE, `public_id` (24-char random, unique; the visitor's capability), `user_id` (when signed in), `display_name`, `ip`, `user_agent`, `user_turns`, `created_at`, `last_message_at`, `purged_at` |
| `chat_link_messages` (`ChatLinkMessage`) | `session_id` FK CASCADE, `role` `user` / `assistant`, `content` (MEDIUMTEXT), `images` (JSON list of stored file names), `model`, `created_at` |

Files: `CHAT_LINKS_PATH` (default `STORAGE_PATH\ChatLinks`) `\<link_id>\<session public_id>\<16 hex>.jpg` (`storage.chat_links_path()`, always through `safe_join`; [../core/05-storage-and-paths.md](../core/05-storage-and-paths.md)).

## Routes

Both blueprints answer 404 while `CHAT_LINKS_ENABLED` is off.

**Admin** (`@login_required` + `@super_admin_required`):

| Method | Path | Purpose |
|---|---|---|
| GET | `/admin/chat-links/` | List: status (on / off / expired), access badges, endpoint, chats, messages, last activity; copy link, QR, edit. Runs the hourly unsaved purge |
| GET, POST | `/admin/chat-links/new` | Create form. POST redirects to the edit page; a validation error re-renders the form with 400 |
| GET, POST | `/admin/chat-links/<id>/edit` | Edit form + Share card (link, copy, QR, PNG / SVG download) + Manage card |
| POST | `/admin/chat-links/<id>/toggle` | Enable / disable (`back=edit` returns to the edit page) |
| POST | `/admin/chat-links/<id>/regenerate-token` | New address; the old link and QR stop working |
| POST | `/admin/chat-links/<id>/delete` | `confirm` must equal the title. Deletes the link, its chats and their images |
| GET | `/admin/chat-links/<id>/qr.png`, `/qr.svg` | QR of the public URL (`qrcode` package). `?download=1` → attachment |
| GET | `/admin/chat-links/<id>/sessions` | Saved chats of a link (only when **Save chats** is on) |
| GET | `/admin/chat-links/sessions/<session_id>` | One transcript (404 when purged or the link no longer saves chats) |
| GET | `/admin/chat-links/sessions/<session_id>/img/<name>` | An image from that transcript |

**Public** (no `@login_required`; every request passes `service.link_state`):

| Method | Path | Purpose / shapes |
|---|---|---|
| GET | `/chat/<token>` | Chat page, or the password form, or a redirect to `/login?next=` (sign-in links), or `unavailable.html` (404 unknown / disabled, 410 expired). Runs the hourly unsaved purge |
| POST | `/chat/<token>/unlock` | Form `password` (+ CSRF field). 10 tries per 5 min per address and link (429); wrong → 401; right → stores `{link_id: password_version}` in the Flask session and redirects |
| POST | `/chat/<token>/sessions` | `{name}` (required when **Ask for a name**) → `{session_id, display_name, created_at, remaining}` |
| GET | `/chat/<token>/sessions/<sid>` | Resume → `{session_id, display_name, created_at, remaining, messages: [{role, content, html, images}]}`; 404 unknown, 410 purged |
| GET | `/chat/<token>/sessions/<sid>/img/<name>` | A stored image of that chat |
| POST | `/chat/<token>/sessions/<sid>/message` | `{text, images: [data URLs]}` → SSE: `preamble`, `delta {content}`*, then `done {reply, reply_html, remaining, images}` or `error {message}`. Refusals before the stream are JSON `{error, code}` with 400 / 403 / 409 (`limit_reached`, `busy`) / 413 / 429 (`rate_limited`, `daily_cap`) / 503 (`no_endpoint`) |

Gate statuses on the API: unknown or disabled 404, expired 410, sign-in needed 401, password needed 403.

## Business rules / invariants

- **Access** is any combination of: public (neither flag), a password, OQB sign-in. A password unlock is per browser session and per `password_version`; setting or clearing a password bumps the version, so earlier unlocks stop working.
- **Disabled = 404, expired = 410** for everyone except a super admin, who (signed in) sees a **Preview** banner and skips the password.
- **Turn limit:** one chat may send `1 + max_followups` user messages (unlimited → `CHAT_LINKS_MAX_TURNS_PER_SESSION`), never above that hard cap. A turn counts only when the reply is stored (`record_turn` saves the user message and the reply together), so a failed stream costs nothing.
- **The server owns the conversation.** The browser sends only the new turn; `build_messages` rebuilds `system + stored history + new turn` from the DB every time. The system prompt plus the welcome message form the one system message (some providers refuse an assistant turn first). Only the newest 12 images go to the model; older ones become a text note.
- **Images** only when the link allows them and the endpoint `supports_vision` (checked when saving and again per turn). The client downscales to 2000 px JPEG; the server re-prepares with `llm_client.prepare_image_from_data_url` (`LLM_IMAGE_MAX_DIM`), stores JPEG under `<link>/<session>/`, and serves them only through the two image routes after the same gate as the chat.
- **Session ownership:** the `public_id` is the capability. A chat started while signed in (or on a sign-in link) also needs the same OQB user.
- **Abuse guards:** per-address rate limit (`CHAT_LINKS_RATE_LIMIT_PER_MINUTE`, separate buckets for starting chats and messages), an optional per-link daily message cap, one open stream per chat (busy lock, stale after 600 s), text ≤ 8 000 chars, ≤ 6 images and ≤ 24 MB per turn.
- **Save chats off:** the chat still lives in the DB while it is used (the server needs the history), then `purge_unsaved` deletes its messages and images once idle for `CHAT_LINKS_UNSAVED_RETENTION_DAYS`, clears name / address / browser, and keeps the row (`purged_at`) so the turn count still holds. The admin never sees such chats. It runs at most once an hour, from the list page and the public page.
- **Errors never leak LLM detail** to the visitor: the provider's message goes to the log; the visitor gets a translated sentence.
- **Local copy:** `localStorage['oqb_chat_links'][token]` = `{session_id, created_at, updated_at, display_name, messages[≤ 60]}`. On return the page offers **Continue previous chat** (reloads from the server; if the server no longer has it, shows the local copy read-only) or **Start a new chat**.

## Settings & config keys

System Settings group "Chat links": `CHAT_LINKS_ENABLED`, `CHAT_LINKS_RATE_LIMIT_PER_MINUTE`, `CHAT_LINKS_MAX_TURNS_PER_SESSION`, `CHAT_LINKS_UNSAVED_RETENTION_DAYS`. `.env` only: `CHAT_LINKS_PATH`. See [../core/06-system-settings.md](../core/06-system-settings.md).

## Permissions

Admin pages and transcripts: super admins only. Public pages: whoever passes the link's gate ([../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md)). Public routes never read questions, subjects or user files.

## Background work / SSE / threads

The message route streams SSE from a generator that runs inside `app.app_context()`, re-loads the `LLMConfig` there, calls `llm_client.chat_messages_stream`, stores the turn, then releases the busy lock in `finally`. No background threads. One open stream pins one dev-server thread, like the dashboard Explain chat.

## Gotchas

- **CSRF is not exempted.** Anonymous visitors get the session-bound token from the `<meta name="csrf-token">` of `chat.html`; `static/js/csrf.js` adds the header to `fetch`. The password form uses `{{ csrf_field() }}`. A cached page in another browser session gets 400 on POST; reloading fixes it.
- **`chat.html` is standalone**: keep the head order (catalogue script when Chinese, `js/i18n.js`, the CSRF meta, `js/csrf.js`) before `chat_link.js`; it does not get `base.html`'s helpers.
- **Never put OQB library data on the public routes** (questions, subjects, files, user lists). The visitor is often not an OQB user.
- **Never trust the client's history or counter.** Do not add a field to the message API that the server copies into the model context.
- **Images only via `service.image_path` / `save_images`** (`safe_join` + `IMAGE_NAME_RE`). Never serve `CHAT_LINKS_PATH` statically.
- The busy lock and the rate limiter are in-process; a second worker process would not share them (one process today).
- Changing the endpoint of a link that allows images to a text-only one is refused on save; deleting an endpoint leaves the link answering 503 `no_endpoint` until it is edited.
- A new column holding a user id goes into `app/user_erase.py` `NULL_REFS` (and its test).

## Removing this feature

1. Delete `app/chat_links/`, `templates/chat_links/`, `static/js/chat_link.js`, `tests/test_chat_links_service.py`, this doc, `.cursor/rules/chat-links.mdc`.
2. `app/__init__.py`: the blueprint import / registration and the `CHAT_LINK_MODELS` boot patch.
3. `app/models.py`: the "Chat links (standalone)" section.
4. `app/user_erase.py` and `tests/test_user_erase.py`: the two `NULL_REFS` entries and the seed rows.
5. `app/settings.py` group "Chat links", `app/config.py` `CHAT_LINKS_*`, `.env.example` block, `app/storage.py` `chat_links_path`.
6. `templates/base.html` nav item and `templates/admin_index.html` hub card (both guarded by `CHAT_LINKS_ENABLED`).
7. `app/translations/zh_Hant.json` keys (optional; unused keys are harmless), `qrcode` in `requirements.txt`.
8. Docs: `STATUS.md`, `OVERVIEW.md`, `ARCHITECTURE.md`, core 02 / 03 / 05 / 06, schema history, frontend conventions, `ADMIN_GUIDE.md`; mark ADR-024 superseded.
9. Data (by the user, after a backup): drop `chat_link_messages`, `chat_link_sessions`, `chat_links`; delete `STORAGE_PATH\ChatLinks`.

## Related

- [ADR-024](../decisions/ADR-024-public-chat-links.md), [ai-tools.md](ai-tools.md) (LLM endpoints), [dashboard.md](dashboard.md) (Explain chat, the same streaming client), [sms-sso.md](sms-sso.md) (CSRF, sessions)
