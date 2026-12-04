"""
Microsoft Word COM automation for high-fidelity DOCX merging and PDF export.

Why Word COM:
  * Source DOC assets may embed MathType OLE objects, drawings, complex tables,
    fonts, etc. docxcompose-style XML splicing can corrupt those.
  * Word itself handles its own format natively — Selection.InsertFile produces
    an output that looks identical to the user opening the source file by hand.
  * Same Word instance can also export the final docx to PDF without leaving
    the OMML/equation/MathType native representation.

Windows + Microsoft Word required. On other platforms `IS_AVAILABLE` is False
and every entry point raises `WordComUnavailable`. Callers branch on
`IS_AVAILABLE` and fall back to the existing placeholder rendering.

Single-threaded by design: a module-level `threading.Lock` serializes all Word
sessions across the whole process. Callers acquire it via `word_session()`.
"""
from __future__ import annotations

import io
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class WordComUnavailable(RuntimeError):
    """Raised when Word COM cannot be used (non-Windows, pywin32 missing, Word missing)."""


# Probe pywin32 once on import. Non-Windows: leave IS_AVAILABLE False and all
# entry points become no-ops that raise WordComUnavailable.
IS_AVAILABLE = False
_IMPORT_ERROR: str | None = None

if sys.platform == 'win32':
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
        IS_AVAILABLE = True
    except ImportError as e:
        _IMPORT_ERROR = str(e)
        logger.warning('pywin32 not installed — Word COM features disabled: %s', e)
else:
    _IMPORT_ERROR = f'sys.platform={sys.platform!r} is not win32'


# Word COM constants (defined here so we don't need win32com.client.constants,
# which only works after EnsureDispatch).
_wdFormatPDF = 17
_wdExportFormatPDF = 17
_wdExportAllDocument = 0
_wdExportOptimizeForPrint = 0
_wdExportDocumentContent = 0
_wdExportCreateNoBookmarks = 0
_wdExportFromTo = 3
_wdDoNotSaveChanges = 0
_wdAlertsNone = 0
_wdGutterPosLeft = 0


# Module-level lock — exactly one Word session at a time per process.
_WORD_COM_LOCK = threading.Lock()


def _require_available():
    if not IS_AVAILABLE:
        raise WordComUnavailable(
            f'Word COM unavailable: {_IMPORT_ERROR or "unknown reason"}'
        )


# ---------------------------------------------------------------------------
# Section-property stripper
# ---------------------------------------------------------------------------

# DOCX is a ZIP. word/document.xml contains the body, and `<w:sectPr>` elements
# inside it define page setup (size, margins, headers/footers references,
# section breaks). When we InsertFile a source DOCX, Word imports those
# section properties too, which can introduce unwanted breaks / margins /
# page-size changes into the master doc.
#
# The fix: produce a "sanitised" copy of the source DOCX with every <w:sectPr>
# stripped from word/document.xml before InsertFile sees it.

_W_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def sanitize_docx_for_insertion(src_path: str, dst_path: str) -> None:
    """
    Copy `src_path` to `dst_path` but strip every <w:sectPr> from
    word/document.xml so the master document's layout dominates after merge.

    Pure-Python; does not need Word. Uses python-docx (already a dependency).
    """
    from docx import Document  # local import — keeps top-level import cheap

    doc = Document(src_path)

    # 1. body-level final sectPr (defines the document's overall page setup)
    body = doc.element.body
    sect_prs = body.findall(f'{{{_W_NS}}}sectPr')
    for sp in sect_prs:
        body.remove(sp)

    # 2. inline sectPr inside paragraphs (defines mid-document section breaks)
    for sp in body.iter(f'{{{_W_NS}}}sectPr'):
        parent = sp.getparent()
        if parent is not None and parent.tag != f'{{{_W_NS}}}body':
            parent.remove(sp)
            # If parent is now an orphan <w:pPr> with no children, prune it too
            if parent.tag == f'{{{_W_NS}}}pPr' and len(parent) == 0:
                grand = parent.getparent()
                if grand is not None:
                    grand.remove(parent)

    doc.save(dst_path)


_HEADER_REF = f'{{{_W_NS}}}headerReference'
_FOOTER_REF = f'{{{_W_NS}}}footerReference'


