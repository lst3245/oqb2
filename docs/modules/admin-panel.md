# Admin Panel

> Blueprint `admin_bp` (`app/admin.py`, prefix `/admin`): admin index, Subjects, Topics/Chapters, Users, Export/Import CSV, Database Health, plus thin HTTP shells for System Settings, AI Prompts and LLM Endpoints. Question Management is documented separately in [admin-questions.md](admin-questions.md).

`app/admin.py` is ~7300 lines. It is organised into labelled sections with `# ==================== <Section> ====================` comment banners; grep for those banners (or `@admin_bp.route(`) to navigate. Every route below is stacked `@login_required` + one authz decorator.

## Files

| File | Role |
|---|---|
| `app/admin.py` | All `admin_bp` routes. Sections (in file order): Subject Management, Topic Management, Chapter Management, Question Tagging, Question Deletion, Batch Question Update, Question Management, Markdown asset endpoints, User Management, Export / Import, Ingestion, Smart Import, PDF Batch Import, Database Health, DOC Thumbnail Backfill, Batch IMG Generation, AI Tools, Auto Question Tagging, Verification, System Settings, AI Prompts, LLM Endpoints, File Browser. |
| `app/utils.py` | `admin_required`, `super_admin_required`, `get_user_admin_subjects()`, `validate_username()` / `USERNAME_RE`, `VERSIONS` / `TYPED_VERSIONS`, `utc_iso`. |
| `app/ingestor.py` | `get_database_stats`, `find_untracked_files`, `sync_database_stream` used by Database Health. See [ingestion.md](ingestion.md). |
| `app/doc_thumbnails.py` | `thumbnail_exists`, `render_doc_thumbnail_sync`, `force_rerender`, lifecycle hooks used by the thumbnail backfill / clear routes. |
| `app/storage.py` | `safe_username`, `user_path` used when renaming a user moves their storage home. |
| `app/user_erase.py` | User Delete = full erase: `preview`, `erase_user`, `EraseRefused` (guards), `NULL_REFS` / `OWNED` / `LINKS`, post-commit file removal confined to `USER_PATH` / `OUTPUT_PATH`. Also refuses while a toolbox PDF save-to-server job for that user is still in memory. |
| `app/users_directory.py` | Users table query: search, status / source / super / subject / group filters, 25-row paging, effective-access summary (`authz.compute_levels`, including group grants). |
| `templates/admin_index.html` | Admin hub cards. |
| `templates/admin_subjects.html` | Manage Subjects (super admin). |
| `templates/admin_topics.html`, `templates/admin_chapters.html` | Topic/Subtopic and Chapter/Subchapter pages; one subject at a time. Markup + Add modals only; Topics adds the numbering / MC-CQ preview chips. |
| `templates/partials/taxonomy_admin_js.html` | `oqbTaxonomyAdmin(cfg)` shared by both pages: SortableJS drag + arrow fallback, double-click inline rename, hide / delete in place, numbering preview. Markup contract in its header comment. |
| `templates/partials/admin_subject_picker.html` | Subject `<select>` used by Topics and Chapters (`endpoint` + `subjects` + `subject`). |
| `templates/admin_users.html` | Users table shell, Add/Edit modal, erase dialog (`#eraseUserModal`), permissions offcanvas. |
| `templates/partials/admin_users_browser.html` | Toolbar (search, filters, Show disabled), table, pager. HTMX swaps this block. |
| `templates/partials/admin_users_row.html` | One user row (chips, access summary, Disable/Enable, action menu). |
| `templates/partials/admin_user_permissions.html` | Offcanvas body: personal grant, read-only group contribution, SMS levels, effective level, group checkboxes. |
| `templates/admin_user_groups.html`, `templates/partials/admin_user_group_panel.html` | User Groups page and its offcanvas. Spec: [user-groups.md](user-groups.md). |
| `templates/admin_export_import.html` | CSV export/import forms. |
| `templates/admin_health.html` | Database Health: stats, anomaly modal, orphan sync, untracked files, DOC thumbnail backfill/clear. |
| `templates/admin_settings.html` | System Settings UI (see [../core/06-system-settings.md](../core/06-system-settings.md)). |
| `templates/admin_prompts.html`, `templates/admin_llm_endpoints.html` | AI Prompts and LLM Endpoints UIs (see [ai-prompts.md](ai-prompts.md), [ai-tools.md](ai-tools.md)). |
| `templates/admin_files.html` | Super-admin File Browser shell (see [file-browser.md](file-browser.md)). |
| `templates/admin_smart_import.html`, `templates/admin_pdf_import.html` | Smart Import ([ingestion.md](ingestion.md)) and PDF Batch Import ([pdf-import.md](pdf-import.md)). |
| `templates/base.html` | Admin navbar dropdown; Super Admin section links Manage Users, Database Health, File Browser, System Settings. |

## Tables

Schema reference: [../core/03-data-model-and-migrations.md](../core/03-data-model-and-migrations.md).

