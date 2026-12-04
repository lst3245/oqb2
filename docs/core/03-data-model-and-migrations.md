# 03 — Data model and schema migrations

> `app/models.py` is the schema source of truth; read it directly when in doubt. This file gives you the map, the constraints that are easy to violate, and the **only** sanctioned way to change the schema (there is no Alembic — [ADR-002](../decisions/ADR-002-no-migration-framework-boot-patches.md)).

## Entity map

```mermaid
erDiagram
  users ||--o{ user_subject_permissions : has
  subjects ||--o{ user_subject_permissions : scopes
  users ||--o{ user_group_members : joins
  user_groups ||--o{ user_group_members : has
  user_groups ||--o{ user_group_permissions : grants
  subjects ||--o{ user_group_permissions : scopes
  subjects ||--o{ topics : owns
  topics ||--o{ subtopics : owns
  subjects ||--o{ chapters : owns
  chapters ||--o{ subchapters : owns
  subjects ||--o{ questions : contains
  questions ||--o{ questions : parent
  questions ||--o{ question_assets : has
  questions }o--o{ topics : minor_topics
  questions }o--o{ subtopics : subtopics
  users ||--o{ saved_filters : owns
  users ||--o{ saved_generation_profiles : owns
  users ||--o{ saved_question_sets : owns
  subjects ||--o{ saved_question_sets : scopes
  users ||--o{ file_sections : owns
  users ||--o{ generated_files : owns
  file_sections ||--o{ generated_files : groups
  file_shares }o--|| generated_files : shares_file
  file_shares }o--|| file_sections : shares_section
  llm_configs ||--o{ prompt_endpoint_assignments : pins
  prompt_variants ||--o{ prompt_endpoint_assignments : pinned
  subjects ||--o{ subject_prompt_notes : tunes
  questions ||--o{ tag_corrections : judged
  subjects ||..o{ subject_restore_points : "snapshots (no FK)"
  users ||--o{ subject_restore_points : took
  review_batches ||--o{ review_items : holds
  questions ||..o{ review_items : "proposes (no FK)"
  support_requests ||--o{ support_request_questions : links
  support_requests ||--o{ support_request_messages : thread
  support_request_messages ||--o{ support_request_attachments : files
  support_requests ||--o{ support_request_reads : read_by
  chat_links ||--o{ chat_link_sessions : chats
  chat_link_sessions ||--o{ chat_link_messages : turns
```

## Tables