def strip_docx_header_footer_refs(src_path: str, dst_path: str) -> None:
    """
    Copy `src_path` to `dst_path`, removing every ``headerReference`` and
    ``footerReference`` from ``<w:sectPr>``. Page size and margins stay.

    Extracted short questions often inherit a PAGE field from the compiled
    source book. Word then draws a page number at the bottom of an A4
    sheet, and the thumbnail crop treats that glyph as content — the
    preview becomes a stamp on a blank page. Stripping the refs (pure
    Python, no Word) lets the existing whitespace crop tighten to the
    question body. Used only by thumbnail export, not by merge (merge
    already drops the whole ``sectPr`` via ``sanitize_docx_for_insertion``).
    """
    from docx import Document  # local import — keeps top-level import cheap

    doc = Document(src_path)
    body = doc.element.body
    for sp in body.iter(f'{{{_W_NS}}}sectPr'):
        for child in list(sp):
            if child.tag in (_HEADER_REF, _FOOTER_REF):
                sp.remove(child)
    parent = os.path.dirname(os.path.abspath(dst_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    doc.save(dst_path)


# ---------------------------------------------------------------------------
# Watchdog: kill WINWORD if a single COM call hangs longer than the timeout.
# ---------------------------------------------------------------------------

def _kill_word_processes_started_after(start_time: float) -> int:
    """
    Best-effort cleanup of any WINWORD.EXE process started after `start_time`.
    Uses psutil if available, otherwise falls back to `taskkill /f /im WINWORD.EXE`
    (which kills ALL Word instances — only acceptable on a dedicated server).
    Returns the number of processes killed.
    """
    killed = 0
    try:
        import psutil  # type: ignore
        for proc in psutil.process_iter(['name', 'create_time']):
            try:
                if proc.info['name'] and proc.info['name'].lower() == 'winword.exe':
                    if proc.info['create_time'] >= start_time - 1:
                        proc.kill()
                        killed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except ImportError:
        # No psutil — fall back to taskkill, which kills ALL Word instances.
        # This is acceptable because the server is dedicated to this app and
        # the alternative is a zombie process holding the global lock forever.
        try:
            import subprocess
            subprocess.run(
                ['taskkill', '/f', '/im', 'WINWORD.EXE'],
                capture_output=True, timeout=10
            )
            killed = -1  # unknown count
        except Exception as e:  # pragma: no cover
            logger.error('Fallback taskkill failed: %s', e)
    return killed


# ---------------------------------------------------------------------------
# Session context manager
# ---------------------------------------------------------------------------

@contextmanager
def word_session(lock_timeout: float = 600.0, visible: bool = False):
    """
    Acquire the global Word COM lock, initialise COM in this thread, start a
    fresh Word.Application, yield it, then close it cleanly on exit.

    Caller MUST be in a background thread (Flask requests should NOT block on
    the lock). The lock is bounded by `lock_timeout` seconds; on timeout a
    `TimeoutError` is raised.

    Usage:
        with word_session() as word:
            merge_doc_into_master(word, master_path, insertions)
            export_to_pdf(word, master_path, pdf_path)
    """
    _require_available()

    acquired = _WORD_COM_LOCK.acquire(timeout=lock_timeout)
    if not acquired:
        raise TimeoutError(
            f'Could not acquire Word COM lock within {lock_timeout}s — '
            'another generation is in progress.'
        )

    pythoncom.CoInitialize()
    word = None
    session_start = time.time()
    try:
        # DispatchEx forces a NEW Word.Application process (not an existing
        # foreground instance owned by an interactive user). Safer for servers.
        word = win32com.client.DispatchEx('Word.Application')
        word.Visible = visible
        word.DisplayAlerts = _wdAlertsNone
        try:
            word.ScreenUpdating = False
        except Exception:
            pass

        yield word
    finally:
        # Quit Word, swallowing any exception so we always release the lock.
        if word is not None:
            try:
                word.Quit(SaveChanges=_wdDoNotSaveChanges)
            except Exception as e:
                logger.warning('Word.Quit raised: %s — falling back to taskkill', e)
                _kill_word_processes_started_after(session_start)
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass
        _WORD_COM_LOCK.release()


class ReusableWordSession:
    """
    One `word_session` shared across many renders in a long batch, opened
    on the first `get()`.

    Every `max_uses` renders the session is closed and the global lock is
    released for `yield_s` seconds, so a paper generation or lazy PDF that
    is waiting on the lock gets a turn instead of timing out behind the
    whole batch. `close()` after a failed render so the next `get()` starts
    a fresh Word. Must be entered and closed on the same thread (COM
    apartment). `get()` raises `TimeoutError` like `word_session`.
    """

    def __init__(self, lock_timeout: float = 600.0, max_uses: int = 20,
                 yield_s: float = 0.5):
        self.lock_timeout = lock_timeout
        self.max_uses = max(1, int(max_uses))
        self.yield_s = max(0.0, float(yield_s))
        self._cm = None
        self._app = None
        self._uses = 0

    def get(self):
        if self._app is not None and self._uses >= self.max_uses:
            self.close()
            if self.yield_s:
                time.sleep(self.yield_s)
        if self._app is None:
            self._open()
        self._uses += 1
        return self._app

    def _open(self) -> None:
        # Starting Word right after another instance quit can return a
        # half-initialised Application without `Documents`; quit it and
        # retry once after a pause.
        for attempt in (1, 2):
            cm = word_session(lock_timeout=self.lock_timeout)
            app = cm.__enter__()
            try:
                app.Documents
            except Exception:
                logger.warning('Word started without Documents (attempt %d); restarting', attempt)
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    logger.exception('Word session close failed')
                if attempt == 2:
                    raise RuntimeError('Word started without a usable Documents collection')
                time.sleep(2.0)
                continue
            self._cm, self._app, self._uses = cm, app, 0
            return

    def close(self) -> None:
        cm, self._cm, self._app, self._uses = self._cm, None, None, 0
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                logger.exception('Word session close failed')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ---------------------------------------------------------------------------
# Public operations
# ---------------------------------------------------------------------------

def merge_doc_into_master(word_app, master_path: str, marker_to_doc_paths: dict) -> None:
    """
    Open `master_path` in Word, locate each marker text (and the matching
    bookmark), strip section properties from the corresponding source DOCX,
    then replace the marker with the inserted content via Selection.InsertFile.

    Args:
        word_app: live Word.Application COM instance
        master_path: absolute path to the master .docx (will be modified in place)
        marker_to_doc_paths: {marker_string: abs_path_to_source_docx}

    Behaviour:
        * Sanitises each source DOCX to a temp file first (strips <w:sectPr>).
        * If the source file is missing or sanitisation fails, leaves a small
          italic placeholder paragraph in place of the marker.
        * Saves and closes the master document.
    """
    _require_available()

    if not marker_to_doc_paths:
        return

    abs_master = os.path.abspath(master_path)
    doc = word_app.Documents.Open(
        abs_master,
        ConfirmConversions=False,
        ReadOnly=False,
        AddToRecentFiles=False,
    )
    try:
        with tempfile.TemporaryDirectory(prefix='oqb_docmerge_') as tmpdir:
            for marker, src_path in marker_to_doc_paths.items():
                _insert_one(doc, word_app, marker, src_path, tmpdir)

        # Save back to the same path (Word infers format from extension).
        doc.Save()
    finally:
        try:
            doc.Close(SaveChanges=_wdDoNotSaveChanges)
        except Exception:
            pass


def _insert_one(doc, word_app, marker: str, src_path: str, tmpdir: str) -> None:
    """
    Find the paragraph containing `marker`, select it, replace its content
    with the InsertFile output of a sanitised copy of `src_path`. Errors
    leave a placeholder paragraph behind.
    """
    # Use Word's Find to locate the marker text.
    rng = doc.Content
    rng.Find.ClearFormatting()
    rng.Find.Text = marker
    rng.Find.Forward = True
    rng.Find.Wrap = 0  # wdFindStop — don't wrap around
    rng.Find.MatchCase = True
    rng.Find.MatchWholeWord = False

    if not rng.Find.Execute():
        logger.warning('DOC merge: marker %r not found in master', marker)
        return

    # rng now points to just the marker text. Extend it to cover the whole
    # paragraph (including the trailing ¶) so InsertFile replaces the whole
    # placeholder line, not just the text fragment.
    rng.Expand(4)  # wdParagraph
    rng.Select()
    selection = word_app.Selection

    # The marker paragraph might be followed by other content; we want to
    # delete just our placeholder, then InsertFile at that point.
    selection.Delete()

    if not os.path.isfile(src_path):
        # Placeholder for missing file.
        selection.TypeText(f'[DOC source missing: {os.path.basename(src_path)}]')
        selection.TypeParagraph()
        return

    # Strip section properties to a temp copy.
    safe_name = f'src_{abs(hash(marker)) & 0xFFFFFFFF:08x}.docx'
    sanitised_path = os.path.join(tmpdir, safe_name)
    try:
        sanitize_docx_for_insertion(src_path, sanitised_path)
    except Exception as e:
        logger.error('DOC merge: sanitize failed for %s: %s', src_path, e)
        selection.TypeText(f'[Error preparing DOC source {os.path.basename(src_path)}: {e}]')
        selection.TypeParagraph()
        return

    try:
        selection.InsertFile(
            FileName=sanitised_path,
            ConfirmConversions=False,
            Link=False,
            Attachment=False,
        )
    except Exception as e:
        logger.error('DOC merge: InsertFile failed for %s: %s', src_path, e)
        selection.TypeText(f'[Error inserting DOC source {os.path.basename(src_path)}: {e}]')
        selection.TypeParagraph()


def _read_page_setup(doc) -> dict | None:
    """
    First section's page width and side margins in points, as Word laid
    the document out: ``{'page_width', 'left', 'right', 'mirror'}``. A
    left gutter is folded into ``left``. Returns None when Word reports
    nothing usable (callers then fall back to the ink-based crop).
    """
    try:
        ps = doc.Sections(1).PageSetup
        page_width = float(ps.PageWidth)
        left = float(ps.LeftMargin)
        right = float(ps.RightMargin)
        try:
            if int(ps.GutterPos) == _wdGutterPosLeft:
                left += float(ps.Gutter or 0)
        except Exception:
            pass
        try:
            mirror = bool(ps.MirrorMargins)
        except Exception:
            mirror = False
    except Exception as e:
        logger.warning('Could not read Word page setup: %s', e)
        return None
    if page_width <= 0 or left < 0 or right < 0 or left + right >= page_width:
        return None
    return {'page_width': page_width, 'left': left, 'right': right, 'mirror': mirror}


def export_to_pdf(word_app, docx_path: str, pdf_path: str) -> dict | None:
    """
    Open `docx_path` in Word and export it to `pdf_path` as PDF using
    ExportAsFixedFormat. Native equations / MathType / fonts are preserved.

    Returns the first section's page geometry (`_read_page_setup`) so image
    renders can crop to the page text area; callers that only want the PDF
    ignore it.
    """
    _require_available()
    abs_docx = os.path.abspath(docx_path)
    abs_pdf = os.path.abspath(pdf_path)

    doc = word_app.Documents.Open(
        abs_docx,
        ConfirmConversions=False,
        ReadOnly=True,
        AddToRecentFiles=False,
    )
    # Documents.Open sometimes returns None instead of raising. Seen in bursts
    # across many unrelated files that render fine later, so it is the Word
    # session, not the file.
    if doc is None:
        try:
            logger.warning(
                'Documents.Open returned None for %s (Documents=%s, ProtectedViewWindows=%s)',
                abs_docx, word_app.Documents.Count, word_app.ProtectedViewWindows.Count,
            )
        except Exception as e:
            logger.warning('Documents.Open returned None for %s (no diagnostics: %s)', abs_docx, e)
        raise RuntimeError(
            f'Word did not open {os.path.basename(docx_path)} (it returned no document). '
            'This is usually a temporary Word problem; try again in a minute.'
        )
    try:
        page_setup = _read_page_setup(doc)
        doc.ExportAsFixedFormat(
            OutputFileName=abs_pdf,
            ExportFormat=_wdExportFormatPDF,
            OpenAfterExport=False,
            OptimizeFor=_wdExportOptimizeForPrint,
            Range=_wdExportAllDocument,
            Item=_wdExportDocumentContent,
            IncludeDocProps=False,
            KeepIRM=True,
            CreateBookmarks=_wdExportCreateNoBookmarks,
            DocStructureTags=True,
            BitmapMissingFonts=True,
            UseISO19005_1=False,
        )
    finally:
        try:
            doc.Close(SaveChanges=_wdDoNotSaveChanges)
        except Exception:
            pass
    return page_setup


def _text_area_px(img_w: int, page_setup: dict | None, page_index: int = 0,
                  page_width_pt: float | None = None):
    """
    ``(x0, x1)`` pixel columns of the page text area (page width minus the
    left / right margins) on a render `img_w` px wide, or None.

    Mirrored margins swap left / right on even pages. When the PDF page is
    not the width Word reported for section 1 (a later section with another
    page size), returns None so that page keeps the ink-based crop.
    """
    if not page_setup or img_w <= 0:
        return None
    try:
        pw = float(page_setup['page_width'])
        left = float(page_setup['left'])
        right = float(page_setup['right'])
    except (KeyError, TypeError, ValueError):
        return None
    if pw <= 0 or left < 0 or right < 0 or left + right >= pw:
        return None
    if page_width_pt is not None and abs(float(page_width_pt) - pw) > 1.0:
        return None
    if page_setup.get('mirror') and page_index % 2 == 1:
        left, right = right, left
    scale = img_w / pw
    return (int(round(left * scale)), int(round(img_w - right * scale)))


def render_first_page_png(word_app, docx_path: str, png_path: str,
                          width_px: int = 1000, **tunables) -> None:
    """`render_doc_png` limited to page 1."""
    render_doc_png(word_app, docx_path, png_path, width_px=width_px,
                   max_pages=1, **tunables)


def render_doc_png(word_app, docx_path: str, png_path: str,
                   width_px: int = 1000,
                   transparent: bool | None = None,
                   whiteness_threshold: int | None = None,
                   bottom_padding_px: int | None = None,
                   symmetric_horizontal_crop: bool | None = None,
                   text_area_crop: bool | None = None,
                   max_pages: int | None = None) -> None:
    """
    Render `docx_path` to `png_path` (PNG): every page (or the first
    `max_pages`), each cropped on its own, stacked top to bottom. A
    one-page document gives exactly the old first-page thumbnail.

    Implementation: strip inherited header/footer refs (PAGE fields),
    export the full doc to a temporary PDF via Word, then use PyMuPDF
    (fitz) to rasterise each page at the requested width. Each page is
    auto-cropped to the ink (isolated footer-zone marks are ignored) so a
    one-paragraph question doesn't get a full A4 page of empty space below.

    Tunables (all optional; resolved from `current_app.config` when None):
      * `transparent` (bool, default False)
            If True, post-process the cropped image so the white page
            background becomes transparent. Antialiased text edges are
            preserved via a luminance-based alpha mask. Read from
            `THUMBNAIL_TRANSPARENT`.
      * `whiteness_threshold` (int 0–255, default 250)
            Pixels brighter than this are treated as background when
            cropping. Read from `THUMBNAIL_WHITENESS_THRESHOLD`.
      * `bottom_padding_px` (int, default 24)
            Blank space kept around the cropped content (applied to top /
            bottom / left / right with the symmetric-crop cap). Read from
            `THUMBNAIL_BOTTOM_PADDING_PX`.
      * `symmetric_horizontal_crop` (bool, default False)
            When True, the left and right horizontal crops are both
            limited to `min(left_white_margin, right_white_margin)`. This
            preserves the content's proportional position on the A4 page
            — short questions keep enough whitespace so they render at the
            same text scale as full-width questions when displayed at a
            uniform card width. Read from `THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP`.
      * `text_area_crop` (bool, default True)
            When True, the horizontal crop is the page text area (page
            width minus the margins Word reports) + padding, widened only
            when ink runs into a margin. Every render of the same page
            setup gets the same width. Wins over `symmetric_horizontal_crop`.
            Read from `THUMBNAIL_TEXT_AREA_CROP`.
    """
    _require_available()

    try:
        import fitz  # type: ignore
    except ImportError as e:
        raise WordComUnavailable(f'PyMuPDF (fitz) not installed: {e}') from e

    # Resolve tunables from app.config when not supplied explicitly.
    (transparent, whiteness_threshold, bottom_padding_px,
     symmetric_horizontal_crop, text_area_crop) = _resolve_thumb_tunables(
        transparent, whiteness_threshold, bottom_padding_px,
        symmetric_horizontal_crop, text_area_crop,
    )

    with tempfile.TemporaryDirectory(prefix='oqb_doc_thumb_') as tmpdir:
        sanitised = os.path.join(tmpdir, 'src.docx')
        try:
            strip_docx_header_footer_refs(docx_path, sanitised)
            export_src = sanitised
        except Exception as e:
            logger.warning(
                'strip_docx_header_footer_refs failed for %s (%s); using original',
                docx_path, e,
            )
            export_src = docx_path
        tmp_pdf = os.path.join(tmpdir, 'page.pdf')
        page_setup = export_to_pdf(word_app, export_src, tmp_pdf)

        if not os.path.exists(tmp_pdf):
            raise RuntimeError(f'Word produced no PDF for {docx_path}')

        pdf = fitz.open(tmp_pdf)
        try:
            if pdf.page_count == 0:
                raise RuntimeError(f'Empty PDF rendered from {docx_path}')
            n_pages = pdf.page_count
            if max_pages:
                n_pages = min(n_pages, max(1, int(max_pages)))
            pages = []
            for page_index in range(n_pages):
                page = pdf.load_page(page_index)
                # Compute zoom so the rendered width matches `width_px`.
                base_width = page.rect.width or 595.0  # A4 width in points fallback
                zoom = max(0.1, width_px / base_width)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                text_area = (_text_area_px(pix.width, page_setup, page_index,
                                           page.rect.width)
                             if text_area_crop else None)
                pages.append((pix, text_area))
            os.makedirs(os.path.dirname(png_path), exist_ok=True)

            # Auto-crop trailing whitespace: most question DOCX files only
            # use a fraction of the A4 page, so the rendered page has a
            # large blank tail. Crop to the actual content height (keeping
            # the page text-area width so cards line up uniformly).
            crop = dict(
                bottom_padding_px=bottom_padding_px,
                whiteness_threshold=whiteness_threshold,
                transparent=transparent,
                symmetric_horizontal_crop=symmetric_horizontal_crop,
            )
            if len(pages) == 1:
                _save_cropped_png(pages[0][0], png_path, text_area=pages[0][1], **crop)
            else:
                _save_stitched_png(pages, png_path, **crop)
        finally:
            pdf.close()


def _resolve_thumb_tunables(transparent, whiteness_threshold, bottom_padding_px,
                            symmetric_horizontal_crop=None, text_area_crop=None):
    """Pull defaults from `current_app.config` when a tunable is None.

    Falls back to module-level literals when no Flask app context is
    available (e.g. when called from a unit test or smoke script).
    """
    try:
        from flask import current_app
        cfg = current_app.config
    except Exception:  # pragma: no cover — no Flask context
        cfg = {}
    if transparent is None:
        transparent = bool(cfg.get('THUMBNAIL_TRANSPARENT', False))
    if whiteness_threshold is None:
        whiteness_threshold = int(cfg.get('THUMBNAIL_WHITENESS_THRESHOLD', 250))
    if bottom_padding_px is None:
        bottom_padding_px = int(cfg.get('THUMBNAIL_BOTTOM_PADDING_PX', 24))
    if symmetric_horizontal_crop is None:
        symmetric_horizontal_crop = bool(cfg.get('THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP', False))
    if text_area_crop is None:
        text_area_crop = bool(cfg.get('THUMBNAIL_TEXT_AREA_CROP', True))
    return (transparent, whiteness_threshold, bottom_padding_px,
            symmetric_horizontal_crop, text_area_crop)


def _compute_crop_box(img_size, bbox, pad: int, symmetric_horizontal: bool,
                      text_area=None):
    """
    Compute the (left, top, right, bottom) crop box from a content bbox.

    Behaviour:
      * Vertical: always tight to bbox, expanded by `pad` on top and bottom,
        clamped to image bounds.
      * Horizontal (text-area mode, `text_area=(x0, x1)` given): the page
        text area expanded by `pad`, widened to the bbox when ink runs into
        a margin. Wins over `symmetric_horizontal`.
      * Horizontal (default): same — tight to bbox, expanded by `pad`.
      * Horizontal (symmetric mode): crop the SAME amount from both sides,
        set by `min(left_white_margin, right_white_margin) - pad`. The
        content's relative position on the original page is preserved, so
        short questions retain proportional whitespace and don't blow up
        when displayed at a uniform target width.

    Why symmetric:
        A full-page question has left/right margins of ~96 px on a 1000-px
        A4 render. A short one-line equation in the middle of the page may
        have ~350 px on each side. Tight cropping yields ~808 px and
        ~300 px respectively — when both are rendered at the same target
        card width, the short one's content is enlarged ~2.7x. Symmetric
        cropping yields ~808 px and ~300 px ONLY if the content is
        precisely centred; for any asymmetric layout the side with less
        whitespace is the binding constraint, so the result still
        preserves proportional context.

    Args:
        img_size: `(width, height)` of the source image in pixels.
        bbox: content bounding box `(left, top, right, bottom)`.
        pad: padding (px) added around the content on each side.
        symmetric_horizontal: enable the symmetric horizontal crop.
        text_area: optional `(x0, x1)` text-area columns (`_text_area_px`).
    """
    img_w, img_h = img_size
    left, top, right, bottom = bbox
    pad = max(0, int(pad))

    if text_area is not None:
        crop_left = max(0, min(int(text_area[0]), left) - pad)
        crop_right = min(img_w, max(int(text_area[1]), right) + pad)
    elif symmetric_horizontal:
        left_white = left
        right_white = max(0, img_w - right)
        # Crop the SMALLER of the two margins from BOTH sides, minus `pad`
        # so a thin padding column survives on each side. If `pad` exceeds
        # the available margin we just crop nothing.
        side_crop = max(0, min(left_white, right_white) - pad)
        crop_left = side_crop
        crop_right = img_w - side_crop
    else:
        crop_left = max(0, left - pad)
        crop_right = min(img_w, right + pad)

    crop_top = max(0, top - pad)
    crop_bottom = min(img_h, bottom + pad)

    # Guarantee a non-zero region even in pathological inputs.
    if crop_right <= crop_left:
        crop_right = min(img_w, crop_left + 1)
    if crop_bottom <= crop_top:
        crop_bottom = min(img_h, crop_top + 1)

    return (crop_left, crop_top, crop_right, crop_bottom)


def _content_bbox(img, threshold: int):
    """
    Tight bounding box of non-white pixels, ignoring an isolated
    page-number island in the footer zone.

    Same darkness mask as the original thumbnail crop (subtract against a
    flat reference at ``threshold``). A bottom ink run is dropped only
    when it sits in the last 12% of the page, is at most 80 px / 4% of
    page height tall, and is separated from the run above by at least
    120 px / 8% of page height. Full-page questions keep their last
    content block because it is too tall or too close to the body.
    """
    from PIL import Image, ImageChops

    rgb = img.convert('RGB')
    threshold = max(0, min(255, int(threshold)))
    ref = Image.new('RGB', rgb.size, (threshold, threshold, threshold))
    darkness = ImageChops.subtract(ref, ImageChops.darker(rgb, ref))
    bbox = darkness.getbbox()
    if bbox is None:
        return None
    return _drop_isolated_bottom_mark(darkness, bbox)


def _ink_row_runs(darkness):
    """Half-open ``(y0, y1)`` runs of rows that contain any non-zero pixel."""
    try:
        import numpy as np
        arr = np.asarray(darkness.convert('L'))
        row_has = (arr > 0).any(axis=1)
        flags = row_has.tolist()
    except Exception:
        gray = darkness.convert('L')
        w, h = gray.size
        pix = gray.load()
        flags = []
        for y in range(h):
            ink = False
            for x in range(w):
                if pix[x, y]:
                    ink = True
                    break
            flags.append(ink)

    runs = []
    in_run = False
    start = 0
    for i, flag in enumerate(flags):
        if flag and not in_run:
            start = i
            in_run = True
        elif not flag and in_run:
            runs.append((start, i))
            in_run = False
    if in_run:
        runs.append((start, len(flags)))
    return runs


def _drop_isolated_bottom_mark(darkness, bbox):
    """See ``_content_bbox`` — drop a PAGE-number-sized footer-zone island."""
    _w, h = darkness.size
    if h < 200:
        return bbox
    runs = _ink_row_runs(darkness)
    if len(runs) < 2:
        return bbox
    y0, y1 = runs[-1]
    run_h = y1 - y0
    footer_zone = int(h * 0.88)
    max_run_h = max(80, int(h * 0.04))
    min_gap = max(120, int(h * 0.08))
    if y0 < footer_zone or run_h > max_run_h:
        return bbox
    prev_y1 = runs[-2][1]
    if (y0 - prev_y1) < min_gap:
        return bbox
    trimmed = darkness.crop((0, 0, darkness.size[0], y0))
    new_bbox = trimmed.getbbox()
    return new_bbox if new_bbox else bbox


def _crop_pixmap_image(pix, bottom_padding_px: int, whiteness_threshold: int,
                       transparent: bool, symmetric_horizontal_crop: bool,
                       text_area=None):
    """Cropped (optionally transparent) PIL Image of one page pixmap."""
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(pix.tobytes('png'))).convert('RGB')
    bbox = _content_bbox(img, whiteness_threshold)
    pad = max(0, int(bottom_padding_px))

    if bbox is None:
        # Page is entirely white. Keep a small thumbnail so the resolver
        # doesn't fall through to "not rendered yet" forever.
        cropped = img.crop((0, 0, min(img.size[0], 400), min(img.size[1], 200)))
    else:
        crop_box = _compute_crop_box(
            img_size=img.size, bbox=bbox, pad=pad,
            symmetric_horizontal=symmetric_horizontal_crop,
            text_area=text_area,
        )
        cropped = img.crop(crop_box)

    if transparent:
        # RGB → RGBA where alpha = 255 - luminance. White → 0 alpha,
        # antialiased grey → semi-transparent, black → opaque. This is
        # the standard "save as transparent PNG" trick — fast (no
        # per-pixel Python loop), and produces smooth edges.
        gray = cropped.convert('L')
        alpha = ImageOps.invert(gray)
        cropped = cropped.convert('RGBA')
        cropped.putalpha(alpha)
    return cropped


def _write_png_atomic(img, png_path: str, transparent: bool) -> None:
    os.makedirs(os.path.dirname(png_path), exist_ok=True)
    # Write to a temp sibling first, then atomically replace the target.
    # Without this, a concurrent reader could see a partially-written
    # PNG and return a corrupt response.
    tmp_path = png_path + '.tmp'
    # `optimize=True` is expensive for large RGBA PNGs. Skip it for the
    # transparent path so a stuck Word session doesn't compound a slow
    # save into a > 60 s tail.
    img.save(tmp_path, format='PNG', optimize=(not transparent))
    os.replace(tmp_path, png_path)


def _save_stitched_png(pages, png_path: str, bottom_padding_px: int = 24,
                       whiteness_threshold: int = 250,
                       transparent: bool = False,
                       symmetric_horizontal_crop: bool = False) -> None:
    """
    Crop each `(pixmap, text_area)` page like `_save_cropped_png` and stack
    them top to bottom, left-aligned (same look as a stitched batch IMG).
    Falls back to the first page alone if stitching fails.
    """
    try:
        from PIL import Image

        images = [
            _crop_pixmap_image(pix, bottom_padding_px, whiteness_threshold,
                               transparent, symmetric_horizontal_crop, text_area)
            for pix, text_area in pages
        ]
        mode = 'RGBA' if transparent else 'RGB'
        background = (0, 0, 0, 0) if transparent else (255, 255, 255)
        canvas = Image.new(mode, (max(im.width for im in images),
                                  sum(im.height for im in images)), background)
        y = 0
        for im in images:
            canvas.paste(im if im.mode == mode else im.convert(mode), (0, y))
            y += im.height
        _write_png_atomic(canvas, png_path, transparent)
    except Exception as e:
        logger.exception('Stitched PNG failed; saving page 1 only: %s', e)
        _save_cropped_png(pages[0][0], png_path, bottom_padding_px=bottom_padding_px,
                          whiteness_threshold=whiteness_threshold,
                          transparent=transparent,
                          symmetric_horizontal_crop=symmetric_horizontal_crop,
                          text_area=pages[0][1])


def _save_cropped_png(pix, png_path: str, bottom_padding_px: int = 24,
                      whiteness_threshold: int = 250,
                      transparent: bool = False,
                      symmetric_horizontal_crop: bool = False,
                      text_area=None) -> None:
    """
    Save a PyMuPDF Pixmap to `png_path` after cropping whitespace on every
    side.

    Strategy:
      * Convert the pixmap to a PIL Image.
      * Compute a "content mask" by diffing against a near-white reference
        image (`_content_bbox`). An isolated PAGE-number island in the
        footer zone is ignored so short questions crop tight.
      * Crop to that bbox plus `bottom_padding_px` of margin on **all four
        sides** (capped to image bounds). Vertical crop is always tight.
      * When `symmetric_horizontal_crop` is True, the horizontal crop on
        each side is limited to `min(left_white_margin, right_white_margin)`
        so a short question (e.g. a one-line equation in the middle of the
        page) keeps proportional whitespace. This produces visually
        consistent text scale across thumbnails when they're displayed at
        a uniform width (e.g. dashboard cards). When False, both sides are
        cropped tight to the content bounding box.
      * When `text_area` (`(x0, x1)` from `_text_area_px`) is given, the
        horizontal crop is that text area + padding instead (see
        `_compute_crop_box`).
      * Optionally apply a luminance-based alpha mask so the white page
        background becomes transparent. Antialiased grey text edges
        receive partial alpha for clean rendering against any backdrop.
      * Fall back to writing the un-cropped pixmap on any error so the
        caller always gets *some* file on disk.
    """
    try:
        from PIL import Image, ImageOps
    except ImportError:
        # Pillow should be present (it's already a dependency) but guard
        # the import so a broken environment still produces a thumbnail.
        pix.save(png_path)
        return

    try:
        cropped = _crop_pixmap_image(
            pix, bottom_padding_px, whiteness_threshold, transparent,
            symmetric_horizontal_crop, text_area,
        )
        _write_png_atomic(cropped, png_path, transparent)
    except Exception as e:
        logger.exception('Cropped-PNG save failed; falling back to raw pixmap: %s', e)
        try:
            os.makedirs(os.path.dirname(png_path), exist_ok=True)
            pix.save(png_path)
        except Exception as e2:
            logger.exception('Raw pixmap save also failed for %s: %s', png_path, e2)
