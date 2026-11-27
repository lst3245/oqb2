"""Resolve gathered DSE exam PDFs and locate a question's starting page.

Gathered DSE papers live under ``Shared/<SUBJECT>/DSE <SUBJECT> EN|CH/`` in
year folders (``2024/2024_P1A.pdf``) plus ``SP/`` and ``PP/`` for sample and
practice papers. Everything here is read-only against Shared/Source and writes
only disposable page-lookup JSON files under ``System/source_pdf_pages/``.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import logging
import os
import re
import threading
from typing import Iterable, Optional, Sequence

from app import storage

log = logging.getLogger(__name__)

_SUBJECT_RE = re.compile(r'^[A-Z0-9]{1,10}$')
_PAPER_RE = re.compile(r'^(PSP|PP|SP|P)(\d)([A-D])?$', re.IGNORECASE)
_SECTION_RE = re.compile(
    r'^(?:(?:SEC(?:TION)?\s*)?|P?(\d))([A-D])\d*$',
    re.IGNORECASE,
)
_NON_QUESTION_PDF_RE = re.compile(
    r'(marking|\bms\b|\banswers\b|suggested\s+answer|hint|analysis|evaluation)',
    re.IGNORECASE,
)
_CJK_RE = re.compile(r'[\u4e00-\u9fff]')
_ZH_PAPER_NUM = {'1': '一', '2': '二'}
_ZH_SECTION_LET = {'A': '甲', 'B': '乙', 'C': '丙', 'D': '丁'}

MATCH_DPI = 48
FAST_WIDTH_FRACTIONS = (0.78,)
FALLBACK_WIDTH_FRACTIONS = (0.90, 0.84, 0.72, 0.64, 0.54)
WIDTH_FRACTIONS = FAST_WIDTH_FRACTIONS + FALLBACK_WIDTH_FRACTIONS
MAX_CANDIDATE_IMAGES = 3
MIN_MATCH_SCORE = 0.35
MIN_MATCH_GAP = 0.08
MIN_MATCH_RATIO = 1.15
CACHE_SUBDIR = 'source_pdf_pages'
CACHE_SCHEMA_VERSION = 'v1'

# Small in-memory LRU of rendered page edge maps (keyed by path + size +
# mtime_ns + dpi) so subsequent uncached questions from the same paper skip
# PDF rasterisation. ~2-4 MB per 15-page PDF at 48 dpi.
_PAGE_EDGE_CACHE_MAX = 8
_PAGE_EDGE_CACHE: OrderedDict = OrderedDict()
_PAGE_EDGE_LOCK = threading.Lock()


@dataclass(frozen=True)
class SourcePdfMatch:
    """Resolved gathered PDF inside a subject's Shared directory."""
    lang: str        # 'EN' or 'CH'
    rel_path: str    # forward-slash path relative to Shared/<SUBJECT>
    abs_path: str    # validated absolute path via storage.safe_join


def preferred_lang(version: Optional[str]) -> str:
    """Map a card preview version (EN/CH/BI/ENO/CHO) to 'EN' or 'CH'."""
    v = (version or '').strip().upper()
    return 'CH' if v in ('CH', 'CHO') else 'EN'


def official_version_for_lang(lang: str) -> str:
    """Official scan asset version that corresponds to a PDF language folder."""
    return 'CHO' if (lang or '').strip().upper() == 'CH' else 'ENO'


def _section_letter(section: Optional[str], paper_num: str) -> Optional[str]:
    """Extract a section letter (A-D) from ``Question.section`` when it matches
    ``paper_num`` (e.g. ``1A1`` -> ``A``, ``2B`` -> ``B``, ``A`` -> ``A``; bare
    ``1`` -> ``None``)."""
    raw = (section or '').strip()
    if not raw:
        return None
    m = _SECTION_RE.match(raw)
    if not m:
        return None
    sec_num, letter = m.group(1), m.group(2)
    if sec_num and sec_num != paper_num:
        return None
    return letter.upper()