| Model | Table | Purpose | Constraints and notes |
|---|---|---|---|
| `User` | `users` | Login + `is_super_admin` + account state | `is_admin` is legacy, ignore it. `file_browser_location` TEXT NULL is JSON `{"user": {"root", "path"}, "admin": {"root", "path"}}` (last file-browser folder per scope). Account state (patched by `app/sso_schema.py`): `active` TINYINT(1) NOT NULL DEFAULT 1 (0 = cannot sign in, no level anywhere), `disabled_reason` VARCHAR(32), `disabled_at`, `display_name` / `name_zh` VARCHAR(200), `email` VARCHAR(254), `staff_code` VARCHAR(32), `session_version` INT NOT NULL DEFAULT 0 (part of the session id; bump = sign out everywhere), `local_only` TINYINT(1) NOT NULL DEFAULT 0 (never linked to SMS), `last_login_at`, `last_login_method` VARCHAR(16) (`password` / later `sms`). A `password_hash` starting with `!` is unusable. Helpers: [02-auth-and-permissions.md](02-auth-and-permissions.md), [../modules/sms-sso.md](../modules/sms-sso.md) |
| `UserSubjectPermission` | `user_subject_permissions` | `role` ∈ `viewer` / `user` / `admin` per subject | unique `(user_id, subject_id)`. Personal grant only; groups and SMS are separate ([../modules/user-groups.md](../modules/user-groups.md)) |
| `UserGroup` | `user_groups` | Named set of per-subject roles | `name` VARCHAR(80) unique, `description` VARCHAR(200) NULL. A person may be in several. Effective level is the highest role, and a group never lowers a personal grant or SMS ([ADR-020](../decisions/ADR-020-user-groups.md)) |
| `UserGroupPermission` | `user_group_permissions` | `role` ∈ `viewer` / `user` / `admin` for one group and subject | unique `(group_id, subject_id)`; FK `user_groups` CASCADE; FK `subjects` has no cascade (subject delete removes the rows) |
| `UserGroupMember` | `user_group_members` | Membership | PK `(user_id, group_id)`; FK `user_groups` CASCADE; FK `users` has no cascade (user erase removes the rows, the group stays) |
| `Subject` | `subjects` | `id` is a **string PK** (`MATC`), `name` (English), `name_zh` VARCHAR(100) NULL (Chinese, [../modules/i18n.md](../modules/i18n.md)); `split_parts_default` bool (default false); `topic_number_prefix` bool (default true); `subtopic_number_prefix` bool (default false); `marks_spacing` TEXT NULL (JSON marks → spacing rules for Generate "By marks", [../modules/marks.md](../modules/marks.md)); `preview_format_priority` VARCHAR(20) NULL (comma list such as `MD,IMG,DOC`; NULL = built-in IMG, MD, DOC; dashboard / Present previews only, [../modules/dashboard.md](../modules/dashboard.md)) | `id` is embedded in QIDs and the `SOURCE_PATH/<id>/` layout → immutable. Topics/chapters cascade on delete; delete is blocked while questions reference it (see [../modules/admin-panel.md](../modules/admin-panel.md)). `split_parts_default` is on the Subjects form and seeds the PDF-import split checkbox. The number-prefix flags only change how topic / subtopic names are displayed in the UI (`01 Name`, `1.1 Name`, `app/tax_numbers.py`); edited on the Topics page, like `preview_format_priority` (written through `utils.stored_format_priority`, so the built-in order is stored as NULL). |
| `Topic` / `Subtopic` | `topics` / `subtopics` | Curriculum tagging; `name` (English, sort / match key) + `name_zh` VARCHAR(200) NULL (Chinese); `sort_order`; `hidden` on both (bool, default false); `description` (≤ 300, auto-tag hint) | Subtopics cascade from topic. Hidden nodes (and children of a hidden topic) are left out of the dashboard filter by default, generation numbering and the auto-tag taxonomy; tag editors still list them. Show names via `i18n.display_name`, match via `i18n.build_name_index` ([../modules/i18n.md](../modules/i18n.md)) |
| `Chapter` / `Subchapter` | `chapters` / `subchapters` | Textbook organisation; `name` + `name_zh` VARCHAR(200) NULL; `sort_order`; `hidden` on both; `description` (≤ 300, auto-tag hint) | `questions.chapter_id/subchapter_id` are `ON DELETE SET NULL`. Same hidden semantics as topics (no numbering for chapters) |
| `Question` | `questions` | One logical question (standalone, stem, or part) | `qid` unique (the only identity — `(subject, source, year, paper, qno)` is **not** unique). `subject`, `source` (`DSE/CE/AL/QB`), `year` (NULL for QB), `paper`, `section`, `qno` int (start of the QNO token), `qno_end` (inclusive end of a range stem; NULL otherwise), `parent_id` self-FK `ON DELETE RESTRICT` (NULL = root), `part` (own label `a`/`i`, not the full path; `~c` = shared block, [ADR-015](../decisions/ADR-015-shared-blocks.md)), `part_sort` (letter 1–26, roman 101–110; a block stores its anchor's value), `block_end` VARCHAR(10) NULL (shared blocks only: last part segment the block owns, e.g. `b`; NULL = up to the next block / end; ignored on other rows; write via `hierarchy.set_block_end`), `needs_prev_parts` bool (default false; a part that refers to earlier parts — `resolve_render_plan` then renders its earlier siblings as background), `q_type` (`MC/CQ`/NULL), `level` 1–3/NULL, `major_topic_id`, `major_subtopic_id` (must belong to major topic — enforced in code, not DB), `chapter_id`, `subchapter_id`, `description`, `correct_percentage` 0–100, `marks` SMALLINT NULL (leaves only; a stem's total is derived by `hierarchy.whole_marks`, [../modules/marks.md](../modules/marks.md)), `answer` text, `comment`, `verified/verified_at/verified_by`, `created_at`. Relationships `parent` / `children`. M2M `minor_topics` (`question_minor_topics`), `subtopics` (`question_subtopics`). Grammar: [../modules/question-hierarchy.md](../modules/question-hierarchy.md) |
| `QuestionAsset` | `question_assets` | One file slot | `asset_type` enum `QUE/ANS/SOL/WHOLE`; `file_format` enum `IMG/DOC/MD`; `version` enum `EN/CH/BI/ENO/CHO`; `file_path` forward-slash relative to `SOURCE_PATH`; `part_number` ≥ 1 (IMG multi-part only; DOC and MD are single-slot). **Unique `(question_id, asset_type, version, file_format, part_number)`**. `WHOLE` is IMG-only on a **root** (unsplit original for Combine restore; never rendered in papers / Present / Explain). AI check fields: `check_state` (NULL/`checking`/`ok`/`issues`/`error`), `check_result` JSON, `check_raw`, `checked_at` — per format (IMG parts share one state) |
| `SavedFilter` | `saved_filters` | Dashboard search profile | `filter_data` JSON (includes `subject`, `sort_group_order`), `is_starred`, `is_shared` |
| `SavedGenerationProfile` | `saved_generation_profiles` | Generation options preset | `options_data` JSON (no question ids) |
| `SavedQuestionSet` | `saved_question_sets` | Named list of `Question.id` per subject | `question_ids` JSON list materialised at save; FK `subject` without cascade |
| `FileSection` | `file_sections` | My Files folder | unique `(user_id, name)`; exactly one `is_default` per user (lazy-created); `sort_field` ∈ `name/created_at/completed_at/question_count/manual` |
| `GeneratedFile` | `generated_files` | Generated doc job + file | `status` `pending → generating → completed | failed`; `filter_data`, `generation_options` JSON; `section_id` `ON DELETE SET NULL`; `manual_position` |
| `FileShare` | `file_shares` | Share a file or a section with a user | CHECK exactly one of `file_id`/`section_id`; unique per target; CASCADE from file/section |
| `SystemSetting` | `system_settings` | Runtime tunable overrides | `key` PK, `value` JSON-encoded text; also holds the non-registry `FILE_BROWSER_EXTRA_ROOTS` list. See [06-system-settings.md](06-system-settings.md) |
| `LLMConfig` | `llm_configs` | LLM endpoint | `name` unique; `api_key_enc` Fernet; `kind` `local/cloud`; `max_concurrency`; `service_tier(_batch)`; `api_protocol` `chat/responses`; `box_coord_order` `''/xyxy/yxyx` (blank = `PDF_IMPORT_COORD_ORDER`); reasoning fields; `request_extra_json`. See [../modules/ai-tools.md](../modules/ai-tools.md) |
| `PromptVariant` | `prompt_variants` | Named prompt versions per key | unique `(prompt_key, name)`; one `is_builtin` (content NULL = registry default) and one `is_active` per key |
| `PromptEndpointAssignment` | `prompt_endpoint_assignments` | Pin endpoint → variant per key | unique `(prompt_key, endpoint_id)`; CASCADE both FKs |
| `PromptOverride` | `prompt_overrides` | **Legacy**; migrated into built-in variants at boot | Do not write new rows |
| `SubjectPromptNote` | `subject_prompt_notes` | Subject-admin instructions layered on an AI feature (`feature='tag'`) | unique `(subject_id, feature)`; `mode` `append/replace`; `content`; `examples_limit` 0–30; FK `subjects.id` CASCADE. See [../modules/subject-ai.md](../modules/subject-ai.md) |
| `TagCorrection` | `tag_corrections` | Model suggestion vs teacher decision per field | `question_id` CASCADE, `subject_id` idx, `field`, `suggested` / `saved` display names, `agreed`, `reason`, `model`, `user_id`, `created_at` |
| `SubjectRestorePoint` | `subject_restore_points` | One subject's topic/chapter lists + every question's tag fields, as they were **before** a save | `subject_id` VARCHAR(10) idx, **no FK** (subject delete clears rows explicitly); `user_id` FK `users.id` `SET NULL`; `action`; `note` ≤ 200; `pinned` TINYINT(1) NOT NULL DEFAULT 0; `payload` MEDIUMTEXT versioned JSON (`subject_snapshot.encode_state`); `created_at`. Pruned per subject on every capture (newest 100 + first per UTC day for 30 days + every pinned row). See [../modules/subject-snapshots.md](../modules/subject-snapshots.md) |

