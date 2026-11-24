# OQB2 — Online Question Bank System

> Read this first. Then [STATUS.md](STATUS.md), then [ARCHITECTURE.md](ARCHITECTURE.md), then only the `docs/` files your task touches.

This repository is **built and maintained primarily by AI coding agents** across many
fresh sessions. Documentation and Cursor rules are first-class deliverables: a change is
not done until the matching doc and (if a new invariant or footgun appeared) the matching
rule are updated in the same turn. See [`.cursor/rules/docs-maintenance.mdc`](.cursor/rules/docs-maintenance.mdc).

## What it is

A Flask web app for a school department that manages a library of exam questions
(images, Word documents, Markdown) tagged by subject / topic / chapter / level, and
generates printable exam papers (`.docx`, lazily `.pdf`) from any filtered selection.
It also hosts admin tooling around that library: file ingestion, AI-assisted proofreading /
transcription / tagging, PDF batch import of scanned papers, a PDF workbench, and a
mobile handwriting PWA.

**Audience:** teachers (browse, generate), subject admins (tag, ingest, AI tools),
one or more super admins (users, subjects, settings, everything).

## Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.14, Flask 3, Flask-SQLAlchemy, Flask-Login, MariaDB via `pymysql` |
| Frontend | Server-rendered Jinja2 + Bootstrap 5.3 + HTMX 1.9 partials; SortableJS; KaTeX; no SPA (see [ADR-001](docs/decisions/ADR-001-server-rendered-htmx-no-spa.md)) |
| Documents | python-docx + docxcompose + Pillow; Microsoft Word COM (`pywin32`, Windows-only) for native DOC merge and PDF export ([ADR-003](docs/decisions/ADR-003-word-com-for-doc-merge-and-pdf.md)); pandoc for MD to docx |
| PDF / images | PyMuPDF, pypdf, NumPy, Tesseract (optional OCR) |
| AI | OpenAI-compatible Chat Completions / Responses API over `requests`; keys Fernet-encrypted |
| Runtime | Windows host, system Python (no venv), one live MariaDB — see [docs/core/01-runtime-and-ops.md](docs/core/01-runtime-and-ops.md) |

## Hard invariants (never violate)

