"""
Configuration settings for the Flask application
"""
import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote_plus
from dotenv import load_dotenv

# Always load .env from the project root (not the process cwd — Flask's debug
# reloader can start workers with a different working directory).
# override=True ensures .env wins over empty DB_* vars left in the shell env.
ENV_PATH = Path(__file__).resolve().parent.parent / '.env'
load_dotenv(ENV_PATH, override=True)


def build_database_uri() -> str:
    """Build the SQLAlchemy URI from current os.environ (after load_dotenv)."""
    user = os.getenv('DB_USER', 'root')
    password = os.getenv('DB_PASSWORD', '')
    host = os.getenv('DB_HOST', 'localhost')
    name = os.getenv('DB_NAME', 'oqb2')
    return (
        f"mysql+pymysql://{quote_plus(user)}:{quote_plus(password)}"
        f"@{host}/{name}?charset=utf8mb4"
    )


class Config:
    """Base configuration class"""
    
    # Flask settings
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')
    # Cookies `oqb_session` / `oqb_remember`: HttpOnly, SameSite=Lax (None +
    # Secure + Partitioned while SMS_EMBED_ENABLED). app/web_security.py sets
    # the names and flags at boot (docs/modules/sms-sso.md, ADR-018).
    SESSION_COOKIE_NAME = 'oqb_session'
    REMEMBER_COOKIE_NAME = 'oqb_remember'
    REMEMBER_COOKIE_DURATION = timedelta(days=30)  # each login passes its own duration
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    # Env-only. auto = Secure when PUBLIC_ORIGIN is https://; true / false
    # force it (false only while LAN clients still use plain http).
    SESSION_COOKIE_SECURE_MODE = os.getenv('SESSION_COOKIE_SECURE', 'auto').strip().lower()
    # [tunable] enforce = refuse a POST/PUT/PATCH/DELETE without the CSRF
    # token; report = log `csrf_failed` and let it through (rollout only).
    CSRF_MODE = os.getenv('CSRF_MODE', 'enforce').strip().lower()
    # [tunable] Password sessions without remember-me end after 12 h, or 2 h idle.
    PASSWORD_SESSION_LIMITS = os.getenv('PASSWORD_SESSION_LIMITS', '1').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Remember-me lifetime for unlinked password accounts (0-30; 0 = off).
    PASSWORD_REMEMBER_DAYS = int(os.getenv('PASSWORD_REMEMBER_DAYS', '30') or 0)
    # None → trust private/loopback/link-local peers for X-Real-IP and
    # X-Forwarded-For. A comma list pins the reverse proxy. An empty value
    # trusts nobody (every internet client then shares the proxy's address).
    TRUSTED_PROXIES = (
        None if os.getenv('TRUSTED_PROXIES') is None
        else tuple(p.strip() for p in os.getenv('TRUSTED_PROXIES', '').split(',') if p.strip())
    )
    
    # ---- SMS sign-in (docs/modules/sms-sso.md, docs/core/06) -------------
    # Env-only. production / staging / test / dev; anything else = production.
    # Contract-test issuers (*.invalid) are only ever trusted outside production.
    OQB_ENVIRONMENT = os.getenv('OQB_ENVIRONMENT', 'production').strip().lower()
    # JSON trust list replacing the DB list; honoured only outside production.
    SMS_TRUST_BOOTSTRAP_FILE = os.getenv('SMS_TRUST_BOOTSTRAP_FILE', '').strip()
    # Public origin users reach OQB at (scheme://host[:port]); the SSO token
    # POST requires Origin == this. Empty = SMS sign-in off.
    PUBLIC_ORIGIN = os.getenv('PUBLIC_ORIGIN', '').strip()
    # Reverse-proxy hops to trust for X-Forwarded-For/Proto/Host/Port (ProxyFix).
    PROXY_FIX_HOPS = int(os.getenv('PROXY_FIX_HOPS', '0') or 0)
    # [tunable] Master switch for /sso/* and SMS-sourced levels.
    SMS_SSO_ENABLED = os.getenv('SMS_SSO_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Show "Sign in with SMS" on /login. Off: staff open OQB from the SMS.
    SMS_LOGIN_BUTTON_ENABLED = os.getenv('SMS_LOGIN_BUTTON_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Create accounts for unlinked SMS staff (primary issuer only).
    SMS_JIT_ENABLED = os.getenv('SMS_JIT_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Accept directory snapshots on POST /api/sms/directory.
    SMS_FEED_ENABLED = os.getenv('SMS_FEED_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Safety brake: hold a snapshot that would deactivate more than
    # max(BRAKE_MIN, ceil(BRAKE_PCT% of linked users)).
    SMS_FEED_BRAKE_MIN = int(os.getenv('SMS_FEED_BRAKE_MIN', '5'))
    SMS_FEED_BRAKE_PCT = int(os.getenv('SMS_FEED_BRAKE_PCT', '10'))
    # [tunable] Let the SMS frame OQB (frame-ancestors = the SMS hosts; cookies
    # SameSite=None; Secure; Partitioned). Needs HTTPS.
    SMS_EMBED_ENABLED = os.getenv('SMS_EMBED_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')

    # ---- Agent endpoint, Requests and Review (docs/modules/agent-mcp.md) --
    # Env-only secret. Bearer token an AI agent sends to POST /mcp. Empty =
    # the endpoint answers 404 even when AGENT_MCP_ENABLED is on.
    AGENT_API_TOKEN = os.getenv('AGENT_API_TOKEN', '').strip()
    # [tunable] Master switch for POST /mcp.
    AGENT_MCP_ENABLED = os.getenv('AGENT_MCP_ENABLED', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Client addresses allowed to call /mcp (comma list of IPs or
    # CIDR networks; * = any). Default: this computer only.
    AGENT_MCP_ALLOWED_IPS = os.getenv('AGENT_MCP_ALLOWED_IPS', '127.0.0.1,::1').strip()
    # [tunable] Name shown on agent messages when the agent sends none.
    AGENT_DEFAULT_NAME = os.getenv('AGENT_DEFAULT_NAME', 'AI agent').strip() or 'AI agent'
    # Env-only (the URL may embed a capability token). Agent wake webhook:
    # POSTed when a person's action puts a request in the agent queue
    # (app/agent_wake.py). Empty = off. HTTPS, or http to localhost.
    AGENT_WAKE_WEBHOOK_URL = os.getenv('AGENT_WAKE_WEBHOOK_URL', '').strip()
    # Env-only secret, sent as "Authorization: Bearer" and "X-Webhook-Secret".
    AGENT_WAKE_WEBHOOK_SECRET = os.getenv('AGENT_WAKE_WEBHOOK_SECRET', '').strip()
    # [tunable] Issue reports (Requests) on / off.
    REQUESTS_ENABLED = os.getenv('REQUESTS_ENABLED', '1').strip().lower() in ('1', 'true', 'yes', 'on')
    # [tunable] Lowest subject level that may open a report: viewer / user / admin.
    REQUESTS_MIN_REPORT_LEVEL = os.getenv('REQUESTS_MIN_REPORT_LEVEL', 'user').strip().lower()
    # [tunable] Attachment limits per file (MB) and per message.
    REQUESTS_MAX_ATTACHMENT_MB = int(os.getenv('REQUESTS_MAX_ATTACHMENT_MB', '20'))
    REQUESTS_MAX_ATTACHMENTS_PER_MESSAGE = int(os.getenv('REQUESTS_MAX_ATTACHMENTS_PER_MESSAGE', '10'))
    # [tunable] Chat links (docs/modules/chat-links.md): on / off, messages
    # per minute per client address, hard cap per chat, unsaved retention.
    CHAT_LINKS_ENABLED = os.getenv('CHAT_LINKS_ENABLED', '1').strip().lower() in ('1', 'true', 'yes', 'on')
    CHAT_LINKS_RATE_LIMIT_PER_MINUTE = int(os.getenv('CHAT_LINKS_RATE_LIMIT_PER_MINUTE', '10'))
    CHAT_LINKS_MAX_TURNS_PER_SESSION = int(os.getenv('CHAT_LINKS_MAX_TURNS_PER_SESSION', '50'))
    CHAT_LINKS_UNSAVED_RETENTION_DAYS = int(os.getenv('CHAT_LINKS_UNSAVED_RETENTION_DAYS', '7'))

    # Database settings
    DB_HOST = os.getenv('DB_HOST', 'localhost')
    DB_USER = os.getenv('DB_USER', 'root')
    DB_PASSWORD = os.getenv('DB_PASSWORD', '')
    DB_NAME = os.getenv('DB_NAME', 'oqb2')
    
    # SQLAlchemy settings
    SQLALCHEMY_DATABASE_URI = build_database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
    }
    
    # Application paths
    # SOURCE_PATH holds the question-bank assets (images / DOC / MD). It is the
    # canonical, read-mostly library and is unchanged by the storage refactor.
    SOURCE_PATH = os.getenv('SOURCE_PATH', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'Source'))

    # ---- Unified Storage tree (Shared / System / User) -------------------
    # STORAGE_PATH is the parent of three sibling roots. Each child is
    # overridable independently via its own env var, but by default they all
    # live under STORAGE_PATH so a deployment only needs to set STORAGE_PATH
    # (e.g. STORAGE_PATH=Q:\Storage beside SOURCE_PATH=Q:\Source).
    #   Shared  — per-subject shared files (replaces the old flat Source_PDF);
    #             role-gated subfolder per subject.
    #   System  — server-internal caches/temp: DOC thumbnails, PDF import +
    #             Toolbox staging.
    #   User    — per-user home folders, each with a `generated/` subfolder for
    #             that user's generated documents.
    STORAGE_PATH = os.getenv('STORAGE_PATH', os.path.join(os.path.dirname(SOURCE_PATH), 'Storage'))
    SHARED_PATH = os.getenv('SHARED_PATH', os.path.join(STORAGE_PATH, 'Shared'))
    SYSTEM_PATH = os.getenv('SYSTEM_PATH', os.path.join(STORAGE_PATH, 'System'))
    USER_PATH = os.getenv('USER_PATH', os.path.join(STORAGE_PATH, 'User'))
    # Requests — attachments of issue reports, one folder per request
    # (permanent, unlike System/). Served only through /requests routes.
    REQUESTS_PATH = os.getenv('REQUESTS_PATH', os.path.join(STORAGE_PATH, 'Requests'))
    # Chat links — images people send in a chat link, one folder per chat.
    # Served only through /chat and /admin/chat-links routes.
    CHAT_LINKS_PATH = os.getenv('CHAT_LINKS_PATH', os.path.join(STORAGE_PATH, 'ChatLinks'))

    # OUTPUT_PATH is now a LEGACY base, kept for backward compatibility: it is
    # the fallback location for generated files created before the per-user
    # relocation, and still the default if STORAGE_PATH is not configured.
    OUTPUT_PATH = os.getenv('OUTPUT_PATH', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'output'))

    # Server-side PDF library the PDF Batch Import / Toolbox tools pick from.
    # Now defaults to the Shared tree (per-subject subfolders). A legacy
    # `Source_PDF` deployment keeps working by setting PDF_SOURCE_PATH in .env.
    PDF_SOURCE_PATH = os.getenv('PDF_SOURCE_PATH', SHARED_PATH)
    
    # Pagination
    QUESTIONS_PER_PAGE = 20

    # Markdown source format
    # Path to pandoc binary used for MD -> docx during generation.
    # Defaults to looking up `pandoc` on PATH.
    PANDOC_PATH = os.getenv('PANDOC_PATH', 'pandoc')
    # Hard cap for an individual .md asset (base64-embedded images can balloon size).
    MD_MAX_SIZE_BYTES = int(os.getenv('MD_MAX_SIZE_BYTES', str(5 * 1024 * 1024)))

    # DOC source format + PDF output (Word COM automation, Windows-only).
    # Per-job watchdog: kill WINWORD.EXE if a single Word call exceeds this.
    WORD_COM_TIMEOUT = int(os.getenv('WORD_COM_TIMEOUT', '300'))
    # Bounded wait for the global Word COM lock when another generation is running.
    WORD_COM_LOCK_TIMEOUT = int(os.getenv('WORD_COM_LOCK_TIMEOUT', '600'))
    # Where to store cached DOC asset thumbnails (PNG, keyed by asset_id).
    # Defaults under the System tree so caches/temp live together, separate
    # from generated documents and shared files.
    DOC_THUMBNAIL_PATH = os.getenv(
        'DOC_THUMBNAIL_PATH',
        os.path.join(SYSTEM_PATH, 'doc_thumbnails')
    )
    # Thumbnail render width in pixels (~A4 page width at 96 DPI).
    DOC_THUMBNAIL_WIDTH = int(os.getenv('DOC_THUMBNAIL_WIDTH', '1000'))

    # Thumbnail post-processing — runtime-tunable via the Admin → System
    # Settings page; the values below are .env bootstrap defaults only.
    THUMBNAIL_TRANSPARENT = os.getenv('THUMBNAIL_TRANSPARENT', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    THUMBNAIL_WHITENESS_THRESHOLD = int(os.getenv('THUMBNAIL_WHITENESS_THRESHOLD', '250'))
    THUMBNAIL_BOTTOM_PADDING_PX = int(os.getenv('THUMBNAIL_BOTTOM_PADDING_PX', '24'))
    THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP = os.getenv('THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    THUMBNAIL_TEXT_AREA_CROP = os.getenv('THUMBNAIL_TEXT_AREA_CROP', '1').strip().lower() in ('1', 'true', 'yes', 'on')

    # Batch IMG generation defaults — runtime-tunable via System Settings.
    BATCH_IMG_DEFAULT_WIDTH = int(os.getenv('BATCH_IMG_DEFAULT_WIDTH', '1500'))
    BATCH_IMG_DEFAULT_STITCH = os.getenv('BATCH_IMG_DEFAULT_STITCH', '1').strip().lower() in ('1', 'true', 'yes', 'on')

    # AI Tools (LLM proofreading / markdown generation).
    # Global fallback API key used when a configured endpoint has no key of
    # its own (hybrid model — see app/llm_client.py). Stays in .env only.
    LLM_API_KEY = os.getenv('LLM_API_KEY', '')
    # Optional dedicated secret for encrypting UI-entered endpoint keys at
    # rest (Fernet). When blank, a key is derived from SECRET_KEY instead.
    LLM_KEY_SECRET = os.getenv('LLM_KEY_SECRET', '')
    # Long edge (px) to downscale images to before sending to the LLM —
    # runtime-tunable via System Settings.
    LLM_IMAGE_MAX_DIM = int(os.getenv('LLM_IMAGE_MAX_DIM', '1600'))
    # Master on/off switch for the AI Tools admin feature.
    AI_TOOLS_ENABLED = os.getenv('AI_TOOLS_ENABLED', '1').strip().lower() in ('1', 'true', 'yes', 'on')
    # Name of the LLM endpoint to use for the dashboard Explain tutor chat.
    # Empty string = auto-select the first enabled, vision-capable endpoint
    # by sort_order then name (original behaviour).
    EXPLAIN_DEFAULT_LLM = os.getenv('EXPLAIN_DEFAULT_LLM', '')
    # Per-feature default LLM endpoints (by endpoint name). Empty = auto-pick
    # the first enabled vision-capable endpoint by sort_order, name. These
    # are pre-selected in the corresponding UI dropdowns and used as the
    # server-side fallback when no `endpoint_id` is supplied.
    AUTOTAG_DEFAULT_LLM = os.getenv('AUTOTAG_DEFAULT_LLM', '')
    MD_DEFAULT_LLM = os.getenv('MD_DEFAULT_LLM', '')
    CHECK_DEFAULT_LLM = os.getenv('CHECK_DEFAULT_LLM', '')
    PDF_IMPORT_DEFAULT_LLM = os.getenv('PDF_IMPORT_DEFAULT_LLM', '')
    # Paper-name auto-guess only. Blank = the PDF Import detection endpoint
    # (PDF_IMPORT_DEFAULT_LLM), not the first vision endpoint.
    PDF_PAPER_NAME_DEFAULT_LLM = os.getenv('PDF_PAPER_NAME_DEFAULT_LLM', '')
    SMART_IMPORT_DEFAULT_LLM = os.getenv('SMART_IMPORT_DEFAULT_LLM', '')
    # Per-feature timeout override for interactive LLM chat (the dashboard
    # Explain tutor and the LLM Endpoints chat console). Reasoning models
    # can take several minutes thinking before they emit any visible output,
    # so this defaults much higher than the per-endpoint `timeout_seconds`
    # (which is fine for fast batch ops like proofreading). Set to 0 to fall
    # back to the endpoint's own timeout.
    LLM_CHAT_TIMEOUT_SECONDS = int(os.getenv('LLM_CHAT_TIMEOUT_SECONDS', '600'))
    # Default reasoning effort for endpoints that inherit ('' = inherit).
    # 'off' = omit reasoning params; 'low'/'medium'/'high' enable thinking.
    LLM_REASONING_EFFORT_DEFAULT = os.getenv('LLM_REASONING_EFFORT_DEFAULT', 'off').strip().lower()
    # Default reasoning summary for Responses API ('auto' or 'none').
    LLM_REASONING_SUMMARY_DEFAULT = os.getenv('LLM_REASONING_SUMMARY_DEFAULT', 'auto').strip().lower()

    # PDF Batch Import — width (px) to rasterise uploaded PDF pages to. The
    # high-res page PNGs are what per-question crops are cut from (the image
    # sent to the LLM is downscaled separately to LLM_IMAGE_MAX_DIM), so a
    # larger value yields sharper crops at the cost of disk/CPU.
    PDF_IMPORT_RASTER_WIDTH = int(os.getenv('PDF_IMPORT_RASTER_WIDTH', '1700'))
    # PDF Batch Import — how many pages to rasterise concurrently during the
    # "Load PDF" staging step. Page rendering (PyMuPDF) + image filters (deskew
    # etc.) are CPU-bound and independent per page, so this fans them across
    # cores; capped by the machine's CPU count at runtime. 1 = sequential.
    PDF_IMPORT_RASTER_WORKERS = int(os.getenv('PDF_IMPORT_RASTER_WORKERS', '4'))
    # PDF Batch Import — how the vision model orders bounding-box coordinates.
    # 'xyxy' = [x1,y1,x2,y2] (Qwen and most models); 'yxyx' = [y1,x1,y2,x2]
    # (Gemma / Gemini / PaliGemma family). Range (0..1 vs 0..1000 vs pixels) is
    # auto-detected; only the axis ORDER is ambiguous, so it's configurable.
    PDF_IMPORT_COORD_ORDER = os.getenv('PDF_IMPORT_COORD_ORDER', 'xyxy').strip().lower()
    # PDF Batch Import — per-call LLM timeout for page detection, part split,
    # Re-run and the paper-name guess (one image, short JSON reply). Replaces
    # the endpoint's own `timeout_seconds` for these calls; 0 = use the
    # endpoint's. A timed-out page is retried once.
    PDF_IMPORT_LLM_TIMEOUT_SECONDS = int(os.getenv('PDF_IMPORT_LLM_TIMEOUT_SECONDS', '60'))
    # PDF Batch Import — whether the "Auto-deskew scans" checkbox starts ticked.
    # Deskew straightens skewed/rotated scanned pages during staging (NumPy).
    PDF_IMPORT_DESKEW_DEFAULT = os.getenv('PDF_IMPORT_DESKEW_DEFAULT', '1').strip().lower() in ('1', 'true', 'yes', 'on')
    # PDF Batch Import — default detection method pre-selected in Setup:
    # 'llm' (model draws boxes) or 'cv' (classical CV, no model call).
    # Retired names refine / segment are not valid; the page falls back to llm.
    PDF_IMPORT_DEFAULT_METHOD = os.getenv('PDF_IMPORT_DEFAULT_METHOD', 'llm').strip().lower()
    # PDF Batch Import — safety margin (% of page) added around every detected
    # box before the final crop. Larger = safer against clipping content; the
    # white-trim still removes excess blank space afterwards, so content stays
    # the focus.
    PDF_IMPORT_CROP_PAD_PCT = float(os.getenv('PDF_IMPORT_CROP_PAD_PCT', '0.6'))
    # PDF Batch Import — classical CV: how far (% of page) a question box may
    # grow while its edges snap to ink. The search stops at the next anchor.
    PDF_IMPORT_REFINE_GROW_PCT = float(os.getenv('PDF_IMPORT_REFINE_GROW_PCT', '3.5'))
    # PDF Batch Import — classical CV: padding (% of page) kept around the
    # snapped ink.
    PDF_IMPORT_ASSIST_PAD_PCT = float(os.getenv('PDF_IMPORT_ASSIST_PAD_PCT', '0.6'))
    # PDF Batch Import — a CV page or question at or below this score (0–1)
    # is low-confidence. The UI offers an LLM re-run; it does not start one.
    PDF_IMPORT_CV_LOW_CONFIDENCE = float(os.getenv('PDF_IMPORT_CV_LOW_CONFIDENCE', '0.55'))
    # PDF Batch Import — whether the "Trim whitespace" checkbox starts ticked.
    # When trimming is on, each imported crop is tightened to its non-white
    # content (drops blank answer space / loose margins). When off, the crop
    # respects the selected bounding box exactly (only the crop safety margin
    # is applied). Users can toggle it per run.
    PDF_IMPORT_TRIM_WHITE_DEFAULT = os.getenv('PDF_IMPORT_TRIM_WHITE_DEFAULT', '0').strip().lower() in ('1', 'true', 'yes', 'on')
    # PDF Batch Import — initial "Crop width" mode in Step 2: 'auto' (printed
    # frame where detected, else uniform width), 'uniform' (widest box's
    # width, frames ignored) or 'model' (the model's own x extents).
    PDF_IMPORT_WIDTH_MODE_DEFAULT = os.getenv('PDF_IMPORT_WIDTH_MODE_DEFAULT', 'auto').strip().lower()
    # PDF Batch Import — inset inside the detected frame rails (% of page
    # width) at which snapped boxes start/end, so the printed rule line and
    # residual skew are excluded from crops.
    PDF_IMPORT_FRAME_INSET_PCT = float(os.getenv('PDF_IMPORT_FRAME_INSET_PCT', '0.5'))
    # PDF Batch Import — on commit, resample frame-snapped crops so every
    # crop of the paper shares one pixel width (the median frame width).
    PDF_IMPORT_FRAME_NORMALISE_WIDTH = os.getenv('PDF_IMPORT_FRAME_NORMALISE_WIDTH', '1').strip().lower() in ('1', 'true', 'yes', 'on')

    # PDF Batch Import — AI agent layer (app/pdf_agent.py): whole-paper
    # outline batching, thumbnail size, visual verify/repair rounds and the
    # per-run LLM call budget.
    PDF_AGENT_OUTLINE_BATCH_PAGES = int(os.getenv('PDF_AGENT_OUTLINE_BATCH_PAGES', '6'))
    PDF_AGENT_THUMB_MAX_DIM = int(os.getenv('PDF_AGENT_THUMB_MAX_DIM', '900'))
    PDF_AGENT_MAX_REPAIR_ROUNDS = int(os.getenv('PDF_AGENT_MAX_REPAIR_ROUNDS', '2'))
    PDF_AGENT_MAX_LLM_CALLS = int(os.getenv('PDF_AGENT_MAX_LLM_CALLS', '150'))

    # PDF Toolbox — width (px) used to rasterise pages for the preview thumbnails
    # and any raster-only processing in the working set.
    TOOLBOX_RASTER_WIDTH = int(os.getenv('TOOLBOX_RASTER_WIDTH', '1700'))
    # PDF Toolbox — width (px) of rasterised pages on EXPORT (only pages that
    # carry a raster-only op are rasterised; vector pages stay lossless).
    # Used only as a fallback for pages staged before the per-page DPI existed.
    TOOLBOX_EXPORT_WIDTH = int(os.getenv('TOOLBOX_EXPORT_WIDTH', '2200'))
    # PDF Toolbox — default processing/export resolution in DPI, chosen per
    # batch in step 2. DPI is page-size independent, so it gives a predictable
    # quality for both A4 and A3 (e.g. 200 DPI → A4 ≈ 1654 px wide, A3 ≈ 2339
    # px wide). 150 = draft/screen, 200 = normal (recommended), 300 = print.
    TOOLBOX_DEFAULT_DPI = int(os.getenv('TOOLBOX_DEFAULT_DPI', '200'))
    # PDF Toolbox — subfolder (under PDF_SOURCE_PATH) where "Save to server"
    # writes assembled PDFs/ZIPs so Batch PDF Import can pick them.
    TOOLBOX_SAVE_SUBDIR = os.getenv('TOOLBOX_SAVE_SUBDIR', 'Saved')
    # PDF Toolbox — Tesseract executable for the Find & Mark OCR engine.
    # Blank = auto-detect (common Windows install paths, then PATH).
    TESSERACT_CMD = os.getenv('TESSERACT_CMD', '')
    # PDF Toolbox — DPI used to rasterise pages for OCR word extraction in
    # Find & Mark (higher = better recognition of small print, slower).
    TOOLBOX_OCR_DPI = int(os.getenv('TOOLBOX_OCR_DPI', '300'))
    # PDF Toolbox — number of pages OCR'd / extracted concurrently in Find &
    # Mark when "Parallel" is on (Tesseract runs as a subprocess, so threads
    # scale across CPU cores). Capped by the CPU count at runtime.
    TOOLBOX_OCR_WORKERS = int(os.getenv('TOOLBOX_OCR_WORKERS', '4'))
    # PDF Toolbox — when a page's upright OCR pass finds little text, retry at
    # 90/180/270° and keep the best (handles sideways scans). Costs up to 3
    # extra OCR passes on sparse/rotated pages only.
    TOOLBOX_OCR_AUTO_ORIENT = os.getenv(
        'TOOLBOX_OCR_AUTO_ORIENT', '1').strip().lower() in ('1', 'true', 'yes', 'on')

    # Markup — longest edge (world units) for resolution-normalized image imports.
    MARKUP_NORMALIZED_MAX_DIM = int(os.getenv('MARKUP_NORMALIZED_MAX_DIM', '2400'))