### Agent, Review and Requests tables

Created by one boot patch (`AGENT_REVIEW_REQUEST_MODELS`, `checkfirst`, parents first), all `ENGINE=InnoDB`, utf8mb4_unicode_ci. Foreign keys exist **only between these tables**; `users.id`, `questions.id` and `subjects.id` are stored as plain columns so rows outlive deleted questions (the QID text is kept) and user erase can null them. Specs: [../modules/agent-mcp.md](../modules/agent-mcp.md), [../modules/review.md](../modules/review.md), [../modules/requests.md](../modules/requests.md).

| Model | Table | Purpose | Constraints and notes |
|---|---|---|---|
| `AgentActionLog` | `agent_action_log` | One write tool call through `/mcp` | `tool`, `outcome` `ok` / `error`, `agent_name`, `subject_id` / `question_id` / `request_id` / `batch_id` (what it touched), `reason` ≤ 500, `summary` (arguments, long values cut), `error`; indexed `created_at`, `tool`, `subject_id`, `request_id`. Never holds the token |
| `ReviewBatch` | `review_batches` | Proposed changes for one subject | `subject_id` idx, `title` ≤ 200, `summary`, `source` `agent` / `import`, `agent_name`, `created_by` (users.id), `linked_request_id`, `status` `open` / `done` / `archived` idx, `created_at`, `updated_at` |
| `ReviewItem` | `review_items` | One proposal | FK `batch_id` CASCADE; `question_id` idx (no FK) + `qid` text; `position`; `kind` `fields` / `freeform`; `changes` JSON `[{field, old, new}]` (taxonomy values as ids, fields from `question_edit_service.FIELDS`); `title`, `rationale`, `confidence` 0–1; `status` `pending` / `skipped` / `applied` / `done` / `rejected` idx; `applied_changes` JSON (what actually changed); `admin_note` ≤ 1000; `decided_by` (users.id), `decided_at` |
| `SupportRequest` | `support_requests` | An issue thread | `title` ≤ 200, `category` `question` / `general` / `app_bug` / `feature`, `subject_id` idx (NULL = general), `reporter_id` idx (users.id; NULL after erase), `status` `open` / `in_progress` / `needs_info` / `awaiting_approval` / `approved` / `resolved` / `closed` idx, `last_actor_kind` `user` / `admin` / `agent`, `last_message_at` idx, `closed_by`, `closed_at` |
| `SupportRequestQuestion` | `support_request_questions` | A question the thread is about | FK `request_id` CASCADE; `question_id` idx (no FK); `qid` and `subject_id` copied at report time |
| `SupportRequestMessage` | `support_request_messages` | One thread entry | FK `request_id` CASCADE; `author_kind` `user` / `agent` / `system`; `author_user_id`; `agent_name`; `kind` `message` / `approval_request` / `approval` / `rejection` / `status_change`; `body` MEDIUMTEXT; `meta` JSON; `created_at` idx |
| `SupportRequestAttachment` | `support_request_attachments` | A file on a message | FK `message_id` CASCADE; `request_id` idx; `original_name`, `stored_name` (file under `STORAGE_PATH/Requests/<request_id>/`), `mime`, `size` |
| `SupportRequestRead` | `support_request_reads` | Last message a user has seen | PK `(user_id, request_id)`; FK `request_id` CASCADE; `last_read_message_id` |