def parse_dse_paper(
    paper: Optional[str],
    year,
    section: Optional[str] = None,
) -> Optional[tuple[str, str, str, Optional[str]]]:
    """Parse ``(paper, year, section)`` into ``(folder, file_prefix, paper_num, letter)``.

    Sample/practice papers (``SP1``, ``PSP1A``, ``PP1A``) use the ``SP`` / ``PP``
    folders regardless of the row's stored year. Regular papers (``P1``, ``P1A``,
    ``P2``) require an integer year.
    """
    raw = (paper or '').strip()
    if not raw:
        return None
    m = _PAPER_RE.match(raw)
    if not m:
        return None
    prefix = m.group(1).upper()
    paper_num = m.group(2)
    letter = m.group(3).upper() if m.group(3) else _section_letter(section, paper_num)

    if prefix == 'PP':
        return ('PP', 'PP_', paper_num, letter)
    if prefix in ('SP', 'PSP'):
        return ('SP', 'SP_', paper_num, letter)

    try:
        yr = int(year)
    except (TypeError, ValueError):
        return None
    if yr < 1900 or yr > 2100:
        return None
    return (str(yr), f'{yr}_', paper_num, letter)


def candidate_paths(
    subject: Optional[str],
    source: Optional[str],
    year,
    paper: Optional[str],
    section: Optional[str] = None,
    version: Optional[str] = None,
) -> list[tuple[str, tuple[str, str, str]]]:
    """Ordered ``[(lang, (lang_dir, year_dir, filename)), ...]`` candidates.

    Only DSE question papers are considered; marking schemes (``*_MS.pdf``),
    examiner reports (``*_PER.pdf``), CE/AL, and question-bank items return [].
    Prefers the requested language (section split first, then whole paper),
    then falls back to the other language.
    """
    if (source or '').strip().upper() != 'DSE':
        return []
    subj = (subject or '').strip().upper()
    if not subj or not _SUBJECT_RE.match(subj):
        return []

    parsed = parse_dse_paper(paper, year, section)
    if parsed is None:
        return []
    folder, file_prefix, paper_num, letter = parsed

    filenames: list[str] = []
    if letter:
        filenames.append(f'{file_prefix}P{paper_num}{letter}.pdf')
    filenames.append(f'{file_prefix}P{paper_num}.pdf')

    pref = preferred_lang(version)
    langs = ('CH', 'EN') if pref == 'CH' else ('EN', 'CH')

    out: list[tuple[str, tuple[str, str, str]]] = []
    for lang in langs:
        lang_dir = f'DSE {subj} {lang}'
        for fname in filenames:
            out.append((lang, (lang_dir, folder, fname)))
    return out


def _resolve_tic_dse_pdf(
    subject_dir: str,
    folder: str,
    paper_num: str,
    letter: Optional[str],
    pref_lang: str,
) -> Optional[SourcePdfMatch]:
    """Fallback for ICT's ``HKDSE from TIC/<year> DSE/`` layout.

    Picks the best question-paper PDF (exact section > whole paper > combined
    P1P2, preferring ``pref_lang``) and excludes marking schemes, answers,
    hints, analyses, and evaluations.
    """
    if not folder.isdigit():
        return None
    year_sub = f'{folder} DSE'
    year_dir = storage.safe_join(subject_dir, 'HKDSE from TIC', year_sub)
    if not year_dir or not os.path.isdir(year_dir):
        return None

    try:
        entries = sorted(os.listdir(year_dir))
    except OSError:
        return None

    num_zh = _ZH_PAPER_NUM.get(paper_num, '')
    sec_zh = _ZH_SECTION_LET.get(letter or '', '')
    let_low = (letter or '').lower()

    best_candidates: list[tuple[int, int, str, str]] = []
    for fname in entries:
        if not fname.lower().endswith('.pdf'):
            continue
        if _NON_QUESTION_PDF_RE.search(fname):
            continue
        fl = fname.lower()
        lang = (
            'CH'
            if (_CJK_RE.search(fname) or '(chi)' in fl or '(ch)' in fl or '(c)' in fl)
            else 'EN'
        )
        pri: Optional[int] = None
        if letter:
            if (
                re.search(rf'(?:paper[\s_]*|p|ict[\s_]+){paper_num}[\s_]*{let_low}(?![a-z0-9])', fl)
                or re.search(rf'paper[\s_]*{paper_num}[\s_]+section[\s_]*{let_low}(?![a-z0-9])', fl)
                or (num_zh and sec_zh and f'試卷{num_zh}{sec_zh}部' in fname)
            ):
                pri = 1
        if pri is None and re.search(rf'(?:paper[\s_]*|(?<![a-z0-9])p){paper_num}(?![a-z0-9])', fl):
            # Reject a different section file (e.g. "Paper 1 Section B" when looking for P1A)
            if not re.search(r'section[\s_]*[a-d](?![a-z0-9])', fl) and not re.search(r'試卷[一二][甲乙丙丁]部', fname):
                pri = 2
        if pri is None and paper_num in ('1', '2') and re.search(r'p1[\s_&]*p2', fl):
            pri = 3
        if pri is not None:
            lang_rank = 0 if lang == pref_lang else 1
            best_candidates.append((lang_rank, pri, fname, lang))

    if not best_candidates:
        return None
    best_candidates.sort()
    _, _, chosen_name, chosen_lang = best_candidates[0]
    full = storage.safe_join(year_dir, chosen_name)
    if not full or not os.path.isfile(full):
        return None
    return SourcePdfMatch(
        lang=chosen_lang,
        rel_path=f'HKDSE from TIC/{year_sub}/{chosen_name}',
        abs_path=full,
    )


