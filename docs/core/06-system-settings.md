# 06 — System Settings (DB-backed runtime tunables)

> `system_settings` is a key/value table whose rows override the `.env` / `Config` bootstrap defaults at runtime. The REGISTRY in `app/settings.py` is the source of truth for each tunable's type, default, label, help, and validator. Decision record: [ADR-004](../decisions/ADR-004-db-backed-settings-with-env-bootstrap.md).

## Files

| Concern | File |
|---|---|
| Model | `app/models.py` `SystemSetting` (`key` PK, `value` JSON text, `updated_at`, `updated_by`) |
| REGISTRY + `load_all` / `get_value` / `set_value` / `reset` / `as_dict` | `app/settings.py` |
| Routes | `app/admin.py` `settings_page` (`GET /admin/settings`), `settings_data` (`GET /admin/settings/data`), `settings_save` (`POST /admin/settings/save`), `settings_reset` (`POST /admin/settings/reset/<key>`) — all `@super_admin_required` |
| UI | `templates/admin_settings.html` (auto-renders every registry row; `choices_fn` → `<select>`) |
| Bootstrap defaults | `app/config.py` `Config` — what `reset()` restores; `.env.example` documents them |

## Precedence

```
module literal  <  Config default  <  .env  <  system_settings row
```

`app.config[KEY]` always holds the winner. **Consumers must read `current_app.config[KEY]`** (or `app.config[KEY]` inside a thread's `app_context`). Never re-read `os.getenv` or `Config.KEY` at call time.

## Lifecycle

1. **Startup** — `create_app()` calls `settings.load_all(app)`: snapshot every registry key's current `app.config` value into `_BOOTSTRAP_DEFAULTS`, then overwrite `app.config[key]` from each valid row. Missing table / bad JSON / failed validation → log and keep bootstrap default; never raises.
2. **Save** — `POST /admin/settings/save` body `{key: value, ...}`; each key validated, upserted, mirrored to `app.config`; response carries per-key `errors` so partial saves apply the good rows.
3. **Reset** — `POST /admin/settings/reset/<key>` deletes the row and restores `_BOOTSTRAP_DEFAULTS[key]`.

Hot reload is immediate for a single process. Multi-worker deployments would see the change only in the worker that handled the POST — the app is single-process by assumption.

## REGISTRY (keep in sync with `app/settings.py`)

Entry: `_spec(key, type, group, label, help, min?, max?, validator?, choices_fn?)`; types `int | float | bool | string`. `_choice_validator(...)` restricts strings; `_llm_endpoint_choices` lists enabled LLM endpoints for `<select>` rendering.

| Group | Key | Type | Default | Meaning |
|---|---|---|---|---|
| Dashboard | `QUESTIONS_PER_PAGE` | int | 20 | page size cap |
| Markdown | `MD_MAX_SIZE_BYTES` | int | 5 MiB | max `.md` asset size |
| Word COM | `WORD_COM_TIMEOUT` | int s | 300 | intended per-job limit — **registered but not read by `app/word_com.py`** (no watchdog exists yet) |
| Word COM | `WORD_COM_LOCK_TIMEOUT` | int s | 600 | max wait for the global Word lock |
| Thumbnails | `DOC_THUMBNAIL_WIDTH` | int px | 1000 | DOC first-page render width |
| Thumbnails | `THUMBNAIL_TRANSPARENT` | bool | False | white → alpha |
| Thumbnails | `THUMBNAIL_WHITENESS_THRESHOLD` | int 0–255 | 250 | background cutoff |
| Thumbnails | `THUMBNAIL_BOTTOM_PADDING_PX` | int | 24 | padding kept on every side after auto-crop |
| Thumbnails | `THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP` | bool | False | cap L/R crop at `min(left, right)` to keep A4-relative position (used only when the text-area crop is off / unavailable) |
| Thumbnails | `THUMBNAIL_TEXT_AREA_CROP` | bool | True | L/R crop = page text area (page width − Word-reported margins) + padding, widened for ink in a margin; uniform width per page setup. Thumbnails, Generate IMG, AI renders |
| Batch IMG Generation | `BATCH_IMG_DEFAULT_WIDTH` | int px | 1500 | pre-fill for bulk DOC/MD → IMG |
| Batch IMG Generation | `BATCH_IMG_DEFAULT_STITCH` | bool | True | stitch multi-page sources |
| AI Tools | `AI_TOOLS_ENABLED` | bool | True | master switch (also gates Explain) |
| AI Tools | `LLM_IMAGE_MAX_DIM` | int 256–4096 | 1600 | long-edge downscale before sending images |
| AI Tools | `EXPLAIN_DEFAULT_LLM` | string (select) | `''` | dashboard Explain tutor endpoint; blank = first enabled vision endpoint |
| AI Tools | `AUTOTAG_DEFAULT_LLM` | string (select) | `''` | Auto-tag (single + batch) |
| AI Tools | `MD_DEFAULT_LLM` | string (select) | `''` | Generate Markdown (+ figure-bbox pass) |
| AI Tools | `CHECK_DEFAULT_LLM` | string (select) | `''` | Proofread / Quick check |
| AI Tools | `SOLVEGEN_DEFAULT_LLM` | string (select) | `''` | Solve → generate ANS / SOL / Answer Text |
| AI Tools | `SOLVECHECK_DEFAULT_LLM` | string (select) | `''` | Solve → check ANS / SOL / Answer Text |
| AI Tools | `PDF_IMPORT_DEFAULT_LLM` | string (select) | `''` | PDF Import bbox detect (falls back to `EXPLAIN_DEFAULT_LLM`) |
| AI Tools | `PDF_PAPER_NAME_DEFAULT_LLM` | string (select) | `''` | PDF Import paper-name guess only. Blank, or a name that is not an enabled vision endpoint, uses `PDF_IMPORT_DEFAULT_LLM` |
| AI Tools | `SMART_IMPORT_DEFAULT_LLM` | string (select) | `''` | Smart Import "Analyze with AI" — **text-only**, vision not required |
| AI Tools | `LLM_CHAT_TIMEOUT_SECONDS` | int 0–3600 | 600 | interactive chat timeout (Explain, admin chat console); 0 = endpoint's own |
| AI Tools | `LLM_REASONING_EFFORT_DEFAULT` | `off|low|medium|high` | `off` | inherited by endpoints with blank effort |
| AI Tools | `LLM_REASONING_SUMMARY_DEFAULT` | `auto|none` | `auto` | inherited by Responses-API endpoints |
| PDF Import | `PDF_IMPORT_RASTER_WIDTH` | int 600–4000 | 1700 | page raster width for crops |
| PDF Import | `PDF_IMPORT_RASTER_WORKERS` | int 1–32 | 4 | parallel page rasterisation (capped by CPU count) |
| PDF Import | `PDF_IMPORT_COORD_ORDER` | `xyxy|yxyx` | `xyxy` | default bbox axis order for endpoints whose "Box axis order" is blank (`llm_client.box_coord_order`); PDF import, PDF tool scan, MD figure cropping |
| PDF Import | `PDF_IMPORT_LLM_TIMEOUT_SECONDS` | int 0–600 | 60 | per-call model timeout for PDF import detect / part split (incl. IMG Split auto-detect) / paper-name guess; replaces the endpoint's `timeout_seconds` for these calls only; 0 = endpoint's. A page Re-run (`/redo-page`) uses the longer of this and the endpoint's `timeout_seconds` |
| PDF Import | `PDF_IMPORT_DESKEW_DEFAULT` | bool | True | "Auto-deskew scans" starts ticked |
| PDF Import | `PDF_IMPORT_DEFAULT_METHOD` | `llm\|cv` | `llm` | detection method pre-selected (`refine`/`segment` are no longer valid) |
| PDF Import | `PDF_IMPORT_CROP_PAD_PCT` | float 0–10 | 0.6 | safety margin (% of page) around every box |
| PDF Import | `PDF_IMPORT_REFINE_GROW_PCT` | float 0–20 | 3.5 | CV: ink-snap grow, stops at the next question |
| PDF Import | `PDF_IMPORT_ASSIST_PAD_PCT` | float 0–10 | 0.6 | CV: padding around snapped ink |
| PDF Import | `PDF_IMPORT_CV_LOW_CONFIDENCE` | float 0.05–0.95 | 0.55 | CV score at or below this is low; LLM re-run is opt-in |
| PDF Import | `PDF_IMPORT_TRIM_WHITE_DEFAULT` | bool | False | "Trim whitespace" starts ticked |
| PDF Import | `PDF_IMPORT_WIDTH_MODE_DEFAULT` | `auto|uniform|model` | `auto` | initial "Crop width" mode: printed frame else uniform width per side / uniform width everywhere / the model's own boxes (ADR-014; replaced `PDF_IMPORT_UNIFORM_WIDTH_DEFAULT` + `PDF_IMPORT_FRAME_SNAP_DEFAULT`) |
| PDF Import | `PDF_IMPORT_FRAME_INSET_PCT` | float 0–5 | 0.5 | inset inside detected frame rails (% of page width) |
| PDF Import | `PDF_IMPORT_FRAME_NORMALISE_WIDTH` | bool | True | resample frame-snapped crops to one paper-wide pixel width |
| PDF Import | `PDF_AGENT_OUTLINE_BATCH_PAGES` | int 1–20 | 6 | AI agent: page thumbnails per outline call |
| PDF Import | `PDF_AGENT_THUMB_MAX_DIM` | int 400–2000 | 900 | AI agent: long edge of outline thumbnails (px) |
| PDF Import | `PDF_AGENT_MAX_REPAIR_ROUNDS` | int 0–5 | 2 | AI agent: visual check + repair rounds per question (0 = no verify) |
| PDF Import | `PDF_AGENT_MAX_LLM_CALLS` | int 10–2000 | 150 | AI agent: hard cap on model calls per run; remaining stages are skipped and flagged |
| Toolbox | `TOOLBOX_DEFAULT_DPI` | int 72–600 | 200 | PDF Tool process/export DPI |
| Toolbox | `TOOLBOX_OCR_DPI` | int 72–600 | 300 | Find & Mark OCR raster DPI |
| Toolbox | `TOOLBOX_OCR_WORKERS` | int 1–32 | 4 | parallel OCR pages (capped by CPU count) |
| Toolbox | `TOOLBOX_OCR_AUTO_ORIENT` | bool | True | retry OCR at 90/180/270° on sparse pages |
| Toolbox | `TOOLBOX_SESSION_RETENTION_HOURS` | int 1–720 | 48 | how long PDF Tool staging sessions stay restorable before purge (no `Config` attribute; registry default only) |
| Markup | `MARKUP_NORMALIZED_MAX_DIM` | int 400–8000 | 2400 | longest-edge world units for imported images |
| SMS sign-in | `SMS_SSO_ENABLED` | bool | False | master switch for `/sso/*` (404 when off) and for counting SMS-sourced levels; also needs `PUBLIC_ORIGIN` and a pinned key on the primary issuer ([../modules/sms-sso.md](../modules/sms-sso.md)) |
| SMS sign-in | `SMS_LOGIN_BUTTON_ENABLED` | bool | False | show **Sign in with SMS** on `/login`. Off: staff open OQB from the SMS; `/sso/sms`, linking and account creation are unchanged |
| SMS sign-in | `SMS_JIT_ENABLED` | bool | False | create a password-less account for an unlinked SMS user from the **primary** issuer (also needs the trust entry's `allow_jit`); never for non-primary issuers |
| SMS sign-in | `SMS_FEED_ENABLED` | bool | False | accept the SMS directory snapshot at `POST /api/sms/directory` (404 when off); independent of `SMS_SSO_ENABLED`, so the roster can arrive before sign-in is on |
| SMS sign-in | `SMS_FEED_BRAKE_MIN` | int 1–10000 | 5 | feed safety brake: a snapshot that would disable more than max(this, pct below) linked accounts is held (202) for a super admin |
| SMS sign-in | `SMS_FEED_BRAKE_PCT` | int 1–100 | 10 | feed safety brake: percent of linked accounts |
| SMS sign-in | `SMS_EMBED_ENABLED` | bool | False | let the SMS frame OQB: `frame-ancestors https://ms.tic.edu.hk` (+ `https://ms-test.tic.edu.hk` while the workshop entry is active), no `X-Frame-Options`, cookies `SameSite=None; Secure; Partitioned` (needs HTTPS). Off: `frame-ancestors 'none'` + `X-Frame-Options: DENY` |
| Sign-in and sessions | `CSRF_MODE` | string `enforce` / `report` | `enforce` | `enforce` refuses a POST / PUT / PATCH / DELETE without the session token (400); `report` logs `csrf_failed` and lets it through (deployment rollout only). Anything else = enforce ([04-backend-conventions.md](04-backend-conventions.md)) |
| Sign-in and sessions | `PASSWORD_SESSION_LIMITS` | bool | True | password sessions without remember-me end after 12 h or 2 h idle (SMS sessions always do) |
| Sign-in and sessions | `PASSWORD_REMEMBER_DAYS` | int 0–30 | 30 | lifetime of the opt-in "Remember me" for unlinked password accounts (absolute, no idle limit); 0 hides the box and refuses existing remember cookies |
| AI agent | `AGENT_MCP_ENABLED` | bool | False | master switch for `POST /mcp` (404 when off). Also needs `AGENT_API_TOKEN` in `.env`; an empty token keeps the endpoint off ([../modules/agent-mcp.md](../modules/agent-mcp.md)) |
| AI agent | `AGENT_MCP_ALLOWED_IPS` | string (IP / CIDR list) | `127.0.0.1,::1` | client addresses allowed to call `/mcp`; `*` = any. Each entry is validated as an address or network |
| AI agent | `AGENT_DEFAULT_NAME` | string | `AI agent` | name on agent messages, review batches and the action log when a call sends no `agent_name` |
| Requests and Review | `REQUESTS_ENABLED` | bool | True | `/requests` pages, the Requests nav menu and every Report button (off: 404 and hidden). Review (`/admin/review`) is not gated by it ([../modules/requests.md](../modules/requests.md)) |
| Requests and Review | `REQUESTS_MIN_REPORT_LEVEL` | `viewer\|user\|admin` | `user` | lowest level on a question's subject that may report it; a general report needs it on at least one subject. Super admins always may |
| Requests and Review | `REQUESTS_MAX_ATTACHMENT_MB` | int 1–200 | 20 | largest single attachment on a request message (web and agent) |
| Requests and Review | `REQUESTS_MAX_ATTACHMENTS_PER_MESSAGE` | int 1–50 | 10 | most files on one request message (web and agent) |
| Chat links | `CHAT_LINKS_ENABLED` | bool | True | `/admin/chat-links` and every `/chat/<token>` page (off: 404; nav item and hub card hidden) ([../modules/chat-links.md](../modules/chat-links.md)) |
| Chat links | `CHAT_LINKS_RATE_LIMIT_PER_MINUTE` | int 1–600 | 10 | per visitor address: messages per minute, and new chats per minute (separate buckets) |
| Chat links | `CHAT_LINKS_MAX_TURNS_PER_SESSION` | int 1–1000 | 50 | most messages one chat may send, also when a link allows unlimited replies |
| Chat links | `CHAT_LINKS_UNSAVED_RETENTION_DAYS` | int 1–365 | 7 | on links with **Save chats** off, idle chats lose their messages and images after this many days |

Not in the registry but stored in `system_settings`: `FILE_BROWSER_EXTRA_ROOTS` (JSON list of absolute paths) — managed by the File Browser's own roots routes; `load_all` logs and ignores it as unknown.

LLM **endpoints** are not settings; they live in `llm_configs` (Admin → LLM Endpoints). See [../modules/ai-tools.md](../modules/ai-tools.md).

## What stays in `.env` only

Secrets and infrastructure: `SECRET_KEY`, `DB_*`, all path roots ([05-storage-and-paths.md](05-storage-and-paths.md), incl. `REQUESTS_PATH`, `CHAT_LINKS_PATH`), `PANDOC_PATH`, `TESSERACT_CMD`, `LLM_API_KEY`, `LLM_KEY_SECRET`, `AGENT_API_TOKEN` (the `/mcp` bearer token; acts as a super admin, [../modules/agent-mcp.md](../modules/agent-mcp.md)), `AGENT_WAKE_WEBHOOK_URL` / `AGENT_WAKE_WEBHOOK_SECRET` (optional agent wake webhook, empty = off; the URL may embed a capability token, [../modules/requests.md](../modules/requests.md#background-work--sse--threads), ADR-023), `TRUSTED_PROXIES` (login client-IP; unset = private/loopback/link-local peers), the SMS sign-in infrastructure keys (`OQB_ENVIRONMENT` = `production` (default; anything unknown counts as production) / `staging` / `test` / `dev` — contract-test issuers and the bootstrap file are honoured only outside production; `SMS_TRUST_BOOTSTRAP_FILE` (JSON trust list replacing the DB list, non-production only, format [../reference/sms-trust-bootstrap.example.json](../reference/sms-trust-bootstrap.example.json)); `PUBLIC_ORIGIN` (`scheme://host[:port]` users reach OQB at; the token POST requires `Origin` equal to it; empty = SMS sign-in off); `PROXY_FIX_HOPS` (reverse-proxy hops for ProxyFix; 0 = off); `SESSION_COOKIE_SECURE` (`auto` (default) = `Secure` cookies when `PUBLIC_ORIGIN` is `https://`, `true` / `false` force it; read into `SESSION_COOKIE_SECURE_MODE` and resolved at boot for both `oqb_session` and `oqb_remember`)), `TOOLBOX_RASTER_WIDTH`, `TOOLBOX_EXPORT_WIDTH`, `TOOLBOX_SAVE_SUBDIR`, and anything needing a restart (engine options).

## Adding a tunable

1. Add `('KEY', _spec('KEY', type, group=..., label=..., help=..., min/max or validator, choices_fn?))` to `REGISTRY`.
2. Add `KEY = os.getenv('KEY', default)` to `Config` in `app/config.py` (with the same coercion as neighbours).
3. Add a commented line to `.env.example` under the right group with `[tunable]`.
4. Read it via `current_app.config['KEY']` in the consumer.
5. Add the row to the table above. The UI needs no changes.
6. Add `group` (if new), `label` and `help` as keys to `app/translations/zh_Hant.json`: the settings page shows them through `OQB.t(spec.label)` / `OQB.t(spec.help)`, and `tests.test_i18n` (`test_dynamic_keys_are_translated`) fails on a missing one. Changing a label or help text orphans its translation.

## Gotchas

- Do not hardcode tunable values in modules; accept a `None` argument and resolve from config.
- Capture `app = current_app._get_current_object()` before starting a thread; read config inside `with app.app_context()`.
- `load_all` must never raise; a corrupt row falls back to the bootstrap default.
- Validate at write time (`set_value`) so admins get a clean per-key error.
- Settings routes are super-admin only; `@admin_required` is not enough for system-wide changes.