### Chat Links tables

Created by one boot patch (`CHAT_LINK_MODELS`, `checkfirst`, parents first), `ENGINE=InnoDB`, utf8mb4_unicode_ci. Foreign keys exist **only between these three**, so the standalone feature can be dropped without touching other tables ([ADR-024](../decisions/ADR-024-public-chat-links.md)). Spec: [../modules/chat-links.md](../modules/chat-links.md).

| Model | Table | Purpose | Constraints and notes |
|---|---|---|---|
| `ChatLink` | `chat_links` | One pre-defined prompt chat | `token` VARCHAR(32) unique (the `/chat/<token>` address), `title` ≤ 200, `description`, `system_prompt` MEDIUMTEXT, `welcome_message`, `allow_text`, `allow_images`, `max_images_per_turn`, `max_followups` (NULL = unlimited up to `CHAT_LINKS_MAX_TURNS_PER_SESSION`), `save_chats`, `ask_name`, `name_label`, `llm_config_id` (no FK), `max_output_tokens`, `daily_message_cap`, `require_login`, `password_hash`, `password_version`, `expires_at` (naive UTC), `enabled`, `created_by` (users.id, no FK; NULL after erase), `created_at`, `updated_at` |
| `ChatLinkSession` | `chat_link_sessions` | One visitor's chat | FK `link_id` CASCADE; `public_id` VARCHAR(40) unique (the visitor's capability); `user_id` (no FK; NULL after erase); `display_name`, `ip`, `user_agent`; `user_turns`; `created_at`, `last_message_at`, `purged_at` (messages deleted, row kept for the turn count) |
| `ChatLinkMessage` | `chat_link_messages` | One turn | FK `session_id` CASCADE; `role` `user` / `assistant`; `content` MEDIUMTEXT; `images` JSON list of stored file names (under `CHAT_LINKS_PATH/<link_id>/<public_id>/`); `model`; `created_at` |