def resolve_source_pdf(
    subject: Optional[str],
    source: Optional[str],
    year,
    paper: Optional[str],
    section: Optional[str] = None,
    version: Optional[str] = None,
    *,
    shared_root: Optional[str] = None,
) -> Optional[SourcePdfMatch]:
    """Return the first existing gathered PDF for a question, or ``None``.

    Every filesystem join passes through ``storage.safe_join``.
    """
    subj = (subject or '').strip().upper()
    if not subj or not _SUBJECT_RE.match(subj):
        return None
    candidates = candidate_paths(subj, source, year, paper, section, version)
    if not candidates:
        return None

    if shared_root is not None:
        subject_dir = storage.safe_join(shared_root, subj)
    else:
        subject_dir = storage.shared_subject_dir(subj)
    if not subject_dir or not os.path.isdir(subject_dir):
        return None

    for lang, parts in candidates:
        full = storage.safe_join(subject_dir, *parts)
        if full and os.path.isfile(full):
            return SourcePdfMatch(
                lang=lang,
                rel_path='/'.join(parts),
                abs_path=full,
            )

    parsed = parse_dse_paper(paper, year, section)
    if parsed is not None:
        folder, _, paper_num, letter = parsed
        return _resolve_tic_dse_pdf(
            subject_dir, folder, paper_num, letter, preferred_lang(version),
        )
    return None


def pick_winning_page(
    scores: Sequence[tuple[float, int]],
    *,
    min_score: float = MIN_MATCH_SCORE,
    min_gap: float = MIN_MATCH_GAP,
    min_ratio: float = MIN_MATCH_RATIO,
) -> Optional[int]:
    """Choose a 1-based page from ``[(score, page_number), ...]``, or ``None``.

    Accepts the top page only when it is clearly ahead of the runner-up so a
    weak or ambiguous match falls back to page 1 rather than the wrong question.
    """
    if not scores:
        return None
    if len(scores) == 1:
        return int(scores[0][1])

    ranked = sorted(scores, key=lambda item: (item[0], -item[1]), reverse=True)
    best_score, best_page = ranked[0]
    second_score = ranked[1][0]

    if best_score < min_score:
        return None
    gap = best_score - second_score
    if gap < min_gap:
        return None
    if second_score > 0 and (best_score / second_score) < min_ratio and gap < 0.15:
        return None
    return int(best_page)


def _prep_edges(gray, cv2):
    """Blurred Canny edge map: robust to scan contrast and 1-2 px shifts."""
    edges = cv2.Canny(gray, 50, 150)
    return cv2.GaussianBlur(edges, (3, 3), 0)


def _trim_vertical(gray, np):
    """Trim blank top/bottom rows while keeping full horizontal crop width."""
    ys = np.where((gray < 245).any(axis=1))[0]
    if len(ys):
        return gray[ys[0]:ys[-1] + 1, :]
    return gray


