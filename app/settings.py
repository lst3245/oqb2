"""
Runtime-tunable system settings, persisted in the `system_settings` DB table
and mirrored into `app.config` so consumers never need to touch the DB.

Architecture
------------
* `app/config.py` (the `Config` class) defines the bootstrap defaults read
  from `.env`. These remain the source of truth for secrets (DB creds,
  paths, SECRET_KEY) which intentionally do NOT live in `system_settings`.
* `app/settings.py` (this module) defines the REGISTRY of all tunables
  exposed via the admin UI: their type, default, validator, group, label.
* On app startup, `load_all(app)` reads every row of `system_settings` and
  writes the value into `app.config[key]`, overriding the `.env` bootstrap.
* When an admin saves a setting via `POST /admin/settings/save`, the new
  value is upserted into the DB AND mirrored to `app.config` immediately
  — no server restart needed.
* The reset endpoint deletes the DB row and restores `app.config[key]` to
  the `.env`/Config default (which was captured during `load_all`).

Hot-reload guarantees
---------------------
The single-process Flask dev server and a single-worker production WSGI
server see settings changes immediately. Multi-worker deployments (e.g.
gunicorn -w 4) only update the worker that processed the POST; other
workers still see the old value until they restart or until they look up
a setting that triggers a DB re-read (NOT currently implemented — see
docs for future enhancement).

Concurrency
-----------
Concurrent writes to the same key are serialised by the database's
row-level locking. The in-memory mirror is set after the commit succeeds.
"""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from typing import Any, Callable

from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Type coercion / validation helpers
# ---------------------------------------------------------------------------

def _coerce_int(raw: Any) -> int:
    if isinstance(raw, bool):  # bool is an int subclass — reject explicitly
        raise ValueError('expected integer, got bool')
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        return int(raw.strip())
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    raise ValueError(f'cannot coerce {raw!r} to int')


def _coerce_float(raw: Any) -> float:
    if isinstance(raw, bool):
        raise ValueError('expected float, got bool')
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        return float(raw.strip())
    raise ValueError(f'cannot coerce {raw!r} to float')


def _coerce_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    if isinstance(raw, str):
        s = raw.strip().lower()
        if s in ('1', 'true', 'yes', 'on'):
            return True
        if s in ('0', 'false', 'no', 'off', ''):
            return False
        raise ValueError(f'cannot parse boolean from string {raw!r}')
    raise ValueError(f'cannot coerce {raw!r} to bool')


def _coerce_string(raw: Any) -> str:
    if raw is None:
        return ''
    return str(raw)


_COERCERS: dict[str, Callable[[Any], Any]] = {
    'int': _coerce_int,
    'float': _coerce_float,
    'bool': _coerce_bool,
    'string': _coerce_string,
}


def _range_validator(low: int | float | None = None,
                     high: int | float | None = None):
    """Build a validator that enforces an inclusive numeric range."""
    def _check(v):
        if low is not None and v < low:
            raise ValueError(f'must be >= {low}')
        if high is not None and v > high:
            raise ValueError(f'must be <= {high}')
        return v
    return _check


def _choice_validator(*choices: str):
    """Build a validator that restricts a string to a fixed set (case-
    insensitive). The stored value is whatever the admin typed; consumers
    are expected to ``.strip().lower()`` it."""
    allowed = {c.lower() for c in choices}

    def _check(v):
        if str(v).strip().lower() not in allowed:
            raise ValueError('must be one of: ' + ', '.join(choices))
        return v
    return _check


def _ip_list_validator(v):
    """Comma list of IP addresses / CIDR networks, or ``*``."""
    import ipaddress
    items = [p.strip() for p in str(v or '').split(',') if p.strip()]
    for item in items:
        if item == '*':
            continue
        try:
            ipaddress.ip_network(item, strict=False)
        except ValueError:
            raise ValueError(f'not an IP address or network: {item}') from None
    return v


# ---------------------------------------------------------------------------
# REGISTRY of tunables
# ---------------------------------------------------------------------------

class _Spec(dict):
    """Tiny dict subclass for nicer attribute-style access in templates."""
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as e:
            raise AttributeError(name) from e


def _spec(key: str, type_: str, *, group: str, label: str, help: str = '',
          validator: Callable[[Any], Any] | None = None,
          min: int | float | None = None, max: int | float | None = None,
          choices_fn: Callable[[], list] | None = None) -> _Spec:
    """Build a registry spec. `min`/`max` are convenience shortcuts for a
    numeric range validator on int/float types.

    `choices_fn` is an optional zero-argument callable that returns a list of
    ``{'value': ..., 'label': ...}`` dicts for a dropdown UI. It is called
    lazily inside ``as_dict()`` so it can query the DB safely. When present,
    the settings UI renders a ``<select>`` instead of a text input.
    """
    if validator is None and (min is not None or max is not None):
        validator = _range_validator(min, max)
    return _Spec(
        key=key, type=type_, group=group, label=label, help=help,
        validator=validator, min=min, max=max, choices_fn=choices_fn,
    )


def _llm_endpoint_choices() -> list:
    """Return ``[{value, label}, ...]`` for all enabled LLMConfig rows,
    ordered by sort_order then name. Called lazily from ``as_dict()``."""
    try:
        from app.models import LLMConfig
        rows = (LLMConfig.query
                .filter_by(enabled=True)
                .order_by(LLMConfig.sort_order, LLMConfig.name)
                .all())
        return [
            {
                'value': r.name,
                'label': f'{r.name} ({r.model_name})'
                         + (' · vision' if r.supports_vision else ''),
            }
            for r in rows
        ]
    except Exception:
        return []