### SMS sign-in tables

Created by `app/sso_schema.create_sso_tables` (`checkfirst`, in `SSO_MODELS` FK order), all `ENGINE=InnoDB`, `utf8mb4` / `utf8mb4_unicode_ci`. Issuer columns are VARCHAR(191) (utf8mb4 index limit). Times are naive UTC via `app/sms_clock.py`. Spec: [../modules/sms-sso.md](../modules/sms-sso.md).

| Model | Table | Purpose | Constraints and notes |
|---|---|---|---|
| `ExternalIdentity` | `external_identities` | Link `(issuer, sub)` → one user | unique `uq_extid_issuer_sub (issuer, sub)` and `uq_extid_issuer_user (issuer, user_id)`; `user_id` FK CASCADE; `link_method` `self` / `admin` / `jit`; `linked_by_user_id`, `linked_at`, `last_login_at`, `last_seen_snapshot_at`, `missing_since` |
| `UserSmsLevel` | `user_sms_levels` | SMS-sourced levels (never mixed with `user_subject_permissions`) | unique `uq_sms_level (user_id, issuer, sms_subject_uuid)`, index `ix_sms_level_uuid`; `sms_subject_uuid = ''` is the `default_level` row; `level` holds the **OQB** level name; `source` `handoff` / `snapshot`; replaced per user + issuer |
| `SmsSubjectMap` | `sms_subject_map` | Admin-confirmed SMS uuid → OQB subject (one-to-many) | unique `uq_sms_map (sms_uuid, oqb_subject_id)`, index on the subject; FK `subjects.id` CASCADE; `confirmed_by_user_id`, `confirmed_at` |
| `SmsSubjectCatalogue` | `sms_subject_catalogue` | SMS subjects seen | PK `sms_uuid`; `code`, `name_en`, `name_zh`, `is_active`, `seen_in` `snapshot` / `token`, `issuer`, first / last seen |
| `SmsRoster` | `sms_roster` | Latest snapshot entry per `(issuer, sub)` (stage 4) | unique `(issuer, sub)`; `active`, profile fields, `default_level` (SMS label), `subjects_json`, `snapshot_id` |
| `SmsFeedState` | `sms_feed_state` | Last applied snapshot per issuer (stage 4) | PK `issuer`; `last_iat` BIGINT, `last_snapshot_id` |
| `SmsSnapshot` | `sms_snapshots` | Received snapshots (stage 4) | `status`, `counts_json`, `held_subs_json` MEDIUMTEXT, `unmapped_json`, decision fields; index `(issuer, iat)` |
| `SsoUsedJti` | `sso_used_jti` | Shared single-use store | unique `uq_jti (issuer, jti)` (the replay guard), index on `used_at`; `purpose`, `exp` BIGINT; purged after 24 h |
| `SsoPendingLink` | `sso_pending_links` | Verified claims of an unlinked handoff | unique `nonce_hash` (sha256 of the session nonce); `claims_json`, `expires_at` (10 min), `consumed_at` |
| `SmsTrustIssuer` | `sms_trust_issuers` | Trust list entry | unique `issuer`; `enabled`, `enabled_until`, `is_primary`, `allow_jit`, `accepts_feed`, `allowed_subs_json` (`[{"sub","label"}]`), `level_cap`, `jwks_url`, `jwks_auto`, `jwks_seen_kids_json`, `updated_*`; seeded insert-if-absent |
| `SmsTrustKey` | `sms_trust_keys` | Pinned public key | unique `(issuer_id, kid)`; FK CASCADE; `public_pem`, `fingerprint` (sha256 of DER SPKI), `pinned_at`, `pinned_by_user_id` |
| `AuthAuditLog` | `auth_audit_log` | Sign-in / link / trust / feed audit | BIGINT id; `created_at` / `event` indexed, index `(is_alert, acknowledged_at)`; `outcome` `ok` / `fail` / `info`, `reason`, `issuer`, `sub`, `user_id` / `actor_user_id` (no FK: rows outlive users), `ip`, `detail` JSON (tokens scrubbed), `is_alert`, acknowledgement |

