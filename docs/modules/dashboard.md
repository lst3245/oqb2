# Dashboard

> Question browsing: sidebar filter + Python-side multi-sort + HTMX partial swaps, an independent client-side selection, the Set Operations builder, the unified asset preview resolver, and the Explain AI-tutor chat.

## Files

| File | Role |
|---|---|
| `app/dashboard.py` | `dashboard_bp` (`/dashboard`). `_build_filtered_query(params)` (shared query builder; excludes stem ids unless `qids`/`ids`), `filter_questions()` (group via `hierarchy.group_for_dashboard`), `get_sort_groups()`, taxonomy lookups, asset preview resolver (`_resolve_preview_assets`, `get_question_preview`), `serve_file`, `doc_thumbnail`, `open_source_pdf` / `source_pdf_file`, Explain routes (`explain_endpoints`, `explain_preview`, `explain_question`) + shared context resolver (`_resolve_explain_slot`, `_collect_explain_sections`, `_materialize_explain_section`, `_default_explain_endpoint`, `_can_pick_explain_endpoint`). |
| `app/image_meta.py` | PNG / GIF / JPEG header size and the preview cache token (`mtime` + size). Process cache keyed by asset id. No schema. |
| `app/source_pdf.py` | Pure resolver and page-matcher for gathered DSE source PDFs under `Shared/<SUBJECT>/DSE <SUBJECT> EN|CH/<year|SP|PP>/`: section-split before whole paper, language fallback, `storage.safe_join`, blurred-Canny template match (`ENO`/`CHO` official scans) with a size/mtime-keyed JSON cache under `System/source_pdf_pages/`. |
| `templates/source_pdf_open.html` | Minimal redirect shim returned by `/dashboard/source-pdf/<id>` to open the inline PDF URL with `#page=N`. |
| `templates/dashboard.html` | Full page. Sidebar `#filterForm`, hidden `#qidsInput` / `#idsInput` / `#sortConfigInput` / `#sortGroupOrderInput`, View menu (Version Priority widget, Preview format dropdown, page size, Show Selected Only), Sort By panel + Reorder-blocks modal, `#setOpsModal`, `#explainModal`, `#batchEditModal` (preview then apply), filter-profile save/load, all selection state JS (leaf + `.stem-checkbox`). Question-sheet CSS (top `<style>`) and JS: `oqbFitSheetImages` (one image scale per sheet), `oqbZoomQuestion` (Enlarge overlay), `toggleStemGroup` / `toggleStemWhole` (state classes on the group). |
| `templates/partials/question_list.html` | HTMX target fragment swapped into `#questionList`. Emits `#allQuestionIds[data-ids]` (**leaves only** across all pages). Every question renders as one **question sheet** (`.qsheet`, see [Question sheets](#question-sheets-card-layout)). Jinja macros: `tag_badges`, `que_preview`, `action_buttons(question, labels=true)`, `source_line`, `rail_notes`, `zoom_button`, `leaf_card` (standalone sheet), `part_row` (one part row), `substem_row` (intermediate stem such as `Q1c`). Split questions render as `.hierarchy-group.qsheet` = `.stem-header-card` (head + shared-background row) + `.hierarchy-children` rows. Pagination links (`hx-get` with `hx-include="#filterForm"`). |
| `templates/base.html` | Shared preview helpers used by the cards: `oqbLoadMarkdownPreviewCards`, `oqbPollDocThumbnails`, `oqbRerenderThumb`, `_oqbBuildThumbHtml`, Version Priority and Preview format drag widgets (`partials/_version_priority_widget_js.html`). |
| `app/utils.py` | `apply_multi_sort`, `SORT_FIELDS`, `GROUPING_FIELDS`, `enumerate_sort_groups`, `parse_version_priority`, `VERSIONS`, `get_user_accessible_subjects`. |
| `app/md_render.py` | Server-side Markdown render (`render_file`, `render_text`) for MD previews and Explain replies. |
| `app/doc_thumbnails.py` | `ensure_thumbnail(asset_id)` used by the card resolver and preview route for DOC assets. See `doc-format.md`. |
| `app/llm_client.py`, `app/ai_prompts.py` | Explain transport (`chat_messages_stream`, `prepare_image`, `prepare_image_from_data_url`, `resolve_default_endpoint`) and prompts (`EXPLAIN_SYSTEM`, `build_explain_initial_user_text`, `normalize_inline_math`). |

## Tables

Read-only against `Question`, `QuestionAsset`, `Topic`, `Subtopic`, `Chapter`, `Subchapter`, `Subject`, `LLMConfig` (Explain endpoint lookup). No writes. Schema: [../core/03-data-model-and-migrations.md](../core/03-data-model-and-migrations.md).

Server session keys written by `filter_questions`: `session['filter_params']`, `session['sort_config']`, `session['sort_group_order']`. The generator reads `session['sort_config']` / `session['sort_group_order']` / `session['generator_question_ids']` (see [generator.md](generator.md)).

## Routes

All routes are `@login_required`. Subject scoping is enforced inside the handler via `current_user.has_subject_access()` / `get_user_accessible_subjects()`; there is no admin-only route in this blueprint.

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET | `/dashboard/` | login | Full page. Renders `dashboard.html` with accessible subjects, `session['sort_config']` (default `[{"field":"qid","direction":"asc"}]`), `subject_roles`. `no_access=True` when the user has no subjects. |
| GET, POST | `/dashboard/filter` | login; 403 if `subject` not accessible | Core filter. Reads params from args or form (see table below). With `HX-Request` header returns `partials/question_list.html`; otherwise the full `dashboard.html`. |
| POST | `/dashboard/api/selection-units` | login; ids outside accessible subjects omitted | JSON `{ids:[...]}` → `{units: {"<id>": <question id>}}` via `hierarchy.question_unit_id` (root id; each row under a range stem is its own question — same rule as `paginate_by_root`). Deleted / inaccessible ids are left out. Feeds the selection badge ("N questions · M parts selected"); the client seeds its cache from `#allQuestionIds` `data-units` (parallel to `data-ids`) and only asks for ids it has not seen. |
| POST | `/dashboard/api/sort-groups` | login; 403 if `subject` not accessible | Same filter fields as `/filter` plus `group_fields` (JSON array or csv of `topic|subtopic|chapter|subchapter`). Returns `{group_fields, blocks:[{key, labels, count}]}` in saved taxonomy order (`sort_order`, then `id`; untagged last) for the Reorder-blocks modal. Uses `_build_filtered_query` so it sees exactly the same result set as `/filter`. |
| GET | `/dashboard/api/topics/<subject_id>?include_hidden=0&with_meta=0` | login; `[]` if no access | `[{id, name, name_en, name_zh, hidden, number}]` ordered by `(sort_order, id)`; with `with_meta=1` returns `{items:[...], has_untagged: bool}` (checks leaf questions with `major_topic_id IS NULL`). On all four taxonomy APIs `name` is the display name for the caller's taxonomy cookie (`i18n.display_name`), `name_en` the stored English name, `name_zh` the Chinese name or `null`; client search matches all three (`OQB.taxSearchKey`), and anything that posts or compares a name must use `name_en`. `number` is `"01"` (or `null`) from `number_taxonomy` when `Subject.topic_number_prefix` is on; hidden topics stay `null`. Clients show it as plain text before the name via `OQB.taxLabel(node)` (`01 Basic Algebra`) in the filter, the tag editor and Bulk Edit; never post the label. Hidden topics excluded unless `include_hidden=1` (sidebar eye switch; every tag editor — edit modal, tag form, Bulk Edit — always passes `1`). |
| GET | `/dashboard/api/subtopics?topic_ids=1,2&include_hidden=0&q_type=all&with_meta=0` | login | `[{id, name, name_en, name_zh, topic_id, hidden, count, types, number}]`; with `with_meta=1` returns `{items:[...], has_untagged: bool}` (leaf questions in those topics with `major_subtopic_id IS NULL`). `count` = **leaf** questions with the subtopic as major OR in the M2M, optionally restricted by `q_type`. `types` = `['MC']` / `['CQ']` / `['MC','CQ']` / `[]` present among those leaves, **ignoring** `q_type` (drives the MC / CQ chips in the subtopic dropdown). One grouped `(q_type, count)` query per subtopic. `number` is `"1.1"` (or `null`) when that subject’s `subtopic_number_prefix` is on; the topic index is the subject’s whole list, so topic 3’s first subtopic is `3.1` even if only topic 3 was requested. Shown as plain text (`1.1 Law of Indices`, `OQB.taxLabel`), not a chip. Server-rendered names (question-sheet tag chips, Reorder blocks labels via `GROUP_NAME_KEYS`) get the same prefix from `app/tax_numbers.numbered_name` (cached per request). Hidden subtopics excluded unless `include_hidden=1`. Stems are excluded. |
| GET | `/dashboard/api/chapters/<subject_id>?include_hidden=0&with_meta=0` | login; `[]` if no access | `[{id, name, name_en, name_zh, hidden}]` ordered by `(sort_order, id)`; with `with_meta=1` returns `{items:[...], has_untagged: bool}`. Same `include_hidden` rule as topics. |
| GET | `/dashboard/api/subchapters?chapter_ids=1,2&include_hidden=0&with_meta=0` | login | `[{id, name, name_en, name_zh, chapter_id, hidden}]`; with `with_meta=1` returns `{items:[...], has_untagged: bool}`. |
| GET | `/dashboard/api/years/<subject_id>/<source>?with_meta=0` | login; `[]` if no access | Distinct years, descending; with `with_meta=1` returns `{values:[...], has_untagged: bool}` (`year IS NULL` leaves). |
| GET | `/dashboard/api/sections/<subject_id>/<source>?with_meta=0` | login; `[]` if no access | Distinct non-empty sections, ascending; with `with_meta=1` returns `{values:[...], has_untagged: bool}` (`section IS NULL OR ''` leaves). |
| GET | `/dashboard/files/<path:filepath>` | login; 403 without subject access | Serves a registered asset (`question_assets.file_path`) via `storage.safe_join`. The URL path is normalised to forward slashes; a legacy row still stored with `\` matches too. 404 if the path is not a relative asset path, matches no row, or the file is missing. |
| GET | `/dashboard/api/asset/<int:asset_id>` | login; 403 without subject access | `{id, type, format, version, url}`. |
| GET | `/dashboard/api/asset_preview/<int:asset_id>?v=<token>` | login; 403 without subject access | Sends the asset file itself (`safe_join`). `v` is `image_meta.version_token` (mtime + size), not an access check. A `v` that still matches the file: `Cache-Control: private, max-age=604800, immutable`. Missing or stale `v`: `private, no-cache`. `conditional=True` (ETag / 304). |
| GET | `/dashboard/api/question/<int:id>/assets/<asset_type>` | login; 403 without subject access | Legacy image-centric: all parts of the best version (`version DESC`, then `part_number`). `{parts:[...], id, type, format, version, url}`. |
| GET | `/dashboard/api/question/<int:id>/preview/<asset_type>?version_priority=EN,CH,BI,ENO,CHO&format=IMG|MD|DOC&format_priority=MD,IMG,DOC&format_subject=ENG` | login; 403 without subject access | Unified preview resolver (below). 400 for `asset_type` outside `QUE|ANS|SOL`, 404 when nothing matches. Legacy `?lang=EN` accepted as fallback preferred version. `format` forces one format; otherwise formats rank by `format_priority` when `format_subject` is the question's subject, else by the subject default (`utils.preview_format_priority`). |
| GET | `/dashboard/api/question/<int:id>/explain/endpoints` | login; 403 if no subject access | `{can_pick, default_id, endpoints:[{id, name, model, supports_vision}], slots:{QUE, ANS, SOL}}`. `endpoints` is empty and `can_pick=false` for non-admins; `slots` reflects the full resolved Explain context (ancestors, earlier parts, descendants). Returns the empty shape (200) when `AI_TOOLS_ENABLED` is off. |
| GET | `/dashboard/api/question/<int:id>/explain/preview/<asset_type>` | login; 403 if no subject access | `asset_type` ∈ `QUE\|SOL`. Returns `{asset_type, qid, sections:[{role, question_id, qid, label, version, mode, parts?\|html?}]}` from `_collect_explain_sections`, matching the exact QUE/SOL sections sent to the LLM. |
| POST | `/dashboard/api/question/<int:id>/explain` | login; 403 if no subject access; 400 if `AI_TOOLS_ENABLED` off | Explain tutor chat, SSE response (below). |
| GET | `/dashboard/api/doc_thumbnail/<int:asset_id>.png` | login; 403 if no subject access | Cached PNG (every page stacked) for a DOC asset. 404 if not DOC or PNG not on disk. `Cache-Control: private, no-cache, must-revalidate` + `conditional=True` (ETag/304). |
| GET | `/dashboard/source-pdf/<int:question_id>?version=EN` | login; `authz.require_subject(..., 'viewer')` | Resolves the gathered DSE paper under `Shared/<subject>/DSE <subject> EN|CH/<year|SP|PP>/`, looks up or matches the question's 1-based start page (`System/source_pdf_pages/` cache keyed by file size, mtime, and official scan signatures), and returns `source_pdf_open.html` redirecting to `/file#page=N` (or page 1 when no confident match). 404 when no gathered paper matches. |
| GET | `/dashboard/source-pdf/<int:question_id>/file?version=EN` | login; `authz.require_subject(..., 'viewer')` | Streams the resolved gathered DSE PDF inline (`conditional=True`, `Cache-Control: private, no-cache`). 404 when no gathered paper matches. |

### `/dashboard/filter` parameters

| Param | Type | Notes |
|---|---|---|
| `subject` | string | Subject ID (e.g. `MATC`). 403 if the user lacks access. |
| `source_type` | string | `DSE`, `CE`, `AL` (matched against `Question.source`) or `QB`. |
| `years` | list[int\|`'null'`] | Multi-select, past papers only. `'null'` matches `Question.year IS NULL` (`split_int_filter_tokens`). Empty = Any (no filter). |
| `section` | list[str] | Multi-select (repeated `section=` fields), matched with `IN`; none checked = Any (no filter). `'__null__'` matches `section IS NULL OR ''` (`split_section_tokens`). `normalize_sections` still accepts the legacy single string (`all` / empty = no filter) from old saved profiles. Client state uses `sections` (array in localStorage, comma list in profiles); `settingsSections()` falls back to the old `section` key. |
| `topics` | list[int\|`'null'`] | Topic IDs and/or `'null'` (`major_topic_id IS NULL`). Empty = Any. |
| `topic_mode` | `AND` / `OR` | Default `OR`. |
| `subtopics` | list[int\|`'null'`] | Subtopic IDs and/or `'null'` (`major_subtopic_id IS NULL`). Empty = Any. |
| `subtopic_mode` | `AND` / `OR` | Default `OR`. |
| `is_crosstopic` | truthy | OR mode only: match major OR any minor topic. Ignored in AND mode (see business rules). |
| `is_crosssubtopic` | truthy | Same for subtopics (major subtopic OR M2M `subtopics`). |
| `chapters` / `subchapters` | list[int\|`'null'`] | Chapter / Subchapter IDs and/or `'null'` (`IS NULL`). Empty = Any. |
| `levels` | list | `1`, `2`, `3` and/or `'null'` (questions with no level). Empty = Any (default; legacy saved `["null","1","2","3"]` normalizes to empty in `restoreFilterSettings`). |
| `q_type` | string | `MC`, `CQ`, or `all`. |
| `qid_search` | string | Pattern search on `Question.qid`. |
| `qid_strict` | bool (`on`/`true`/`1`) | Strict: user-controlled pattern, `*` maps to SQL `%`, no wildcard = substring. Loose (default): uppercase, split on non-alphanumerics, `%TOK1%TOK2%`; a `*` / `%` in loose mode switches to the strict pattern. Pure: `question_scope.dashboard_qid_pattern`. A stem whose QID matches also brings in every row under it (`_descendants_of_matching_stems`), because the list is leaves-only and range children do not repeat the stem QID (`Q16-17` → `Q16`, `Q17`). |
| `qids` | csv string | Explicit QID list. **Overrides every other filter** (only intersected with accessible subjects). Set from Admin DB Health via `?qids=` or `?qids_token=<localStorage key>`; held in hidden `#qidsInput` with a dismissible banner. |
| `ids` | csv int | Explicit `Question.id` list. Same override semantics as `qids`. Powers **Show Selected Only** (hidden `#idsInput`). Non-integer tokens are dropped. |
| `page` | int | Default 1. Pagination links pass it as a query arg on a `hx-get`. |
| `page_size` | int | 10, 20, 50, 100; anything else becomes 20; missing = `QUESTIONS_PER_PAGE` (default 20). |
| `version_priority` | csv | Ordered version preference for card previews (e.g. `EN,CH,BI,ENO,CHO`). Legacy `preview_language` (`EN`/`CH`) accepted and converted via `parse_version_priority()`. |
| `format_priority` | csv | The teacher's own preview format order for the sidebar `subject` (e.g. `MD,IMG,DOC`); blank = subject default. Not a form field: added to every `/filter` request by the `htmx:configRequest` hook (and `triggerSearchWithPage`) from `localStorage['oqb_formatPriority']`. Cards of other subjects (`qids` / `ids` overrides) use their own subject default. |
| `sort_config` | JSON string | `[{field, direction}, ...]`. Invalid JSON falls back to `qid asc`. |
| `sort_group_order` | JSON string | `{fields:[...], order:[[id,...],...]}` manual block order. Passed to `apply_multi_sort(..., group_order=)`; ignored unless `fields` match the grouping fields in `sort_config`. |

Response context for the partial: `questions` (flat leaf dicts), `question_groups` (`[{stem, leaves, rows}]` — `stem` is null for standalone cards; `rows` is the ordered tree `[{kind:'substem'|'leaf', card}]` with intermediate stems emitted once before their first part), `page`, `total_pages`, `total` (**whole questions** = lettered roots + standalone + each range leaf), `total_parts` (non-stem rows), `all_question_ids` (leaves only), `sort_config`, `admin_subjects`. Every card carries `depth` (root 0). Each leaf may include `stem_qid` / `stem_preview`; the template uses them only when the leaf is rendered as a standalone card outside its group (`ids`/`qids` overrides), because inside a group the header already shows the background once. Inside a group, a part or intermediate stem with no QUE of its own does not render the yellow “No preview available” alert and does not repeat the stem crop: the part paper is the muted note “No question image for this part.”, and an empty shared intro keeps “No shared text…”. A standalone card with a stem preview and no own QUE shows that background plus the same note; the yellow alert remains only when the card has neither. Image cards also carry `que_images` (and stem cards `whole_images`): `[{id, w, h, v}]` from `app/image_meta.py`. `v` is the preview URL's cache token. The id lists stay, and `stem_preview` copies `que_images`.

### Preview resolver response shapes (`/preview/<type>`)

```text
{mode:'image',     format:'IMG', version, parts:[{id, part_number, url}]}
{mode:'html',      format:'MD',  version, asset_id, html, url}
{mode:'thumbnail', format:'DOC', version, asset_id, question_id, thumbnail_url, download_url, filename}
{mode:'download',  format:'DOC', version, asset_id, question_id, url, filename}
```

`thumbnail` is returned when `doc_thumbnails.ensure_thumbnail(asset_id)` finds a cached PNG; otherwise a render is scheduled and `download` is returned for now. The `.md-preview-card` loader in `base.html` forwards `data-preview-format` as the `format` param so the edit-modal MD card shows its MD even when an IMG outranks it.

### Explain SSE contract (`POST .../explain`)

Request body: `{turns:[{role:'user'|'assistant', content, images?:[dataURL]}], version_priority?, endpoint_id?}`.

- `turns` is the conversation AFTER the server-built initial turn; the server rebuilds turn 1 (system `EXPLAIN_SYSTEM` + labelled QUE/SOL context via `_explain_slot_context`, plus ancestor QUE images labelled "Shared background" when the row is a part, earlier siblings when `needs_prev_parts`, and — when the row is a stem — every descendant part's QUE/SOL labelled `PART (a)`, `PART (c)(i)` …) on every call, so source images are never uploaded by the browser. Only the last 20 turns are kept; text is capped at 8000 chars per turn; empty turns are dropped.
- `endpoint_id` is honoured only when `_can_pick_explain_endpoint(question)` (super admin or subject admin of the question's subject); otherwise silently ignored and `_default_explain_endpoint()` is used. 400 if no endpoint resolves.
- User images: max `EXPLAIN_MAX_IMAGES_PER_TURN = 6` per turn (extra silently dropped), `EXPLAIN_MAX_IMAGES_TOTAL_BYTES = 32 MB` post-encode across the request (413). Each is run through `llm_client.prepare_image_from_data_url(du, LLM_IMAGE_MAX_DIM)`. Images on a non-vision endpoint return 400 `"The selected LLM endpoint can't see images..."`. Undecodable image returns 400.
- 400 if the question has neither a QUE image nor QUE Markdown.

Response is `text/event-stream` with headers `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Connection: keep-alive`. First bytes are a `: stream-start` comment, then:

```text
{type:'preamble'}
{type:'delta', content?, reasoning?}      (zero or more)
{type:'done', reply, reply_html, model, endpoint, has_solution}
   | {type:'error', message}
```

`reply` is `normalize_inline_math(text)`; `reply_html` is `md_render.render_text(reply)` (bleach-sanitised; KaTeX is client-side). If the model returns no content but did return reasoning, the reasoning is used as the reply. Empty reply emits an `error` event mentioning `finish_reason`.

## Business rules / invariants

### Filter evaluation order (`_build_filtered_query`)

1. `qids` (if non-empty) — exact `Question.qid IN (...)` intersected with accessible subjects; **nulls every other filter variable** so the later blocks are no-ops.
2. else `ids` — same, keyed on `Question.id`.
3. else `qid_search` — strict or loose LIKE pattern.
4. then subject, source, years, section, topics, subtopics, chapters, subchapters, levels, q_type.

`qids` wins over `ids` wins over `qid_search`. When both `qids` and `ids` are set (DB-Health banner plus Show Selected Only), the anomaly list wins.

### Topic / subtopic AND vs OR

- **AND with 2+ IDs**: one `.filter()` per ID, each `major == id OR minor.any(id)`. A question has only one major topic, so AND is meaningful only if minors count; the `is_crosstopic` flag is **not consulted** in this branch.
- **OR (or AND with a single ID)**: `is_crosstopic` truthy → `major IN ids OR minor.any(IN ids)`; falsy → `major IN ids` only.
- Identical logic for subtopics with `major_subtopic_id` / `Question.subtopics` and `is_crosssubtopic`.

### "Include tagged in minor" is implied in AND mode (verified in `templates/dashboard.html`)

`updateCrosstopicImpliedState()` / `updateCrosssubtopicImpliedState()` run on topic/subtopic checkbox change, mode radio change, restore-from-storage and reset:

- When `mode === 'AND'` and **>= 2** topics (subtopics) are checked, the `#crosstopic` (`#crosssubtopic`) checkbox is **force-checked and disabled**, and the `(implied by AND)` note `#crosstopicImplied` is shown. Before disabling, the user's own value is stashed in `cb.dataset.userValue` (`'1'`/`'0'`).
- When the condition stops holding, the checkbox is re-enabled and restored from `dataset.userValue`.
- **Persistence stores intent, not the forced value**: `saveStateToStorage()` writes `is_crosstopic` as `dataset.userValue === '1'` when the box is disabled, else `cb.checked`, into `localStorage['oqb_filterSettings']`. `restoreFilterSettings()` sets both `checked` and `dataset.userValue` from the stored value, then re-runs the implied-state functions.
- Because a disabled checkbox is not submitted by the browser, the backend never sees `is_crosstopic` in AND mode; that is fine because the AND branch ignores it anyway.
- Exception to intent-persistence: `getCurrentFilterValues()` (used for the "filter modified" indicator and for **saving a Saved Search Profile** via `saveFilterProfile()`) reads raw `cb.checked`, so a profile saved while the box is implied stores `is_crosstopic: true`. Loading that profile in a non-implied state therefore shows the box ticked.
- `resetFilters` clears `checked`, `disabled`, `dataset.userValue='0'` and hides the note.
- `resetFilters` leaves `#subjectSelect` alone. `DEFAULT_SUBJECT` (`MATC`) is the first-visit fallback when `oqb_filterSettings` is missing, not the reset target. After the form is cleared, `saveStateToStorage()` persists the subject that stayed selected (a mid-reset save inside `updateQidSearchHint()` is overwritten). Topics, years and chapters are reloaded for that subject.

### Multi-select filter semantics & Easy / Advanced mode

- **0 checked = `Any` (unfiltered)**: every multi-select dropdown (Years, Section, Topics, Subtopics, Chapters, Subchapters) and the **Level** toggle-pill bar default to 0 checked (`Any`, button inactive), which sends no SQL filter and includes untagged (`NULL`) and hidden items. Ticking 1+ items activates `.filter-btn-active` and labels the button distinctly (`All listed`, `All tagged` when an untagged option exists and is left unchecked, short item names, or `{n} <noun>`). When `?with_meta=1` reports `has_untagged: true`, a separated `(No year)` / `(No section)` / `(Untagged)` checkbox appears at the bottom of the dropdown; numeric ID filters strip `'null'` before calling `/api/subtopics` / `/api/subchapters` or counting topics for the ≥ 2 AND-mode implication.
- **Easy vs Advanced mode** (`OQB.uiMode()`, default `'easy'`, toggled from the navbar): Easy mode puts Question Type right below Source Type and hides `.oqb-advanced-only` controls (Topic/Subtopic `OR/AND`, show-hidden switches, Include tagged in minor, Chapters/Subchapters, Level, QID Strict toggle, Sort By Reorder blocks, Set Operations button, and advanced View tag toggles). Hidden active filters stay active and are surfaced by `#hiddenAdvancedFiltersNotice` above Search with one-click **Show** (switches to Advanced) and **Clear** (`clearHiddenAdvancedFilters()`).

### Sorting and pagination are in Python

`query.all()` then `apply_multi_sort(all_questions, sort_config, group_order=sort_group_order)` then `hierarchy.paginate_by_root(sorted, page, per_page)`. This is intentional: multi-field sort with null handling, manual block order, and hierarchy-aware `qid`/`qno` keys (`hierarchy.sort_key` / `qno_sort_key` so `Q3ci` / `Q23-24` order correctly) cannot be expressed as a simple `ORDER BY`. Do not move sorting into SQLAlchemy without reproducing all of that. Sort fields come from `SORT_FIELDS` in `app/utils.py`: `qid`, `qno`, `year`, `level`, `topic`, `subtopic`, `source`, `section`, `q_type`, `correct_percentage`, `marks` (the item's own marks), `total_marks` (whole-question total via `hierarchy.question_marks`; every part of a question sorts by the same total), `chapter`, `subchapter`, `created_time`. `qno` (integer start of the paper token) is a sort criterion only, never a filter or grouping field. `topic` / `subtopic` / `chapter` / `subchapter` sort by the **saved admin order**, not the name: `utils.topic_order_key` etc. return `(sort_order, id)` (a subtopic / subchapter is prefixed with its parent's tuple), `None` when untagged (last ascending). `enumerate_sort_groups` uses the same keys (`GROUP_ORDER_KEYS`) for the default block order.

Unless `qids` or `ids` override, `_build_filtered_query` keeps leaves only (`hierarchy.leaf_clause()`: not a stem id and not a shared block, so a block with no parts yet is never listed as a question). Subtopic counts use the same clause.

**Pagination counts whole questions.** `paginate_by_root` buckets the sorted rows by `root(q).id` (first-seen order). A lettered-part tree (Q5 / Q5a) is **one** question; a range stem (Q16-17: shared MC data, independent paper numbers) is **one question per matched leaf**; a standalone is one. Buckets pack into pages by that weight without splitting a root — a range that does not fit the remaining budget starts the next page (an overweight bucket still gets a page of its own). Topic sorts that would interleave `Q5a` / `Q9` / `Q5b` snap the parts together at the first sibling. `total_parts` (non-stem rows) is passed alongside; the partial prints `N questions · M parts` and `Select All (N questions, M parts)` only when they differ. A filter that matches only some parts of a lettered question still counts it once and shows only the matched parts — unmatched siblings are **not** fetched (tags live on leaves; `hierarchy_mode=whole` at generate time covers that). `enumerate_sort_groups` (Reorder blocks) still counts rows. Range headers show `N questions share this data` instead of `N parts`.

After pagination, `group_for_dashboard` wraps consecutive leaves that share a root under a stem header (collapsible); `filter_questions` then expands each group into `rows`, inserting intermediate stems (`Q1c`) once before their first sub-part so nested shared intros are visible and selectable. A **shared block** (`Q7~c`, [ADR-015](../decisions/ADR-015-shared-blocks.md)) is emitted the same way, as a substem row labelled "Shared · before (c)" (with a block end: "Shared · before (b), (b) only" / "…, up to (d)", from `block_display_label`) with "Printed between parts · used by the N parts below it"; its checkbox selects those parts. Parts after a block's end are ordinary children of the root again and render without the block. Depth ignores blocks: (c) and (d) under `Q7~c` get depth 1 like (a), and the block row itself sits at the depth of its level. Lettered part rows show `(a)`; range-stem leaves have no `part` and `part_row` omits the letter (never `(None)`). Standalone roots stay ungrouped. Select All uses `#allQuestionIds` (leaves, plus a range preamble with no child questions left, which is otherwise a stem row nobody could select; its header checkbox's `leaf_ids` is its own id). A stem header / substem checkbox is an aggregate over `data-leaf-ids` (selects or clears all those leaves; shows indeterminate when only some are selected) — the stem id itself is never stored, so Select All, the counter, Set Ops and Generate all see one consistent leaf-only set. `resolve_render_plan` re-adds the stem background at render time. Topic filters match tagged **leaves**; the stem is only a header.

### Question sheets (card layout)

A split question should read like the printed original while every part keeps its own checkbox, actions and tags. So every question, split or not, is one **sheet**:

| Piece | Markup | Holds |
|---|---|---|
| Head bar | `.qsheet-head` | Checkbox (leaf, or the stem's aggregate `stem-checkbox`), chevron (groups), QID, `N parts` / `N questions share this data` badge, source line, whole-question actions with text labels (`.qact-label`, hidden below 576px). Both standalone cards (at the left of `action_buttons`) and split groups (between **Enlarge whole question** `data-zoom-scope="sheet"` and `Whole`) show a small **Open the source PDF** icon link (`bi-file-earmark-pdf`) when a gathered DSE PDF exists. |
| Row | `.qsheet-row` = CSS grid `.qsheet-paper` \| `.qsheet-rail` | Paper: that row's QUE crop(s) plus a corner **Enlarge** button (`.qsheet-zoom`, in the paper's right gutter). A part with no QUE of its own is `.qsheet-paper--empty` and the muted note “No question image for this part.” — not the yellow “No preview available” alert, and not a repeat of the stem crop. An intermediate stem with no QUE keeps “No shared text…”. Rail: part rows get checkbox + label `(a)` + icon-only actions, then tags (incl. an `Nm` marks badge when `marks` is set) and notes. A stem header shows `N marks` (the derived whole-question total, card key `whole_marks`). A standalone sheet's rail has tags and notes only, because its actions are in the head. |
| Standalone | `leaf_card` → `.question-card.qsheet` | Head + one row. |
| Split | `.hierarchy-group.qsheet` | `.stem-header-card` (head + `.qsheet-stem-row` with the shared background, and the WHOLE images hidden until Whole is on) then `.hierarchy-children`: `substem_row` / `part_row`, each a `.question-card.qsheet-row`. A faint dashed line marks each cut. |

Layout rules:

- **Columns line up across the list.** Every row uses `minmax(0, var(--qs-paper-max)) minmax(var(--qs-rail-min), 1fr)` (52rem paper, at least 13rem rail, set on `#questionList`). Below 768px a row stacks into a single column: standalone cards keep the rail (tags/notes) under their crop (since their header bar is already above), while split-question parts/substems inside `.hierarchy-children` place `.qsheet-rail` (`order: -1`) **above** `.qsheet-paper` so each part's checkbox/label/tags bar clearly introduces its own image.
- **Clean reading view (`#questionList.clean-reading-view`, all screen widths).** `#cleanReadingViewBtn` (toolbar button beside View) and `#cleanReadingViewSwitch` (inside the View dropdown) toggle `.clean-reading-view` on `#questionList` (persisted in `localStorage['oqb_cleanReadingView']`, falling back to legacy `oqb_mobileCleanView`). When active, `.qsheet-row` collapses to a single column, `.qsheet-rail` and empty placeholder rows (`.qsheet-paper--empty` and `.hierarchy-children > .qsheet-row:has(> .qsheet-paper--empty)`) are hidden, and per-part borders/zoom buttons collapse so question crops flow continuously like a printed page. Toggling anchors the currently visible `.qsheet-head` or non-empty `.qsheet-paper` (`captureReadingAnchor` + `pinAnchorElement`) so the page does not jump when rails hide or re-appear.
- **Scroll position restore across refreshes (`sessionStorage['oqb_readingAnchor']`).** Because `#questionList` loads asynchronously via HTMX (or `triggerSearchWithPage`) with `loading="lazy"` images, native browser scroll restoration is disabled (`history.scrollRestoration = 'manual'`). Scrolling records the visible question's `{rowId, sheetId, part, offset, page, subject}` in `sessionStorage`; on reload, `onQuestionListRendered` calls `maybeRestoreReadingAnchor`, promotes nearby images to `loading="eager"`, jumps to the saved element, and pins it with a `ResizeObserver` + image `load` capture listener until layout settles (cancelling immediately on any user wheel/touch/pointer/key scroll). Pagination and new user searches clear the saved anchor. After a `.pagination-link` swap, `scrollQuestionListToTop` scrolls up to the Questions card top (under the navbar, not the page top, which on phones is the filter sidebar); it only ever scrolls up. The trigger is `event.detail.requestConfig.elt` — in htmx 1.9 `afterSwap`'s `detail.elt` is the swapped `#questionList`, not the clicked link.
- **Page changes show a wait on the pager.** A `.pagination-link` click calls `beginQuestionListPageLoad` immediately: `#questionList` gets `.is-page-loading` (questions fade, clicks ignored) and `.sticky-pagination` gets `.is-loading`, which reveals `.pagination-status` (“Loading page…”, one spinner). The clicked link is highlighted (`.is-pending`) and gets no second spinner. The bar is sticky, so the message stays in view while the list is tall. `endQuestionListPageLoad` runs on `htmx:afterSwap` and again on `htmx:afterRequest` (a failed request must not leave the list faded). The filter form still uses `#loading`; it does not use this state.
- **One image scale per sheet.** PDF-import crops of one question share a frame width (ICT crops are all 1989px), so each crop gets plain CSS 2.1 `width: pct%; max-width: wpx; height: auto;` (widest = `width: 100%; max-width: wpx`, narrower crops scaled by `w / widest`, with no HTML `width`/`height` attributes and no CSS `min()`/`calc()` math functions on `<img>`). `app/image_meta.py` reads `w` / `h` from the file header and `apply_sheet_widths` computes `width_css` server-side per sheet, emitting `data-natural-width` and an initial `aspect-ratio: w/h` so the HTML arrives already scaled on first parse and `loading="lazy"` only fetches the first screen. `_qsheetIntrinsicWidth` **must prefer `data-natural-width` over `img.naturalWidth`** (falling back to `naturalWidth` only when the server did not emit a width, e.g. DOC thumbnails): on iOS Safari / WebKit, images decoded after layout width is known can be subsampled to the rendered physical-pixel width (e.g. `319px × 3 DPR = 955px`) and report that subsampled size as `img.naturalWidth`, which would falsely shrink those crops to ~45–50% against full-resolution (`~2000px`) siblings in the same sheet. Once an image decodes, `oqbFitSheetImages` clears `style.aspectRatio` and re-applies `width` / `maxWidth`; it also runs on `DOMContentLoaded`, `#questionList` swaps (including `refreshCurrentPage` after edits), and polled DOC thumbnails (`oqbPollDocThumbnails`). `.qsheet-paper .question-image` resets `object-fit: fill` over `base.html`'s `object-fit: contain`. The WHOLE archive is scaled separately. The `onerror` placeholder (`data:` URL) clears `data-natural-width`, `width`, `maxWidth`, and `aspectRatio` and is left out of the scale. `/dashboard/` and `/dashboard/filter` send `Cache-Control: private, no-cache` so mobile Safari tabs do not pair a stale dashboard shell with fresh partials; preview URLs include `?v=` (mtime + size) for immutable caching.
- **Depth indents the rail, never the paper** (`--depth` on rows → rail `padding-left`). The crops already carry the printed indentation.
- **Row height = max(crop, rail).** A one-line part with two long topic badges leaves white space under its crop at mid widths. That is the price of keeping the tags exactly beside their part; it mostly disappears on wide screens, and Enlarge shows the gap-free original.
- **Card chrome.** Rows inside a group drop the `base.html` `.question-card` border, shadow and margin. Hover and selection tint the head, the rail and the crop (`.qsheet-paper::after`). The `::before` accent bar marks the selected row. The group border turns blue when the stem is `.selected` and light blue when `.partially-selected` (`:has()`).
- **Collapse / Whole are state classes** on `.hierarchy-group`: `.is-collapsed` hides `.hierarchy-children`; `.is-whole` hides the background and parts and shows `.stem-whole-preview` plus its rail note. A root with WHOLE but no QUE has a `.qsheet-row--whole-only` stem row that shows only in Whole mode.

**Enlarge overlay** (`oqbZoomQuestion`). The corner button enlarges that row's crop. The head button enlarges the whole question (all visible papers in the sheet, or only the WHOLE archive while Whole is on). It **clones what is on the page** (no request): buttons and hidden previews are removed, `id` / `data-*` / `on*` attributes are stripped, and `.md-preview-card` is renamed to `.md-preview` so the list loaders and Whole CSS ignore the clone. The clone keeps the sheet's relative crop widths. 100% means the widest crop at natural size, at least 960px and at most the screen width. Steps are 50–300% (`QZOOM_STEPS`). Keys: `+` / `-` / `0` (fit) / `Esc`. A backdrop click closes it, body scroll is locked while open, and focus returns to the button.

**Gathered source PDF button** (`app/source_pdf.py`). Shown once per whole question in the card header (between Enlarge and Whole on split groups; at the left of the action buttons on standalone cards) only when a matching DSE paper exists under `Shared/<SUBJECT>/DSE <SUBJECT> EN|CH/<year|SP|PP>/` or ICT's `Shared/ICT/HKDSE from TIC/<year> DSE/` fallback. Card rendering checks file existence only (request-cached on `g._source_pdf_cache`, zero extra DB queries). Clicking opens `/dashboard/source-pdf/<id>?version=EN|CH`, which matches the question's official scan (`ENO` for EN, `CHO` for CH; root `QUE`, root `WHOLE`, then children in reading order) against the PDF pages at 48 dpi using blurred Canny edges (`cv2.matchTemplate`, trying the standard 0.78 text-block width first and keeping a small in-memory LRU of rendered page edge maps), caches the 1-based start page under `System/source_pdf_pages/` keyed by PDF size, mtime, and image signatures, and redirects to `/file#page=N` (or page 1 if no page wins clearly). Marking schemes (`*_MS.pdf`, `*Marking*`), examiner reports (`*_PER.pdf`), and non-DSE items are never matched.

### Manual block reordering

When `sort_config` contains a grouping field (`topic`/`subtopic`/`chapter`/`subchapter`) the Sort By panel shows **Reorder blocks**. The modal POSTs the current filter form + `group_fields` to `/dashboard/api/sort-groups`, renders the blocks with SortableJS, stores the order in hidden `#sortGroupOrderInput` and `localStorage['oqb_sortGroupOrder']`, includes it in `getCurrentFilterValues()` as `sort_group_order`, and resubmits. Stale orders are cleared client-side when the grouping fields change. The dashboard forwards `sort_group_order` to the Generate page via `submitQuestionIds()`.

### Card preview asset selection (`filter_questions`)

QUE assets are ordered by a SQL `CASE` on `version_priority` then `part_number`; the first row's version wins; within that version the best format wins by the card subject's **preview format order**; all parts of that `(version, format)` group are returned. **Version outranks format here** (an EN-DOC beats a CH-IMG when EN is first). `_resolve_preview_assets()` used by `/preview/<type>` and Explain sorts `(version_rank, format_rank, part_number)` — the same rule. The viewer and generator sort format first; see [generator.md](generator.md).

**Preview format order.** One order of IMG / MD / DOC per card, resolved per subject by `_format_ranks` (one `subjects` query per page): the teacher's own order when the request's `format_priority` is for that subject, else `Subject.preview_format_priority` (set by subject admins on the Topics page, [admin-panel.md](admin-panel.md)), else the built-in IMG, MD, DOC. Parsing is `utils.parse_format_priority` (every format once, unknown tokens dropped). The teacher's order lives only in the browser: View menu → **Preview format**, a drag list like Version Priority (`#formatPriorityWidget`, `oqbInitFormatPriorityWidget`) showing the effective order, with `#formatPriorityState` reading "Subject default" or "Your order · Use subject default". Saved per subject in `localStorage['oqb_formatPriority']` (`saveFormatPriorityOverride`; dragging back to the subject's order deletes the entry so later subject changes reach this browser) and re-rendered on subject change and when the View menu opens. The dialog (`previewAsset`) sends it with `format_subject`; Present reads the same key. Explain keeps the built-in order (it calls `_resolve_preview_assets` without one). A DOC preview is the thumbnail (every page stacked, up to 10; see [doc-format.md](doc-format.md)), rendered on demand even when the slot also has an IMG, and `download` until Word has rendered it. An MD card loads its HTML with `data-preview-format="MD"`, so the second request cannot pick a different format than the card did.

### Selection vs filter independence

The page keeps two independent pieces of state that must never be coupled as a hidden side-effect ([ADR-008](../decisions/ADR-008-selection-independent-of-filter.md)):

- **Selection** `selectedQuestions: Set<string>` (stringified DB IDs), persisted in `localStorage['oqb_selectedQuestions']`. Survives filter changes, reloads and HTMX swaps. There is **no auto-prune** of selection on filter change.
- **Filter** = `#filterForm` + hidden `#qidsInput` / `#idsInput`, persisted in `localStorage['oqb_filterSettings']`.

| Trigger | Filter | Selection | Banner |
|---|---|---|---|
| Sidebar submit / Reset | yes | no | no |
| Sidebar subject change | yes | **cleared** (the one exception) | no |
| Card / checkbox toggle, Select Page / All, Deselect All, the × on the header selection count | no | yes | no |
| Show Selected Only toggle | overridden via `ids` | no | `showSelectedOnlyNotice` |
| Set Ops Replace / Append / Save | no | yes | no |
| `?profile_id=` | yes | no | no |
| `?filter_data_id=` (My Files Re-filter) | yes | yes | no |
| `?question_set_id=` same subject | no | replaced | Show Selected Only auto-on |
| `?question_set_id=` different subject | reset to subject-only | replaced | Show Selected Only auto-on |
| `?qids=` / `?qids_token=` | one-shot `qids` override | no | dismissible |
| Initial localStorage restore | yes | yes | no |
| HTMX swap of `#questionList` | n/a | reorder only, never delete | no |

Category names used in commit messages: **(1) Selection-only**, **(2) Both**, **(3) Both + banner + special-purpose filter**, **Filter-only**.

Selections are subject-tied (Generate cannot mix subjects), so changing `#subjectSelect` clears the selection. `let suppressSelectionClearOnSubjectChange = false;` is set briefly during a different-subject `?question_set_id=` apply so the seeded selection survives the implied subject switch.

### Show Selected Only is server-side

`#showSelectedOnly` (View menu) is not a client-side hide. `syncShowSelectedOnlyToServer()` is the single entry point:

```text
toggle ON  → #idsInput.value = Array.from(selectedQuestions).join(',') → submit form
toggle OFF → #idsInput.value = ''                                       → submit form
```

It is also called whenever the selection changes while the toggle is on (Clear, Set Ops Apply, Select All). The same toggle is also reachable from the compact funnel button (`#selectionChipFilterBtn`) inside `#mainSelectionCounter` (shown whenever at least one question is selected or the toggle is on; stays synced with `#showSelectedOnly` via `syncShowSelectedChipUI()`). `applyShowSelectedOnly()` is cosmetic only (banner + Select-All controls). Edge case: unticking a card while the toggle is on hides that card locally in `updateSelection()` for instant feedback; the next fetch already excludes it. While the toggle is on, `#allQuestionIds` equals the selection.

### URL handlers (`DOMContentLoaded` in `dashboard.html`)

- `?profile_id=` → `GET /user/profiles/<id>/data` → `convertProfileToSettings()` → `restoreFilterSettings()` → submit.
- `?filter_data_id=` → `GET /user/files/<id>/filter` → restores filter AND selection from the generated file.
- `?question_set_id=` → `GET /user/sets/<id>/data`; same-subject = selection-only + Show Selected Only on, no auto-submit; different subject = switch subject with the suppress flag, reset filter to subject-only defaults, seed selection, auto-submit, Show Selected Only on. See [question-sets.md](question-sets.md).
- `?qids=` or `?qids_token=<key>` (the token names a `localStorage` entry holding the csv, removed after read) → hidden `#qidsInput` + banner.
- After handling, these params are stripped from the URL (`cleanUrl`).

### Set Operations modal (`#setOpsModal`)

Opened by the **Set** button in the list header (between Manage and Generate, gated on `current_user.can_generate()`). Sources panel chip kinds, resolved by `resolveSetChip(chip)` on `chip.src`:

| Chip | `chip.src` | Resolves to |
|---|---|---|
| Selection | `'selection'` | `new Set(selectedQuestions)` |
| Filter Result | `'filter'` | `getCurrentFilterResultIds()` reading `#allQuestionIds.dataset.ids` (all pages of the current filter) |
| Result | `'result'` | `setOpsLastResult` (previous Evaluate); shown after first Evaluate |
| Scratch | `'scratch'` (+`id`, `name`) | `getScratchById(id).ids` from `setOpsScratchCache` |
| Saved set | `'saved'` (+`id`, `name`, cached `ids`) | payload from `GET /user/sets/<id>/data` |

Operators `union`, `intersect`, `diff` (left minus right, binary); single precedence, left-associative, parentheses for grouping; recursive-descent parse over the chip array evaluated client-side on `Set<string>`. No complement. Empty expression = empty result. Apply actions: Replace Selection (order-preserving), Append to Selection, Save Result as set, plus "Save current Selection as set" bypassing the expression. Apply actions are category (1) and re-sync Show Selected Only if it is on. `Selection ∩ Filter Result → Replace` is the "trim selection to current filter" idiom.

**Scratch sets** are browser-only frozen snapshots in `localStorage['oqb_scratchSets']`, flat array `[{id:'scr_<base36>_<rand>', subject, name, ids:[string], createdAt}]`, subject-scoped (modal lists only `setOpsCurrentSubject`). Helpers: `loadScratchSets`/`saveScratchSets`, `refreshScratchCacheForCurrentSubject`, `getScratchById`, `duplicateAsScratch(src)` (default name `"<Source> snapshot"`), `renameScratch`, `deleteScratch`, `clearAllScratches` (current subject only), `addScratchChip`, `renderScratchSets`. Deleting a scratch also removes matching chips from the expression. Not synced or shareable; promote via "Save Result as set".

All chip IDs are **strings** (checkbox `value`); saved sets are int on the server and coerced back to string on load.

### Bulk Edit modal (`#batchEditModal`)

Admin-only (same gate as the card Edit button). **Preview changes** POSTs `/admin/questions/batch-update/preview` and lists each selected question whose ticked fields would change: current value struck out, new value after the arrow, and for minor topics / M2M subtopics a `+` / `-` of the names. The list is paged **10 at a time** in the browser (both pagers); **Apply changes** still writes every changed question, not only the visible page. Each row's eye button calls `previewAsset(id, 'QUE')`, the shared preview modal stacked above Bulk Edit. Questions that already match are counted, with their QIDs under a collapsed "already have these values" line. **Apply changes** is enabled only when at least one question would change; it POSTs `/admin/questions/batch-update` with the same form (`buildBatchEditFormData`). Preview does not write and does not take a restore point. Ticking **Topics & subtopics** or **Chapter & subchapter** overwrites that whole bundle (an empty minor-topic list clears them). A major subtopic that does not belong to the chosen major topic, and a subchapter that does not belong to the chosen chapter, are cleared — the preview says so before apply. **Marks** (`update_marks` + `marks`, blank clears) is written to parts and unsplit questions only; stems in the selection are skipped ([marks.md](marks.md)). Spec of the form and the JSON: [admin-questions.md](admin-questions.md).

### Explain modal (`#explainModal`)

- `openExplainModal(questionId, qid, {QUE, ANS, SOL})` is called from the card with initial availability flags and fetches `/explain/endpoints?version_priority=...` to populate the picker AND sync `slots` (`_explainApplyEndpoints`) from the full resolved Explain context (so stems gain a SOL button when parts carry SOL, and parts/substems without own QUE still show QUE when ancestors or descendants supply it). Clicking `QUE` or `SOL` fetches `/explain/preview/<type>` and renders every section sent to the LLM in order (shared background, earlier sibling parts, parts, solutions) inside `#previewModal`; `ANS` reuses `previewAsset()`.
- First Send may be blank (means "full explanation") only before the chat starts. `sendExplainMessage()` → `_explainStreamRequest(url, body, bubble, callbacks)` reads `response.body.getReader()`, parses SSE blocks, renders reasoning in a `<details>` disclosure and content via `window.oqbRenderMarkdownLiveSplit` (throttled ~10 fps, stable prefix frozen), then on `done` swaps in the server `reply_html` and runs `oqbTypesetMath`. Raw `reply` and any user `images` stay in `explainState.turns` and are re-sent every turn.
- Attach/paste/drop staging: `_explainStageFiles`, `_explainRenderStaged`; caps `EXPLAIN_MAX_IMAGES_PER_TURN = 6`, `EXPLAIN_MAX_IMAGE_BYTES = 8 MB`, `EXPLAIN_MAX_TOTAL_IMAGE_BYTES = 32 MB`. `_explainSyncVisionFromPicker` greys out Attach when the picked endpoint lacks `supports_vision`.
- Picker change after the chat started triggers `_explainRegenerate()`: aborts the in-flight stream via `explainState.aborter` (AbortController), drops the last assistant turn and trailing assistant bubbles, re-fires `_explainSend(null, null)`. Every stream's `onDone`/`.finally` is guarded by an aborter-equality check so a stale stream cannot clobber the new one.

### localStorage keys (`STORAGE_KEYS` in `dashboard.html`)

`oqb_selectedQuestions`, `oqb_filterSettings`, `oqb_sortConfig`, `oqb_sortGroupOrder`, `oqb_viewSettings`, `oqb_previewLanguage` (legacy fallback), `oqb_versionPriority` (absent → the widget starts from `OQB_DEFAULT_VERSION_PRIORITY`, i.e. the device's paper language; the navbar **Paper language** menu removes both version keys, see [i18n.md](i18n.md)), `oqb_formatPriority` (`{subject_id: "MD,IMG,DOC"}`; a missing subject follows the subject default; also read by `viewer.html`), `oqb_pageSize`, `oqb_showSelectedOnly`, `oqb_cleanReadingView`, `oqb_showHiddenSubtopics`, `oqb_showHiddenSubchapters`, `oqb_currentPage`, `oqb_scratchSets`. Plus ad-hoc `qids_token` keys written by DB Health.

`oqb_viewSettings` holds the View settings → Show Tags toggles (`level`, `qtype`, `marks`, `major-topic`, `major-subtopic`, `minor-topics`, `subtopics`, `chapter`, `subchapter`), each hiding the matching `.tag-<key>` span from `tag_badges` in `question_list.html`. Defaults in `DEFAULT_VIEW_SETTINGS`: Level, Subtopics (M2M) and Subchapter off, the rest on. A saved key wins over the default; a key missing from saved settings (added later) falls back to the default.

The four show-hidden eye switches (Topics, Subtopics, Chapters, Subchapters) travel inside `oqb_filterSettings` / filter profiles as `show_hidden_topics`, `show_hidden_subtopics`, `show_hidden_chapters`, `show_hidden_subchapters`. The topic / chapter switches are restored **before** `loadSubjectData` / `loadChaptersAsync` fetch the lists (`includeHiddenParam(switchId)`); toggling one re-fetches the list keeping current ticks, so a tick on a now-hidden topic or chapter drops out.

## Settings & config keys

| Key | Read in | Purpose |
|---|---|---|
| `SOURCE_PATH` | `serve_file`, `get_asset`, `get_asset_preview`, `get_question_preview`, `explain_question` | Asset root. |
| `QUESTIONS_PER_PAGE` (default 20) | `filter_questions` | Page size when the client sends none. |
| `AI_TOOLS_ENABLED` (default True) | `explain_endpoints`, `explain_question` | Gates Explain. |
| `LLM_IMAGE_MAX_DIM` (default 1600) | `explain_question` | Long-edge downscale for QUE/SOL and user images. |
| `LLM_CHAT_TIMEOUT_SECONDS` | `explain_question` | Passed as `timeout` to `chat_messages_stream`; 0/blank = library default. |
| `EXPLAIN_DEFAULT_LLM` | `_default_explain_endpoint` via `llm_client.resolve_default_endpoint(..., vision_only=True, named_vision_only=False)` | Named endpoint (may be text-only) else first enabled vision endpoint by `sort_order, name`. |

Runtime-tunable keys hot-reload from System Settings: [../core/06-system-settings.md](../core/06-system-settings.md).

## Permissions

- Everything requires login. Subject access is checked per request (`has_subject_access`); taxonomy lookups return `[]` rather than 403 for inaccessible subjects, while `/filter`, `/api/sort-groups`, asset reads (`/files`, `/api/asset`, `/api/asset_preview`, `/api/question/.../assets`, `/preview`, `/api/doc_thumbnail`), and Explain return 403.
- `qids` / `ids` overrides are always intersected with `get_user_accessible_subjects()`.
- The **Set** button and Generate/Viewer submission are gated on `current_user.can_generate()` (viewers cannot).
- Edit buttons on cards render only for subjects in `current_user.get_admin_subjects()`.
- Explain is available to any user with subject access; only super admins and subject admins of that subject may pick a non-default endpoint (`_can_pick_explain_endpoint`).
- Details: [../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md).

## Background work / SSE / threads

- `POST .../explain` streams SSE from a generator that pushes `app.app_context()` (request context is gone by then). Requires a threaded server; nginx needs `proxy_buffering off` (the route also sets `X-Accel-Buffering: no`).
- The card resolver and `/preview/<type>` call `doc_thumbnails.ensure_thumbnail()`, which may schedule a background Word COM render (deduped per process). See `doc-format.md`.
- No other threads. Sorting all matching rows in Python on every request is the main per-request cost.

## Gotchas

0. **No per-card queries.** `filter_questions` collects every card id on the page (page items + their ancestors), then `_prefetch_card_assets` (one `question_assets` query for QUE / ANS / SOL / WHOLE) and `_prefetch_card_tags` (selectinload of tags + two levels of children for stem marks). `_dashboard_card` only reads that data; ordering mirrors the old SQL (version rank, then `part_number`, NULL first). A new card field that needs the DB goes into a prefetch, not into the card. `apply_multi_sort` caches one key per row. ICT CQ (20 questions, 231 rows, ~3k-row result) went from 3.4 s / 1,415 statements to ~0.85 s / 39. QUE crops use `loading="lazy"`; the whole-sheet Enlarge loads unloaded crops itself and rescales on load.
1. **`qids` > `ids` > `qid_search`**, and the first two null every other filter variable. Do not add a filter block before this cascade.
2. **Never prune `selectedQuestions` on an HTMX swap.** The `htmx:afterSwap` handler on `#questionList` may only run `applyViewSettings`, `initializeSelectionState`, `applyShowSelectedOnly` and the layout-only `oqbFitSheetImages`. `initializeSelectionState()` must set `cb.checked = isSelected` in both branches.
3. **Subject change is the only flow allowed to clear selection implicitly**; use `suppressSelectionClearOnSubjectChange` when you need to switch subject and keep a seeded selection.
4. **Show Selected Only lives in `#idsInput`, not in CSS.** Any code that mutates the selection while the toggle is on must call `syncShowSelectedOnlyToServer()`.
5. **AND mode ignores `is_crosstopic`.** The UI mirrors this by force-checking and disabling the box; persist `dataset.userValue`, not the forced state. `getCurrentFilterValues()` deliberately reads the forced value (profiles saved in that state carry `true`).
6. **Version beats format in the dashboard resolver** (`_resolve_preview_assets` and the card loop) but format beats version in the viewer/generator. Do not "fix" one to match the other without checking both call sites. The preview format order only changes the format ranks; it does not change which of the two wins.
7. **Sorting/pagination is Python-side by design** (natural sort, null handling, manual block order). Avoid `ORDER BY`/`LIMIT` shortcuts. Taxonomy fields sort by `sort_order` (then `id`), never alphabetically — do not reintroduce name keys.
8. **`sort_group_order` is ignored unless its `fields` equal the grouping fields in `sort_config`**; the client clears it when grouping changes.
9. **Explain is stateless server-side**: turn 1 is rebuilt each call; the client must re-send `turns` including any user `images` every time. Stale-stream races are prevented by the `aborter` identity check; keep it when touching `_explainStreamRequest`.
10. **`chat_messages_stream` sets `resp.encoding='utf-8'`** because some local LLM servers omit charset and `requests` would otherwise decode ISO-8859-1 (mojibake in CJK/curly quotes).
11. **DOC thumbnail endpoint must stay `no-cache, must-revalidate`**; the rerender button relies on it.
12. **Jinja prints `None` as the text `None`.** A missing `part` on a range-stem leaf must be gated (`{% if part_letter %}`) — `({{ question.part }})` becomes `(None)`.
12. **`/api/subtopics` counts are OR-style** (major or M2M) regardless of the sidebar's mode, and are recomputed when `q_type` changes.
13. **Explain JSON error responses** (400/403/413) happen before the stream starts; once streaming, errors arrive as `{type:'error'}` events. The frontend handles both.
14. **`#allQuestionIds` must stay leaves-only.** Adding stem ids there would make Select All double-count (stem + parts). Stem header **and substem-row** checkboxes are a separate `name="stem_checkbox"` and are **aggregates, not selection members**: `selectedQuestions` holds leaf ids only. Each stem card carries `data-leaf-ids` (every matched descendant leaf in the whole result set, all pages); ticking it calls `setLeafSelected` for each id, and `refreshStemCheckboxes()` (run from `updateSelectAllCheckbox`) re-derives checked / indeterminate / `.partially-selected` from the leaves. `initializeSelectionState` migrates a legacy stem id found in the stored selection into its leaf ids. `refreshStemCheckboxes` / `countLeafCardsOnPage` key off `.question-card[data-stem="1"]`, so the stem header and substem rows must keep `data-stem="1"`, and part rows must keep `.question-card` without it. `toggleStemGroup` / `toggleStemWhole` only toggle classes on `btn.closest('.hierarchy-group')`. They do not depend on sibling order.
15. **Explain on a stem sends the whole question.** `explain_question` detects `is_stem(question)` and appends every descendant's QUE (and SOL) labelled `PART (c)(i)` relative to the stem (`hierarchy.part_position_label`, which skips shared blocks), after the stem's own text; a shared block in the subtree is labelled "(shared text printed before (c))". A leaf flagged `needs_prev_parts` also gets its earlier siblings as "Earlier part (i)" context. Image count therefore scales with the part count.
16. **A page never splits a root.** `paginate_by_root` is the only slice; do not reintroduce `sorted_questions[start:end]`. `per_page` is a question-weight budget (lettered root = 1, range leaf = 1). A page of long ICT questions can be tall — that is the trade-off, surfaced by the `· M parts` suffix. `updateVisibleCountDisplay` counts `.question-card:not([data-stem])` so "page shows N" stays comparable with the leaf-only selection size.
17. **WHOLE on the group header is view-only.** Stem cards carry `has_whole` / `whole_asset_ids` (best version, IMG only); the header shows a `Whole` button (`toggleStemWhole`). It toggles `.is-whole`, which hides the shared background **and the parts** and shows `.stem-whole-preview` (images via `get_asset_preview`, `loading="lazy"`) plus a rail note. Enlarge then shows the archive. Nothing else on the dashboard reads WHOLE; the typed `/preview/<asset_type>` route still rejects it. Manage the archive in the Edit modal → Assets on the root.
18. **Asset paths in preview URLs are forward-slash.** `question_assets.file_path` is stored with `/`. `/dashboard/files/` and the preview resolver normalise `\` before lookup and before building the image URL, and the file route also matches a row still stored with backslashes. An exact-match lookup 404s the Answer / Solution dialog (the card still loads, because it uses `/api/asset_preview/<id>`). The boot patch rewrites legacy backslash rows; do not store new ones.
19. **Question sheets: do not reintroduce per-image size caps or paper indentation.** A `max-height` on a crop inside `.qsheet-paper` (or the old `que_preview(max_height)`) shrinks only the tall crops, so stem and parts stop lining up. Likewise indenting the paper by `--depth` shifts crops that already carry their printed indentation. Keep both in the rail. Every row must keep the same grid template, or rails stop lining up down the list. New card content goes in the head (whole-question actions) or the rail (per-row data), never inside the paper next to the crop. The Enlarge overlay clones the paper, so any new paper markup must survive having its `id` / `data-*` / `on*` attributes stripped.
20. **Taxonomy names on the dashboard are display text.** Card tags (`major_topic`, `subtopics`, …) and the API `name` follow the viewer's taxonomy cookie (English / 中文 / both), so two teachers see different strings for the same id. Filters, saved filters and selections carry ids only; never compare or post a displayed name (use `name_en` or the id). `numbered_name` / `OQB.taxLabel` do not prefix a number the displayed name already starts with, so a topic stored as `21 Astronomy` badges as `21 Astronomy`, not `21 21 Astronomy`. That is display only — do not rename the stored name to “fix” it. Spec: [i18n.md](i18n.md).
21. **The question-list header follows the column width.** `.qheader` is an inline-size container (not the sticky bar, so the dropdown is not clipped by containment on the sticky element). Title and soft selection pill stay left; `.qheader-actions` groups primary actions (Generate / Present / Batch Edit), a hairline divider, and neutral tools (Sets / Manage / Report / View) on the right. Below 54rem secondary tool buttons become icons while key actions keep their labels; below 46rem all buttons become icons on one line; below 30rem the actions take a full-width row of their own with View pushed right. Do not put the size container on `.sticky-question-header`.
22. **A part row with no QUE is not a broken preview.** Subjects that keep the question image on the stem (PHYS Paper 2 electives are the common case) leave the part without a QUE asset on purpose. `part_row` must not call `que_preview` then (its last branch is the yellow “No preview available” alert, which stays correct for a standalone card that has neither its own QUE nor a `stem_preview`) and must not copy the stem crop onto the part. The paper is `.qsheet-paper--empty` with “No question image for this part.” Empty substems already use “No shared text…”. `stem_preview` is rendered only by `leaf_card`, when a part is listed outside its group.

## Related

- [i18n.md](i18n.md) — UI language, taxonomy display cookie, `name_en` / `name_zh` in the APIs.

- [question-hierarchy.md](question-hierarchy.md) — tree model, `group_for_dashboard`, `#allQuestionIds` leaves-only.
- [generator.md](generator.md) — receives `question_ids`, `sort_config`, `sort_group_order`, `filter_data` from `submitQuestionIds()`; viewer asset resolver.
- [question-sets.md](question-sets.md) — saved sets used by the Set Ops modal and `?question_set_id=`.
- [my-files.md](my-files.md) — saved search profiles (`?profile_id=`), My Files Re-filter (`?filter_data_id=`).
- `doc-format.md` — DOC thumbnails consumed by the card resolver.
- [../decisions/ADR-001-server-rendered-htmx-no-spa.md](../decisions/ADR-001-server-rendered-htmx-no-spa.md)
- [../decisions/ADR-008-selection-independent-of-filter.md](../decisions/ADR-008-selection-independent-of-filter.md)
- [../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md), [../core/04-backend-conventions.md](../core/04-backend-conventions.md), [../core/06-system-settings.md](../core/06-system-settings.md)