| Model | Touched by |
|---|---|
| `Subject` (`id` string PK, `name`, `split_parts_default`, `topic_number_prefix`, `subtopic_number_prefix`, `preview_format_priority`) | Subjects CRUD. `id` is immutable (embedded in QIDs and `SOURCE_PATH/<subject>/`). `split_parts_default` is on the add/edit form and seeds the PDF-import **Split questions into parts** checkbox. The number-prefix flags and the default preview format are edited on the Topics page (`POST /subjects/<id>/number-prefixes`, `POST /subjects/<id>/preview-format`). |
| `Topic` / `Subtopic` (`subject_id`, `sort_order`, `hidden` on both) | Topics page, Topics CSV. Cascade-deleted with their Subject. |
| `Chapter` / `Subchapter` (same shape as Topic/Subtopic) | Chapters page, Chapters CSV. |
| `Question` | Counted for subject delete-block; Question Tags CSV writes `major_topic_id`, `major_subtopic_id`, `minor_topics`, `subtopics`, `chapter_id`, `subchapter_id`, `section`, `level`, `q_type`, `correct_percentage`, `marks` (leaves only), `description`, `answer`, `comment`. |
| `QuestionAsset` | Health stats (duplicates, path mismatches), orphan sync deletes rows. |
| `User` (`username`, `password_hash`, `is_super_admin`, legacy `is_admin`) | Users CRUD. `is_admin` is kept in sync with `is_super_admin` for backwards compatibility. Delete erases the user's rows in `generated_files`, `file_sections`, `file_shares`, `saved_*`, `user_subject_permissions`, `user_sms_levels`, `external_identities`, `support_request_reads` and NULLs references elsewhere (`user_erase.NULL_REFS`, including review and request authorship and chat-link owners / signed-in chats). |
| `UserSubjectPermission` (`user_id`, `subject_id`, `role`) | Personal grants; deleted explicitly on subject delete (FK without cascade). |
| `UserGroup` / `UserGroupPermission` / `UserGroupMember` | User Groups ([user-groups.md](user-groups.md)). Subject delete also deletes `user_group_permissions` for that subject. User erase deletes memberships only. |
| `SavedQuestionSet` (`subject`) | Deleted explicitly on subject delete (FK without cascade). |
| `SavedFilter` (`filter_data` JSON) | Rows whose JSON has `subject == <id>` are deleted on subject delete (JSON scan, not an FK). |
| `SystemSetting` | Settings routes (`app/settings.py` REGISTRY). |
| `LLMConfig`, `PromptVariant`, `PromptEndpointAssignment` | LLM Endpoints / AI Prompts routes. |

## Routes

All paths are relative to `/admin`. Authz column: `A` = `@admin_required` (any subject admin or super admin), `S` = `@super_admin_required`.

### Index

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/` | A | `admin_index.html` hub cards. Every admin page has a card here as well as a navbar dropdown entry — add both when adding a page (Content Management: Questions, Topics, Chapters, AI Tagging Tuning; Operations; super-admin row). |

### Subject Management (`admin_subjects.html`)

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/subjects` | S | Page; table with per-subject question/topic/chapter counts. |
| GET | `/subjects/<subject_id>/usage` | S | JSON `{id, name, questions, topics, chapters, saved_filters, question_sets, permissions}` for the delete-confirm modal. `saved_filters` comes from `_saved_filter_subject_count()` parsing every `SavedFilter.filter_data`. |
| POST | `/subjects/add` | S | Form `{id, name, name_zh?, split_parts_default?}`. `id` is stripped, uppercased, must match `^[A-Z0-9]{1,10}$` and be unique. Returns `{id, name, name_zh, split_parts_default}`. |
| POST | `/subjects/<subject_id>/edit` | S | Form `{name, name_zh?, split_parts_default?}`. Name, Chinese name (only changed when posted; blank clears) and the split-default flag; the ID cannot change. |
| POST/DELETE | `/subjects/<subject_id>/delete` | S | 400 if any `Question.subject == id`. Otherwise deletes `SavedQuestionSet`, matching `SavedFilter` rows, `UserSubjectPermission`, group permissions, restore points, review batches, detaches requests, then the `Subject` (topics/subtopics/chapters/subchapters cascade). The `SOURCE_PATH/<subject>/` folder is left untouched. |