JSON-in-text columns (`filter_data`, `options_data`, `question_ids`, `generation_options`, `check_result`, `system_settings.value`, `users.file_browser_location`) are parsed in Python; keep them backward compatible — old blobs are never migrated.

## Invariants the DB does not enforce

- `major_subtopic_id` must belong to `major_topic_id` (checked in the tag-editor save path).
- `SavedFilter.filter_data['subject']` is the only link between a saved filter and a subject (no FK) — subject deletion scans JSON to clean up.
- `Question.subject` must equal the `SUBJ` token in `qid`. `qno` is the integer **start** of the QNO token (`Q5` / `Q5a` / `Q23-24` → 5); `qno_end` and `part` hold the rest. Source of truth: `app/hierarchy.py`, not a second regex. A shared block (`Q7~c`) is the parent of the parts it introduces, so a part's `parent_id` is not always "its QID minus the last segment"; place parts with `ensure_question` / `relink_parent`. With a `block_end`, parts after the end sit under the lettered parent again; change the end with `set_block_end`, never a part's `parent_id` by hand.
- Exactly one default `FileSection` per user; the code lazily creates it.
- `PromptVariant`: exactly one active row per key — enforced by the admin routes and `ensure_seeded()`.
- Every write to `topics` / `subtopics` / `chapters` / `subchapters`, to a question's `major_topic_id`, `major_subtopic_id`, `chapter_id`, `subchapter_id`, `level`, `q_type`, `section`, `correct_percentage`, `marks`, or to `question_minor_topics` / `question_subtopics`, is preceded by `subject_snapshot.capture(...)` in the same transaction. Nothing in the DB enforces it; a writer that skips it leaves a gap in the subject's undo history ([../modules/subject-snapshots.md](../modules/subject-snapshots.md)).
- `subject_restore_points.payload` is opaque JSON owned by `app/subject_snapshot.py` (`PAYLOAD_VERSION`); readers must stay tolerant of older payloads — never rewrite stored payloads.

