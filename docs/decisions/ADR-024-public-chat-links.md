# ADR-024 — Public chat links live in OQB as a removable module with server-held conversations

**Status:** accepted, 2026-11-09.

## Context

The super admin wants "pre-defined prompt chats": a system prompt (for example a Chinese-writing tutor that must only give advice), shared as a link and a QR code, so students and others can chat with a model, often from a phone and often without an OQB account. This is not question banking, but OQB already has the LLM endpoints (encrypted keys), the streaming client, the Markdown / KaTeX renderer, sign-in and storage. The owner may want to remove it later.

## Decision

- **A self-contained package** `app/chat_links/` with two blueprints (`/admin/chat-links` for super admins, `/chat` public), its own three tables with no FK to other tables, its own templates, JS, settings group, storage root (`CHAT_LINKS_PATH`) and translations. It reads only `llm_configs` and the signed-in user; it never reads questions, subjects or files. Removal is a checklist in [chat-links.md](../modules/chat-links.md).
- **First public feature route.** `/chat/<token>` has no `@login_required`; each link chooses any combination of a password (per-session unlock bound to `password_version`) and OQB sign-in. The 16-character random token is the address; a new token retires the old link and QR.
- **The server holds the conversation.** The browser sends only the new turn; the server rebuilds `system + stored history + new turn` each time and counts turns in `chat_link_sessions.user_turns`. So a visitor cannot forge an assistant turn, edit the system prompt or reset the reply limit by clearing storage (a new chat is a new session, which the rate limit and the daily cap bound).
- **"Save chats" off still stores while in use**, then purges messages and images after `CHAT_LINKS_UNSAVED_RETENTION_DAYS` idle. The browser's `localStorage` copy is a convenience for resuming, not the record.
- **CSRF stays on** (no exemption): anonymous visitors use the same session-bound token as everyone else.
- **QR codes are made on the server** with the `qrcode` package (PNG and SVG), not a CDN script.

## Consequences

- OQB now serves anonymous visitors on the LAN / internet origin; abuse is bounded by an in-process rate limit per address, an optional per-link daily cap, a per-session turn cap and one open stream per chat. A multi-process deployment would need a shared limiter.
- Unsaved chats are still in the DB for up to the retention period; the admin cannot see them, but a DB dump contains them.
- The chat page is standalone (no `base.html`), so shared helpers there (`showToast`, the nav) are unavailable; it loads i18n and CSRF itself.
- Files (PDF / Word input) are out of scope; adding them means new storage rules and model support.