- **There is one database and it is live.** No test DB exists. Never run `init_db.py`, `migrate_*.py`, `cli.py sync --no-dry-run`, or any script that writes to MariaDB unless the user explicitly asks. Starting `create_app()` itself runs idempotent `ALTER TABLE` patches against the live schema. See [`.cursor/rules/safety-ops.mdc`](.cursor/rules/safety-ops.mdc).
- **`.env` holds real secrets** (DB password, LLM API key). Never print, copy, or commit it. `.env.example` is the documented template.
- **Every file the app serves goes through an authenticated route**; the filesystem is never exposed directly. All path joins under a root use `app/storage.safe_join`, never `startswith`.
- **Authorization is declared at the route edge** with the decorators in `app/utils.py` (`@admin_required`, `@super_admin_required`, `@subject_access_required`, `@subject_admin_required`, `@subject_level_required`); services trust their caller. Every level decision comes from `app/authz.py` (effective level per subject, cached per request: the highest of the personal grant, user groups and SMS); the subject decorators fail closed ([ADR-019](docs/decisions/ADR-019-effective-level-authz.md), [ADR-020](docs/decisions/ADR-020-user-groups.md)). See [docs/core/02-auth-and-permissions.md](docs/core/02-auth-and-permissions.md).
- **`app/models.py` is the schema source of truth.** Schema changes are made by editing the model *and* adding an idempotent boot patch in `app/__init__.py` (no Alembic; [ADR-002](docs/decisions/ADR-002-no-migration-framework-boot-patches.md)).
- **Runtime tunables are read from `current_app.config[KEY]`**, never `os.getenv` or the `Config` class, because DB-backed System Settings override `.env` at runtime ([ADR-004](docs/decisions/ADR-004-db-backed-settings-with-env-bootstrap.md)).
- **QIDs, `Subject.id`, and asset filenames are stable public identifiers** embedded in the on-disk layout under `SOURCE_PATH`; never rename them casually. Grammar in [docs/reference/filename-convention.md](docs/reference/filename-convention.md).
- **Asset versions are `EN / CH / BI / ENO / CHO`** (formerly "languages"); the canonical list lives in `app/utils.VERSIONS` and templates get it via a context processor. Do not hardcode the list ([ADR-006](docs/decisions/ADR-006-versions-replace-languages.md)).
- **Dashboard Selection is independent of the Filter** ([ADR-008](docs/decisions/ADR-008-selection-independent-of-filter.md)).
- **UI language is not the paper version.** UI text goes through `t()` / `OQB.t()` with keys in `app/translations/zh_Hant.json`; taxonomy names are shown through `i18n.display_name` (never raw `.name` in teacher-facing text) and matched through `i18n.build_name_index` (English, Chinese or both), while stored references stay ids ([ADR-017](docs/decisions/ADR-017-bilingual-ui-and-taxonomy.md)).
- **Question Management works on one subject at a time**: no "All subjects" option; list APIs require `subject`, and every bulk route refuses ids outside `subject_id` (`_bulk_subject_guard`) — super admins included ([ADR-016](docs/decisions/ADR-016-single-subject-question-management.md)).
- **Questions form a tree** (`parent_id`) rather than peer links. A part is its own `Question`. Shared grammar and render-plan expansion live in `app/hierarchy.py` ([ADR-009](docs/decisions/ADR-009-question-hierarchy-over-linking.md)). Text printed **between** parts is a transparent tree node `Q7~c` that parents the parts after it, never an extra page on the root ([ADR-015](docs/decisions/ADR-015-shared-blocks.md)).
- **The PDF import agent is a fixed state machine, not a free-running agent**: strict-JSON LLM steps, code applies every fix, doubts go to an attention list, the human commits ([ADR-010](docs/decisions/ADR-010-agent-layer-over-pdf-import-tools.md)). It is the experimental full-auto path; the normal path is Detect questions + Detect parts.
- **PDF import crop width is one mode, not independent toggles**: printed frame > uniform width per side > the model's own edges (`auto` / `uniform` / `model`, default `auto`) ([ADR-014](docs/decisions/ADR-014-crop-width-mode.md)).
- **Subject admins tune Auto Tag through a prompt layer, never the output contract**: notes / taxonomy hints / aggregated corrections are injected by `ai_tools.build_tag_prompt`; the `TAG_FORMAT` block is always re-attached server-side ([ADR-012](docs/decisions/ADR-012-subject-prompt-layer-over-fine-tuning.md)).
- **The external AI agent changes OQB only through `/mcp` tools, and every write tool calls a service shared with the web routes** (`question_edit_service`, `review_service`, `support_requests_service`, `library_ops_service`); never give it a second path to the DB or `SOURCE_PATH`, and never add a delete tool ([ADR-021](docs/decisions/ADR-021-agent-mcp-endpoint.md), [ADR-022](docs/decisions/ADR-022-requests-review-and-agent-writes.md)).
- **Every write to a subject's topic / chapter lists or its questions' tags captures a restore point first**: `subject_snapshot.capture(subject_id, action)` before the first mutation, same transaction (`capture_committed` for per-row-committing writers like Auto Tag). A writer without it silently breaks per-subject undo ([ADR-013](docs/decisions/ADR-013-subject-restore-points.md), [modules/subject-snapshots.md](docs/modules/subject-snapshots.md)).

## Area map