## How schema changes are made (the only sanctioned way)

1. Edit the model in `app/models.py`.
2. Add an **idempotent boot patch** in `create_app()` (`app/__init__.py`) next to the existing ones:
   - New table: `Model.__table__.create(db.engine, checkfirst=True)`.
   - New column / index / enum widening: query `INFORMATION_SCHEMA.COLUMNS` for `TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ...`, and only `ALTER TABLE` when the column is missing (or the enum lacks the value). Wrap in `try/except Exception: pass` like the neighbours so a broken DB still boots.
   - Back-fills go in the same block, guarded by the same "was just added" flag.
   - Exception: account-state and SMS sign-in patches live in `app/sso_schema.py` (pure SQL builders + `patch_users`, and `create_sso_tables` for the SMS tables; testable against the guarded test DB) and are called first from `create_app()`. They return `False` on failure instead of swallowing silently, which keeps SMS sign-in disabled (`SMS_SCHEMA_READY`, `/sso/*` answer 503). New SSO models go into `SSO_MODELS` in FK order with `_SSO_TABLE` table args (InnoDB, utf8mb4_unicode_ci).
3. Record the change in [../reference/schema-history.md](../reference/schema-history.md) and update the table above and the module doc's Tables section.
4. Do **not** write a new `migrate_*.py`; those three root scripts are historical and superseded by the boot patches. Do not introduce Alembic without an ADR.
5. Remember the patch runs against the **live** database the next time anything calls `create_app()` (server reload, `cli.py`, some tests). Test the SQL mentally for MariaDB syntax; you cannot rehearse it on a copy unless the user provides one.

Example (existing pattern, `questions.verified`):

```python
with db.engine.begin() as conn:
    existing = {row[0] for row in conn.execute(text(
        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'questions'"))}
    if 'verified' not in existing:
        conn.execute(text("ALTER TABLE questions ADD COLUMN verified TINYINT(1) NOT NULL DEFAULT 0"))
```

## Data operations

| Operation | Tool | Safety |
|---|---|---|
| Ingest files → rows | `python cli.py ingest` or Admin → Smart Import | Additive upsert; safe |
| Remove rows whose files vanished | `python cli.py sync` (dry-run) / `--no-dry-run`; Admin → Health → Sync | Destructive with `--no-dry-run`; 24-hour grace on newly created questions; never drops a row that still has children |
| Storage relocation | `python cli.py migrate-storage` | Idempotent; skips existing targets |
| Fresh install | `python init_db.py` | Only on an empty DB |
| Undo a subject's tag / topic / chapter edits | Admin → Restore Points (preview, then restore) | One subject, one transaction, `before-restore` point first; see [../modules/subject-snapshots.md](../modules/subject-snapshots.md) |
| Backup / restore | `mysqldump` + file copies | See [01-runtime-and-ops.md](01-runtime-and-ops.md) |

## Lifecycle-scoped data

OQB2 has **no rollover period** (no academic-year reset). Questions accumulate; `year` is a tag, not a partition. Per-user data (files, sections, filters, presets, sets) lives until the user or a super admin deletes it. If you introduce anything period-scoped, add its carry/reset behaviour here and in the module doc before calling it done.