def _score_crop_fractions(crop, page_edges, fractions, cv2) -> tuple[list[tuple[float, int]], bool]:
    """Score ``crop`` across ``fractions``, resizing templates once per unique
    page width instead of once per page."""
    ch, cw = crop.shape[:2]
    templ_by_width: dict[int, list] = {}
    scores: list[tuple[float, int]] = []
    any_matched = False

    for idx, p_edge in enumerate(page_edges):
        ph, pw = p_edge.shape[:2]
        if pw not in templ_by_width:
            templs = []
            for frac in fractions:
                w = int(pw * frac)
                h = max(8, int(round(ch * (w / cw))))
                if w < 24 or w >= pw - 2 or h < 8:
                    continue
                resized = cv2.resize(crop, (w, h), interpolation=cv2.INTER_AREA)
                templ = _prep_edges(resized, cv2)
                if float(templ.std()) >= 1.0:
                    templs.append(templ)
            templ_by_width[pw] = templs

        best = 0.0
        for templ in templ_by_width[pw]:
            if templ.shape[0] >= ph - 2:
                continue
            any_matched = True
            res = cv2.matchTemplate(p_edge, templ, cv2.TM_CCOEFF_NORMED)
            score = float(res.max())
            if score > best:
                best = score
        scores.append((best, idx + 1))

    return scores, any_matched