REGISTRY: 'OrderedDict[str, _Spec]' = OrderedDict([
    # Dashboard
    ('QUESTIONS_PER_PAGE', _spec(
        'QUESTIONS_PER_PAGE', 'int', group='Dashboard',
        label='Questions per page',
        help='Default page size for question lists. Users can still override per session via the page-size dropdown.',
        min=5, max=200,
    )),

    # Markdown
    ('MD_MAX_SIZE_BYTES', _spec(
        'MD_MAX_SIZE_BYTES', 'int', group='Markdown',
        label='Max MD file size (bytes)',
        help='Hard cap on individual .md asset uploads. Base64-embedded images bloat this fast — default 5 MiB.',
        min=64 * 1024,
    )),

    # Word COM
    ('WORD_COM_TIMEOUT', _spec(
        'WORD_COM_TIMEOUT', 'int', group='Word COM',
        label='Per-job watchdog (seconds)',
        help='Kill the WINWORD process if a single Word call exceeds this. Not currently enforced strictly; reserved for future watchdog.',
        min=30, max=3600,
    )),
    ('WORD_COM_LOCK_TIMEOUT', _spec(
        'WORD_COM_LOCK_TIMEOUT', 'int', group='Word COM',
        label='Lock-acquire timeout (seconds)',
        help='Max wait when another generation is holding the Word COM lock. On timeout, the new job fails with a clear error.',
        min=10, max=7200,
    )),

    # Thumbnails
    ('DOC_THUMBNAIL_WIDTH', _spec(
        'DOC_THUMBNAIL_WIDTH', 'int', group='Thumbnails',
        label='Thumbnail width (px)',
        help='Render width of DOC asset first-page PNG thumbnails. ~A4 width at 96 DPI ≈ 1000 px.',
        min=200, max=4000,
    )),
    ('THUMBNAIL_TRANSPARENT', _spec(
        'THUMBNAIL_TRANSPARENT', 'bool', group='Thumbnails',
        label='Transparent background',
        help='Post-process the rendered PNG so the white page background becomes transparent. Antialiased text edges are kept smooth via a luminance-based alpha mask.',
    )),
    ('THUMBNAIL_WHITENESS_THRESHOLD', _spec(
        'THUMBNAIL_WHITENESS_THRESHOLD', 'int', group='Thumbnails',
        label='Whiteness threshold (0–255)',
        help='Pixels brighter than this are considered "white" when cropping trailing whitespace. Higher = more aggressive cropping.',
        min=0, max=255,
    )),
    ('THUMBNAIL_BOTTOM_PADDING_PX', _spec(
        'THUMBNAIL_BOTTOM_PADDING_PX', 'int', group='Thumbnails',
        label='Bottom padding (px)',
        help='Extra blank space kept below the content after auto-cropping. 0 hugs the content tightly; 24 leaves a small margin.',
        min=0, max=500,
    )),
    ('THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP', _spec(
        'THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP', 'bool', group='Thumbnails',
        label='Symmetric horizontal cropping',
        help=(
            "When ON, the left and right margins are cropped by the SAME "
            "amount — min(left_white_margin, right_white_margin). The content's "
            "relative position on the original A4 page is preserved, so "
            "asymmetric layouts (right-aligned text, indented content, "
            "left-justified equations with trailing whitespace) don't get "
            "their position collapsed by the bbox crop. "
            "Note: for content that's already centred on the page, this "
            "behaves identically to tight cropping (both margins are equal). "
            "When OFF (default), both sides are cropped tight to the content "
            "bounding box — short asymmetric questions look stretched when "
            "displayed in a card."
        ),
    )),
    ('THUMBNAIL_TEXT_AREA_CROP', _spec(
        'THUMBNAIL_TEXT_AREA_CROP', 'bool', group='Thumbnails',
        label='Crop to page text area',
        help=(
            "When ON (default), DOC / MD renders keep the full width between "
            "the page margins (page width minus the left and right margins "
            "Word reports) plus the padding, so every image from the same "
            "page setup has the same width and text scale. The crop widens "
            "only when content runs into a margin. Wins over symmetric "
            "cropping. When OFF, the symmetric / tight crop applies."
        ),
    )),

    # Batch image generation
    ('BATCH_IMG_DEFAULT_WIDTH', _spec(
        'BATCH_IMG_DEFAULT_WIDTH', 'int', group='Batch IMG Generation',
        label='Default render width (px)',
        help='Pre-fills the width field in the bulk "Generate IMG from DOC/MD" modal on Question Management.',
        min=200, max=4000,
    )),
    ('BATCH_IMG_DEFAULT_STITCH', _spec(
        'BATCH_IMG_DEFAULT_STITCH', 'bool', group='Batch IMG Generation',
        label='Stitch multi-page sources by default',
        help='When ON, the modal defaults to stitching all source pages vertically into one tall PNG. When OFF, it defaults to producing one PNG per source page (multi-part IMG).',
    )),

    # AI Tools
    ('AI_TOOLS_ENABLED', _spec(
        'AI_TOOLS_ENABLED', 'bool', group='AI Tools',
        label='Enable AI Tools',
        help='Master switch for the admin AI Tools (image proofreading + Markdown generation). When OFF, the AI Tools button and endpoints are disabled. Configure LLM endpoints on the dedicated LLM Endpoints page.',
    )),
    ('LLM_IMAGE_MAX_DIM', _spec(
        'LLM_IMAGE_MAX_DIM', 'int', group='AI Tools',
        label='Max image dimension sent to LLM (px)',
        help='Images are downscaled so their longest edge is at most this many pixels before being base64-encoded and sent to the model. Lower = cheaper/faster but less legible; 1600 is a good balance for exam scans.',
        min=256, max=4096,
    )),
    ('EXPLAIN_DEFAULT_LLM', _spec(
        'EXPLAIN_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Explain feature',
        help=(
            'LLM endpoint to use for the Explain tutor chat on the dashboard. '
            'Leave blank to auto-select the first enabled, vision-capable '
            'endpoint ordered by sort order then name. The chosen endpoint '
            'does not need to be vision-capable — text-only questions fall '
            'back to Markdown text automatically — but vision is required to '
            'explain image-based questions.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('AUTOTAG_DEFAULT_LLM', _spec(
        'AUTOTAG_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Auto-tag',
        help=(
            'LLM endpoint pre-selected for the Auto-tag operation (single-'
            'question and batch). Leave blank to auto-pick the first enabled '
            'vision-capable endpoint by sort order then name. Auto-tag sends '
            'rendered question images, so a vision-capable endpoint is required.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('MD_DEFAULT_LLM', _spec(
        'MD_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Markdown generation',
        help=(
            'LLM endpoint pre-selected for the Generate Markdown operation '
            '(per-slot and batch). Also used for the figure-bbox second pass '
            'when "embed image" is on. Leave blank to auto-pick the first '
            'enabled vision-capable endpoint.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('CHECK_DEFAULT_LLM', _spec(
        'CHECK_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Proofreading (Check)',
        help=(
            'LLM endpoint pre-selected for the Proofread / Quick check '
            'operation (per-slot and batch). Leave blank to auto-pick the '
            'first enabled vision-capable endpoint.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('SOLVEGEN_DEFAULT_LLM', _spec(
        'SOLVEGEN_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Solve generation',
        help=(
            'LLM endpoint pre-selected for generating ANS / SOL / Answer Text '
            'by having the model solve the question. Leave blank to auto-pick '
            'the first enabled vision-capable endpoint.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('SOLVECHECK_DEFAULT_LLM', _spec(
        'SOLVECHECK_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Solve checking',
        help=(
            'LLM endpoint pre-selected for checking ANS / SOL / Answer Text by '
            'having the model solve the question and compare the target. Leave '
            'blank to auto-pick the first enabled vision-capable endpoint.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('PDF_IMPORT_DEFAULT_LLM', _spec(
        'PDF_IMPORT_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for PDF Batch Import',
        help=(
            'LLM endpoint pre-selected for PDF Batch Import bounding-box '
            'detection. Leave blank to auto-pick the first enabled '
            'vision-capable endpoint. Per-page re-runs in the review UI '
            'honour this default too.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('PDF_PAPER_NAME_DEFAULT_LLM', _spec(
        'PDF_PAPER_NAME_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for PDF paper name',
        help=(
            'LLM endpoint for guessing the paper name from the first page '
            'when a PDF is chosen in PDF Batch Import. Leave blank to use '
            'the PDF Batch Import endpoint. The named endpoint must be '
            'enabled and vision-capable; otherwise the PDF Batch Import '
            'endpoint is used.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('SMART_IMPORT_DEFAULT_LLM', _spec(
        'SMART_IMPORT_DEFAULT_LLM', 'string', group='AI Tools',
        label='Default LLM for Smart Import structure inference',
        help=(
            'LLM endpoint used by the "Analyze with AI" assist on the Smart '
            'Import Folder-import page (infers folder-level defaults from the '
            'directory tree). This is a TEXT-only task, so a vision-capable '
            'endpoint is not required. Leave blank to auto-pick the first '
            'enabled endpoint by sort order then name.'
        ),
        choices_fn=_llm_endpoint_choices,
    )),
    ('LLM_CHAT_TIMEOUT_SECONDS', _spec(
        'LLM_CHAT_TIMEOUT_SECONDS', 'int', group='AI Tools',
        label='Interactive chat timeout (seconds)',
        help=(
            'How long to wait for the LLM to respond to an interactive chat '
            'request — the dashboard Explain tutor and the LLM Endpoints '
            'Chat console. Reasoning models (DeepSeek-R1, Gemma reasoning, '
            'QwQ, etc.) often think for several minutes before producing '
            'visible output, so this defaults much higher than the per-'
            'endpoint timeout (which still applies to fast batch ops like '
            'proofreading). Set to 0 to fall back to the endpoint\'s own '
            'timeout.'
        ),
        min=0, max=3600,
    )),
    ('LLM_REASONING_EFFORT_DEFAULT', _spec(
        'LLM_REASONING_EFFORT_DEFAULT', 'string', group='AI Tools',
        label='Default reasoning effort',
        help=(
            'Default reasoning effort for LLM endpoints that inherit reasoning '
            'settings (blank/inherit on the endpoint). Use off for legacy '
            'local servers; low/medium/high for OpenRouter GPT-5.5, Poe '
            'Responses, Claude Opus, etc. Endpoints with reasoning effort '
            'set to off never send reasoning params.'
        ),
        validator=_choice_validator('off', 'low', 'medium', 'high'),
    )),
    ('LLM_REASONING_SUMMARY_DEFAULT', _spec(
        'LLM_REASONING_SUMMARY_DEFAULT', 'string', group='AI Tools',
        label='Default reasoning summary',
        help=(
            'Default reasoning summary mode for Responses API endpoints that '
            'inherit. auto exposes chain-of-thought in the reasoning channel; '
            'none omits it. Chat Completions endpoints ignore this.'
        ),
        validator=_choice_validator('auto', 'none'),
    )),

    # PDF Batch Import
    ('PDF_IMPORT_RASTER_WIDTH', _spec(
        'PDF_IMPORT_RASTER_WIDTH', 'int', group='PDF Import',
        label='PDF page raster width (px)',
        help='Width that uploaded PDF pages are rasterised to. Per-question crops are cut from these high-res page images (the copy sent to the LLM is downscaled separately to "Max image dimension sent to LLM"). Higher = sharper crops but larger temp files; 1700 suits A4 exam papers.',
        min=600, max=4000,
    )),
    ('PDF_IMPORT_RASTER_WORKERS', _spec(
        'PDF_IMPORT_RASTER_WORKERS', 'int', group='PDF Import',
        label='PDF page raster parallel workers',
        help='How many PDF pages the "Load PDF" step rasterises concurrently. Page rendering (PyMuPDF) and image filters (deskew / brightness / B&W) are CPU-bound and independent per page, so this fans staging across CPU cores and is the main lever on load time for multi-page papers. The value is capped by the machine\'s CPU count at runtime. 1 = sequential (old behaviour). Detection (the LLM step) has its own separate parallelism.',
        min=1, max=32,
    )),
    ('PDF_IMPORT_LLM_TIMEOUT_SECONDS', _spec(
        'PDF_IMPORT_LLM_TIMEOUT_SECONDS', 'int', group='PDF Import',
        label='LLM timeout for PDF import calls (seconds)',
        help='How long one PDF import model call may take before it is abandoned: detecting the questions on a page, splitting a question into parts (also the Split tool\'s Auto-detect) and the paper-name guess. A page that times out during detection is retried once, then shown as "detection failed — Re-run". A page Re-run waits for this or the endpoint\'s own timeout, whichever is longer. Replaces the endpoint\'s own timeout for these calls only (other features keep it); the AI agent\'s outline and verify calls also keep the endpoint\'s timeout. 0 = use the endpoint\'s timeout. Default 60.',
        min=0, max=600,
    )),
    ('PDF_IMPORT_COORD_ORDER', _spec(
        'PDF_IMPORT_COORD_ORDER', 'string', group='PDF Import',
        label='Bounding-box coordinate order',
        help='Axis order the vision model uses for detected boxes. "xyxy" = [x1,y1,x2,y2] (Qwen and most models). "yxyx" = [y1,x1,y2,x2] (Gemma / Gemini / PaliGemma family — they put the vertical coordinate first). If detected boxes are shifted or rotated relative to the real questions, flip this. The number range (0–1, 0–1000, or pixels) is auto-detected; only the axis order needs setting.',
        validator=_choice_validator('xyxy', 'yxyx'),
    )),
    ('PDF_IMPORT_DESKEW_DEFAULT', _spec(
        'PDF_IMPORT_DESKEW_DEFAULT', 'bool', group='PDF Import',
        label='Auto-deskew scans by default',
        help='Whether the "Auto-deskew scans" checkbox in PDF Import Setup starts ticked. Deskew straightens skewed/rotated scanned pages during staging (projection-profile angle search, NumPy required). Users can still toggle it per run.',
    )),
    ('PDF_IMPORT_DEFAULT_METHOD', _spec(
        'PDF_IMPORT_DEFAULT_METHOD', 'string', group='PDF Import',
        label='Default detection method',
        help='Detection method pre-selected in PDF Import Setup. "llm" = the model draws boxes (works without NumPy). "cv" = classical computer vision finds question numbers and boxes with no model call (needs NumPy; optional local Tesseract). Low-confidence CV pages stay as drawn until you choose to re-detect them with the LLM. Users can change the method per run and per page.',
        validator=_choice_validator('llm', 'cv'),
    )),
    ('PDF_IMPORT_CROP_PAD_PCT', _spec(
        'PDF_IMPORT_CROP_PAD_PCT', 'float', group='PDF Import',
        label='Crop safety margin (% of page)',
        help='Extra margin added around every detected box before the final crop, as a percentage of the page size. Larger = safer (less chance of clipping the question or a figure at the box edge). The automatic white-margin trim still removes excess blank space afterwards, so a bigger value mainly recovers content near the edges rather than padding the image with whitespace. Default 0.6.',
        min=0.0, max=10.0,
    )),
    ('PDF_IMPORT_REFINE_GROW_PCT', _spec(
        'PDF_IMPORT_REFINE_GROW_PCT', 'float', group='PDF Import',
        label='CV detection: ink-snap grow (% of page)',
        help='For classical CV detection: how far (% of page) a question box may grow while its edges snap to printed ink. The search stops at the next question start. Larger recovers a marks line or a figure just outside the ink; too large can pull in a footer. Default 3.5.',
        min=0.0, max=20.0,
    )),
    ('PDF_IMPORT_ASSIST_PAD_PCT', _spec(
        'PDF_IMPORT_ASSIST_PAD_PCT', 'float', group='PDF Import',
        label='CV detection: content pad (% of page)',
        help='For classical CV detection: padding kept around the snapped ink (% of page). A small value hugs the content. Default 0.6.',
        min=0.0, max=10.0,
    )),
    ('PDF_IMPORT_CV_LOW_CONFIDENCE', _spec(
        'PDF_IMPORT_CV_LOW_CONFIDENCE', 'float', group='PDF Import',
        label='CV low-confidence threshold',
        help='A classical-CV page (or any question on it) at or below this score, from 0 to 1, is marked low-confidence. PDF Import then offers an LLM re-detect for those pages and does not call the model unless you accept. Default 0.55.',
        min=0.05, max=0.95,
    )),
    ('PDF_IMPORT_TRIM_WHITE_DEFAULT', _spec(
        'PDF_IMPORT_TRIM_WHITE_DEFAULT', 'bool', group='PDF Import',
        label='Trim whitespace on import by default',
        help='Whether the "Trim whitespace" checkbox in PDF Import starts ticked. When ON, each imported crop is tightened to its non-white content — trailing blank answer space and loose left/right margins are removed (good for DSE papers). When OFF, the crop respects the selected bounding box exactly (only the crop safety margin is applied), so any margin you deliberately leave in the box is kept. Users can toggle it per run. Default OFF.',
    )),
    ('PDF_IMPORT_WIDTH_MODE_DEFAULT', _spec(
        'PDF_IMPORT_WIDTH_MODE_DEFAULT', 'string', group='PDF Import',
        label='Default crop width mode',
        help='Initial value of the "Crop width" control in PDF Import Step 2. "auto" = pages with a detected printed frame (the rectangle on DSE answer books) take their left/right edges from it; frameless pages (e.g. multiple-choice papers) share the widest box\'s width, each box keeping its own left edge. "uniform" = that shared width everywhere, ignoring frames. "model" = keep the model\'s own horizontal extents. Users can change it per run; generic extraction always starts on "model". Default auto.',
        validator=_choice_validator('auto', 'uniform', 'model'),
    )),
    ('PDF_IMPORT_FRAME_INSET_PCT', _spec(
        'PDF_IMPORT_FRAME_INSET_PCT', 'float', group='PDF Import',
        label='Frame inset (% of page width)',
        help='Distance inside the detected frame rails at which snapped boxes start/end, so the printed rule line and residual skew are excluded from crops.',
        min=0.0, max=5.0,
    )),
    ('PDF_IMPORT_FRAME_NORMALISE_WIDTH', _spec(
        'PDF_IMPORT_FRAME_NORMALISE_WIDTH', 'bool', group='PDF Import',
        label='Normalise crop width to the paper\'s frame',
        help='On commit, frame-snapped crops are resampled so every crop of the paper shares one pixel width (the median frame width), hiding per-page scan stretch/compression.',
    )),
    ('PDF_AGENT_OUTLINE_BATCH_PAGES', _spec(
        'PDF_AGENT_OUTLINE_BATCH_PAGES', 'int', group='PDF Import',
        label='AI agent: pages per outline call',
        help='How many page thumbnails the PDF import agent sends in one "read the whole paper" call. Larger batches give the model more context per call (better multi-page question tracking) but cost more tokens per request and can exceed small context windows. 6 suits most endpoints.',
        min=1, max=20,
    )),
    ('PDF_AGENT_THUMB_MAX_DIM', _spec(
        'PDF_AGENT_THUMB_MAX_DIM', 'int', group='PDF Import',
        label='AI agent: outline thumbnail size (px)',
        help='Long-edge size of the page thumbnails used by the agent\'s outline stage. The outline only needs to read question numbers and part labels, so this can be much smaller than "Max image dimension sent to LLM" (which detection and verification still use). Default 900.',
        min=400, max=2000,
    )),
    ('PDF_AGENT_MAX_REPAIR_ROUNDS', _spec(
        'PDF_AGENT_MAX_REPAIR_ROUNDS', 'int', group='PDF Import',
        label='AI agent: max repair rounds per question',
        help='After segmenting a question into parts the agent re-draws the boxes on the crop and asks the model to check them. Each round applies the suggested fixes and re-checks. 0 disables the visual check; 2 is a good balance of accuracy and cost. Unresolved issues go to the attention list.',
        min=0, max=5,
    )),
    ('PDF_AGENT_MAX_LLM_CALLS', _spec(
        'PDF_AGENT_MAX_LLM_CALLS', 'int', group='PDF Import',
        label='AI agent: LLM call budget per run',
        help='Hard cap on model calls for one agent run (outline + page detection + part split + verification + repairs). When the budget is used up the remaining stages are skipped and flagged in the attention list rather than silently continuing. A 12-page paper with 8 questions typically needs 40-60 calls.',
        min=10, max=2000,
    )),

    # Toolbox (PDF Tool)
    ('TOOLBOX_DEFAULT_DPI', _spec(
        'TOOLBOX_DEFAULT_DPI', 'int', group='Toolbox',
        label='PDF Tool default resolution (DPI)',
        help='Default resolution pre-selected in the Toolbox PDF Tool "Process & add" step, used to rasterise pages for export and any image processing. DPI is page-size independent, so it gives predictable quality for both A4 and A3 (200 DPI → A4 ≈ 1654 px wide, A3 ≈ 2339 px). 150 = draft/screen, 200 = normal (recommended), 300 = print. Pages that only need lossless ops (crop / 90° rotate) stay vector regardless. Users can change it per batch.',
        min=72, max=600,
    )),
    ('TOOLBOX_OCR_DPI', _spec(
        'TOOLBOX_OCR_DPI', 'int', group='Toolbox',
        label='PDF Tool OCR resolution (DPI)',
        help='Resolution used to rasterise pages for Tesseract OCR in the PDF Tool\'s Find & Mark (scanned-page keyword search). Higher recognises small print better but is slower. 300 is a good default; 400 for dense or low-quality scans. Requires a local Tesseract install (auto-detected, or TESSERACT_CMD in .env).',
        min=72, max=600,
    )),
    ('TOOLBOX_OCR_WORKERS', _spec(
        'TOOLBOX_OCR_WORKERS', 'int', group='Toolbox',
        label='PDF Tool Find & Mark parallel workers',
        help='How many pages the PDF Tool\'s Find & Mark extracts/OCRs concurrently when "Parallel" is ticked. Tesseract runs as a subprocess, so this scales OCR across CPU cores; the value is capped by the machine\'s CPU count at runtime. 1 disables parallelism. Cross-page phrase matching still runs once after all pages are scanned, so results are unaffected.',
        min=1, max=32,
    )),
    ('TOOLBOX_OCR_AUTO_ORIENT', _spec(
        'TOOLBOX_OCR_AUTO_ORIENT', 'bool', group='Toolbox',
        label='PDF Tool OCR auto-orientation',
        help='When ON, a page whose upright OCR pass finds little text is re-OCR\'d at 90/180/270° and the best orientation wins (its boxes are mapped back so highlights land correctly). Fixes sideways/rotated scans not matching. Adds up to 3 extra OCR passes on sparse or rotated pages only; normal upright text pages do a single pass.',
    )),
    ('TOOLBOX_SESSION_RETENTION_HOURS', _spec(
        'TOOLBOX_SESSION_RETENTION_HOURS', 'int', group='Toolbox',
        label='PDF Tool session retention (hours)',
        help='How long to keep staging sessions on disk before they are automatically purged. Sessions within this window are shown in the "Restore session" list. Increase if you want to resume work from a previous day; decrease to save disk space. Default 48 h.',
        min=1, max=720,
    )),

    # Markup
    ('MARKUP_NORMALIZED_MAX_DIM', _spec(
        'MARKUP_NORMALIZED_MAX_DIM', 'int', group='Markup',
        label='Import normalize size (world units)',
        help=(
            'When an image is imported into Markup, its longest edge is scaled to '
            'this many canvas world units regardless of source pixel resolution. '
            'Larger values make imports appear bigger at the default fit zoom and '
            'increase default pen/highlighter sizes; smaller values do the opposite. '
            'Default 2400.'
        ),
        min=400, max=8000,
    )),

    # SMS sign-in (docs/modules/sms-sso.md). Trust anchors are not settings:
    # they live in the trust list (super admin) or the env-only bootstrap file.
    ('SMS_SSO_ENABLED', _spec(
        'SMS_SSO_ENABLED', 'bool', group='SMS sign-in',
        label='SMS sign-in',
        help='Allow signing in from the school SMS (/sso/sms) and count SMS-sourced levels. Also needs PUBLIC_ORIGIN in .env and a pinned key for the live issuer. Off: the SMS routes answer 404 and only local grants count.',
    )),
    ('SMS_LOGIN_BUTTON_ENABLED', _spec(
        'SMS_LOGIN_BUTTON_ENABLED', 'bool', group='SMS sign-in',
        label='Show Sign in with SMS on the login page',
        help='Show the Sign in with SMS button on the OQB login page. Off: staff open OQB from inside the SMS instead. Opening OQB from the SMS (/sso/sms), linking and account creation work either way.',
    )),
    ('SMS_JIT_ENABLED', _spec(
        'SMS_JIT_ENABLED', 'bool', group='SMS sign-in',
        label='Create accounts for unlinked SMS staff',
        help='When an SMS user with no linked OQB account signs in from the live SMS, create a password-less OQB account for them. Turn on only after existing teachers are linked. Never applies to the workshop SMS.',
    )),
    ('SMS_FEED_ENABLED', _spec(
        'SMS_FEED_ENABLED', 'bool', group='SMS sign-in',
        label='Accept the SMS directory feed',
        help='Accept staff snapshots pushed by the live SMS (POST /api/sms/directory): roster, subject catalogue, level updates, deactivations. Off: the endpoint answers 404.',
    )),
    ('SMS_FEED_BRAKE_MIN', _spec(
        'SMS_FEED_BRAKE_MIN', 'int', group='SMS sign-in',
        label='Feed safety brake: minimum deactivations',
        help='A snapshot that would deactivate more than the larger of this number and the percentage below of linked accounts is held for a super admin to approve. Default 5.',
        min=1, max=10000,
    )),
    ('SMS_FEED_BRAKE_PCT', _spec(
        'SMS_FEED_BRAKE_PCT', 'int', group='SMS sign-in',
        label='Feed safety brake: percent of linked accounts',
        help='Percentage of linked accounts a single snapshot may deactivate before it is held. Default 10.',
        min=1, max=100,
    )),
    ('SMS_EMBED_ENABLED', _spec(
        'SMS_EMBED_ENABLED', 'bool', group='SMS sign-in',
        label='Allow SMS to show OQB inside its page',
        help='Let the school SMS (and the workshop SMS while its test window is open) show OQB in a frame. Sign-in cookies then become SameSite=None; Secure; Partitioned, so OQB must be served over HTTPS. Off: no site may frame OQB.',
    )),

    # Sign-in and sessions (docs/modules/sms-sso.md, ADR-018)
    ('CSRF_MODE', _spec(
        'CSRF_MODE', 'string', group='Sign-in and sessions',
        label='CSRF protection mode',
        help='"enforce" refuses any form post or API change that lacks the page\'s security token. "report" only logs csrf_failed with the page address and lets the request through; use it for the first days of a deployment, then switch back to enforce.',
        validator=_choice_validator('enforce', 'report'),
    )),
    ('PASSWORD_SESSION_LIMITS', _spec(
        'PASSWORD_SESSION_LIMITS', 'bool', group='Sign-in and sessions',
        label='Time limits for password sessions',
        help='Password sign-ins without "Remember me" end after 12 hours, or after 2 hours without activity (the same limits as SMS sign-ins, which always apply). Off: they last until the browser is closed.',
    )),
    ('PASSWORD_REMEMBER_DAYS', _spec(
        'PASSWORD_REMEMBER_DAYS', 'int', group='Sign-in and sessions',
        label='Remember me (days)',
        help='How long "Remember me" keeps an OQB password account signed in. Never offered to accounts linked to SMS. 0 hides the option. Default 30, at most 30.',
        min=0, max=30,
    )),

    # Agent endpoint (docs/modules/agent-mcp.md, ADR-021). The token itself
    # is AGENT_API_TOKEN in .env, never a setting.
    ('AGENT_MCP_ENABLED', _spec(
        'AGENT_MCP_ENABLED', 'bool', group='AI agent',
        label='Agent endpoint (/mcp)',
        help='Let an AI agent use OQB through the MCP endpoint POST /mcp: read questions and images, answer requests, create review lists and make library changes. Also needs AGENT_API_TOKEN in .env. Off: the endpoint answers 404.',
    )),
    ('AGENT_MCP_ALLOWED_IPS', _spec(
        'AGENT_MCP_ALLOWED_IPS', 'string', group='AI agent',
        label='Agent endpoint: allowed addresses',
        help='Comma-separated client IP addresses or networks (e.g. 192.168.1.0/24) that may call /mcp; * allows any address. Default 127.0.0.1,::1 (this computer only).',
        validator=_ip_list_validator,
    )),
    ('AGENT_DEFAULT_NAME', _spec(
        'AGENT_DEFAULT_NAME', 'string', group='AI agent',
        label='Agent display name',
        help='Name shown on agent replies and review lists when the agent does not send its own name. Default "AI agent".',
    )),

    # Requests and Review (docs/modules/requests.md, docs/modules/review.md)
    ('REQUESTS_ENABLED', _spec(
        'REQUESTS_ENABLED', 'bool', group='Requests and Review',
        label='Issue reports (Requests)',
        help='Let users report problems with questions or the app, with text and attachments, and talk with admins and the AI agent in a thread. Off: the Requests pages answer 404 and the Report buttons are hidden.',
    )),
    ('REQUESTS_MIN_REPORT_LEVEL', _spec(
        'REQUESTS_MIN_REPORT_LEVEL', 'string', group='Requests and Review',
        label='Who can report issues',
        help='Lowest access level on a subject that may open a report: viewer, user or admin. General reports (no question) need this level on at least one subject. Default user.',
        validator=_choice_validator('viewer', 'user', 'admin'),
    )),
    ('REQUESTS_MAX_ATTACHMENT_MB', _spec(
        'REQUESTS_MAX_ATTACHMENT_MB', 'int', group='Requests and Review',
        label='Largest attachment (MB)',
        help='Largest single file that can be attached to a request message. Default 20.',
        min=1, max=200,
    )),
    ('REQUESTS_MAX_ATTACHMENTS_PER_MESSAGE', _spec(
        'REQUESTS_MAX_ATTACHMENTS_PER_MESSAGE', 'int', group='Requests and Review',
        label='Attachments per message',
        help='Most files one request message can carry. Default 10.',
        min=1, max=50,
    )),

    # Chat links (docs/modules/chat-links.md, standalone)
    ('CHAT_LINKS_ENABLED', _spec(
        'CHAT_LINKS_ENABLED', 'bool', group='Chat links',
        label='Chat links',
        help='Let super admins publish pre-defined prompt chats at /chat/<code> and share them by link or QR code. Off: the Chat Links pages and every /chat link answer 404.',
    )),
    ('CHAT_LINKS_RATE_LIMIT_PER_MINUTE', _spec(
        'CHAT_LINKS_RATE_LIMIT_PER_MINUTE', 'int', group='Chat links',
        label='Chat link messages per minute (per address)',
        help='Most chat-link messages one client address may send per minute, across all links. Protects the LLM budget when a link is public. Default 10.',
        min=1, max=600,
    )),
    ('CHAT_LINKS_MAX_TURNS_PER_SESSION', _spec(
        'CHAT_LINKS_MAX_TURNS_PER_SESSION', 'int', group='Chat links',
        label='Chat link messages per chat (hard cap)',
        help='Most messages a person can send in one chat, even when the link allows unlimited replies. Default 50.',
        min=1, max=1000,
    )),
    ('CHAT_LINKS_UNSAVED_RETENTION_DAYS', _spec(
        'CHAT_LINKS_UNSAVED_RETENTION_DAYS', 'int', group='Chat links',
        label='Keep unsaved chats for (days)',
        help='For links with "Save chats" off, the server still keeps each chat so its reply limit holds and it can be resumed. Its messages and images are deleted after this many days without activity. Default 7.',
        min=1, max=365,
    )),
])


# ---------------------------------------------------------------------------
# Bootstrap defaults captured from app.config at first load.
# Used by reset() to restore the .env/Config default after a DB row is removed.
# ---------------------------------------------------------------------------
_BOOTSTRAP_DEFAULTS: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def coerce(key: str, raw_value: Any) -> Any:
    """Parse a raw value (str / int / bool / float) into the registry type
    for `key` and run its validator. Raises ValueError on invalid input.

    Public-side helper so the admin route can use the same validation that
    `set()` would apply, without committing anything.
    """
    spec = REGISTRY.get(key)
    if not spec:
        raise KeyError(f'Unknown setting key: {key}')
    coercer = _COERCERS[spec['type']]
    parsed = coercer(raw_value)
    validator = spec.get('validator')
    if validator:
        validator(parsed)
    return parsed


def load_all(app) -> None:
    """Bootstrap pass — called once from create_app() after `db.init_app(app)`.

    1. Snapshot each REGISTRY key's current `app.config` value into
       `_BOOTSTRAP_DEFAULTS` (so reset() can restore the .env default).
    2. Read every row from `system_settings` and overwrite `app.config[key]`
       with the parsed DB value.

    Robust against the case where the table doesn't exist yet (fresh DB
    before `init_db.py` runs) — those errors are swallowed and the bootstrap
    defaults remain authoritative.
    """
    # Step 1: capture bootstrap defaults from the live app.config.
    for key in REGISTRY:
        if key in app.config:
            _BOOTSTRAP_DEFAULTS[key] = app.config[key]
        else:
            _BOOTSTRAP_DEFAULTS[key] = None

    # Step 2: load DB overrides, if the table exists.
    from app import db
    from app.models import SystemSetting

    try:
        with app.app_context():
            rows = SystemSetting.query.all()
            for row in rows:
                if row.key not in REGISTRY:
                    logger.warning('SystemSetting row %r is unknown; ignored', row.key)
                    continue
                try:
                    raw = json.loads(row.value)
                except (ValueError, TypeError):
                    logger.warning('SystemSetting %r has malformed JSON value %r; using bootstrap default', row.key, row.value)
                    continue
                try:
                    parsed = coerce(row.key, raw)
                except (ValueError, KeyError) as e:
                    logger.warning('SystemSetting %r failed validation (%s); using bootstrap default', row.key, e)
                    continue
                app.config[row.key] = parsed
                logger.info('SystemSetting loaded: %s = %r', row.key, parsed)
    except SQLAlchemyError as e:
        logger.warning('Could not load system_settings (table missing?): %s', e)
        # silently use bootstrap defaults — table will be created by init_db.py


def get(key: str) -> Any:
    """Read the live value of a setting. Equivalent to `current_app.config.get`."""
    from flask import current_app
    return current_app.config.get(key)


def set_value(key: str, raw_value: Any, user_id: int | None = None) -> Any:
    """Validate, persist (upsert into `system_settings`), and mirror to
    `app.config`. Returns the parsed value.

    Raises ValueError / KeyError on invalid input; the caller maps these
    to a 400 response.
    """
    from flask import current_app
    from app import db
    from app.models import SystemSetting

    parsed = coerce(key, raw_value)
    encoded = json.dumps(parsed)

    row = SystemSetting.query.get(key)
    if row is None:
        row = SystemSetting(key=key, value=encoded, updated_by=user_id)
        db.session.add(row)
    else:
        row.value = encoded
        row.updated_by = user_id
    db.session.commit()

    # Mirror to app.config so subsequent reads see the new value immediately.
    current_app.config[key] = parsed
    logger.info('SystemSetting saved: %s = %r (by user %s)', key, parsed, user_id)
    return parsed


def reset(key: str, user_id: int | None = None) -> Any:
    """Delete the DB row for `key` (if any) and restore `app.config[key]`
    to the bootstrap default captured at startup. Returns the restored
    default value."""
    from flask import current_app
    from app import db
    from app.models import SystemSetting

    if key not in REGISTRY:
        raise KeyError(f'Unknown setting key: {key}')

    row = SystemSetting.query.get(key)
    if row is not None:
        db.session.delete(row)
        db.session.commit()

    default = _BOOTSTRAP_DEFAULTS.get(key)
    if default is None:
        # No .env default either — drop from app.config too so consumers
        # can fall back to their own hardcoded defaults.
        current_app.config.pop(key, None)
    else:
        current_app.config[key] = default
    logger.info('SystemSetting reset to default: %s = %r (by user %s)', key, default, user_id)
    return default


def as_dict() -> dict:
    """Return a JSON-friendly snapshot for the admin UI:

        {
          'groups': ['Dashboard', 'Markdown', ...],
          'registry': {
            'KEY': {key, type, group, label, help, min?, max?,
                    value, default, has_override},
            ...
          }
        }

    `value` is the live `app.config` value; `default` is the bootstrap value
    captured at startup; `has_override` is True when a DB row exists.
    """
    from flask import current_app
    from app.models import SystemSetting

    overrides = {row.key for row in SystemSetting.query.all()}
    out_registry = {}
    groups = []
    for key, spec in REGISTRY.items():
        if spec['group'] not in groups:
            groups.append(spec['group'])
        choices_fn = spec.get('choices_fn')
        choices = None
        if choices_fn is not None:
            try:
                choices = choices_fn()
            except Exception:
                choices = []
        out_registry[key] = {
            'key': key,
            'type': spec['type'],
            'group': spec['group'],
            'label': spec['label'],
            'help': spec.get('help', ''),
            'min': spec.get('min'),
            'max': spec.get('max'),
            'choices': choices,
            'value': current_app.config.get(key, _BOOTSTRAP_DEFAULTS.get(key)),
            'default': _BOOTSTRAP_DEFAULTS.get(key),
            'has_override': key in overrides,
        }
    return {'groups': groups, 'registry': out_registry}