### Topic Management (`admin_topics.html`)

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/topics` | A | Page for **one** subject. `?subject_id=` (must be an admin subject) → session `admin_taxonomy_subject` → first admin subject by id. Missing/unknown id is ignored (not 403). Canonical 302 to `?subject_id=` when the query does not already match. Topics ordered by `(sort_order, id)`. Also passes `topic_stats` / `subtopic_stats` = `{id: {count, types}}` from `_major_type_stats` (leaf questions by **major** topic / subtopic — the grouping generation uses, so `types` is the suffix a heading would get). |
| POST | `/subjects/<subject_id>/number-prefixes` | A + subject admin | JSON `{topic?, subtopic?}` bools. Sets `Subject.topic_number_prefix` / `subtopic_number_prefix` (UI name prefix only, `app/tax_numbers.py`). No restore point. |
| POST | `/subjects/<subject_id>/preview-format` | A + subject admin | JSON `{format_priority: "MD,IMG,DOC"}` (blank or the built-in order stores NULL via `utils.stored_format_priority`). Sets `Subject.preview_format_priority`, the subject default for dashboard / Present previews ([dashboard.md](dashboard.md)). Returns `{format_priority: [...]}`. No restore point; generated papers unaffected. |
| POST | `/topics/add` | A | Form `{subject_id, name, name_zh?}`; `sort_order = max + 1`. Returns `{id, name, name_zh, subject_id}`. |
| POST | `/topics/<int:topic_id>/edit` | A + subject admin of the topic | Form `{name?, name_zh?, hidden?}` — at least one of `name` / `name_zh`; a posted `name` is trimmed and must not be blank (400 before any restore point); a blank `name_zh` clears it; `hidden` only changes when present. Returns `{id, name, name_zh, hidden}`. |
| POST | `/topics/<int:topic_id>/toggle-hidden` | A + subject admin | Flip `hidden`; returns `{id, name, hidden}`. Subtopics keep their own flags. |
| POST/DELETE | `/topics/<int:topic_id>/delete` | A | Delete topic (subtopics cascade). |
| POST | `/subtopics/add` | A | Form `{topic_id, name, name_zh?, hidden('1'/'0')}`. |
| POST | `/subtopics/<int:subtopic_id>/edit` | A + subject admin | Same body / reply as the topic edit. |
| POST | `/subtopics/<int:subtopic_id>/toggle-hidden` | A + subject admin | Flip `hidden`; returns `{id, name, hidden}`. |
| POST/DELETE | `/subtopics/<int:subtopic_id>/delete` | A | Delete subtopic. |
| POST | `/topics/reorder` | A | JSON `{topic_ids: [...]}`; index becomes `sort_order`. |
| POST | `/subtopics/reorder` | A | JSON `{subtopic_ids: [...]}`. |

### Chapter Management (`admin_chapters.html`)

Identical shape to Topics with `chapter`/`subchapter` names:

| Method | Path | Authz |
|---|---|---|
| GET | `/chapters` | A | Same subject resolution as Topics (shared session key). No numbering preview / stats. |
| POST | `/chapters/add`, `/chapters/reorder` | A |
| POST | `/chapters/<int:chapter_id>/edit`, `/chapters/<int:chapter_id>/toggle-hidden` | A + subject admin |
| POST/DELETE | `/chapters/<int:chapter_id>/delete` | A |
| POST | `/subchapters/add`, `/subchapters/reorder` | A |
| POST | `/subchapters/<int:subchapter_id>/edit`, `/subchapters/<int:subchapter_id>/toggle-hidden` | A + subject admin |
| POST/DELETE | `/subchapters/<int:subchapter_id>/delete` | A |

Reorder bodies are `{chapter_ids: [...]}` / `{subchapter_ids: [...]}`. Edit / toggle-hidden bodies and responses match the topic ones.

### Topics / Chapters page UX

Both pages share `oqbTaxonomyAdmin` (`partials/taxonomy_admin_js.html`); every change except Add updates the DOM in place (no reload):

- **Reorder**: drag the grip (SortableJS standard config, children only within their own parent) or the arrows; both POST the full sibling id list to the reorder route.
- **Rename**: double-click the name (or the pencil) → inline input; Enter / blur saves through the edit route, Esc cancels. Blank or unchanged names are not sent.
- **Chinese name**: the muted span after the name (`.tax-name-zh`, "+ 中文名稱" when empty) — double-click it or press **中** to edit inline; it posts only `name_zh`, and saving it blank clears it. The Add modals have a Chinese name field. How names are shown elsewhere: [i18n.md](i18n.md).
- **Hide / delete**: eye button → toggle-hidden route; hidden rows are dimmed and badged, children of a hidden parent are dimmed too.
- **Preview (Topics only)**: `Numbering & MC/CQ preview` switch (default on, `localStorage['oqb_adminTaxonomyPreview']`) shows the `01` / `1.1` prefix `number_taxonomy` would assign (recomputed client-side after every drag / hide / delete; default padding only), the MC / CQ chips and the major-tag count.
- **Show numbers before topic names** (Topics page, two switches, saved immediately): `topic_number_prefix` (default on) and `subtopic_number_prefix` (default off). Every teacher-facing topic / subtopic name then carries that number as plain text: server side through `tax_numbers.numbered_name` (dashboard tag chips, Reorder blocks, Batch Edit preview, edit-modal stem tag union), client side through `OQB.taxLabel(node)` on the `number` field of `/dashboard/api/topics|subtopics` (filter, tag editor, Bulk Edit modal). If the displayed name already starts with that same number (`21 Astronomy`, or `1` when the prefix is `01`), it is not added again — a stored curriculum number must not render as `21 21 Astronomy`. Display only — matching / posting uses ids or `name_en`, and this is not a reason to rename topics. Generated papers are unchanged (Generate-page option).
- **Default preview format** (Topics page, IMG / MD / DOC drag list `#previewFormatWidget` like Version Priority, saved on every reorder): `Subject.preview_format_priority`. It decides which format the dashboard cards, the dashboard preview dialog and Present show when a slot has more than one; a teacher's own order (dashboard View menu, browser-saved) wins for that teacher. Generated papers keep the Generate page Format Priority.
- The Add modals carry no Subject field (the page subject is used).