def _match_crop_to_page(crop_gray, page_edges, cv2, np) -> Optional[int]:
    """Find a clear winning 1-based page for one grayscale crop, or ``None``.

    Tries ``FAST_WIDTH_FRACTIONS`` (standard DSE text-block width) first; only
    runs the wider fallback sweep when the fast pass is inconclusive.
    """
    crop = _trim_vertical(crop_gray, np)
    ch, cw = crop.shape[:2]
    if ch < 8 or cw < 16:
        return None

    fast_scores, matched_fast = _score_crop_fractions(crop, page_edges, FAST_WIDTH_FRACTIONS, cv2)
    winner = pick_winning_page(fast_scores)
    if winner is not None:
        return winner

    fb_scores, matched_fb = _score_crop_fractions(crop, page_edges, FALLBACK_WIDTH_FRACTIONS, cv2)
    combined = [(max(a[0], b[0]), a[1]) for a, b in zip(fast_scores, fb_scores)]
    winner = pick_winning_page(combined)
    if winner is not None:
        return winner

    if not (matched_fast or matched_fb) and ch > cw:
        # Very tall crop (e.g. full-page scan): match its top half.
        top_crop = crop[:max(16, ch // 2), :]
        top_scores, _ = _score_crop_fractions(top_crop, page_edges, WIDTH_FRACTIONS, cv2)
        return pick_winning_page(top_scores)

    return None


def _load_page_edges(pdf_path: str, dpi: int, fitz, cv2, np):
    """Return ``(page_count, page_edges | None)``, using the small in-memory
    LRU cache keyed by ``(pdf_path, size, mtime_ns, dpi)``."""
    try:
        st = os.stat(pdf_path)
        cache_key = (pdf_path, st.st_size, st.st_mtime_ns, int(dpi))
    except OSError:
        cache_key = None

    if cache_key is not None:
        with _PAGE_EDGE_LOCK:
            cached = _PAGE_EDGE_CACHE.get(cache_key)
            if cached is not None:
                _PAGE_EDGE_CACHE.move_to_end(cache_key)
                return len(cached), cached

    doc = fitz.open(pdf_path)
    try:
        page_count = doc.page_count
        if page_count <= 1:
            return page_count, None
        page_edges = []
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                pix.height, pix.width
            ).copy()
            page_edges.append(_prep_edges(arr, cv2))
    finally:
        doc.close()

    if cache_key is not None:
        with _PAGE_EDGE_LOCK:
            _PAGE_EDGE_CACHE[cache_key] = page_edges
            _PAGE_EDGE_CACHE.move_to_end(cache_key)
            while len(_PAGE_EDGE_CACHE) > _PAGE_EDGE_CACHE_MAX:
                _PAGE_EDGE_CACHE.popitem(last=False)

    return page_count, page_edges


def find_question_page(
    pdf_path: str,
    image_paths: Sequence[str],
    *,
    dpi: int = MATCH_DPI,
) -> Optional[int]:
    """Locate the 1-based start page of a question in ``pdf_path``.

    Tries ``image_paths`` in reading order (up to ``MAX_CANDIDATE_IMAGES``);
    the first image that clearly wins one page decides the result. Returns
    ``None`` when no match is confident or required imaging libs are missing.
    """
    existing = [p for p in image_paths if p and os.path.isfile(p)][:MAX_CANDIDATE_IMAGES]
    try:
        import fitz
    except ImportError:
        return None

    try:
        import cv2
        import numpy as np
    except ImportError:
        log.warning('source_pdf: cv2/numpy unavailable; opening PDF at page 1')
        return None

    if not existing:
        doc = fitz.open(pdf_path)
        try:
            return 1 if doc.page_count == 1 else None
        finally:
            doc.close()

    page_count, page_edges = _load_page_edges(pdf_path, dpi, fitz, cv2, np)
    if page_count <= 0:
        return None
    if page_count == 1:
        return 1
    if not page_edges:
        return None

    for img_path in existing:
        try:
            raw = np.fromfile(img_path, dtype=np.uint8)
            crop_gray = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        except OSError:
            continue
        if crop_gray is None:
            continue
        winner = _match_crop_to_page(crop_gray, page_edges, cv2, np)
        if winner is not None:
            return winner
    return None


def cache_dir(system_root: Optional[str] = None) -> str:
    """Cache directory for matched page numbers (disposable under ``System/``)."""
    base = system_root if system_root is not None else storage.system_path()
    return os.path.join(base, CACHE_SUBDIR)


def _image_signatures(image_paths: Iterable[str]) -> tuple[list[str], list[tuple[str, int, int]]]:
    existing: list[str] = []
    sigs: list[tuple[str, int, int]] = []
    for p in image_paths:
        if not p:
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        if not os.path.isfile(p):
            continue
        existing.append(p)
        sigs.append((os.path.basename(p), st.st_size, st.st_mtime_ns))
        if len(existing) >= MAX_CANDIDATE_IMAGES:
            break
    return existing, sigs


def cache_file_path(
    cache_root: str,
    question_id: int,
    lang: str,
    rel_path: str,
    pdf_size: int,
    pdf_mtime_ns: int,
    image_sigs: Sequence[tuple[str, int, int]],
) -> Optional[str]:
    """Deterministic safe cache filename keyed by file size, mtime, and images."""
    key_payload = json.dumps(
        [
            CACHE_SCHEMA_VERSION,
            int(question_id),
            lang,
            rel_path,
            int(pdf_size),
            int(pdf_mtime_ns),
            list(image_sigs),
        ],
        separators=(',', ':'),
    )
    digest = hashlib.sha256(key_payload.encode('utf-8')).hexdigest()[:16]
    lang_tok = 'CH' if lang == 'CH' else 'EN'
    filename = f'q{int(question_id)}_{lang_tok}_{digest}.json'
    return storage.safe_join(cache_root, filename)


def resolve_question_page(
    question_id: int,
    match: SourcePdfMatch,
    image_paths: Sequence[str],
    *,
    system_root: Optional[str] = None,
) -> Optional[int]:
    """Return the cached or freshly matched 1-based start page, or ``None``."""
    try:
        pdf_stat = os.stat(match.abs_path)
    except OSError:
        return None

    existing_images, img_sigs = _image_signatures(image_paths)
    cdir = cache_dir(system_root)
    cpath = cache_file_path(
        cdir,
        question_id,
        match.lang,
        match.rel_path,
        pdf_stat.st_size,
        pdf_stat.st_mtime_ns,
        img_sigs,
    )

    if cpath and os.path.isfile(cpath):
        try:
            with open(cpath, 'r', encoding='utf-8') as fh:
                cached = json.load(fh)
            if isinstance(cached, dict) and 'page' in cached:
                val = cached['page']
                if val is None or (isinstance(val, int) and val >= 1):
                    return val
        except (OSError, ValueError, TypeError):
            pass

    page = find_question_page(match.abs_path, existing_images)

    if cpath:
        try:
            os.makedirs(cdir, exist_ok=True)
            tmp = f'{cpath}.{os.getpid()}.tmp'
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump({'page': page}, fh)
            os.replace(tmp, cpath)
        except OSError:
            pass

    return page