| Area | Blueprint / prefix | Code | Doc |
|---|---|---|---|
| Auth | `auth_bp` `/` | `app/auth.py` | [core/02](docs/core/02-auth-and-permissions.md) |
| Dashboard (browse, filter, select, Explain chat) | `dashboard_bp` `/dashboard` | `app/dashboard.py` | [modules/dashboard.md](docs/modules/dashboard.md) |
| Document generation + viewer | `generator_bp` `/generate` | `app/generator.py`, `app/word_com.py` | [modules/generator.md](docs/modules/generator.md) |
| My Files, search profiles, generation presets | `user_bp` `/user` | `app/user.py` | [modules/my-files.md](docs/modules/my-files.md) |
| Question Sets | `user_bp` `/user/sets` | `app/user.py` | [modules/question-sets.md](docs/modules/question-sets.md) |
| Admin panel (topics, chapters, subjects, users, export/import, health, settings pages) | `admin_bp` `/admin` | `app/admin.py` | [modules/admin-panel.md](docs/modules/admin-panel.md) |
| Question Management (single-subject tree, bulk panel) + Edit modal + batch ops | `admin_bp` `/admin/questions` | `app/admin.py`, `app/question_scope.py`, `app/batch_image_gen.py` | [modules/admin-questions.md](docs/modules/admin-questions.md) |
| AI Tools (proofread, generate MD, solve, auto-tag, LLM endpoints) | `admin_bp` | `app/ai_tools.py`, `app/llm_client.py`, `app/parallel.py` | [modules/ai-tools.md](docs/modules/ai-tools.md) |
| AI Prompts registry + variants | `admin_bp` `/admin/prompts` | `app/ai_prompts.py` | [modules/ai-prompts.md](docs/modules/ai-prompts.md) |
| Subject AI tuning (per-subject Auto Tag instructions, taxonomy hints, preview, evaluate, correction log) | `subject_ai_bp` `/admin/subjects/<sid>/ai` | `app/subject_ai.py`, `app/subject_ai_service.py` | [modules/subject-ai.md](docs/modules/subject-ai.md) |
| Subject restore points (auto snapshot before every tag / taxonomy save, manual snapshot, preview, per-subject restore) | `restore_points_bp` `/admin/restore-points` | `app/restore_points.py`, `app/subject_snapshot.py` | [modules/subject-snapshots.md](docs/modules/subject-snapshots.md) |
| Review (batches of proposed tag / field changes from the agent or JSON import, worked one question at a time) | `review_bp` `/admin/review` | `app/review.py`, `app/review_service.py`, `app/question_edit_service.py` | [modules/review.md](docs/modules/review.md) |
| Requests (issue reports as chat threads with attachments, statuses, agent approval requests, unread badge, Report buttons) | `support_requests_bp` `/requests` | `app/support_requests.py`, `app/support_requests_service.py` | [modules/requests.md](docs/modules/requests.md) |
| AI agent endpoint (MCP tools for questions, requests, review, library writes; action log; playbook) | `agent_mcp_bp` `/mcp` | `app/agent_mcp.py`, `app/agent_mcp_tools.py`, `app/library_ops_service.py`, `docs/agents/PLAYBOOK.md` | [modules/agent-mcp.md](docs/modules/agent-mcp.md) |
| Chat Links (standalone, removable: super-admin pre-defined prompt chats shared as `/chat/<token>` + QR; password / sign-in / expiry gate; saved transcripts) | `chat_links_admin_bp` `/admin/chat-links`, `chat_links_public_bp` `/chat` | `app/chat_links/`, `static/js/chat_link.js` | [modules/chat-links.md](docs/modules/chat-links.md) |
| PDF Batch Import | `admin_bp` `/admin/pdf-import` | `app/pdf_import.py`, `app/pdf_layout.py`, `app/pdf_cv_detect.py` | [modules/pdf-import.md](docs/modules/pdf-import.md) |
| PDF Import AI agent | `admin_bp` `/admin/pdf-import/agent` | `app/pdf_agent.py` | [modules/pdf-agent.md](docs/modules/pdf-agent.md) |
| Ingestion + Smart Import | `admin_bp` `/admin/import`, `cli.py` | `app/ingestor.py`, `app/smart_import.py` | [modules/ingestion.md](docs/modules/ingestion.md) |
| Question marks + spacing by marks (leaf marks, whole-question total, per-subject spacing rules) | cross-cutting; `admin_bp` `/admin/subjects/<sid>/marks-spacing` | `app/marks_spacing.py`, `app/hierarchy.py`, `app/generator.py` | [modules/marks.md](docs/modules/marks.md) |
| Question hierarchy (stem / parts) | cross-cutting | `app/hierarchy.py`, `app/question_split.py`, `app/question_combine.py` | [modules/question-hierarchy.md](docs/modules/question-hierarchy.md) |
| File Browser (user + super-admin) | `files_bp` `/files`, `admin_bp` `/admin/files` | `app/files.py`, `app/files_service.py`, `app/storage.py` | [modules/file-browser.md](docs/modules/file-browser.md), [core/05](docs/core/05-storage-and-paths.md) |
| Toolbox PDF Tool | `toolbox_bp` `/admin/toolbox/pdf` | `app/toolbox/pdf.py`, `app/pdf_tools.py`, `app/pdf_text.py` | [modules/toolbox-pdf.md](docs/modules/toolbox-pdf.md) |
| Markup PWA | `toolbox_bp` `/admin/toolbox/markup`, `pwa_bp` `/` | `app/toolbox/markup.py`, `app/pwa.py`, `static/markup/` | [modules/markup.md](docs/modules/markup.md) |
| DOC source format (Word COM, thumbnails) | cross-cutting | `app/word_com.py`, `app/doc_thumbnails.py` | [modules/doc-format.md](docs/modules/doc-format.md) |
| MD source format (render, editor, pandoc) | cross-cutting | `app/md_render.py` | [modules/md-format.md](docs/modules/md-format.md) |
| System Settings | `admin_bp` `/admin/settings` | `app/settings.py` | [core/06](docs/core/06-system-settings.md) |
| Bilingual UI + taxonomy names (English / 繁體中文: language cookies, catalogue, `name_zh`, document heading language) | cross-cutting; `i18n_bp` `/i18n/<lang>.js` | `app/i18n.py`, `app/translations/zh_Hant.json`, `static/js/i18n.js` | [modules/i18n.md](docs/modules/i18n.md) |
| Authorization (effective level, scope helpers, download policy) + SMS sign-in (all six stages built: account state, trust list, verifier, audit, `/sso/sms` sign-in + linking, directory feed, super-admin screens `/admin/sms/*` + account actions, session limits + remember-me + CSRF + security headers) | cross-cutting | `app/authz.py`, `app/files_policy.py`, `app/sso_schema.py`, `app/sms_*.py` (incl. `sms_admin.py`), `app/account_admin.py`, `app/sso.py`, `app/auth_audit.py`, `app/web_security.py`, `app/csrf.py`, `static/js/csrf.js` | [modules/sms-sso.md](docs/modules/sms-sso.md) |