### User Management (`admin_users.html`)

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/users` | S | Paged table (`app/users_directory.py`). Query: `q`, `status` (`active` default / `disabled` / `all`), `source` (`all` / `local` / `sms` / `jit`), `super=1`, `subject`, `group` (a `user_groups.id`; `0` / blank / non-integer = no filter), `page` (25). Unknown args are ignored. `HX-Request` returns `partials/admin_users_browser.html` only. |
| POST | `/users/add` | S | Form `{username, password, is_super_admin('1')}`. Runs `validate_username`; rejects duplicates. Returns `{success, id, username}`. |
| POST | `/users/<int:user_id>/edit` | S | Form `{username, password?, is_super_admin}`. Editing yourself accepts **password only** (400 if blank) and ignores username and `is_super_admin`. For anyone else, a changed `username` moves `User/<old>` to `User/<new>` under `STORAGE_PATH` via `_rename_user_storage_folder` (best effort) before the DB update. Blank password keeps the old one. |
| GET | `/users/<int:user_id>/delete-preview` | S | Read only. `{success, user: {id, username, active, is_super_admin}, counts: {generated_files, file_sections, saved_filters(_shared), saved_generation_profiles(_shared), saved_question_sets(_shared), file_shares, subject_permissions, sms_identities, sms_levels}, sms_linked, home_files, in_progress, blocked}` — `blocked` is the translated refusal or `null`. JSON 404 / 500. |
| POST/DELETE | `/users/<int:user_id>/delete` | S | **Full erase** via `user_erase.erase_user` (see Business rules). `{success, counts, nulled: {"table.column": n}, files_deleted, files_failed, files_refused, message?}`; refusals `{error, reason}` with 400 (`self`) / 409 (`last_super_admin`, `job_running`); 404 / 500 are JSON too (500 = rolled back, no file touched). |
| POST | `/users/<int:user_id>/permissions` | S | JSON `{permissions: {subject_id: role}}`; role is `'viewer'`, `'user'`, `'admin'`, or `''`/`null` to remove. Only the submitted subject keys are touched (upsert/delete per key, not a full replace). The page sends one subject per change. |
| GET | `/users/<int:user_id>/permissions/get` | S | `{user_id, username, is_super_admin, permissions}`. |
| GET | `/users/<int:user_id>/permissions-panel` | S | HTML partial for the permissions offcanvas (personal selects, group contribution, SMS levels, effective level, group checkboxes). 404 unknown id. |
| POST | `/users/<int:user_id>/groups` | S | JSON `{group_ids: [...]}` replaces that user's group memberships. Empty list clears them. Unknown id → 400. Personal grants and SMS levels stay. See [user-groups.md](user-groups.md). |
| GET | `/users/<int:user_id>/row` | S | One `<tr>` (access summary refresh after a permission save). 404 unknown id. |

### Export / Import (`admin_export_import.html`)

All exports are CSV (`text/csv; charset=utf-8`, attachment) written by `_csv_download`, which prepends a UTF-8 BOM so Excel shows Chinese correctly. Imports read `utf-8-sig` (BOM optional), are idempotent (upsert), flash a summary plus up to 50 warnings, and redirect back to `/admin/export-import`. Every import matches taxonomy names in English, Chinese or `English 中文` (`i18n.build_name_index`, case- and whitespace-insensitive).

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/export-import` | A | Page; subject picker limited to admin subjects. |
| GET | `/export/question-tags` | A | Either `?question_ids=1,2,3` (DB ids, filtered to the caller's admin subjects unless super admin; filename `question_tags_selected_{N}.csv`, used by the "Dashboard selections only" toggle) **or** `?subject_id=MATC` (whole subject; `question_tags_{subject_id}.csv`). `question_ids` wins when both present. Rows sorted by `hierarchy.sort_key`. Columns: `qid, subject, major_topic, major_subtopic, minor_topics, subtopics, chapter, subchapter, section, level, q_type, correct_percentage, marks, description, answer, comment`. Multi-valued columns are `; `-joined names. |
| POST | `/import/question-tags` | A | Multipart `file` (`.csv`) + repeated `import_fields` checkboxes (subset of the 14 non-key columns; none submitted = import all). Only fields both selected and present in the CSV are applied. Matches by `qid`; rows for unknown QIDs or non-admin subjects are skipped. Names resolve within the question's subject; unknown names null the field and add a warning. `major_subtopic` requires a resolved `major_topic`; `subchapter` requires a resolved `chapter`. `correct_percentage` outside 0-100 becomes NULL. `marks`: blank clears; a whole number 0-999 is written on leaves; stems and bad values are skipped with a warning (it is a restore-point field, so a `tag-import` point is taken when it is imported). |
| GET | `/export/topics` | A | `?subject_id=`; columns `subject_id, topic_name, topic_name_zh, topic_hidden, subtopic_name, subtopic_name_zh, subtopic_hidden`; row order = `sort_order`. |
| POST | `/import/topics` | A | Requires `subject_id` + `topic_name` columns. Row position defines `sort_order` (topics and subtopics renumbered from 1). An existing node is found by `*_name` in either language, else by its `*_name_zh` cell (warning; the English name is kept). Creates missing topics/subtopics (with the Chinese name when given); `topic_hidden` / `subtopic_hidden` `0`/`1` and a filled `topic_name_zh` / `subtopic_name_zh` update the row when present (blank or missing column = leave alone, so older CSVs still import). Never renames an English name. |
| GET | `/export/chapters` | A | `?subject_id=`; columns `subject_id, chapter_name, chapter_name_zh, chapter_hidden, subchapter_name, subchapter_name_zh, subchapter_hidden`. |
| POST | `/import/chapters` | A | Same rules as topics import. |

### Ingestion (legacy) and Smart Import

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/ingestion` | A | **302 redirect** to `/admin/import` (query string forwarded). Still routed for legacy links. |
| GET | `/ingestion/preview`, `/ingestion/start` | A | Live; used by Smart Import's Library scan mode. |
| GET/POST | `/import`, `/import/analyze`, `/import/analyze-llm`, `/import/prepare`, `/import/apply`, `/import/upload`, `/import/uploaded-file` | A | Smart Import. Documented in [ingestion.md](ingestion.md). |
| * | `/pdf-import/*` | A | PDF Batch Import. Documented in [pdf-import.md](pdf-import.md). |

### Database Health (`admin_health.html`)

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/health` | S | Page (`source_path` passed for display). |
| GET | `/health/stats` | S | `get_database_stats()` JSON: `total_questions`, `total_assets`, `total_subjects`, `subjects[]`, `untagged_questions(_list)` (**excluding stems**), `questions_no_subtopic(_list)` (excluding stems), `questions_no_assets(_list)` (older than 24 h, **excluding** stems that still have children), `questions_no_assets_recent(_list)`, `assets_missing_files` (always `null`, see Gotchas), `duplicate_qids[]`, `duplicate_assets(_list)`, `path_mismatches(_list)`, `questions_no_type(_list)` (excluding stems), `questions_no_level(_list)` (excluding stems), `stems_with_tags(_list)`, `parts_missing_que(_list)` (child has no QUE and neither does its root), `empty_range_stems(_list)`. Lists are capped at 500 entries. DB-only; no filesystem access. |
| GET | `/health/untracked` | S | `{count, files[:500]}` of parseable files on disk with no `QuestionAsset.file_path`. Each entry `{file_path, qid, filename}`. |
| GET | `/health/sync` | S | **SSE.** `?mode=dry_run` (default) or `?mode=delete`. Streams `sync_database_stream()` events `info|warning|progress|success|error|done`; `done.stats = {orphaned_assets, orphaned_questions, deleted_assets, deleted_questions, skipped_grace, dry_run}`. Delete mode removes asset rows whose file is missing, then questions with zero assets (skipping those created < 24 h ago), and drops cached DOC thumbnails for deleted DOC rows. |
| GET | `/health/doc-thumbnails/backfill` | S | **SSE.** `?force=0|1`. 400 (JSON) when Word COM is unavailable. Walks every DOC asset; skips slots where an IMG exists (`IMG wins slot`; a teacher with Word first gets those rendered on demand), skips cached PNGs unless `force=1`, else `render_doc_thumbnail_sync`. `done.stats = {rendered, skipped_img, skipped_existing, failed}`. |
| POST | `/health/doc-thumbnails/clear` | S | Deletes every `*.png` in `DOC_THUMBNAIL_PATH`; `{success, deleted, errors[], message}`. Lazy resolver re-renders on demand. |

Anomaly modal (in `admin_health.html`): two parallel maps, `anomalyData[key]` (display strings) and `anomalyDataQids[key]` (raw QIDs for the "View in Dashboard" / "View in Question Management" footer buttons). For `duplicate_assets_list` and `path_mismatches_list` the QID is recovered from each formatted entry via `extractQidPrefix()`. Buttons navigate with `?qids=Q1,Q2,...`; when the joined list exceeds ~6 KB they store it in `localStorage` under a generated token and pass `?qids_token=<token>` instead (the receiving page reads and removes the key).

### System Settings (`admin_settings.html`)

Full reference: [../core/06-system-settings.md](../core/06-system-settings.md).

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/settings` | S | Page (`settings_page`). |
| GET | `/settings/data` | S | `settings.as_dict()` JSON (`{groups, registry}`) (`settings_data`). |
| POST | `/settings/save` | S | JSON `{KEY: value, ...}`; per-key validation; always 200 with `{saved[], errors{}, values{}}` so partial saves succeed (`settings_save`). Unknown keys are reported in `errors`. |
| POST | `/settings/reset/<key>` | S | Drop the DB override; 404 for unknown key; returns `{key, value, has_override: false}` (`settings_reset`). |

### AI Prompts (`admin_prompts.html`)

Super-admin only; see [ai-prompts.md](ai-prompts.md). Routes: `GET /prompts`, `GET /prompts/data`, `POST /prompts/variant/create`, `POST /prompts/variant/<int:variant_id>/save|delete|activate|assign`, `POST /prompts/<key>/reset-builtin`, `POST /prompts/<key>/unassign`.

### LLM Endpoints (`admin_llm_endpoints.html`)

Super-admin only; see [ai-tools.md](ai-tools.md). Routes: `GET /llm-endpoints` (page), `GET /llm-endpoints/data` (keys masked), `POST /llm-endpoints/save` (encrypts a newly entered key; blank keeps the existing one; `clear_key` removes it), `POST /llm-endpoints/<int:cid>/delete`, `POST /llm-endpoints/<int:cid>/duplicate` (clones all fields incl. `api_key_enc`, auto-unique name), `POST /llm-endpoints/<int:cid>/test` (connectivity ping), `POST /llm-endpoints/<int:cid>/chat` (raw chat; passes `turns` straight to `llm_client.chat_messages`, no system prompt). Linked from System Settings and the Admin navbar.

### File Browser shell

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/files` | S | Renders `admin_files.html` with `RootRegistry(current_user, scope='admin').list_dicts()`, `allowed_drive`, `fb_can_manage_roots=True`, `fb_scope='admin'`. All data calls go to `/files/api/*` (`files_bp`). See [file-browser.md](file-browser.md). |

## Business rules / invariants

- `Subject.id` is immutable: it is the PK, embedded in every QID and in the on-disk `SOURCE_PATH/<subject>/` layout. Only `name` is editable.
- Subject delete is blocked (400) while any `Question` references it. When allowed, clean-up order is: `SavedQuestionSet` -> matching `SavedFilter` (JSON scan) -> `UserSubjectPermission` -> `UserGroupPermission` -> `subject_restore_points` (`subject_snapshot.delete_for_subject`) -> review batches and their items (`review_service.delete_for_subject`) -> the subject's requests become general ones (`support_requests_service.detach_subject` clears `subject_id` on requests and their question links; threads are kept) -> `Subject` (ORM cascade handles topics/subtopics/chapters/subchapters). `SavedGenerationProfile` is options-only and untouched. Disk folders are never deleted. The group itself is not deleted.
- Topics, subtopics, chapters and subchapters all have `hidden`. Hidden ones are excluded from the dashboard filter (unless its eye switch is on), from generation numbering and from AI tag hints, but stay visible (dimmed) in admin and in every tag editor (`include_hidden=1`). Hiding a parent does not change its children's flags; consumers treat children of a hidden parent as hidden.
- `sort_order` for topics/subtopics/chapters/subchapters is written by the reorder routes (list index) and by CSV import (row position).
- **Every** Topic / Subtopic / Chapter / Subchapter route (add, edit, toggle-hidden, delete, reorder) and the three CSV imports call `subject_snapshot.capture(...)` before mutating, so each change leaves a per-subject restore point (actions `topic-edit`, `chapter-edit`, `tag-import`, `topic-import`, `chapter-import`). Subjects for id lists come from `_subjects_of(model, ids)`. New routes here must do the same — see [subject-snapshots.md](subject-snapshots.md).
- Username policy (`app/utils.validate_username`): must match `USERNAME_RE = ^[A-Za-z0-9._-]{1,80}$`, must not start or end with `.`, and must not be one of the reserved names `generated, con, prn, aux, nul, com1..com4, lpt1..lpt3` (case-insensitive). The same rule keeps the username usable as the `User/<username>` storage folder name. Applied on add and edit.
- Renaming a user moves `User/<safe_username(old)>` to `User/<safe_username(new)>` via `shutil.move`, only when the source exists and the destination does not; `OSError` is logged and swallowed so a locked folder never blocks the rename.
- **Users table.** One row per user. Disabled accounts are hidden unless `status=disabled` or `status=all` (the Show disabled link sets `status=all`). Search is a case-insensitive substring of username, display name, Chinese name, email or staff code. Source `local` = no SMS identity; `sms` = any identity; `jit` = an identity with `link_method` `jit` (set only when SMS auto-creates the account, and only while that identity remains). Subject filter = effective level `user` or `admin` on that subject (active super admins match every subject; a disabled account matches none, because effective access is empty). Group filter = members of that `user_groups` id. The access summary is that same effective level (personal grant, groups and SMS), grouped (`Admin: ICT | User: MATC, MAT1, MAT2 | Viewer: 5 others`, `Viewer: all subjects`, `Super admin: all`, `No access`). Per-subject selects are not on the table; they load from the permissions panel. Saving a personal grant still posts `/users/<id>/permissions`. Saving group membership posts `/users/<id>/groups`. Group definitions live on [user-groups.md](user-groups.md).
- **Disable vs Delete.** Disable (`account_admin.set_active`, the button on the row) is the action for staff who leave: it keeps every row and file. Delete is a deliberate full erase (`app/user_erase.py`, one transaction): guards first (yourself 400; the last active super admin 409; any `generated_files` row `pending` / `generating` 409 — generation has no in-memory registry, the row status is the source; a toolbox PDF save-to-server job still in `app.toolbox.pdf._EXPORT_JOBS` for this user with `mode` `save` and `finished` false is also 409 `toolbox_export` — download exports are not a guard, and there is no schema for it), with the `users` row locked `FOR UPDATE`. Then, in this order: NULL `tag_corrections.user_id`, `system_settings` / `prompt_overrides` / `subject_prompt_notes.updated_by`, `questions.verified_by`, `subject_restore_points.user_id`, `external_identities.linked_by_user_id`, `sms_snapshots.decided_by_user_id`, `sms_subject_map.confirmed_by_user_id`, `sms_trust_issuers.updated_by_user_id`, `sms_trust_keys.pinned_by_user_id`, `review_batches.created_by`, `review_items.decided_by`, `support_requests.reporter_id` / `closed_by`, `support_request_messages.author_user_id`, `chat_links.created_by`, `chat_link_sessions.user_id` (other `updated_at` columns kept; the user's request threads stay for the admins) → delete `saved_filters`, `saved_generation_profiles`, `saved_question_sets` (shared ones too, never reassigned) → NULL other users' `generated_files.section_id` pointing at the victim's sections → delete `generated_files` → `file_sections` → `user_subject_permissions`, `user_group_members`, `user_sms_levels`, `external_identities`, `support_request_reads` → NULL `prompt_variants.updated_by` and delete `file_shares` (by / with the user, or on their files / sections) → delete `users` → `auth_audit_log` `user_deleted` row (actor, target id, `{username, deleted: counts, nulled}`) → commit. Existing audit rows are never touched. All explicit Core statements; no ORM cascade. SMS tables are skipped when absent.
- Erase files: paths are collected before the statements and removed **only after the commit** (a rollback leaves the disk untouched): each generated file + PDF sibling (`generator._pdf_sibling_filename`), located like `generated_file_dir` (own `User/<name>/generated`, else legacy `OUTPUT_PATH`), then the whole `User/<name>` folder. Every path is realpath-confined: generated names must be bare file names; per-user files stay inside the user's folder; the folder must be a direct, non-link child of `USER_PATH` that no other account maps to (`safe_username` collisions, e.g. `Mr Chan` / `Mr_Chan`); a legacy file is kept when another user's row has the same `filename`. Refused targets count in `files_refused`, delete failures in `files_failed` (both logged, response still 200 with a `message`).
- You cannot rename, demote, or delete your own account from the Users page. **Change password** on your own row sets a new password and leaves the username and super-admin flag alone. Reset password (other local accounts that still have a password) reuses the same edit modal.
- CSV imports never create questions; unknown `qid` rows are skipped. Topic/Chapter imports do create hierarchy rows.
- Health orphan sync uses a **24-hour grace period**: questions created less than 24 h ago with no assets are reported separately and never deleted (they may be mid-upload from the Add Question wizard). Empty stems that still have children are also excluded from the no-assets counts (they are not orphans).
- `/health/stats` intentionally does no file-existence checks (network drives are slow); `assets_missing_files` is always `null`. Use the orphan sync for that.
- Path-mismatch check compares `asset.file_path` with `_build_asset_file_path(question, asset)` for at most 5000 assets.

## Settings & config keys

Reference: [../core/06-system-settings.md](../core/06-system-settings.md).

- `SOURCE_PATH` (`.env`) — root scanned by health/untracked/sync; passed to the health page.
- `STORAGE_PATH` / `storage.user_path()` — where `User/<name>` homes live (user rename).
- `DOC_THUMBNAIL_PATH`, `DOC_THUMBNAIL_WIDTH` — thumbnail cache dir cleared by `/health/doc-thumbnails/clear`; renders are cached by `asset_id` only, so changing the width requires clear + backfill.
- `word_com.IS_AVAILABLE` — gate for the thumbnail backfill.
- Settings routes operate on `app/settings.py` `REGISTRY` only; `FILE_BROWSER_EXTRA_ROOTS` is a non-registry `system_settings` row managed by `files_bp` (see [file-browser.md](file-browser.md)).

## Permissions

See [../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md).

- `@admin_required`: caller is super admin or has `role='admin'` on at least one subject. Subject-scoped pages (Topics, Chapters, Export/Import) then filter by `get_user_admin_subjects()`; Topics/Chapters additionally resolve a single subject via `?subject_id=` / session (see Routes). Per-row edit and toggle-hidden routes for topics / subtopics / chapters / subchapters check `current_user.is_subject_admin(<row's subject>)` (`_require_subject_admin`, 403). Add, delete and reorder routes do **not** yet re-check the row's subject.
- `@super_admin_required`: Subjects, Users, User Groups, Health, Settings, Prompts, LLM Endpoints, `/admin/files`.
- Export by `question_ids` filters to admin subjects unless the caller is super admin; export by `subject_id` 403s (flash + redirect) for non-admin subjects.

## Background work / SSE / threads

- SSE endpoints in this module: `GET /health/sync`, `GET /health/doc-thumbnails/backfill` (and the ingestion/import streams documented in [ingestion.md](ingestion.md)). All use `Response(generate(), mimetype='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})`, wrap the generator in `app.app_context()`, and emit `data: {json}\n\n` frames with `type` in `info|success|skip|warning|progress|error|done` plus optional `message`, `current`, `total`, `stats`. Clients close the `EventSource` on `done`.
- Thumbnail backfill renders synchronously inside the stream (`render_doc_thumbnail_sync`), serialised through the global Word COM lock shared with docx generation and batch IMG.
- `rerender-thumb` (documented in [admin-questions.md](admin-questions.md)) schedules an async render and returns immediately.
- nginx must set `proxy_buffering off` for SSE.

## Gotchas

- Topics and Chapters show **one subject**. Session key `admin_taxonomy_subject` is shared, so switching ICT on Topics then opening Chapters lands on ICT. Navbar `/admin/topics` (no query) 302s to the remembered subject, else the first admin subject by id.
- Taxonomy pages build URLs with `url_for(..., topic_id=0)` and swap the `/0/` segment for the row id (`idUrl`). Keep the id a full path segment if you add a route; a bare `.replace('0', id)` hits the first `0` anywhere in the URL.
- The Topics numbering preview mirrors `app/utils.number_taxonomy` in JS (`renumber` in `taxonomy_admin_js.html`). Change both if the numbering rule changes; the preview always uses the default padding, not the user's generation toggles.
- Hiding a topic / chapter is a parent-level flag only. Do not cascade it into children's `hidden` — unhiding the parent must restore exactly the previous child visibility.
- `GET /admin/ingestion` is a redirect, not a page; `templates/admin_ingestion.html` no longer exists. Link to `/admin/import` instead.
- `/health/sync` selects mode with `?mode=delete`; there is no `dry_run` query parameter. Anything else (or absent) is a dry run.
- User erase: `file_shares` and `prompt_variants` are MyISAM on the live server (no transaction), so the erase writes them last, right before the `users` row; only a failure in that final step or the commit can leave those two changes behind. Erasing an SMS-linked user is not permanent with `SMS_JIT_ENABLED` — the next SMS sign-in creates a new empty account; Disable is the leaver action. Never add an ORM cascade on the `User` backrefs instead: non-strict `sql_mode` turns the ORM's `user_id = NULL` into `0` and the FK rejects it (error 1452), which was the original 500.
- The Users table does not render a permission `<select>` per subject. Open **Permissions…** (or `GET /admin/users/<id>/permissions-panel`). A personal-grant save still uses `POST /users/<id>/permissions` and then refreshes that row. Group membership on that panel uses `POST /users/<id>/groups`.
- User permissions payload is wrapped: `{"permissions": {"MATC": "admin"}}`. Sending `{"MATC": "admin"}` at top level silently does nothing.
- Permission updates are per-key merges. To remove access send `''` or `null` for that subject.
- Renaming a user does not rename `GeneratedFile.filename` rows; the storage move keeps the files reachable because `storage.user_home()` is derived from the current username.
- Subject `id` validation happens only on add. Existing lowercase/long IDs seeded by `init_db.py` keep working.
- Question Tags CSV import clears M2M `minor_topics`/`subtopics` when those columns are selected, even if the cell is empty — deselect the column to preserve existing values. A mistaken import is undone from **Restore Points** (`tag-import` point per subject).
- Health anomaly QID hand-off: the receiving pages (`/dashboard`, `/admin/questions`) accept `?qids=` or `?qids_token=`; the token value is a `localStorage` key that the receiving page deletes after reading, so a refresh of the target page loses the pinned list.
- Thumbnail cache is keyed by `asset_id` only. After changing `DOC_THUMBNAIL_WIDTH` run clear then backfill (`force=1` also works).
- `_build_asset_file_path(question, asset)` is the single source of the canonical relative path (`<SUBJ>/PP/<SOURCE>/<YEAR>/<PAPER>/<QID>_<VER>_<TYPE>[_<part>].<ext>` or `<SUBJ>/QB/<DETAIL>/...`). Rename, reorder, health path-mismatch and Smart Import all rely on it; keep them in sync if you change the layout.

## Related

- [question-hierarchy.md](question-hierarchy.md) — `split_parts_default` (Subjects form + PDF wizard checkbox).
- [admin-questions.md](admin-questions.md) — Question Management, Edit modal, batch operations.
- [ingestion.md](ingestion.md) — Library scan, Smart Import, CLI ingest/sync.
- [file-browser.md](file-browser.md) — `/admin/files` and `files_bp`.
- [pdf-import.md](pdf-import.md), [ai-tools.md](ai-tools.md), [ai-prompts.md](ai-prompts.md).
- [subject-snapshots.md](subject-snapshots.md) — Restore Points page and the capture hooks in this module's taxonomy / import routes.
- [../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md), [../core/03-data-model-and-migrations.md](../core/03-data-model-and-migrations.md), [../core/04-backend-conventions.md](../core/04-backend-conventions.md), [../core/05-storage-and-paths.md](../core/05-storage-and-paths.md), [../core/06-system-settings.md](../core/06-system-settings.md).
- [../decisions/ADR-005-unified-storage-tree.md](../decisions/ADR-005-unified-storage-tree.md).
