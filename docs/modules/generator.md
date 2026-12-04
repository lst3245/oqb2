# Generator

> Word document generation from a dashboard selection (python-docx + pandoc + Word COM), background threading, lazy on-demand PDF conversion, and the slide-style Viewer / Present mode.

## Files

| File | Role |
|---|---|
| `app/generator.py` | `generator_bp` (`/generate`). Options page, `create_document()` → background `_generate_in_background()`, `create_word_document()`, `add_question_content_to_doc()` (IMG / MD / DOC branches), compact MC key helpers, `_run_word_postprocess_single/_split`, `_split_questions_into_groups`, lazy PDF (`build_pdf`, `pdf_status`, `download_pdf`, `_pdf_sibling_filename`, `_build_pdf_from_docx`, `_build_pdf_zip_from_docx_zip`), `generated_file_dir()`, viewer routes, `md_to_docx_via_pandoc` / `_append_md_via_pandoc`, `_parse_format_priority`. |
| `app/hierarchy.py` | `resolve_render_plan`, `eager_load_tree`, seq-owner helpers. Called from create, background generate, and viewer. Spec: [question-hierarchy.md](question-hierarchy.md). |
| `app/word_com.py` | Word COM engine: `IS_AVAILABLE`, `word_session(lock_timeout)`, `merge_doc_into_master`, `export_to_pdf`, `sanitize_docx_for_insertion`, `render_doc_png`, `_WORD_COM_LOCK`, `WordComUnavailable`. |
| `templates/generate.html` | Options form (progressive disclosure), Presets bar, Version Priority + Format Priority widgets, Reorder-blocks modal, `submitGeneration()` → status polling → success banner with Download / Get PDF / My Files. |
| `templates/viewer.html` | Standalone Present mode page (does **not** extend `base.html`); `loadAsset`, `loadAnswerAsset`, zoom/layout/theatre controls, Version Priority widget include. |
| `templates/partials/_version_priority_widget_js.html` | Drag-to-reorder widgets: generic `oqbInitOrderWidget`, plus `oqbInitVersionPriorityWidget` (dashboard, generate page, viewer) and `oqbInitFormatPriorityWidget` (dashboard Preview format, Topics page default). |
| `app/utils.py` | `apply_multi_sort`, `SORT_FIELDS`, `GROUPING_FIELDS`, `enumerate_sort_groups`, `parse_version_priority`, `DEFAULT_VERSION_PRIORITY`. |
| `app/storage.py` | `ensure_user_generated_dir(user)` / `user_generated_dir(user)` — where output files are written. |
| `app/user.py` | `_get_or_create_default_section` (new files land in the owner's default My Files section), `_user_can_view_file` (PDF route permission). |
| `app/ai_prompts.py` | `normalize_inline_math` used by `_preprocess_md_for_pandoc`. |
| `tests/test_generator_labels.py` | Section labels: numbering, MC / CQ suffix, heading language (`en` / `zh` / `both`, `Unknown` / `Uncategorized` words), grouping by id, CJK-safe filenames. |
| `tests/test_generator_image_scale.py` | IMG width: `_normalize_image_scale` parsing / clamping, `_compute_image_width` per mode and asset type, tall-image clamp, real `add_picture` width, `create_word_document` passing `image_scale` to every content call. |
| `tests/test_generator_answers.py` | Answer config normalisation (incl. legacy modes), `_pick_answer_source` fallback, per-type inline / end rendering with stubs (no live DB). |

## Tables

- `GeneratedFile` — one row per job: `display_name`, `filename` (on disk), `status` (`pending` → `generating` → `completed` | `failed`), `error_message`, `filter_data` (JSON from dashboard), `generation_options` (JSON, table below), `question_count`, `section_id`, `manual_position`, `created_at`, `completed_at`.
- Reads `Question`, `QuestionAsset`, `SavedGenerationProfile` (via `/user/gen-profiles`, see [my-files.md](my-files.md)).

Schema: [../core/03-data-model-and-migrations.md](../core/03-data-model-and-migrations.md).

## Routes

All routes are `@login_required`. `_require_generate_permission()` aborts 403 when `current_user.can_generate()` is false (viewers).

| Method | Path | Authz | Purpose |
|---|---|---|---|
| GET, POST | `/generate/` | login + can_generate | Options page. POST carries `question_ids[]`, `filter_data`, `sort_config`, `sort_group_order` from the dashboard (`submitQuestionIds()`); stored in `session['generator_question_ids']`, `session['generator_filter_data']`, `session['sort_config']`, `session['sort_group_order']` so refresh works. GET falls back to the session. `?regen_file_id=<id>` (owner or super admin) pre-fills options, question IDs (unless explicit IDs were POSTed), filter data, sort config and block order from a `GeneratedFile`; the trailing `_YYYYMMDD_HHMMSS` is stripped from the display name. Redirects to the dashboard with a flash when no IDs. Form includes `hierarchy_mode` (`selected` default / `whole`). |
| GET, POST | `/generate/viewer` | login | Present mode. Accepts `question_ids[]`, `sort_config`, `sort_group_order`, `hierarchy_mode` (form or query; session fallback `viewer_question_ids`, `viewer_sort_config`). Applies `apply_multi_sort` then `resolve_render_plan`; `viewer.html` slides/drawer are **leaves** with `part`, `stem_id`, `whole_root_id` (root id when it keeps an IMG WHOLE archive, else null), `breadcrumb`, and `context` (`[{id, qid, label, kind:'stem'|'earlier'}]` — every QUE-bearing `stem`-role item `resolve_render_plan([leaf])` emits before the leaf, in paper order: root stem, nested stems, shared blocks (`label` "before (c)", [ADR-015](../decisions/ADR-015-shared-blocks.md)), earlier parts for `needs_prev_parts`; labels come from `hierarchy.part_position_label`). `breadcrumb` drops `kind:'block'` crumbs, so (c) under `Q7~c` reads `Q7 › (c)`. All of them load into `#stemPanel` via `viewer_asset`. Not gated on `can_generate` server-side (the dashboard button is). Questions whose subject the caller cannot access are dropped before the slides are built. |
| POST | `/generate/create` | login + can_generate | Starts a job. Form fields = generation options (below) + `question_ids[]`, `display_name`, `filter_data`. Filters out questions from subjects where the user's role is not `user`/`admin` (403 if none remain). Returns `{id, status:'pending', filename}`. |
| GET | `/generate/status/<int:file_id>` | login; owner or super admin (403 JSON) | `{id, status, error_message, display_name, filename}`. Polled every 2 s by `generate.html`. |
| GET | `/generate/download/<int:file_id>` | login + can_generate; owner or super admin | Sends the `.docx` / `.zip` with mimetype from the extension. Non-completed or missing file → flash + redirect to `/user/files`. |
| POST | `/generate/pdf/<int:file_id>/build` | login; `files_policy.can_download` | Start a background Word export. JSON `{status: ready}` if the sibling is already on disk, else `{status: building}` (202 is not used; both are 200). 503 when Word is unavailable. Does not wait for Word |
| GET | `/generate/pdf/<int:file_id>/status` | login; `files_policy.can_download` | `{status: ready\|building\|failed\|absent}`. `failed` includes `error`. `Cache-Control: no-store`. Polled every 2 s by the Get PDF buttons |
| GET | `/generate/pdf/<int:file_id>` | login; `files_policy.can_download` | **Send the cached PDF only.** Does not run Word. 409 `{error}` when the sibling is not on disk yet. Other JSON errors: 403 access, 409 not completed, 400 not convertible (filename not `.docx`/`.zip`), 404 source missing. Download name is `<display_name>.pdf` or `<display_name>.pdf.zip` |
| POST | `/generate/api/marks-rules/check` | login + can_generate | JSON `{rules}` → `{success, rules}` (canonical or null) / 400 `{success:false, error}`. Validates marks rules edited for one paper; writes nothing ([marks.md](marks.md)). |
| POST | `/generate/api/selection` | login + can_generate | Body `question_ids[]` — the paper after a removal on the Generate page. Keeps only ids already in `session['generator_question_ids']`, in the posted order, and writes that list back. An empty list clears the session (the next GET of `/generate/` redirects to the dashboard). Returns `{success, count, question_ids}`. Does not change the dashboard selection. |
| POST | `/generate/api/sort-groups` | login + can_generate | Body `question_ids[]` + `group_fields` (JSON array or csv). Scopes to accessible subjects. Returns `{group_fields, blocks:[{key, labels, count}]}` for the Reorder-blocks modal. |
| GET | `/generate/api/viewer_asset/<int:question_id>/<asset_type>?version_priority=EN,CH,BI,ENO,CHO&format_priority=MD,IMG,DOC&format_subject=ENG` | login; 403 without subject access | `asset_type` in `QUE/ANS/SOL/WHOLE` (400 otherwise; WHOLE serves only the Present `Whole` chip). Best `(format, version)` group for the viewer: format first, in the teacher's order when `format_subject` is the question's subject, else the subject default (`utils.preview_format_priority`; `viewerAssetUrl` in `viewer.html` sends the dashboard's `localStorage['oqb_formatPriority']` entry for the first question's subject). Falls back ANS ↔ SOL when the requested type is missing (`asset_type` in the response reports the type actually used). Returns `{parts:[{id,type,format,version,part_number,url}], id, question_id, type, format, version, url, asset_type, html?, thumbnail_url?}`; `html` for MD, `thumbnail_url` for DOC when a cached PNG exists (else one is scheduled). Legacy `?lang=EN` accepted. |

## Business rules / invariants

### Flow

1. Dashboard `submitQuestionIds()` POSTs the selection to `GET|POST /generate/`.
2. User configures options; `submitGeneration()` POSTs to `/generate/create`.
3. `create_document()` writes a `GeneratedFile` (status `pending`, `section_id` = owner's default section) and spawns a **daemon thread** running `_generate_in_background(app, ...)` with the real app object (`current_app._get_current_object()`).
4. The thread sorts, splits, expands with `hierarchy.resolve_render_plan(mode=hierarchy_mode)`, builds each docx with python-docx (`create_word_document` → `(doc, doc_insertions)`), and writes to `storage.ensure_user_generated_dir(gen_file.user)` (`User/<name>/generated/`). Stems emit QUE only (no info line). Leaves get seq via `seq_owner_id`. `_plan_document_entries` tags every entry with its heading `owner` (seq owner for leaves, root id for stems) and `group_seq`; `_assign_headings` then flags the **first QUE-bearing entry per owner** with `heading_qid` / `heading_seq`, so the `N. QID` line prints once per whole question (on the stem when it has QUE, else on the first part) and parts print without a heading. The same flags gate inline and THEN-mode ANS/SOL headings (leaf-only list, flagged separately). A leaf without ANS/SOL uses the nearest ancestor once per stem run.
5. If any DOC markers were emitted, the docx is saved to a temp dir, a single `word_com.word_session` replaces each marker via `merge_doc_into_master`, and the result is moved to the final path. Pure IMG/MD jobs never open Word.
6. Frontend polls `/generate/status/<id>` (2 s) until `completed`/`failed`, then shows Download, **Get PDF** (only when filename ends `.docx`/`.zip`) and My Files.
7. PDF is produced **lazily on demand**. The success banner (`buildPdfFromBanner`) and the My Files row button (`buildAndDownloadPdf`) `POST /generate/pdf/<id>/build`, poll `GET .../status` every 2 s, then download with `GET /generate/pdf/<id>` once the sibling exists. Word runs on a daemon thread, not inside the request — a silent request for the whole export is what made the reverse proxy return 504 on a large set.

### Output is always DOCX at create time

`create_document()` pins `output_format = 'DOCX'`; there is no Output Format control in `generate.html` (`onOutputFormatChange()` survives only as a no-op so old presets carrying `output_format` do not throw, and `restoreGenerationOptions()` ignores that key). The final artefact is `<name>_<timestamp>.docx` for a single doc or `<name>_<timestamp>.zip` (one `.docx` per group) for a split job. The `PDF` branches still present inside `_generate_in_background` / `_run_word_postprocess_*` are dead at runtime.

### Lazy PDF sibling

`_pdf_sibling_filename()` maps `x.docx → x.pdf`, `x.zip → x.pdf.zip`, anything else → `None` (UI hides the button; `pdf_supported=false`). The sibling lives beside the source in `generated_file_dir(gen_file)`. The build writes `<sibling>.part` and `os.replace`s it into place, so a failed export does not leave a file `GET` will send. `_build_pdf_zip_from_docx_zip` extracts the zip, converts every `.docx` inside one Word session, copies non-docx entries through unchanged, and rezips with matching names. Deleting a My Files row removes both files (`_remove_file_and_pdf_sibling`). `_serialise_file_row` exposes `pdf_supported` / `pdf_available` (disk check) for the row button. One in-process job per file id (`_pdf_builds`); a second click joins the running job. A process restart drops the job (the next click starts again).

### Output directory resolution

`generated_file_dir(gen_file)`: prefer `User/<owner>/generated` if the source exists there, else legacy `OUTPUT_PATH` if it exists there, else the per-user dir. Use this helper everywhere you touch a generated file on disk; never hard-code `OUTPUT_PATH`.

### Answer placement and per-type answer types

The answer settings are one shared **placement** plus an answer type per question type. `_normalize_answer_config(value, form)` is the single parser (form, saved options, config dict, or legacy string) and returns `{'placement', 'mc', 'cq', 'fallback'}`.

| Key | Values | Meaning |
|---|---|---|
| `answer_placement` | `none` / `inline` / `end` | Questions only; each leaf followed by its answer; all questions, then a new page with one answers section |
| `answer_type_mc` | `none` / `ANS` / `SOL` / `KEY` | Answer for `q_type == 'MC'` leaves. `KEY` = compact answer key, valid only with `end` (clamped to `ANS` otherwise) |
| `answer_type_cq` | `none` / `ANS` / `SOL` | Answer for every other leaf (CQ and `q_type` NULL, same rule as spacing) |
| `answer_fallback` | bool | Swap ANS ↔ SOL when the requested type is missing (see Asset selection). Default on in the form |

With `end`, leaves whose type is `none` are dropped from the answers list **before** `_assign_headings`, so the first answered part carries the answer heading; if nothing is left there is no answers section. Section title: `ANSWERS` (all ANS/KEY), `SOLUTIONS` (all SOL), else `ANSWERS AND SOLUTIONS`, in the heading language (`答案` / `題解` / `答案及題解`, or both; `i18n.doc_label`).

Legacy `answer_mode` (old presets, regenerated files, direct callers) maps as follows. A legacy config has `fallback=False` unless `answer_fallback` is present, so old files regenerate unchanged:

| Legacy `answer_mode` | placement | MC / CQ |
|---|---|---|
| `QUE_ONLY` | `none` | ANS / ANS |
| `QUE_ANS` / `QUE_SOL` | `inline` | ANS / ANS, SOL / SOL |
| `QUE_THEN_ANS` | `end` | ANS / ANS (MC = `KEY` when `compact_mc_answers`) |
| `QUE_THEN_SOL` | `end` | SOL / SOL |

`create_word_document` accepts the config dict or a legacy string (a legacy `QUE_THEN_ANS` uses the key when `mc_answer_key_options['enabled']`). The JS mirror is `normalizeAnswerOptions` / `LEGACY_ANSWER_MODES` in `generate.html`; change both together.

### Compact MC keys (`answer_type_mc = KEY`, placement `end`)

Contiguous eligible MC answer runs become Answer Text blocks. Eligibility (`_compact_mc_answer_text`): `q_type == 'MC'` and non-empty, single-line, trimmed `Question.answer` of at most 80 chars (`_MC_KEY_MAX_ANSWER_LENGTH`). Ineligible MC answers render in full as ANS (with the fallback chain) and split the run; CQ answers render with `answer_type_cq` in their position. MC QID headings are suppressed while the key is active. `_parse_mc_answer_key_options` sets `enabled` from the answer config; `compact_mc_answers` is still stored (`= enabled`) for old readers.

- `_partition_mc_answer_runs(questions, seq_start, seq_nos=)` preserves document order. When `seq_nos` is passed (generator), those are the render-plan leaf numbers; otherwise `seq_start + index`.
- `_split_mc_answer_run(entries, columns, max_rows)` applies the optional `columns * max_rows` block capacity.
- `_add_mc_answer_key_block` emits native `Table Grid` tables (`mc_key_layout='table'`) or tab-stop paragraphs (`'tabs'`).
- Per-answer numbers and `Qx–Qy` range titles use runtime sequential numbers and are gated by `show_seq_no` (`mc_key_include_seq`, `mc_key_range_title` are forced false without it). They never use the stored real-paper `Question.qno`.
- Compact blocks always use Answer Text regardless of `answer_preference` and bypass per-question MC spacing.

### Spacing config

```python
spacing_config = {
    'mc': {'before_mode': 'lines'|'page'|'marks', 'before_lines': int, 'after_mode': 'lines'|'page'|'marks', 'after_lines': int, 'after_style': 'blank'|'ruled'},
    'cq': { ... same ... },
    'marks_rules': {subject_id: rules | None},   # added in _generate_in_background when any mode is 'marks'
}
```

**By marks** (`marks` mode): `resolve_entry_spacing` turns each render-plan entry into concrete `lines` / `page` spacing from its subject's rules (`Subject.marks_spacing`, `app/marks_spacing.py`). *Before* uses the whole-question total and fires only on the entry that starts a whole question; *after* uses the leaf's own marks (a stem has none), or, when the subject's rule has `after.per = question`, the whole-question total once on the entry that ends the question (`ends_question` look-ahead in `emit_que_pass` / `answer_spacing`), with 0 lines between its parts. No rule, unknown marks, or a later part falls back to the card's lines value. A page action carries a count (`before_pages` / `after_pages`, N page breaks; a before-page directly after a break emits N−1). Spec, rule JSON and routes: [marks.md](marks.md).

**Answer lines** (`after_style: 'ruled'`, `_spacing_style`, unknown → `blank`): the *after* lines, manual or resolved from marks rules, are printed as full-width ruled writing lines (`add_answer_line`: a right tab at the margin with an underscore leader, exact line pitch `ANSWER_LINE_HEIGHT_PT` = 22 pt ≈ 0.78 cm, so N ruled lines are taller than N blank lines). Only the question pass with no inline answer passes `allow_ruled=True` to `add_after_spacing`; the answers section, inline answers, *before* spacing and page breaks stay blank.

Form defaults: MC and CQ both `lines/0` before, `lines/1` after (CQ used to default to a page break before and after; saved presets / regenerated files keep whatever they stored). If the previous question already added a page break, a `before_mode='page'` is skipped to avoid a blank page. `apply_spacing_to_ans=False` (default) uses minimal spacing for ANS/SOL in THEN modes.

### Generation options (JSON in `GeneratedFile.generation_options`)

| Option | Type | Default / notes |
|---|---|---|
| `sort_mode` | `custom` / `selection` | `custom` = Auto Sort via `apply_multi_sort`; `selection` = raw selected order |
| `sort_config` | JSON string | `[{field, direction}]` (Auto Sort only) |
| `sort_group_order` | JSON string | `{fields:[...], order:[[id,...],...]}` (Auto Sort only); ignored unless `fields` match the grouping fields in `sort_config` |
| `answer_placement` | `none` / `inline` / `end` | `none`. See Answer placement |
| `answer_type_mc` | `none` / `ANS` / `SOL` / `KEY` | `ANS` |
| `answer_type_cq` | `none` / `ANS` / `SOL` | `ANS` |
| `answer_fallback` | bool | form default on; missing in a legacy config = off |
| `answer_mode` | legacy string | no longer written; read through `_normalize_answer_config` when the keys above are absent |
| `mc_before_mode`, `mc_before_lines`, `mc_after_mode`, `mc_after_lines`, `cq_*` | see spacing | stored flat; modes `lines` / `page` / `marks` (unknown → `lines`); in `marks` mode the lines value is the fallback |
| `mc_after_style`, `cq_after_style` | `blank` / `ruled` | `blank` (absent in older presets / files = blank) |
| `marks_rules_override` | `{subject_id: rules \| null}` | `{}`; per-paper marks rules (form field JSON), merged over saved subject rules; not in presets |
| `compact_mc_answers` | bool | derived: `answer_placement == 'end' and answer_type_mc == 'KEY'`; read only for legacy configs |
| `mc_key_layout` | `table` / `tabs` | `table` |
| `mc_key_columns` | int 1–20 | 5 |
| `mc_key_max_rows` | int 1–100 or null | null = automatic |
| `mc_key_include_seq`, `mc_key_range_title` | bool | effective only with `show_seq_no` |
| `version_priority` | csv | `EN,CH,BI,ENO,CHO`; legacy `preferred_language` accepted on input and converted by `parse_version_priority()`. The form starts from `OQB_DEFAULT_VERSION_PRIORITY` (the device's **Paper language** order, [i18n.md](i18n.md)) unless a preset or regenerate options set it; the viewer starts from the same default |
| `answer_preference` | `image_first` / `text_first` | `image_first` |
| `format_priority` | csv | `IMG,MD,DOC`; parsed by `_parse_format_priority()` |
| `image_scale_mode` | `auto` / `full` / `custom` | `auto` (also when absent / unknown). IMG width: original size capped at 6 in / full printable width / `image_scale_pct` % of it (see Rendering by format) |
| `image_scale_pct` | int 10–100 | 85; used only with `custom` |
| `image_scale_answers` | bool | False. With `full` / `custom`, also scale ANS / SOL images (off so small MC letter images are not stretched) |
| `output_format` | string | always `DOCX` (see above) |
| `show_qid`, `show_qid_answer`, `show_correct_pct` (`QID [75%]`) | bool | heading printed **once per whole question** (`_assign_headings`), never repeated on parts |
| `show_seq_no` | bool | checked on a new form; regen/presets restore the saved value |
| `seq_start` | int ≥ 1 | 1 |
| `show_page_no` | bool | footer page numbers (`_add_page_numbers`) |
| `keep_together` | bool | `keep_with_next` on headings |
| `apply_spacing_to_ans` | bool | False |
| `denote_cross_topic` | bool | appends `[Cross Topic: X, Y]` (`[跨課題: …]` in Chinese) to the info line |
| `heading_lang` | `auto` / `en` / `zh` / `both` | default `auto` (also when absent from old presets / unknown). Language of taxonomy names and fixed words in the document; see Heading language below |
| `hierarchy_mode` | `selected` / `whole` | default `selected`. `selected` = stem + chosen leaves; `whole` = expand every selected node's root. Selecting a stem always expands to all descendants. |
| `info_fields`, `section_fields`, `split_fields` | dict of `topic/subtopic/chapter/subchapter` bools | per-question info line / section heading on change / split into separate docx |
| `number_topics` | bool | False. Section headings + split names prefix topic `01` / subtopic `1.1` from the saved topic list (see Section labels) |
| `number_pad_topic` | bool | True. Topic number `01` (True) or `1` (False); only used with `number_topics` |
| `number_pad_subtopic` | bool | False. Subtopic number `01.01` (True) or `1.1` (False); only used with `number_topics` |
| `type_suffix` | bool | False. Section headings + split names append `MC` / `CQ` / `MC CQ` for the types in that section or file |
| `question_ids` | list[str] | stored for regeneration; stripped from presets |

### Asset selection in generation (`add_question_content_to_doc`)

Assets are sorted by `(format_rank, version_rank, part_number)` where `format_rank` comes from `format_priority` (default `IMG > MD > DOC`) and `version_rank = version_priority.index(asset.version)`. **Format outranks version** here and in the viewer (`get_viewer_asset`), unlike the dashboard preview resolver where version outranks format. All parts of the winning `(format, version)` group are included in `part_number` order. Missing file → italic `[File not found: ...]` placeholder.

For `ANS`: `text_first` uses `question.answer` when present else the asset; `image_first` uses the asset when present else the text.

Every answer slot goes through `_pick_answer_source(question, primary, fallback_on, emitted)` → `(source_question, asset_type)`:

1. The requested type, searched across the leaf's chain (`_pick_asset_source`: the leaf, then the nearest ancestor not yet printed in this stem run). If any node in the chain has it, it wins, including an ancestor already printed (covered → no fallback).
2. Only when no node has it and `answer_fallback` is on: the other type (ANS ↔ SOL), same hierarchy rule. Answer Text counts as ANS content, so a SOL request falls to the ANS asset or Answer Text (in `answer_preference` order), and an ANS request falls to the SOL asset.
3. Otherwise the placeholder names the requested type (`[SOL not available for QID]`).

### Rendering by format

- `IMG` → `doc.add_picture()`; width from `_compute_image_width(px_w, px_h, asset_type, image_scale)`. `auto` (default, and ANS / SOL unless `scale_answers`) = min(6 in, `px / _DPI`) with `_DPI = 96`, the old behaviour. `full` = `PRINTABLE_WIDTH_CM` (18.46 cm); `custom` = `pct` % of it. Both are then clamped so the height stays within `PRINTABLE_HEIGHT_CM` (27.16 cm), aspect ratio kept. Settings parse only through `_normalize_image_scale` (form, stored `image_scale_*` keys, or `{mode, pct, scale_answers}`; unknown = `auto`), once in `create_document` and again in `create_word_document`, then reach every `add_question_content_to_doc` call as `image_scale`. The JS mirror is `updateImageScaleUI` / `readImageScalePct` in `generate.html`.
- `MD` → `_append_md_via_pandoc(doc, path)`: `_preprocess_md_for_pandoc` (collapse blank lines inside `$$` blocks, `normalize_inline_math`) → `pandoc --from=markdown+tex_math_dollars+tex_math_double_backslash-implicit_figures --to=docx` → `docxcompose.Composer(doc).append(fragment)`. Binary from `PANDOC_PATH` (default `pandoc`), with Windows install-path fallbacks in `_resolve_pandoc_binary`. Errors fall through to an italic placeholder; generation does not fail.
- `DOC` → if `doc_insertions is not None and word_com.IS_AVAILABLE`, emit a marker paragraph `__OQB_DOC_INSERT_<uuid>__` and record `doc_insertions[marker] = abs_path`; otherwise italic `[Word document: ...]`. The post-save Word step (`merge_doc_into_master`) finds each marker, deletes it and `Selection.InsertFile`s a section-property-stripped copy (`sanitize_docx_for_insertion`) so the master's A4 + margins + page numbers win. Format details: [doc-format.md](doc-format.md); decision: [ADR-003](../decisions/ADR-003-word-com-for-doc-merge-and-pdf.md).

### Word COM usage in this module

- `_run_word_postprocess_single(app, tmp_docx, doc_insertions, output_format, final_path)` and `_run_word_postprocess_split(app, merge_jobs, tmpdir, output_format)` open **one** `word_session(lock_timeout=WORD_COM_LOCK_TIMEOUT)` per job and do N merges inside it. Without Word (`IS_AVAILABLE=False`) they just move the intermediate docx (placeholders were already emitted).
- `_build_pdf_from_docx` / `_build_pdf_zip_from_docx_zip` open their own session and call `export_to_pdf` per file.
- `word_session` uses `DispatchEx` (fresh WINWORD.EXE), `Visible=False`, `DisplayAlerts=None`, CoInitialize per thread, and serialises on the process-wide `_WORD_COM_LOCK`; a second job blocks up to `WORD_COM_LOCK_TIMEOUT` (default 600 s) then fails with a clear `error_message`. Orphan WINWORD processes are killed via `_kill_word_processes_started_after` when `Quit` raises.

### Split to ZIP

If any `split_fields` are enabled, `_split_questions_into_groups()` groups the **already-sorted** list by first appearance of the section key (returns a list of `(label, questions)`), so manual block order flows into split order automatically. Labels come from `_format_section_label(..., missing=doc_label('unknown'), group_sep=' _ ', lang=…)` (`Topic - Subtopic _ Chapter - Subchapter`, `Uncategorized` when empty; both words follow the heading language) and are sanitised by `_sanitize_filename`, which keeps letters in any script (Chinese names survive); duplicates get ` (2)`, ` (3)`. `zipfile` flags non-ASCII entry names as UTF-8.

### Section labels (headings and split names)

One builder, `_format_section_label(question, fields, numbering, suffix, missing, group_sep, lang)`, serves the section heading (`' | '` between the topic and chapter halves, untagged fields skipped) and the split filename (`' _ '`, untagged = `Unknown`).

- **Numbering** (`number_topics`): `_build_topic_numbering(subject_ids, pad_topic, pad_subtopic)` runs once per job in `_generate_in_background` and calls the pure `app.utils.number_taxonomy(topics, subtopics, pad_topic=True, pad_subtopic=False)` per subject. Topics are numbered `01`, `02` … (`1`, `2` … with `number_pad_topic` off) in `(sort_order, id)` order over the **whole saved list** (not the selection). Visible subtopics of a visible topic get `<topic n>.<k>` (`1.1`; `01.01` with `number_pad_subtopic`). Hidden topics and hidden subtopics get no number and do not consume one; subtopics under a hidden topic are unnumbered too. Chapters / subchapters are never numbered. The Admin → Topics page previews the same numbering client-side (default padding only).
- **Type suffix** (`type_suffix`): `_type_suffix(questions)` → `MC` / `CQ` / `MC CQ` / `''` from the questions **in that section or file**, not the library. Split: per group. Headings: `_section_run_suffixes` looks ahead over each consecutive run of leaf entries sharing a section key. The suffix attaches to the last topic-side part (subtopic if enabled, else topic). A chapter-only label gets none.
- Section change detection compares node **ids** (`_get_section_key`), never names, so neither the decorations nor the heading language can start or merge a section (two nodes with the same name stay separate).
- Example: `01 Basic Algebra - 1.1 Law of Indices MC CQ`.

### Heading language

`heading_lang` (Generate page → Document structure → **Heading language**, saved in presets and `generation_options`) is resolved once per job by `i18n.doc_lang(heading_lang, version_priority)`: `en` / `zh` / `both` as chosen; `auto` follows the **first** version in the priority list (EN / ENO → English, CH / CHO → 中文, BI → both). `_generate_in_background` stores the result in `label_opts['lang']`; `create_word_document` passes it as `label_lang` to `_add_section_heading`, `add_question_content_to_doc` (info line, Cross Topic note) and the answers title, and `_split_questions_into_groups` uses it for split names. Names come from `i18n.doc_name` (Chinese falls back to English per node; both = `English 中文`), fixed words from `i18n.doc_label`. The generator never reads the UI-language or taxonomy cookies (it runs in a thread). Spec: [i18n.md](i18n.md).

### Custom Word styles (`_define_oqb_styles`)

`OQB Section Heading` (centred bold 14 pt), `OQB Question ID` (bold 12 pt), `OQB Question Info` (italic 10 pt grey), `OQB Body Text` (11 pt). All `quick_style=True`, zero space before/after; reused if already present. Each sets the East Asian font `PMingLiU` (`_EAST_ASIAN_FONT`, `w:eastAsia`) so Chinese headings do not fall back to a random font; Latin text keeps the theme font.

### Generate-page UX (`generate.html`)

- **Easy vs Advanced mode** (`OQB.uiMode()`, default `'easy'`): Easy mode keeps File name, Content and answers (`Answers` placement + MC/CQ selects; compact-MC shows `#compactMcEasyHint` instead of `#compactMcAnswerKeyPanel`), Numbering & display (`show_seq_no`, `show_qid`, `show_correct_pct`, `show_page_no`), Question order (`Auto Sort` / `Manual Sort` + criteria list), Presets bar, and the Selected Questions panel. Advanced controls are marked `.oqb-advanced-only` (`#answerFallback` wrapper, `#answerPreferenceDiv`, `#compactMcAnswerKeyPanel`, `#seqStartDiv`, `#hierarchyMode` wrapper, `#showQidAnswerDiv`, `#reorderBlocksWrap`, and `#advancedOptionsSection` wrapping the three accordion sections). Hidden non-default options remain active and appear in `#hiddenAdvancedGenNotice` (`.oqb-easy-only`) above **Generate** with **Show in Advanced mode** (`showAdvancedGenOptions()` → switches mode + `syncAdvancedOptionSummaries({openCustomized: true})`).
- Progressive disclosure: file name → content/answers (placement, MC/CQ types, fallback) → contextual compact-MC panel (directly under content/answers, only when MC = Compact answer key) → numbering/headings → question order; Bootstrap collapses for Asset selection, Document structure, Spacing/pagination. Collapsed controls still submit.
- `syncAdvancedOptionSummaries({openCustomized})` flags non-default sections and opens them after regen/preset restore.
- `getCurrentGenerationOptions()` serialises every control (incl. `sort_config`, `sort_group_order`, compact-MC options, `hierarchy_mode`); `restoreGenerationOptions(opts)` is the single restore path for regen and presets.
- Answers controls: `#answerPlacement`, `#answerTypeMc` (its `#answerTypeMcKey` option is hidden + disabled unless placement is `end`; switching away resets `KEY` to `ANS`), `#answerTypeCq`, `#answerFallback` (checked by default). `readAnswerState()` feeds `updateAnswerQidVisibility()`: types + fallback show when placement is not `none`; `show_qid_answer` when any type answers; Answer source when any type is ANS/KEY or fallback is on with SOL; answer spacing only for `end`; `#compactMcAnswerKeyPanel` only for MC = `KEY` (no checkbox of its own).
- Compact-key numbering controls are hidden (not disabled/cleared) while `show_seq_no` is off; the hint points at sequential numbering in the card below. `updateAnswerQidVisibility()` must not overwrite the user's `show_qid_answer`. `updateFileExtLabel()` shows `.zip` vs `.docx`.
- Spacing card: each Before / After group has a third radio **By marks (subject rules)** (`mcBeforeMarks` etc., value `marks`); `restoreSpacingMode` restores all four. `#marksSpacingInfo` lists the selection's subjects (`marks_subjects` from `_marks_subjects_for`: id, name, `has_rules`, `can_edit`) and opens `#marksRulesModal` (subject switcher, band table + per-mark fallback per side) which reads through `GET /admin/subjects/<id>/marks-spacing`. Everyone can edit: **Use for this paper** validates via `/generate/api/marks-rules/check` and keeps the result in `window.oqbMarksRulesOverride` (badge `SID (edited)`; **Use saved rules** drops it); `submitGeneration` sends it as `marks_rules_override`; Regenerate restores it from `generation_options`. **Save as subject default** / **Clear saved rules** (subject admins only) POST to the admin route. See [marks.md](marks.md). Under each After group a **Skipped lines are** select (`mcAfterStyle` / `cqAfterStyle`, `blank` / `ruled`) chooses blank space or answer lines; it is saved in presets and counted in the spacing summary when not blank.
- Reorder blocks (Auto Sort only, hidden in Manual Sort): `openReorderBlocksModal()` POSTs `question_ids` + `group_fields` to `/generate/api/sort-groups`, stores order in `#sortGroupOrderInput`, persisted in `generation_options` and presets.
- Selected-questions panel: each row has **Quick preview** and **Remove from this paper** (×). Remove opens a confirmation, then drops that row, renumbers, rebuilds the hidden `question_ids`, and POSTs the remainder to `/generate/api/selection` (serialized, so two quick removals cannot overwrite each other). The question stays in the bank and in `localStorage['oqb_selectedQuestions']`, so Back to Dashboard still shows it ticked and a later Generate from the dashboard includes it again. A refresh of this page keeps the removal. The last removal disables **Generate** and shows an empty state. Subject badges under **By marks** hide when that subject has no rows left. The regen source banner still reads `localStorage['oqb_selectedQuestions']`.
- Presets bar: load dropdown (starred first under a Starred optgroup, shared under "Shared by admins"), Save-as-preset modal → `POST /user/gen-profiles/save` (upsert by name; `question_ids` stripped client- and server-side), Manage link → `/user/gen-profiles`. Loading a preset never touches `question_ids` or `filter_data`. See [my-files.md](my-files.md).

### Viewer / Present mode

`viewer.html` is a self-contained page (own copies of `oqbTypesetMath` / `oqbRenderMarkdownInto`; no rerender-thumbnail button). Slides and the drawer list **leaves** from `resolve_render_plan`. `loadStemQue` renders one `.stem-context-block` per entry of `question.context` (root stem, nested stems like `Q1c`, earlier parts) into `#stemPanel`, fetching each QUE in parallel; it falls back to the legacy `stem_id`/`stem_has_que` pair when `context` is absent. `applyZoom('QUE')` sizes the images in `#stemContainer` and `#wholeContainer` together with `#queContainer`, so the background follows the QUE zoom controls. The Question panel header shows a `Whole` chip (`#queWholeBtn`, `.available` only when `question.whole_root_id`) — `toggleWholeView` / `syncWholeView` fetch `viewer_asset/<root>/WHOLE` into `#wholePanel` and hide background + part while on; the preference persists across parts of the same root and resets when the next root has no archive. `loadAsset(type, qid)` and `loadAnswerAsset(qid)` fetch `/generate/api/viewer_asset/...?version_priority=` and render image parts, MD `html`, or the DOC `thumbnail_url` (polling until ready). Supports answer preference (ANS/SOL primary with fallback), zoom per panel, layouts, theatre/fullscreen, question drawer, keyboard shortcuts, and a Markup hand-off (`markupUrlFromAsset`).

## Settings & config keys

| Key | Read in | Purpose |
|---|---|---|
| `SOURCE_PATH` | `create_word_document`, `get_viewer_asset` | Asset root. |
| `OUTPUT_PATH` | `generated_file_dir` | Legacy output dir fallback for un-migrated rows. |
| `WORD_COM_LOCK_TIMEOUT` (default 600) | `_run_word_postprocess_*`, `_build_pdf_*` | Max wait for the global Word lock. |
| `PANDOC_PATH` (default `pandoc`) | `_resolve_pandoc_binary` | pandoc binary for MD → docx. |
| `WORD_COM_TIMEOUT` | `app/word_com.py` | Per-operation timeout. |

Storage root (`STORAGE_PATH`) drives `storage.user_generated_dir`. Runtime-tunable keys: [../core/06-system-settings.md](../core/06-system-settings.md).

## Permissions

- `can_generate()` (role `user`/`admin` or super admin) is required for `/generate/`, `/create`, `/download/<id>`, `/api/selection`, `/api/sort-groups`, `/api/marks-rules/check`. Viewers get 403.
- `/create` silently drops questions from subjects where the caller is a viewer; 403 if nothing remains.
- `/status/<id>` and `/download/<id>`: owner or super admin.
- `/download/<id>`, `/pdf/<id>`, `/pdf/<id>/build`, `/pdf/<id>/status` and `POST /user/files/bulk-download`: `files_policy.can_download` — owner, super admin, or a user with a `FileShare` on the file or its section **who can read every subject** of the file's `question_ids`. No recoverable ids → owner / super admin only.
- Generation needs `user` level on each question's subject: `index` drops viewer-only questions with a flash (redirects to the dashboard when none remain), `create_document` drops them and returns 403 when none remain.
- `/viewer` and `/api/viewer_asset`: login, and the question's subject (`has_subject_access`). Viewer drops inaccessible ids; `viewer_asset` returns 403.
- Details: [../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md).

## Background work / SSE / threads

- Generation runs in a daemon `threading.Thread` inside `with app.app_context()`; always pass `current_app._get_current_object()`, never the proxy. Status is communicated only through `GeneratedFile.status` / `error_message`; the thread commits `generating` first, then `completed` or `failed`.
- Word COM calls happen on that worker thread (CoInitialize inside `word_session`). Thumbnail renders and other jobs contend for the same `_WORD_COM_LOCK`.
- Lazy PDF conversion runs on its own daemon thread (`_run_pdf_build`), under the same Word lock. The request handlers return immediately; the buttons poll. Do not move Word back onto `GET /pdf/<id>` — a proxy read timeout (504) fires when that response stays silent for the whole export.
- No SSE in this module; polling only (2 s on generate page, 5 s on My Files while a row is generating).

## Gotchas

1. **PDF is lazy, not a create-time option.** Do not resurrect an Output Format radio; add PDF behaviour to `build_pdf` / `download_pdf` / `_pdf_sibling_filename` instead. `GET /pdf/<id>` only sends a finished sibling. Presets with `output_format: 'PDF'` are ignored on load.
2. **Never call Word COM outside `word_session`** and never nest a session inside another (the lock is non-reentrant → deadlock). One session per job; N merges/exports inside it.
3. **`word_com.IS_AVAILABLE` is the single gate** for the DOC branch, `_run_word_postprocess_*` and the PDF route (503). Import `word_com` at module scope; entry points raise `WordComUnavailable` on non-Windows.
4. **Format beats version in generation and viewer; version beats format on the dashboard.** Keep the two resolvers' semantics distinct on purpose.
5. **DOC markers must be unique per insertion** (`uuid4().hex`) and `create_word_document` must keep returning `(doc, doc_insertions)`; `_generate_in_background` decides whether Word is needed from that dict.
6. **Section properties are stripped from source DOCX before insertion**; the master layout always wins. Do not swap `Selection.InsertFile` for docxcompose for DOC assets (MathType OLE fidelity).
7. **Split inherits sort order**: `_split_questions_into_groups` groups the sorted list, so `sort_group_order` applies to zip ordering with no extra wiring. Topic/subtopic/chapter/subchapter sorts use the saved `sort_order` (see [dashboard.md](dashboard.md)), so split files and headings follow the admin list order by default.
8. **`sort_group_order` is only honoured when its `fields` match the grouping fields in `sort_config`** and only in `sort_mode='custom'`.
9. **Compact MC keys use runtime sequence numbers, never `Question.qno`**, and always Answer Text regardless of `answer_preference`. They exist only as `answer_type_mc = KEY` with placement `end`; there is no separate checkbox any more.
10. **`show_seq_no` gating**: `mc_key_include_seq` / `mc_key_range_title` are forced off server-side when `show_seq_no` is off; the UI hides (does not clear) those controls.
11. **Files live under `User/<name>/generated`**; resolve paths with `generated_file_dir()` because legacy rows may still be in `OUTPUT_PATH`.
12. **pandoc absence degrades, it does not fail**: MD slots become italic placeholders. Freshly installed pandoc may be invisible to a long-running process (PATH); set `PANDOC_PATH`.
13. **Regen (`?regen_file_id`) honours explicit POSTed `question_ids` over the saved ones** so "regenerate with my current selection" works; filter data always comes from the original file.
14. **`viewer.html` does not extend `base.html`** — duplicate any shared helper you need there.
15. **Stem/part expansion is only `hierarchy.resolve_render_plan`** (ADR-009). Dashboard selection stays ADR-008. Do not expand in the browser or by walking `children` in `create_word_document`.
16. **Pass `entry['heading_qid']` / `entry['heading_seq']` to `add_question_content_to_doc`, never raw `show_qid` / `entry['seq_no']`.** `seq_no` stays on every leaf for the compact MC key and `leaf_seq_nos`; the heading flags are what keep a split question to one `N. QID` line. Flag the QUE list and the answers list separately (`_assign_headings` is pure and keyed on `owner`).
17. **`viewer_asset` accepts `WHOLE` only for the Present `Whole` chip.** `viewer()` sets `whole_root_id` per slide when the root has an IMG WHOLE; `syncWholeView` swaps `#stemPanel` + `#queContainer` for `#wholePanel`. Slides, the drawer and the docx never see WHOLE.
18. **Read answer settings only through `_normalize_answer_config`.** Saved presets and `generation_options` still carry legacy `answer_mode` / `compact_mc_answers`; do not branch on `answer_mode` strings in new code, and keep the JS mirror (`normalizeAnswerOptions`) in step.
19. **Fallback never overrides an ancestor's answer.** If the requested type exists anywhere in the leaf's chain (even already printed for an earlier part), the other type is not tried; this keeps a stem-level solution from being mixed with part-level answers.
20. **Preserve posted `question_ids` order when permission-filtering.** `Question.query.filter(Question.id.in_(question_ids)).all()` returns rows in primary-key order, which silently destroys Manual Sort (`sort_mode='selection'`) for non-super-admins. Always filter via `filter_allowed_question_ids` (or a dict lookup over the posted list).

## Related

- [question-hierarchy.md](question-hierarchy.md) — `resolve_render_plan`, seq owner, ANS/SOL fallback.
- [dashboard.md](dashboard.md) — source of `question_ids`, `sort_config`, `sort_group_order`, `filter_data`; preview resolver semantics.
- [my-files.md](my-files.md) — My Files rows, lazy PDF button, regen / re-filter links, Saved Generation Presets.
- [doc-format.md](doc-format.md) — DOC asset format, thumbnails, `word_com` internals, security model.
- [../decisions/ADR-001-server-rendered-htmx-no-spa.md](../decisions/ADR-001-server-rendered-htmx-no-spa.md)
- [../decisions/ADR-003-word-com-for-doc-merge-and-pdf.md](../decisions/ADR-003-word-com-for-doc-merge-and-pdf.md)
- [../core/02-auth-and-permissions.md](../core/02-auth-and-permissions.md), [../core/04-backend-conventions.md](../core/04-backend-conventions.md), [../core/06-system-settings.md](../core/06-system-settings.md)