## Key decisions (summaries; the why is in `docs/decisions/`)

| ADR | Decision |
|---|---|
| [001](docs/decisions/ADR-001-server-rendered-htmx-no-spa.md) | Server-rendered Jinja + HTMX partials; no SPA framework, no build step |
| [002](docs/decisions/ADR-002-no-migration-framework-boot-patches.md) | No Alembic; idempotent `INFORMATION_SCHEMA`-guarded patches in `create_app()` + rare one-off scripts |
| [003](docs/decisions/ADR-003-word-com-for-doc-merge-and-pdf.md) | Microsoft Word COM for DOC merge, PDF export, and DOC thumbnails (Windows-only by design) |
| [004](docs/decisions/ADR-004-db-backed-settings-with-env-bootstrap.md) | Tunables live in a DB-backed registry with `.env` as bootstrap default; secrets and paths stay in `.env` |
| [005](docs/decisions/ADR-005-unified-storage-tree.md) | One `STORAGE_PATH` tree (`Shared/`, `System/`, `User/<name>/`) beside a read-mostly `SOURCE_PATH` |
| [006](docs/decisions/ADR-006-versions-replace-languages.md) | "Language" became "version" (`EN/CH/BI/ENO/CHO`) with a user-ordered priority list |
| [007](docs/decisions/ADR-007-self-contained-markdown-assets.md) | Markdown assets are single-file, self-contained (LaTeX + base64 images), converted via pandoc |
| [008](docs/decisions/ADR-008-selection-independent-of-filter.md) | Dashboard Selection is a separate set from the Filter result; set algebra composes them |
| [009](docs/decisions/ADR-009-question-hierarchy-over-linking.md) | Stem/parts are a `Question` tree (`parent_id`), not peer links; QNO token `Q5` / `Q5a` / `Q23-24` |
| [010](docs/decisions/ADR-010-agent-layer-over-pdf-import-tools.md) | PDF import agent is a fixed state machine over pass 1/2 with strict-JSON LLM steps and an attention list; roles derived from labels; sibling dependency is a per-part flag |
| [011](docs/decisions/ADR-011-page-frame-crop-anchor.md) | Printed page frame is the crop x-anchor (stage-time detect + per-paper consolidate + snap + vertical-only trim / width normalise) |
| [012](docs/decisions/ADR-012-subject-prompt-layer-over-fine-tuning.md) | Per-subject Auto Tag tuning is a prompt layer under the registry (notes, taxonomy hints, aggregated teacher corrections, evaluate loop), not model fine-tuning; the JSON contract stays server-controlled |
| [013](docs/decisions/ADR-013-subject-restore-points.md) | Per-subject undo = a JSON snapshot of the subject's taxonomy + question tags captured before every such save (100 kept + daily anchors); whole-subject restore in one transaction, preceded by a `before-restore` point; not binlog, not an audit log |
| [014](docs/decisions/ADR-014-crop-width-mode.md) | PDF import crop width is one select (`auto` = frame else uniform width, `uniform`, `model`) replacing the frame-snap and uniform-width checkboxes; one setting `PDF_IMPORT_WIDTH_MODE_DEFAULT` |
| [015](docs/decisions/ADR-015-shared-blocks.md) | Text printed between parts = shared block `Q7~c`: child of the lettered parent, parent of the parts from the anchor on; parts keep their QIDs; always a stem; no schema change |
| [016](docs/decisions/ADR-016-single-subject-question-management.md) | Question Management is scoped to one subject (no "All" option); list APIs require `subject`; bulk routes refuse ids outside `subject_id`; tree list paged by root; one bulk panel with typed-subject confirms |
| [017](docs/decisions/ADR-017-bilingual-ui-and-taxonomy.md) | Bilingual UI = in-house JSON catalogue keyed by English text (`t()` / `OQB.t()`) + per-device cookies `oqb_lang`, `oqb_tax_lang` and `oqb_paper_lang` (default version order only); taxonomy keeps `name` (English) and adds optional `name_zh`; documents use a Generate-page heading language (`auto` follows the top version); matching accepts either language |
| [018](docs/decisions/ADR-018-sessions-csrf-and-headers.md) | Sessions, CSRF and headers: cookies `oqb_session` / `oqb_remember` (Secure per `SESSION_COOKIE_SECURE`), 12 h / 2 h limits from an `oqb_auth` session marker, opt-in remember-me only for unlinked accounts, `POST /logout`, one global session-bound CSRF token (header or form field, `CSRF_MODE` report → enforce, SSO token POST + feed exempt), `frame-ancestors 'none'` unless `SMS_EMBED_ENABLED` |
| [019](docs/decisions/ADR-019-effective-level-authz.md) | One pure effective-level function (`app/authz.py`: max of local grant, SMS default level, mapped SMS subject levels, issuer cap) cached per request decides every subject permission; subject decorators fail closed; object routes check the object's subject before capture |
| [020](docs/decisions/ADR-020-user-groups.md) | User groups add a per-subject role that members inherit; effective level is the highest of the personal grant, every group and SMS; groups never lower access, are not copied into personal grants or SMS, and never grant super admin |
| [021](docs/decisions/ADR-021-agent-mcp-endpoint.md) | The AI agent reaches OQB only through `POST /mcp` (MCP over HTTP inside Flask): one `.env` bearer token with super-admin power + loopback IP allow-list, writes only through services, every write logged with a reason, approval is a playbook rule (soft gate), no delete tools |
| [022](docs/decisions/ADR-022-requests-review-and-agent-writes.md) | Requests (chat threads with a status and an approval state) and Review (batches of stored `{field, old, new}` diffs applied through `question_edit_service`, which shares the Edit modal's field writer, stale check, decisions feed `tag_corrections`) are separate linked features; library writes live in `library_ops_service`, shared by admin routes and agent tools; module named `support_requests` |
| [023](docs/decisions/ADR-023-agent-wake-webhook.md) | Optional outbound wake webhook (`AGENT_WAKE_WEBHOOK_URL`, `.env` only): when a person's action makes a request newly need the agent, OQB POSTs ids / status / title (no message text, no tokens) after the commit, best effort; the agent still works only through `/mcp`, which stays loopback |
| [024](docs/decisions/ADR-024-public-chat-links.md) | Chat Links are a removable package (`app/chat_links/`, own tables without outside FKs, own settings / storage) and OQB's first public feature route `/chat/<token>` (per link: password and / or OQB sign-in); the server rebuilds the conversation and counts turns, the browser copy is only for resuming; CSRF stays on; QR made server-side |

## Documentation map

| Path | Purpose |
|---|---|
| `OVERVIEW.md` / `STATUS.md` / `ARCHITECTURE.md` | Orientation trio (this layer) |
| `docs/core/0N-*.md` | Cross-cutting foundations every module obeys (runtime, authz, data model, conventions, storage, settings) |
| `docs/modules/<module>.md` | One spec per module: files, tables, routes, rules, settings, permissions, gotchas |
| `docs/decisions/ADR-NNN-*.md` | Why a choice was locked |
| `docs/frontend/conventions.md` | Templates, partials, HTMX, shared JS helpers, SortableJS |
| `docs/reference/*.md` | Domain facts: filename grammar, schema history, seeded data |
| `docs/manuals/USER_MANUAL.md`, `docs/manuals/ADMIN_GUIDE.md` | Human-facing manuals (end users / operators) |
| `docs/agents/PLAYBOOK.md` | Instructions for the **external** AI agent, served to it by `get_instructions` over `/mcp`; keep in sync with the tool registry |
| `.cursor/rules/*.mdc` | Session bootloader: always-on orientation, docs-maintenance, safety; scoped per-area rules that point here |
| `README.md` | Human quick start for someone cloning the repo |

There is no CHANGELOG. Feature state lives in `STATUS.md`; feature behaviour lives in the module docs.
