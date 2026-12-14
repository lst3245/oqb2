"""
Dashboard routes for question browsing and filtering
"""
from flask import Blueprint, render_template, request, jsonify, session, current_app, send_file, abort, url_for, Response, g, make_response
from flask_login import login_required, current_user
from sqlalchemy import or_, and_, case
from sqlalchemy.orm import selectinload
from app import authz, db
from app.models import Question, QuestionAsset, Topic, Subtopic, Subject, Chapter, Subchapter
from app.utils import (natural_sort, apply_multi_sort, get_user_accessible_subjects,
                       enumerate_sort_groups, GROUPING_FIELDS,
                       parse_version_priority, VERSIONS, DEFAULT_VERSION_PRIORITY,
                       parse_format_priority, preview_format_priority)
from app.hierarchy import (
    ancestors as hier_ancestors, breadcrumb_parts, eager_load_tree,
    children as hier_children, descendants as hier_descendants,
    group_for_dashboard, is_stem,
    paginate_by_root, root as hier_root, question_root, stem_id_query, leaf_clause,
    is_block, part_position_label, whole_marks, question_unit_id,
)
from app import md_render, source_pdf
from app.question_scope import dashboard_qid_pattern
from app.i18n import display_name, t as _t
from app.tax_numbers import numbered_name, subject_numbers
from app.image_meta import apply_sheet_widths, cache_control, file_token, image_info
from app.storage import safe_join
import os
import re
import json

dashboard_bp = Blueprint('dashboard', __name__, url_prefix='/dashboard')


UNTAGGED_TOKEN = 'null'
UNTAGGED_SECTION_TOKEN = '__null__'


def normalize_sections(raw):
    """Section filter values as a list. Accepts the multi-select list or the
    legacy single string (``'all'`` / ``''`` mean no filter) that older saved
    profiles and localStorage still carry. Preserves ``UNTAGGED_SECTION_TOKEN``."""
    if not raw:
        return []
    if isinstance(raw, str):
        raw = [raw]
    out = []
    seen = set()
    for s in raw:
        if s is None:
            continue
        text = str(s).strip()
        if not text or text.lower() == 'all':
            continue
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out


def split_int_filter_tokens(raw, null_token=UNTAGGED_TOKEN):
    """Split a multi-select integer filter list into ``(ints, include_null)``.

    Non-digit tokens other than ``null_token`` are ignored; duplicates are
    removed while preserving order."""
    if not raw:
        return [], False
    if isinstance(raw, str):
        raw = [raw]
    ints = []
    seen = set()
    include_null = False
    null_lower = null_token.lower()
    for item in raw:
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        if text.lower() == null_lower:
            include_null = True
        elif text.isdigit():
            val = int(text)
            if val not in seen:
                seen.add(val)
                ints.append(val)
    return ints, include_null


def split_section_tokens(raw, null_token=UNTAGGED_SECTION_TOKEN):
    """Split normalized section values into ``(values, include_null)``."""
    sections = normalize_sections(raw)
    values = []
    seen = set()
    include_null = False
    for s in sections:
        if s == null_token:
            include_null = True
        elif s not in seen:
            seen.add(s)
            values.append(s)
    return values, include_null


def _descendants_of_matching_stems(qid_pattern):
    """Ids of every row under a stem whose QID matches ``qid_pattern``.

    The dashboard lists leaves only, and some children do not repeat their
    parent's QID: the range stem ``Q16-17`` holds ``Q16`` / ``Q17``. Without
    this, searching a range (or a shared block ``Q7~c``) finds nothing."""
    frontier = {i for (i,) in db.session.query(Question.id).filter(
        Question.qid.ilike(qid_pattern), Question.id.in_(stem_id_query()))}
    found = set()
    while frontier:
        kids = {i for (i,) in db.session.query(Question.id).filter(
            Question.parent_id.in_(frontier))} - found
        found |= kids
        frontier = kids
    return found


def _build_filtered_query(params):
    """
    Build the question query from a normalized filter-params dict (same shape as
    ``session['filter_params']`` plus ``qid_strict``). Returns a SQLAlchemy query
    (before ``.all()``). Shared by ``filter_questions`` and the sort-groups API so
    both see the exact same result set.
    """
    subject = params.get('subject')
    source_type = params.get('source_type')
    years = params.get('years') or []
    sections = normalize_sections(params.get('section'))
    topics = params.get('topics') or []
    topic_mode = params.get('topic_mode') or 'OR'
    subtopics = params.get('subtopics') or []
    subtopic_mode = params.get('subtopic_mode') or 'OR'
    is_crosstopic = params.get('is_crosstopic')
    is_crosssubtopic = params.get('is_crosssubtopic')
    chapters = params.get('chapters') or []
    subchapters = params.get('subchapters') or []
    levels = params.get('levels') or []
    q_type = params.get('q_type')
    qid_search = params.get('qid_search')
    qid_strict = params.get('qid_strict')
    qid_list = params.get('qids') or []
    id_list = params.get('ids') or []

    query = authz.scope_query(Question.query, Question.subject, 'viewer')

    # Explicit QID list - if provided, filter by exact QID matches and ignore all other filters.
    if qid_list:
        accessible_subjects = [s.id for s in get_user_accessible_subjects()]
        query = query.filter(
            Question.qid.in_(qid_list),
            Question.subject.in_(accessible_subjects)
        )
        subject = source_type = q_type = qid_search = None
        years = sections = topics = subtopics = chapters = subchapters = levels = []
    # Explicit DB id list - same override semantics as `qids` but keyed on Question.id.
    elif id_list:
        accessible_subjects = [s.id for s in get_user_accessible_subjects()]
        query = query.filter(
            Question.id.in_(id_list),
            Question.subject.in_(accessible_subjects)
        )
        subject = source_type = q_type = qid_search = None
        years = sections = topics = subtopics = chapters = subchapters = levels = []
    # Direct QID search - if provided, search by QID directly
    elif qid_search and qid_search.strip():
        qid_pattern = dashboard_qid_pattern(qid_search, bool(qid_strict))
        if qid_pattern:
            under = _descendants_of_matching_stems(qid_pattern)
            if under:
                query = query.filter(or_(Question.qid.ilike(qid_pattern), Question.id.in_(under)))
            else:
                query = query.filter(Question.qid.ilike(qid_pattern))

    # Filter by subject
    if subject:
        query = query.filter(Question.subject == subject)

    # Filter by source type
    if source_type:
        if source_type in ['DSE', 'CE', 'AL']:
            query = query.filter(Question.source == source_type)
        elif source_type == 'QB':
            query = query.filter(Question.source == 'QB')

    # Filter by years (for PP only)
    if years:
        year_ints, include_null = split_int_filter_tokens(years)
        if year_ints and include_null:
            query = query.filter(or_(Question.year.in_(year_ints), Question.year.is_(None)))
        elif year_ints:
            query = query.filter(Question.year.in_(year_ints))
        elif include_null:
            query = query.filter(Question.year.is_(None))

    # Filter by sections
    if sections:
        sec_vals, include_null = split_section_tokens(sections)
        null_sec = or_(Question.section.is_(None), Question.section == '')
        if sec_vals and include_null:
            query = query.filter(or_(Question.section.in_(sec_vals), null_sec))
        elif sec_vals:
            query = query.filter(Question.section.in_(sec_vals))
        elif include_null:
            query = query.filter(null_sec)

    # Filter by topics
    if topics:
        topic_ids, include_null = split_int_filter_tokens(topics)
        if topic_ids or include_null:
            if topic_mode == 'AND' and len(topic_ids) > 1:
                for tid in topic_ids:
                    query = query.filter(
                        or_(
                            Question.major_topic_id == tid,
                            Question.minor_topics.any(Topic.id == tid)
                        )
                    )
                if include_null:
                    query = query.filter(Question.major_topic_id.is_(None))
            else:
                clauses = []
                if topic_ids:
                    if is_crosstopic:
                        clauses.append(
                            or_(
                                Question.major_topic_id.in_(topic_ids),
                                Question.minor_topics.any(Topic.id.in_(topic_ids))
                            )
                        )
                    else:
                        clauses.append(Question.major_topic_id.in_(topic_ids))
                if include_null:
                    clauses.append(Question.major_topic_id.is_(None))
                query = query.filter(or_(*clauses) if len(clauses) > 1 else clauses[0])

    # Filter by subtopics
    if subtopics:
        subtopic_ids, include_null = split_int_filter_tokens(subtopics)
        if subtopic_ids or include_null:
            if subtopic_mode == 'AND' and len(subtopic_ids) > 1:
                for sid in subtopic_ids:
                    query = query.filter(
                        or_(
                            Question.major_subtopic_id == sid,
                            Question.subtopics.any(Subtopic.id == sid)
                        )
                    )
                if include_null:
                    query = query.filter(Question.major_subtopic_id.is_(None))
            else:
                clauses = []
                if subtopic_ids:
                    if is_crosssubtopic:
                        clauses.append(
                            or_(
                                Question.major_subtopic_id.in_(subtopic_ids),
                                Question.subtopics.any(Subtopic.id.in_(subtopic_ids))
                            )
                        )
                    else:
                        clauses.append(Question.major_subtopic_id.in_(subtopic_ids))
                if include_null:
                    clauses.append(Question.major_subtopic_id.is_(None))
                query = query.filter(or_(*clauses) if len(clauses) > 1 else clauses[0])

    # Filter by chapters
    if chapters:
        chapter_ids, include_null = split_int_filter_tokens(chapters)
        if chapter_ids and include_null:
            query = query.filter(or_(Question.chapter_id.in_(chapter_ids), Question.chapter_id.is_(None)))
        elif chapter_ids:
            query = query.filter(Question.chapter_id.in_(chapter_ids))
        elif include_null:
            query = query.filter(Question.chapter_id.is_(None))

    # Filter by subchapters
    if subchapters:
        subchapter_ids, include_null = split_int_filter_tokens(subchapters)
        if subchapter_ids and include_null:
            query = query.filter(or_(Question.subchapter_id.in_(subchapter_ids), Question.subchapter_id.is_(None)))
        elif subchapter_ids:
            query = query.filter(Question.subchapter_id.in_(subchapter_ids))
        elif include_null:
            query = query.filter(Question.subchapter_id.is_(None))

    # Filter by levels
    if levels:
        level_ints, include_null = split_int_filter_tokens(levels)
        if level_ints and include_null:
            query = query.filter(or_(Question.level.in_(level_ints), Question.level.is_(None)))
        elif level_ints:
            query = query.filter(Question.level.in_(level_ints))
        elif include_null:
            query = query.filter(Question.level.is_(None))

    # Filter by question type
    if q_type and q_type != 'all':
        query = query.filter(Question.q_type == q_type)

    # Leaves only unless the caller asked for a specific id/qid list (Show
    # Selected Only / health jump may include stem ids).
    if not qid_list and not id_list:
        query = query.filter(leaf_clause())

    return query


_PREVIEW_FORMAT_RANK = {'IMG': 0, 'MD': 1, 'DOC': 2}


def _format_ranks(subject_ids, override=None, override_subject=None):
    """``{subject_id: {format: rank}}`` for the cards on one page: the
    viewer's own order for ``override_subject``, else each subject's saved
    default (one query for the page)."""
    ids = sorted({s for s in subject_ids if s})
    stored = {}
    if ids:
        stored = dict(Subject.query
                      .with_entities(Subject.id, Subject.preview_format_priority)
                      .filter(Subject.id.in_(ids)).all())
    ranks = {}
    for sid in ids:
        raw = override if (override and sid == override_subject) else stored.get(sid)
        ranks[sid] = {f: i for i, f in enumerate(parse_format_priority(raw))}
    return ranks


def subject_format_defaults(subjects):
    """``{subject_id: [format, ...]}`` for the dashboard's Preview format menu."""
    return {s.id: parse_format_priority(s.preview_format_priority) for s in subjects}


_CARD_ASSET_TYPES = ('QUE', 'ANS', 'SOL', 'WHOLE')


def _prefetch_card_assets(question_ids):
    """``{question_id: [QuestionAsset]}`` for every asset type a card reads,
    in one query for the whole page."""
    by_question = {}
    if not question_ids:
        return by_question
    rows = QuestionAsset.query.filter(
        QuestionAsset.question_id.in_(list(question_ids)),
        QuestionAsset.asset_type.in_(_CARD_ASSET_TYPES),
    ).all()
    for a in rows:
        by_question.setdefault(a.question_id, []).append(a)
    return by_question


def _prefetch_card_tags(question_ids):
    """Load the tag relationships of the page's questions in a few queries
    (fills the already-loaded rows in the session) instead of one lazy load
    per card."""
    if not question_ids:
        return
    Question.query.options(
        selectinload(Question.minor_topics),
        selectinload(Question.subtopics),
        selectinload(Question.major_topic),
        selectinload(Question.major_subtopic),
        selectinload(Question.chapter),
        selectinload(Question.subchapter),
        # Stem headers sum their parts' marks (whole_marks walks children).
        selectinload(Question.children).selectinload(Question.children),
    ).filter(Question.id.in_(list(question_ids))).all()


def _ranked_assets(assets, asset_type, version_rank, file_format=None):
    """Assets of one type in VERSIONS, by version priority then part number
    (NULL part first, as MariaDB orders it)."""
    out = [a for a in assets
           if a.asset_type == asset_type and a.version in VERSIONS
           and (file_format is None or a.file_format == file_format)]
    out.sort(key=lambda a: (version_rank.get(a.version, len(version_rank)),
                            a.part_number is not None, a.part_number or 0, a.id))
    return out


def _effective_source_section(owner, fallback_q=None):
    """Best section hint for resolving a gathered paper without extra queries."""
    sec = owner.section
    if not sec and fallback_q is not None:
        sec = fallback_q.section
    if not sec:
        for ch in hier_children(owner):
            if ch.section:
                return ch.section
    return sec


def _card_source_pdf_url(owner, q, preview_version):
    """Dashboard URL for the gathered source PDF if one exists on disk, else None.
    Uses a request-local cache so a page of questions from the same paper does
    one existence check."""
    lang = source_pdf.preferred_lang(preview_version)
    section = _effective_source_section(owner, q)
    cache = getattr(g, '_source_pdf_cache', None)
    if cache is None:
        cache = {}
        g._source_pdf_cache = cache
    key = (owner.subject, owner.source, owner.year, owner.paper, section, lang)
    if key not in cache:
        cache[key] = source_pdf.resolve_source_pdf(
            owner.subject, owner.source, owner.year, owner.paper,
            section=section, version=lang,
        )
    match = cache[key]
    if match is None:
        return None
    return url_for('dashboard.open_source_pdf', question_id=owner.id, version=match.lang)


def _resolve_question_source_pdf(question, version):
    """Resolve ``(owner, SourcePdfMatch | None)`` for a question route."""
    owner = question_root(question)
    section = _effective_source_section(owner, question)
    match = source_pdf.resolve_source_pdf(
        owner.subject, owner.source, owner.year, owner.paper,
        section=section, version=version,
    )
    return owner, match


def _official_scan_paths(owner, lang):
    """Ordered absolute paths to official scan images (ENO/CHO) for matching
    the question's start page in the gathered PDF."""
    official_ver = source_pdf.official_version_for_lang(lang)
    nodes = [owner] + hier_descendants(owner)
    root_node = hier_root(owner)
    if getattr(root_node, 'id', None) != owner.id:
        nodes.append(root_node)
    node_ids = [n.id for n in nodes if getattr(n, 'id', None) is not None]
    if not node_ids:
        return []

    rows = (
        QuestionAsset.query
        .filter(
            QuestionAsset.question_id.in_(node_ids),
            QuestionAsset.asset_type.in_(('QUE', 'WHOLE')),
            QuestionAsset.file_format == 'IMG',
            QuestionAsset.version == official_ver,
        )
        .order_by(QuestionAsset.part_number.asc(), QuestionAsset.id.asc())
        .all()
    )
    first_by_key = {}
    for asset in rows:
        first_by_key.setdefault((asset.question_id, asset.asset_type), asset)

    paths = []
    seen = set()

    def _add(qid_int, atype):
        asset = first_by_key.get((qid_int, atype))
        if asset is None:
            return
        full = _source_file(asset.file_path)
        if full and full not in seen:
            seen.add(full)
            paths.append(full)

    # Root QUE first, then root WHOLE (unsplit original starts on the same
    # page and helps when the stem QUE is thin or absent), then children in
    # reading order.
    _add(owner.id, 'QUE')
    _add(owner.id, 'WHOLE')
    for node in nodes[1:]:
        _add(node.id, 'QUE')
    return paths


def _preview_images(assets):
    """``[{id, w, h, v}]`` for the card ``<img>`` tags. One stat per file;
    the header is read only when that file is new to this process.
    A missing file still keeps its id so the tag 404s as it does today."""
    out = []
    for asset in assets:
        full = _source_file(asset.file_path)
        info = image_info(asset.id, full) if full else None
        out.append(info or {'id': asset.id, 'w': None, 'h': None, 'v': None})
    return out


def _dashboard_card(q, version_rank, assets_by_question, *, role='leaf',
                    format_rank=None):
    """Card payload for the dashboard list (leaf or stem header).
    ``assets_by_question`` comes from ``_prefetch_card_assets``;
    ``format_rank`` orders formats within the winning version."""
    format_rank = format_rank or _PREVIEW_FORMAT_RANK
    assets = assets_by_question.get(q.id, [])
    que_assets = _ranked_assets(assets, 'QUE', version_rank)

    que_asset_ids = []
    que_images = []
    preview_mode = None
    preview_format = None
    preview_version = None
    preview_doc_asset_id = None
    preview_doc_filename = None
    preview_doc_file_path = None
    if que_assets:
        best_lang = que_assets[0].version
        preview_version = best_lang
        same_lang = [a for a in que_assets if a.version == best_lang]
        same_lang.sort(key=lambda a: (format_rank.get(a.file_format, 99),
                                      a.part_number))
        best_fmt = same_lang[0].file_format
        selected = [a for a in same_lang if a.file_format == best_fmt]
        selected.sort(key=lambda a: a.part_number)
        preview_format = best_fmt
        if best_fmt == 'IMG':
            preview_mode = 'image'
            que_asset_ids = [a.id for a in selected]
            que_images = _preview_images(selected)
        elif best_fmt == 'MD':
            preview_mode = 'html'
        else:
            doc_asset = selected[0]
            preview_doc_asset_id = doc_asset.id
            preview_doc_file_path = _forward_asset_path(doc_asset.file_path)
            preview_doc_filename = preview_doc_file_path.rsplit('/', 1)[-1]
            from app import doc_thumbnails as _doc_thumbnails
            if _doc_thumbnails.ensure_thumbnail(doc_asset.id):
                preview_mode = 'thumbnail'
            else:
                preview_mode = 'download'

    has_ans = any(a.asset_type == 'ANS' for a in assets)
    has_sol = any(a.asset_type == 'SOL' for a in assets)

    # Root-only WHOLE archive (unsplit original kept by PDF import / Split /
    # Combine). Surfaced on the group header as a view-only toggle; it is never
    # used by papers, Present slides, Explain or auto-tag.
    whole_asset_ids: list = []
    whole_images: list = []
    if role == 'stem':
        whole_assets = _ranked_assets(assets, 'WHOLE', version_rank, file_format='IMG')
        if whole_assets:
            best = whole_assets[0].version
            whole_rows = [a for a in whole_assets if a.version == best]
            whole_asset_ids = [a.id for a in whole_rows]
            whole_images = _preview_images(whole_rows)

    r = hier_root(q)
    pdf_owner = question_root(q)
    pdf_pref_ver = preview_version or next(iter(version_rank), None)
    source_pdf_url = _card_source_pdf_url(pdf_owner, q, pdf_pref_ver)
    card = {
        'id': q.id,
        'qid': q.qid,
        'source': q.source,
        'year': q.year,
        'paper': q.paper,
        'section': q.section,
        'qno': q.qno,
        'qno_end': q.qno_end,
        'parent_id': q.parent_id,
        'part': q.part,
        'root_id': getattr(r, 'id', q.id),
        'is_stem': role == 'stem',
        'needs_prev_parts': bool(getattr(q, 'needs_prev_parts', False)),
        'level': q.level,
        'q_type': q.q_type,
        'subject': q.subject,
        'major_topic': numbered_name(q.major_topic) if q.major_topic else 'N/A',
        'major_topic_id': q.major_topic_id,
        'major_subtopic': numbered_name(q.major_subtopic),
        'major_subtopic_id': q.major_subtopic_id,
        'minor_topic_ids': [t.id for t in q.minor_topics],
        'minor_topics': [numbered_name(t) for t in q.minor_topics],
        'subtopic_ids': [s.id for s in q.subtopics],
        'subtopics': [numbered_name(s) for s in q.subtopics],
        'chapter': display_name(q.chapter),
        'chapter_id': q.chapter_id,
        'subchapter': display_name(q.subchapter),
        'subchapter_id': q.subchapter_id,
        'description': q.description,
        'correct_percentage': q.correct_percentage,
        'marks': q.marks,
        # A stem's (or range stem's) own total over its leaves; None on leaves.
        'whole_marks': whole_marks(q)[0] if role == 'stem' else None,
        'que_asset_id': que_asset_ids[0] if que_asset_ids else None,
        'que_asset_ids': que_asset_ids,
        'que_images': que_images,
        'preview_mode': preview_mode,
        'preview_format': preview_format,
        'preview_version': preview_version,
        'preview_doc_asset_id': preview_doc_asset_id,
        'preview_doc_filename': preview_doc_filename,
        'preview_doc_file_path': preview_doc_file_path,
        'has_que': bool(que_assets),
        'has_ans': has_ans,
        'has_sol': has_sol,
        'has_whole': bool(whole_asset_ids),
        'whole_asset_ids': whole_asset_ids,
        'whole_images': whole_images,
        'source_pdf_url': source_pdf_url,
        'answer': q.answer,
        'comment': q.comment,
        'has_answer_text': bool(q.answer),
        'has_comment': bool(q.comment),
        'breadcrumb': breadcrumb_parts(q),
        'stem_qid': None,
        'stem_preview': None,
        'part_label': q.part,
        'child_count': 0,
    }
    return card


def _no_cache_html(template_name, **context):
    """Render HTML with ``private, no-cache`` so mobile Safari tabs / PWAs
    do not pair a stale dashboard shell with freshly swapped HTMX partials."""
    resp = make_response(render_template(template_name, **context))
    resp.headers['Cache-Control'] = 'private, no-cache'
    return resp


@dashboard_bp.route('/')
@login_required
def index():
    """Main dashboard page"""
    # Filter subjects based on user's access permissions
    subjects = get_user_accessible_subjects()
    
    if not subjects:
        # User has no subject access
        return _no_cache_html('dashboard.html', subjects=[], sort_config=[], no_access=True)
    
    # Get sort config from session or use default
    sort_config = session.get('sort_config', [{"field": "qid", "direction": "asc"}])
    subject_roles = current_user.get_subject_roles()
    return _no_cache_html('dashboard.html', subjects=subjects, sort_config=sort_config,
                          subject_roles=subject_roles,
                          subject_format_defaults=subject_format_defaults(subjects))

@dashboard_bp.route('/filter', methods=['POST', 'GET'])
@login_required
def filter_questions():
    """Filter questions based on criteria"""
    
    # Get filter parameters
    subject = request.args.get('subject') or request.form.get('subject')
    
    # Check subject access permission
    if subject and not current_user.has_subject_access(subject):
        return jsonify({'error': _t('Access denied to this subject')}), 403
    source_type = request.args.get('source_type') or request.form.get('source_type')
    years = request.args.getlist('years') or request.form.getlist('years')
    section = request.args.getlist('section') or request.form.getlist('section')
    topics = request.args.getlist('topics') or request.form.getlist('topics')
    topic_mode = request.args.get('topic_mode') or request.form.get('topic_mode') or 'OR'  # AND or OR
    subtopics = request.args.getlist('subtopics') or request.form.getlist('subtopics')
    subtopic_mode = request.args.get('subtopic_mode') or request.form.get('subtopic_mode') or 'OR'  # AND or OR
    is_crosstopic = request.args.get('is_crosstopic') or request.form.get('is_crosstopic')
    is_crosssubtopic = request.args.get('is_crosssubtopic') or request.form.get('is_crosssubtopic')
    chapters = request.args.getlist('chapters') or request.form.getlist('chapters')
    subchapters = request.args.getlist('subchapters') or request.form.getlist('subchapters')
    levels = request.args.getlist('levels') or request.form.getlist('levels')
    q_type = request.args.get('q_type') or request.form.get('q_type')
    qid_search = request.args.get('qid_search') or request.form.get('qid_search')  # Direct QID search
    qid_strict = (request.args.get('qid_strict') or request.form.get('qid_strict')) in ('on', 'true', '1', True)
    # Explicit QID list filter (comma-separated). When provided, overrides all other filters.
    # Used by the Admin → DB Health anomaly view to jump to a specific set of questions.
    qids_raw = request.args.get('qids') or request.form.get('qids')
    qid_list = [q.strip() for q in qids_raw.split(',') if q.strip()] if qids_raw else []
    # Explicit DB id list filter (comma-separated integer Question.id). When provided,
    # overrides all other filters. Used by the dashboard "Show Selected Only" feature
    # so the user can paginate through their full selection regardless of any topic /
    # level / subject filters configured in the sidebar. Access is still scoped to the
    # subjects the user has permission to view.
    ids_raw = request.args.get('ids') or request.form.get('ids')
    id_list = []
    if ids_raw:
        for tok in ids_raw.split(','):
            tok = tok.strip()
            if not tok:
                continue
            try:
                id_list.append(int(tok))
            except ValueError:
                continue
    page = int(request.args.get('page', 1))
    page_size = request.args.get('page_size') or request.form.get('page_size')
    # Ordered version priority (highest first). Accepts the new
    # `version_priority` comma list; falls back to the legacy single-value
    # `preview_language` for older clients / saved state.
    version_priority = parse_version_priority(
        request.args.get('version_priority') or request.form.get('version_priority'),
        legacy_preferred=(request.args.get('preview_language') or request.form.get('preview_language')),
    )
    # The viewer's own preview format order for the sidebar subject (blank =
    # each subject's default).
    format_override = request.args.get('format_priority') or request.form.get('format_priority')
    
    # Handle page size - default to config value or 20
    try:
        page_size = int(page_size) if page_size else None
    except (ValueError, TypeError):
        page_size = None
    
    # Limit page_size to reasonable values
    if page_size and page_size not in [10, 20, 50, 100]:
        page_size = 20
    
    # Get sort configuration - supports multi-level sorting
    # Format: [{"field": "qid", "direction": "asc"}, {"field": "year", "direction": "desc"}]
    sort_config_str = request.args.get('sort_config') or request.form.get('sort_config')
    if sort_config_str:
        try:
            sort_config = json.loads(sort_config_str)
        except json.JSONDecodeError:
            sort_config = [{"field": "qid", "direction": "asc"}]
    else:
        sort_config = [{"field": "qid", "direction": "asc"}]

    # Optional manual block ordering (drives Topic/Subtopic/Chapter/Subchapter
    # block drag-reorder). Kept separate from sort_config; ignored by
    # apply_multi_sort unless its `fields` match the active grouping fields.
    sort_group_order_str = request.args.get('sort_group_order') or request.form.get('sort_group_order')
    sort_group_order = None
    if sort_group_order_str:
        try:
            sort_group_order = json.loads(sort_group_order_str)
        except (json.JSONDecodeError, TypeError):
            sort_group_order = None

    # Store in session for pagination
    session['filter_params'] = {
        'subject': subject,
        'source_type': source_type,
        'years': years,
        'section': section,
        'topics': topics,
        'topic_mode': topic_mode,
        'subtopics': subtopics,
        'subtopic_mode': subtopic_mode,
        'is_crosstopic': is_crosstopic,
        'is_crosssubtopic': is_crosssubtopic,
        'chapters': chapters,
        'subchapters': subchapters,
        'levels': levels,
        'q_type': q_type,
        'qid_search': qid_search,
        'qid_strict': qid_strict,
        'qids': qid_list,
        'ids': id_list,
    }
    session['sort_config'] = sort_config
    session['sort_group_order'] = sort_group_order

    # Build query (shared with the sort-groups API via _build_filtered_query)
    query = eager_load_tree(_build_filtered_query(session['filter_params']))

    # Get all matching questions for sorting
    all_questions = query.all()
    
    # Apply multi-level sorting (with optional manual block ordering)
    sorted_questions = apply_multi_sort(all_questions, sort_config, group_order=sort_group_order)
    
    # Paginate by whole question: one page slot per root, all of a root's
    # matched parts on the same page (see hierarchy.paginate_by_root).
    per_page = page_size if page_size else current_app.config.get('QUESTIONS_PER_PAGE', 20)
    page_items, total, total_parts = paginate_by_root(sorted_questions, page, per_page)

    total_pages = (total + per_page - 1) // per_page
    
    # Prepare question data with assets
    # Version rank from the priority list (highest priority first).
    version_rank = {v: i for i, v in enumerate(version_priority)}

    groups_raw = group_for_dashboard(page_items)

    # Every card on this page is a page item or one of its ancestors (stem
    # headers, shared intros). Load their assets and tags up front.
    card_ids = set()
    for q in page_items:
        card_ids.add(q.id)
        card_ids.update(getattr(a, 'id', None) for a in hier_ancestors(q))
    card_ids.discard(None)
    assets_by_question = _prefetch_card_assets(card_ids)
    _prefetch_card_tags(card_ids)
    format_ranks = _format_ranks({q.subject for q in page_items},
                                 override=format_override, override_subject=subject)

    def _card(q, role):
        return _dashboard_card(q, version_rank, assets_by_question, role=role,
                               format_rank=format_ranks.get(q.subject))

    # Stem / substem checkboxes are aggregates over their descendant leaves in
    # the *whole* result set (not just this page), so ticking Q1 selects every
    # matched part of Q1 even when they spill onto the next page. Selection
    # itself stores leaf ids only (see docs/modules/dashboard.md).
    # A range preamble whose child questions are gone (Q23-24 alone) is
    # still a stem row, but it is the only thing left to select or delete.
    def _selectable(q):
        return not is_stem(q) or (bool(q.qno_end) and not hier_children(q))

    leaf_ids_under: dict = {}
    for q in sorted_questions:
        if not _selectable(q):
            continue
        if is_stem(q):
            leaf_ids_under.setdefault(q.id, []).append(q.id)
        for anc in hier_ancestors(q):
            leaf_ids_under.setdefault(getattr(anc, 'id', None), []).append(q.id)

    question_data = []
    question_groups = []
    for g in groups_raw:
        stem_card = None
        if g['stem'] is not None:
            stem_card = _card(g['stem'], 'stem')
            stem_card['child_count'] = len(g['leaves'])
            stem_card['is_stem'] = True
            stem_card['depth'] = 0
            stem_card['leaf_ids'] = leaf_ids_under.get(g['stem'].id, [])
        leaves = []
        # Ordered rows for the tree view: intermediate stems (e.g. Q1c, the
        # shared intro of (c)(i)/(c)(ii)) appear once, just before their first
        # part; every row carries `depth` for indentation.
        rows = []
        seen_substems = set()
        root_id = getattr(g['stem'], 'id', None)
        for q in g['leaves']:
            card = _card(q, 'leaf')
            stem_obj = g['stem']
            if stem_obj is None:
                r = hier_root(q)
                if is_stem(r) and getattr(r, 'id', None) != q.id:
                    stem_obj = r
            if stem_obj is not None and getattr(stem_obj, 'id', None) != q.id:
                src = stem_card or _card(stem_obj, 'stem')
                card['stem_qid'] = src['qid']
                card['stem_preview'] = {
                    'id': src['id'],
                    'qid': src['qid'],
                    'preview_mode': src['preview_mode'],
                    'preview_format': src['preview_format'],
                    'preview_version': src['preview_version'],
                    'que_asset_ids': src['que_asset_ids'],
                    'que_images': [dict(im) for im in (src.get('que_images') or [])],
                    'preview_doc_asset_id': src['preview_doc_asset_id'],
                    'preview_doc_filename': src['preview_doc_filename'],
                    'preview_doc_file_path': src['preview_doc_file_path'],
                    'has_que': src['has_que'],
                }
            if stem_card is not None:
                chain = [a for a in hier_ancestors(q)
                         if getattr(a, 'id', None) != root_id]
                # A shared block (Q7~c) sits at the level of the parts it
                # introduces and does not indent them: (c) lines up with (a).
                depth_i = 0
                for anc in chain:
                    aid = getattr(anc, 'id', None)
                    if not is_block(anc):
                        depth_i += 1
                    if aid in seen_substems:
                        continue
                    seen_substems.add(aid)
                    sub = _card(anc, 'stem')
                    sub['is_stem'] = True
                    sub['depth'] = depth_i + (1 if is_block(anc) else 0)
                    sub['child_count'] = len(hier_children(anc))
                    sub['stem_qid'] = stem_card['qid']
                    sub['leaf_ids'] = leaf_ids_under.get(aid, [])
                    rows.append({'kind': 'substem', 'card': sub})
                card['depth'] = sum(1 for a in chain if not is_block(a)) + 1
            else:
                card['depth'] = 0
            rows.append({'kind': 'leaf', 'card': card})
            leaves.append(card)
            question_data.append(card)
        if stem_card is not None and not leaves:
            question_data.append(stem_card)
        if stem_card is not None:
            main_lists = []
            if stem_card.get('preview_mode') == 'image':
                main_lists.append(stem_card.get('que_images'))
            for row in rows:
                rc = row['card']
                if rc.get('preview_mode') == 'image':
                    main_lists.append(rc.get('que_images'))
            apply_sheet_widths(main_lists)
            if stem_card.get('whole_images'):
                apply_sheet_widths([stem_card['whole_images']])
        else:
            for leaf in leaves:
                bg = leaf.get('stem_preview')
                bg_imgs = (
                    bg.get('que_images')
                    if (bg and bg.get('has_que') and bg.get('preview_mode') == 'image')
                    else None
                )
                leaf_imgs = leaf.get('que_images') if leaf.get('preview_mode') == 'image' else None
                apply_sheet_widths([bg_imgs, leaf_imgs])
        question_groups.append({'stem': stem_card, 'leaves': leaves, 'rows': rows})
    
    # Select-all uses leaves only so a stem header is not double-counted.
    selectable = [q for q in sorted_questions if _selectable(q)]
    all_question_ids = [q.id for q in selectable]
    # Parallel list: which whole question each id counts toward (selection badge).
    all_question_units = [question_unit_id(q) for q in selectable]
    
    # Get subjects user has admin access to for showing edit buttons
    admin_subjects = current_user.get_admin_subjects()
    
    # If AJAX request, return JSON
    if request.headers.get('HX-Request'):
        return _no_cache_html('partials/question_list.html',
                              questions=question_data,
                              question_groups=question_groups,
                              page=page,
                              total_pages=total_pages,
                              total=total,
                              total_parts=total_parts,
                              all_question_ids=all_question_ids,
                              all_question_units=all_question_units,
                              sort_config=sort_config,
                              admin_subjects=admin_subjects)
    
    # Otherwise return full page
    subjects = get_user_accessible_subjects()
    return _no_cache_html('dashboard.html',
                          subjects=subjects,
                          subject_format_defaults=subject_format_defaults(subjects),
                          questions=question_data,
                          question_groups=question_groups,
                          page=page,
                          total_pages=total_pages,
                          total=total,
                          total_parts=total_parts,
                          all_question_ids=all_question_ids,
                          all_question_units=all_question_units,
                          sort_config=sort_config,
                          admin_subjects=admin_subjects)

@dashboard_bp.route('/api/sort-groups', methods=['POST'])
@login_required
def get_sort_groups():
    """
    Enumerate the grouping-blocks (Topic / Subtopic / Chapter / Subchapter
    combinations) for the current filter, so the frontend can present them for
    manual drag-reordering.

    Accepts the same filter fields as ``/filter`` plus ``group_fields`` (JSON
    array or comma list). Returns ``{group_fields, blocks: [{key, labels, count}]}``
    in the saved taxonomy order (admin Topics / Chapters lists).
    """
    # Parse requested grouping fields
    gf_raw = request.form.get('group_fields') or request.args.get('group_fields') or ''
    group_fields = []
    if gf_raw:
        try:
            parsed = json.loads(gf_raw)
            if isinstance(parsed, list):
                group_fields = [f for f in parsed if f in GROUPING_FIELDS]
        except (json.JSONDecodeError, TypeError):
            group_fields = [f.strip() for f in gf_raw.split(',') if f.strip() in GROUPING_FIELDS]
    if not group_fields:
        return jsonify({'group_fields': [], 'blocks': []})

    # Subject access check (mirrors filter_questions)
    subject = request.form.get('subject') or request.args.get('subject')
    if subject and not current_user.has_subject_access(subject):
        return jsonify({'error': _t('Access denied to this subject')}), 403

    # Build normalized filter params (same shape _build_filtered_query expects)
    qids_raw = request.form.get('qids') or request.args.get('qids')
    qid_list = [q.strip() for q in qids_raw.split(',') if q.strip()] if qids_raw else []
    ids_raw = request.form.get('ids') or request.args.get('ids')
    id_list = []
    if ids_raw:
        for tok in ids_raw.split(','):
            tok = tok.strip()
            if tok:
                try:
                    id_list.append(int(tok))
                except ValueError:
                    continue

    params = {
        'subject': subject,
        'source_type': request.form.get('source_type') or request.args.get('source_type'),
        'years': request.form.getlist('years') or request.args.getlist('years'),
        'section': request.form.getlist('section') or request.args.getlist('section'),
        'topics': request.form.getlist('topics') or request.args.getlist('topics'),
        'topic_mode': request.form.get('topic_mode') or request.args.get('topic_mode') or 'OR',
        'subtopics': request.form.getlist('subtopics') or request.args.getlist('subtopics'),
        'subtopic_mode': request.form.get('subtopic_mode') or request.args.get('subtopic_mode') or 'OR',
        'is_crosstopic': request.form.get('is_crosstopic') or request.args.get('is_crosstopic'),
        'is_crosssubtopic': request.form.get('is_crosssubtopic') or request.args.get('is_crosssubtopic'),
        'chapters': request.form.getlist('chapters') or request.args.getlist('chapters'),
        'subchapters': request.form.getlist('subchapters') or request.args.getlist('subchapters'),
        'levels': request.form.getlist('levels') or request.args.getlist('levels'),
        'q_type': request.form.get('q_type') or request.args.get('q_type'),
        'qid_search': request.form.get('qid_search') or request.args.get('qid_search'),
        'qid_strict': (request.form.get('qid_strict') or request.args.get('qid_strict')) in ('on', 'true', '1', True),
        'qids': qid_list,
        'ids': id_list,
    }

    query = _build_filtered_query(params)
    questions = query.all()
    blocks = enumerate_sort_groups(questions, group_fields)
    return jsonify({'group_fields': group_fields, 'blocks': blocks})


def _tax_names(node):
    """``name`` in the request's taxonomy mode (``oqb_tax_lang``) plus both
    stored names, so client search can match either language."""
    return {'name': display_name(node), 'name_en': node.name, 'name_zh': node.name_zh}


def _subtopic_numbers_for(topic_ids):
    """``{subtopic_id: '1.1'}`` for subjects that prefix subtopic numbers.

    The topic index comes from that subject's whole topic list, so a subtopic
    under topic 3 is ``3.1`` even when the request only asked for topic 3.
    """
    if not topic_ids:
        return {}
    subject_ids = {
        row[0] for row in db.session.query(Topic.subject_id)
        .filter(Topic.id.in_(topic_ids)).distinct()
    }
    numbers = {}
    for sid in subject_ids:
        numbers.update(subject_numbers(sid)[1])
    return numbers


@dashboard_bp.route('/api/selection-units', methods=['POST'])
@login_required
def selection_units():
    """Which whole question each selected id counts toward, for the
    "N questions · M parts selected" badge. JSON ``{ids: [...]}`` →
    ``{units: {"<id>": <question id>}}``. Ids outside the caller's subjects or
    no longer in the DB are left out."""
    data = request.get_json(silent=True) or {}
    ids = []
    for v in data.get('ids') or []:
        try:
            ids.append(int(v))
        except (TypeError, ValueError):
            continue
    if not ids:
        return jsonify({'units': {}})
    accessible = [s.id for s in get_user_accessible_subjects()]
    rows = eager_load_tree(Question.query.filter(
        Question.id.in_(ids), Question.subject.in_(accessible),
    )).all()
    return jsonify({'units': {str(q.id): question_unit_id(q) for q in rows}})


@dashboard_bp.route('/api/topics/<subject_id>')
@login_required
def get_topics(subject_id):
    """Get topics for a subject (hidden ones only with ``include_hidden=1``).
    With ``with_meta=1``, returns ``{items, has_untagged}``."""
    with_meta = request.args.get('with_meta') == '1'
    # Check subject access
    if not current_user.has_subject_access(subject_id):
        return jsonify({'items': [], 'has_untagged': False} if with_meta else [])
    
    query = Topic.query.filter_by(subject_id=subject_id)
    if request.args.get('include_hidden', '0') != '1':
        query = query.filter(Topic.hidden == False)
    topics = query.order_by(Topic.sort_order, Topic.id).all()
    topic_nums = subject_numbers(subject_id)[0]
    items = [dict(
        _tax_names(t), id=t.id, hidden=t.hidden, number=topic_nums.get(t.id),
    ) for t in topics]
    if with_meta:
        has_untagged = (
            db.session.query(Question.id)
            .filter(
                Question.subject == subject_id,
                Question.major_topic_id.is_(None),
                leaf_clause(),
            )
            .limit(1)
            .first()
            is not None
        )
        return jsonify({'items': items, 'has_untagged': has_untagged})
    return jsonify(items)

@dashboard_bp.route('/api/subtopics')
@login_required
def get_subtopics():
    """Get subtopics for selected topics
    
    Query params:
        topic_ids: comma-separated topic IDs
        include_hidden: if '1', include hidden subtopics (for admin edit modes)
        q_type: 'all', 'MC', or 'CQ' - filter question counts by type
        with_meta: if '1', return ``{items, has_untagged}``
    """
    with_meta = request.args.get('with_meta') == '1'
    topic_ids = request.args.get('topic_ids', '').split(',')
    topic_ids = [int(tid) for tid in topic_ids if tid.isdigit()]
    include_hidden = request.args.get('include_hidden', '0') == '1'
    q_type = request.args.get('q_type', 'all')
    
    if not topic_ids:
        return jsonify({'items': [], 'has_untagged': False} if with_meta else [])
    owners = authz.taxonomy_subjects(Topic, topic_ids)
    if not owners:
        return jsonify({'items': [], 'has_untagged': False} if with_meta else [])
    authz.require_subjects(owners, 'viewer')
    
    query = Subtopic.query.filter(Subtopic.topic_id.in_(topic_ids))
    
    # Filter hidden subtopics unless explicitly included
    if not include_hidden:
        query = query.filter(Subtopic.hidden == False)
    
    subtopics = query.order_by(Subtopic.sort_order).all()
    sub_nums = _subtopic_numbers_for(topic_ids)

    # Per subtopic: leaf questions with it as major OR in the M2M, counted per
    # q_type. `count` honours the q_type filter; `types` lists every type present
    # regardless of it (the MC / CQ chips).
    result = []
    for s in subtopics:
        type_counts = dict(
            db.session.query(Question.q_type, db.func.count(Question.id))
            .filter(
                or_(
                    Question.major_subtopic_id == s.id,
                    Question.subtopics.any(Subtopic.id == s.id)
                ),
                leaf_clause(),
            )
            .group_by(Question.q_type)
            .all()
        )
        if q_type and q_type != 'all':
            count = type_counts.get(q_type, 0)
        else:
            count = sum(type_counts.values())
        result.append(dict(
            _tax_names(s),
            id=s.id,
            topic_id=s.topic_id,
            hidden=s.hidden,
            count=count,
            types=[t for t in ('MC', 'CQ') if type_counts.get(t)],
            number=sub_nums.get(s.id),
        ))

    if with_meta:
        untagged_q = db.session.query(Question.id).filter(
            or_(
                Question.major_topic_id.in_(topic_ids),
                Question.minor_topics.any(Topic.id.in_(topic_ids)),
            ),
            Question.major_subtopic_id.is_(None),
            leaf_clause(),
        )
        if q_type and q_type != 'all':
            untagged_q = untagged_q.filter(Question.q_type == q_type)
        has_untagged = untagged_q.limit(1).first() is not None
        return jsonify({'items': result, 'has_untagged': has_untagged})
    return jsonify(result)

@dashboard_bp.route('/api/chapters/<subject_id>')
@login_required
def get_chapters(subject_id):
    """Get chapters for a subject (hidden ones only with ``include_hidden=1``).
    With ``with_meta=1``, returns ``{items, has_untagged}``."""
    with_meta = request.args.get('with_meta') == '1'
    # Check subject access
    if not current_user.has_subject_access(subject_id):
        return jsonify({'items': [], 'has_untagged': False} if with_meta else [])
    
    query = Chapter.query.filter_by(subject_id=subject_id)
    if request.args.get('include_hidden', '0') != '1':
        query = query.filter(Chapter.hidden == False)
    chapters_list = query.order_by(Chapter.sort_order, Chapter.id).all()
    items = [dict(_tax_names(c), id=c.id, hidden=c.hidden) for c in chapters_list]
    if with_meta:
        has_untagged = (
            db.session.query(Question.id)
            .filter(
                Question.subject == subject_id,
                Question.chapter_id.is_(None),
                leaf_clause(),
            )
            .limit(1)
            .first()
            is not None
        )
        return jsonify({'items': items, 'has_untagged': has_untagged})
    return jsonify(items)

@dashboard_bp.route('/api/subchapters')
@login_required
def get_subchapters():
    """Get subchapters for selected chapters
    
    Query params:
        chapter_ids: comma-separated chapter IDs
        include_hidden: if '1', include hidden subchapters (for admin edit modes)
        with_meta: if '1', return ``{items, has_untagged}``
    """
    with_meta = request.args.get('with_meta') == '1'
    chapter_ids = request.args.get('chapter_ids', '').split(',')
    chapter_ids = [int(cid) for cid in chapter_ids if cid.isdigit()]
    include_hidden = request.args.get('include_hidden', '0') == '1'
    
    if not chapter_ids:
        return jsonify({'items': [], 'has_untagged': False} if with_meta else [])
    owners = authz.taxonomy_subjects(Chapter, chapter_ids)
    if not owners:
        return jsonify({'items': [], 'has_untagged': False} if with_meta else [])
    authz.require_subjects(owners, 'viewer')
    
    query = Subchapter.query.filter(Subchapter.chapter_id.in_(chapter_ids))
    
    # Filter hidden subchapters unless explicitly included
    if not include_hidden:
        query = query.filter(Subchapter.hidden == False)
    
    subchapters_list = query.order_by(Subchapter.sort_order).all()
    items = [dict(_tax_names(sc), id=sc.id, chapter_id=sc.chapter_id, hidden=sc.hidden)
             for sc in subchapters_list]
    if with_meta:
        has_untagged = (
            db.session.query(Question.id)
            .filter(
                Question.chapter_id.in_(chapter_ids),
                Question.subchapter_id.is_(None),
                leaf_clause(),
            )
            .limit(1)
            .first()
            is not None
        )
        return jsonify({'items': items, 'has_untagged': has_untagged})
    return jsonify(items)

@dashboard_bp.route('/api/years/<subject_id>/<source>')
@login_required
def get_years(subject_id, source):
    """Get available years for a subject and source.
    With ``with_meta=1``, returns ``{values, has_untagged}``."""
    with_meta = request.args.get('with_meta') == '1'
    # Check subject access
    if not current_user.has_subject_access(subject_id):
        return jsonify({'values': [], 'has_untagged': False} if with_meta else [])
    
    years = db.session.query(Question.year)\
        .filter(Question.subject == subject_id)\
        .filter(Question.source == source)\
        .filter(Question.year.isnot(None))\
        .distinct()\
        .order_by(Question.year.desc())\
        .all()
    values = [y[0] for y in years]
    if with_meta:
        has_untagged = (
            db.session.query(Question.id)
            .filter(
                Question.subject == subject_id,
                Question.source == source,
                Question.year.is_(None),
                leaf_clause(),
            )
            .limit(1)
            .first()
            is not None
        )
        return jsonify({'values': values, 'has_untagged': has_untagged})
    return jsonify(values)

@dashboard_bp.route('/api/sections/<subject_id>/<source>')
@login_required
def get_sections(subject_id, source):
    """Get available sections for a subject and source.
    With ``with_meta=1``, returns ``{values, has_untagged}``."""
    with_meta = request.args.get('with_meta') == '1'
    # Check subject access
    if not current_user.has_subject_access(subject_id):
        return jsonify({'values': [], 'has_untagged': False} if with_meta else [])
    
    sections = db.session.query(Question.section)\
        .filter(Question.subject == subject_id)\
        .filter(Question.source == source)\
        .filter(Question.section.isnot(None))\
        .filter(Question.section != '')\
        .distinct()\
        .order_by(Question.section)\
        .all()
    values = [s[0] for s in sections]
    if with_meta:
        has_untagged = (
            db.session.query(Question.id)
            .filter(
                Question.subject == subject_id,
                Question.source == source,
                or_(Question.section.is_(None), Question.section == ''),
                leaf_clause(),
            )
            .limit(1)
            .first()
            is not None
        )
        return jsonify({'values': values, 'has_untagged': has_untagged})
    return jsonify(values)

def _forward_asset_path(file_path):
    """Stored asset paths use forward slashes. Tolerate a legacy backslash row."""
    return (file_path or '').replace('\\', '/')


def _asset_rel_path(filepath):
    """Forward-slash library path, or None when it is not a relative asset path."""
    rel = _forward_asset_path(filepath).strip().lstrip('/')
    if not rel:
        return None
    parts = rel.split('/')
    if any(part in ('', '.', '..') for part in parts):
        return None
    return rel


def _require_question_subject(question):
    if question is None or not current_user.has_subject_access(question.subject):
        abort(403)


def _require_asset_subject(asset):
    question = Question.query.get(asset.question_id) if asset is not None else None
    _require_question_subject(question)


def _source_file(rel_path):
    rel = _forward_asset_path(rel_path)
    full = safe_join(current_app.config['SOURCE_PATH'], *rel.split('/'))
    if not full or not os.path.isfile(full):
        return None
    return full


@dashboard_bp.route('/files/<path:filepath>')
@login_required
def serve_file(filepath):
    """Serve a library file that is a registered asset in a subject the user can access."""
    rel = _asset_rel_path(filepath)
    if rel is None:
        abort(404)
    # Match a legacy row still stored with backslashes. The boot patch
    # rewrites those; this keeps a preview working if one is written again.
    legacy = rel.replace('/', '\\')
    path_match = QuestionAsset.file_path == rel
    if legacy != rel:
        path_match = or_(path_match, QuestionAsset.file_path == legacy)
    assets = QuestionAsset.query.filter(path_match).all()
    if not assets:
        abort(404)
    questions = Question.query.filter(
        Question.id.in_({a.question_id for a in assets})
    ).all()
    if not questions or not any(current_user.has_subject_access(q.subject) for q in questions):
        abort(403)
    full_path = _source_file(rel)
    if full_path is None:
        abort(404)
    return send_file(full_path)

@dashboard_bp.route('/api/asset/<int:asset_id>')
@login_required
def get_asset(asset_id):
    """Get asset information"""
    asset = QuestionAsset.query.get_or_404(asset_id)
    _require_asset_subject(asset)
    file_url = f"/dashboard/files/{_forward_asset_path(asset.file_path)}"
    
    return jsonify({
        'id': asset.id,
        'type': asset.asset_type,
        'format': asset.file_format,
        'version': asset.version,
        'url': file_url
    })


@dashboard_bp.route('/api/asset_preview/<int:asset_id>')
@login_required
def get_asset_preview(asset_id):
    """Get asset file for preview"""
    asset = QuestionAsset.query.get_or_404(asset_id)
    _require_asset_subject(asset)
    full_path = _source_file(asset.file_path)
    if full_path is None:
        return _t('File not found'), 404

    # ``v`` is a cache-buster (mtime + size), not an access check. A match
    # may stay in this browser for a week; any other caller revalidates so
    # a replaced file cannot linger under the old URL. DOC thumbnails are
    # a different route and stay no-cache.
    token = file_token(full_path)
    response = send_file(full_path, conditional=True)
    response.headers['Cache-Control'] = cache_control(request.args.get('v'), token)
    return response


@dashboard_bp.route('/source-pdf/<int:question_id>')
@login_required
def open_source_pdf(question_id):
    """Locate the question's start page in its gathered source PDF (cached by
    size/mtime) and open the inline file URL at ``#page=N``."""
    question = eager_load_tree(
        Question.query.filter(Question.id == question_id)
    ).first_or_404()
    authz.require_subject(question.subject, 'viewer')
    version = request.args.get('version', '')
    owner, match = _resolve_question_source_pdf(question, version)
    if match is None:
        abort(404)
    image_paths = _official_scan_paths(owner, match.lang)
    page = source_pdf.resolve_question_page(owner.id, match, image_paths)
    file_url = url_for('dashboard.source_pdf_file', question_id=owner.id, version=match.lang)
    target_url = f'{file_url}#page={page}' if page else file_url
    return render_template('source_pdf_open.html', target_url=target_url)


@dashboard_bp.route('/source-pdf/<int:question_id>/file')
@login_required
def source_pdf_file(question_id):
    """Stream the resolved gathered source PDF inline for the browser viewer."""
    question = eager_load_tree(
        Question.query.filter(Question.id == question_id)
    ).first_or_404()
    authz.require_subject(question.subject, 'viewer')
    version = request.args.get('version', '')
    _, match = _resolve_question_source_pdf(question, version)
    if match is None:
        abort(404)
    resp = send_file(
        match.abs_path,
        mimetype='application/pdf',
        as_attachment=False,
        download_name=os.path.basename(match.abs_path),
        conditional=True,
    )
    resp.headers['Cache-Control'] = 'private, no-cache'
    return resp

@dashboard_bp.route('/api/question/<int:question_id>/assets/<asset_type>')
@login_required
def get_question_asset(question_id, asset_type):
    """Get all asset parts for a question and type, ordered by part_number"""
    question = Question.query.get_or_404(question_id)
    _require_question_subject(question)
    assets = QuestionAsset.query.filter_by(
        question_id=question_id,
        asset_type=asset_type
    ).order_by(
        QuestionAsset.version.desc(),  # Prefer EN
        QuestionAsset.part_number
    ).all()
    
    if not assets:
        return jsonify({'error': _t('Asset not found')}), 404
    
    # Pick the best version group (version of first result after ordering)
    best_ver = assets[0].version
    selected = [a for a in assets if a.version == best_ver]
    
    parts = []
    for asset in selected:
        parts.append({
            'id': asset.id,
            'type': asset.asset_type,
            'format': asset.file_format,
            'version': asset.version,
            'part_number': asset.part_number,
            'url': f"/dashboard/files/{_forward_asset_path(asset.file_path)}"
        })
    
    return jsonify({
        'parts': parts,
        # Keep backward-compat single-asset fields from the first part
        'id': parts[0]['id'],
        'type': parts[0]['type'],
        'format': parts[0]['format'],
        'version': parts[0]['version'],
        'url': parts[0]['url']
    })


# Format preference for the unified preview resolver.
# Lower number = preferred. IMG first (rich rendering), then MD (rendered HTML),
# then DOC (download-only). Mirrored in app/generator.py for generation order.
_PREVIEW_FORMAT_ORDER = {'IMG': 0, 'MD': 1, 'DOC': 2}


def _resolve_preview_assets(question_id, asset_type, version_priority,
                            force_format=None, format_priority=None):
    """
    Pick the best asset group for a question's asset_type.

    Order: version priority (the ordered list, highest priority first), then
    format (``format_priority``; default IMG > MD > DOC). All parts in the
    winning (version, format) group are returned in part_number order.

    ``force_format`` (IMG/MD/DOC) restricts the candidates to that format only
    — used by the edit-question modal's per-slot MD preview card so it renders
    the MD even when a higher-priority IMG exists for the same slot.
    """
    assets = QuestionAsset.query.filter_by(
        question_id=question_id, asset_type=asset_type
    ).all()
    if force_format:
        assets = [a for a in assets if a.file_format == force_format]
    if not assets:
        return None, None, []

    ver_rank_map = {v: i for i, v in enumerate(version_priority)}

    def ver_rank(a):
        return ver_rank_map.get(a.version, len(version_priority))

    fmt_rank_map = ({f: i for i, f in enumerate(format_priority)}
                    if format_priority else _PREVIEW_FORMAT_ORDER)

    def fmt_rank(a):
        return fmt_rank_map.get(a.file_format, 99)

    assets.sort(key=lambda a: (ver_rank(a), fmt_rank(a), a.part_number))
    best = assets[0]
    selected = [a for a in assets
                if a.version == best.version and a.file_format == best.file_format]
    selected.sort(key=lambda a: a.part_number)
    return best.version, best.file_format, selected


@dashboard_bp.route('/api/question/<int:question_id>/preview/<asset_type>')
@login_required
def get_question_preview(question_id, asset_type):
    """
    Unified preview resolver. Returns one of four shapes:

      {mode: 'image',     format: 'IMG', version, parts: [{url, part_number, id}]}
      {mode: 'html',      format: 'MD',  version, html, asset_id, url}
      {mode: 'thumbnail', format: 'DOC', version, thumbnail_url, download_url, filename, asset_id}
      {mode: 'download',  format: 'DOC', version, url, filename, asset_id}

    DOC assets prefer 'thumbnail' mode when a cached PNG exists on disk (the
    server-rendered first page); 'download' is the fallback when the
    thumbnail isn't ready yet or Word COM is unavailable.

    Accepts `?version_priority=EN,CH,BI,ENO,CHO` (ordered, highest first).
    Legacy `?lang=EN` is still honoured as a fallback preferred version.
    `?format_priority=MD,IMG,DOC&format_subject=ENG` is the viewer's own
    format order, used only when it names the question's subject; otherwise
    the subject default applies.

    Plus `{error: ...}` with 404 when no matching asset exists.
    """
    if asset_type not in ('QUE', 'ANS', 'SOL'):
        return jsonify({'error': _t('Invalid asset_type')}), 400

    question = Question.query.get_or_404(question_id)
    _require_question_subject(question)

    version_priority = parse_version_priority(
        request.args.get('version_priority'),
        legacy_preferred=request.args.get('lang'),
    )

    force_format = (request.args.get('format') or '').strip().upper() or None
    if force_format and force_format not in ('IMG', 'MD', 'DOC'):
        force_format = None

    format_priority = preview_format_priority(
        question.subject,
        request.args.get('format_priority'),
        request.args.get('format_subject'),
    )

    version, file_format, selected = _resolve_preview_assets(
        question_id, asset_type, version_priority, force_format=force_format,
        format_priority=format_priority,
    )
    if not selected:
        return jsonify({'error': _t('Asset not found')}), 404

    if file_format == 'IMG':
        return jsonify({
            'mode': 'image',
            'format': 'IMG',
            'version': version,
            'parts': [{
                'id': a.id,
                'part_number': a.part_number,
                'url': f"/dashboard/files/{_forward_asset_path(a.file_path)}",
            } for a in selected],
        })

    if file_format == 'MD':
        asset = selected[0]
        abs_path = _source_file(asset.file_path)
        html = md_render.render_file(asset.id, abs_path) if abs_path else ''
        return jsonify({
            'mode': 'html',
            'format': 'MD',
            'version': version,
            'asset_id': asset.id,
            'html': html,
            'url': f"/dashboard/files/{_forward_asset_path(asset.file_path)}",
        })

    # DOC: prefer a server-rendered first-page PNG thumbnail when present;
    # otherwise schedule one in the background and fall back to download-only.
    asset = selected[0]
    from app import doc_thumbnails
    stored = _forward_asset_path(asset.file_path)
    filename = stored.rsplit('/', 1)[-1]
    download_url = f"/dashboard/files/{stored}"
    if doc_thumbnails.ensure_thumbnail(asset.id):
        return jsonify({
            'mode': 'thumbnail',
            'format': 'DOC',
            'version': version,
            'asset_id': asset.id,
            'question_id': asset.question_id,
            'thumbnail_url': url_for('dashboard.doc_thumbnail', asset_id=asset.id),
            'download_url': download_url,
            'filename': filename,
        })
    return jsonify({
        'mode': 'download',
        'format': 'DOC',
        'version': version,
        'asset_id': asset.id,
        'question_id': asset.question_id,
        'url': download_url,
        'filename': filename,
    })


# ==================== Explain (AI tutor chat) ====================

# Caps on user-attached images per Explain chat turn. The frontend's attach
# UI also enforces these but the backend re-checks because the network is
# untrusted. The server downscales every image via
# ``llm_client.prepare_image_from_data_url`` (long edge -> ``LLM_IMAGE_MAX_DIM``)
# so the per-image post-encode size is usually well under the byte cap.
EXPLAIN_MAX_IMAGES_PER_TURN = 6
EXPLAIN_MAX_IMAGES_TOTAL_BYTES = 32 * 1024 * 1024  # 32 MB across all turns


def _default_explain_endpoint():
    """The endpoint used by the Explain tutor.

    Honours ``EXPLAIN_DEFAULT_LLM`` (endpoint name; may be text-only — text-
    only questions fall back to Markdown). Auto-pick falls back to the first
    enabled, vision-capable endpoint by sort_order then name.
    """
    from app import llm_client
    return llm_client.resolve_default_endpoint(
        'EXPLAIN_DEFAULT_LLM',
        vision_only=True, named_vision_only=False)


def _can_pick_explain_endpoint(question):
    """Whether the current user is allowed to override the default Explain
    LLM endpoint via the modal's model picker.

    Super-admins can always pick. Subject-admins of the question's subject
    can pick. Regular users / viewers cannot — they're stuck with the
    configured default (which a super-admin sets system-wide via
    ``EXPLAIN_DEFAULT_LLM`` in System Settings) so we don't bleed
    paid-API tokens to anonymous browsing.
    """
    if not current_user.is_authenticated:
        return False
    if current_user.is_super_admin:
        return True
    return current_user.is_subject_admin(question.subject)


def _resolve_explain_slot(question_id, asset_type, version_priority,
                          source_path, allow_doc_thumb=False):
    """Pick the exact assets that Explain sends for one ``(question_id, asset_type)``.

    Normal slots (``allow_doc_thumb=False``): prefer IMG across
    ``version_priority``, falling back to MD when no usable IMG exists on disk.

    Ancestor QUE slots (``allow_doc_thumb=True``): walk ``version_priority``
    in order and pick IMG if present, else a rendered DOC thumbnail — matching
    ``ai_tools.load_ancestor_que_images``.

    Returns ``{'kind': 'image'|'md'|'doc_thumb', 'version': str,
    'assets': list[QuestionAsset], 'thumb_path': str|None}`` or ``None``.
    """
    if allow_doc_thumb:
        from app import doc_thumbnails
        all_assets = QuestionAsset.query.filter_by(
            question_id=question_id, asset_type=asset_type
        ).all()
        for version in version_priority or []:
            imgs = sorted(
                (a for a in all_assets
                 if a.version == version and a.file_format == 'IMG'),
                key=lambda a: a.part_number,
            )
            usable_imgs = [
                a for a in imgs
                if os.path.isfile(os.path.join(
                    source_path, *_forward_asset_path(a.file_path).split('/')))
            ]
            if usable_imgs:
                return {
                    'kind': 'image',
                    'version': version,
                    'assets': usable_imgs,
                    'thumb_path': None,
                }
            doc = next(
                (a for a in all_assets
                 if a.version == version and a.file_format == 'DOC'),
                None,
            )
            if doc:
                png = doc_thumbnails.thumbnail_path(doc.id)
                if png and os.path.isfile(png):
                    return {
                        'kind': 'doc_thumb',
                        'version': version,
                        'assets': [doc],
                        'thumb_path': png,
                    }
        return None

    v_img, _f, imgs = _resolve_preview_assets(
        question_id, asset_type, version_priority, force_format='IMG')
    usable_imgs = [
        a for a in imgs
        if os.path.isfile(os.path.join(
            source_path, *_forward_asset_path(a.file_path).split('/')))
    ]
    if usable_imgs:
        return {
            'kind': 'image',
            'version': v_img,
            'assets': usable_imgs,
            'thumb_path': None,
        }

    v_md, _f, mds = _resolve_preview_assets(
        question_id, asset_type, version_priority, force_format='MD')
    usable_mds = [
        a for a in mds
        if os.path.isfile(os.path.join(
            source_path, *_forward_asset_path(a.file_path).split('/')))
    ]
    if usable_mds:
        return {
            'kind': 'md',
            'version': v_md,
            'assets': [usable_mds[0]],
            'thumb_path': None,
        }
    return None


def _collect_explain_sections(question, version_priority, source_path):
    """Single source of truth for the QUE and SOL sections sent to the LLM by
    :func:`explain_question` and shown by :func:`explain_preview`.

    Returns ``{'QUE': [...], 'SOL': [...], 'has_part_ctx': bool,
    'part_count': int, 'has_ancestors': bool}``.
    """
    from app.hierarchy import (
        ancestors as hier_ancestors,
        descendants as hier_descendants,
        earlier_siblings,
        sort_key,
    )

    que_sections = []
    sol_sections = []

    def _make_section(role, q_obj, resolved, part_label=''):
        return {
            'role': role,
            'question_id': q_obj.id,
            'qid': q_obj.qid,
            'part_label': part_label,
            'is_block': bool(is_block(q_obj)),
            'kind': resolved['kind'],
            'version': resolved['version'],
            'assets': resolved['assets'],
            'thumb_path': resolved['thumb_path'],
        }

    # 1. Ancestor QUE context (root first) — shared background of a part or
    #    intermediate stem.
    for anc in hier_ancestors(question):
        res = _resolve_explain_slot(
            anc.id, 'QUE', version_priority, source_path, allow_doc_thumb=True)
        if res:
            que_sections.append(_make_section(
                'ancestor', anc, res,
                part_label=part_position_label(anc) or '',
            ))
    has_ancestors = bool(que_sections)

    own_que = _resolve_explain_slot(
        question.id, 'QUE', version_priority, source_path)
    own_sol = _resolve_explain_slot(
        question.id, 'SOL', version_priority, source_path)

    # 2. Stem (whole question or intermediate intro such as Q1c) vs leaf/part.
    has_part_ctx = False
    part_count = 0
    if is_stem(question):
        desc_entries = []
        for d in sorted(hier_descendants(question), key=sort_key):
            dq = _resolve_explain_slot(d.id, 'QUE', version_priority, source_path)
            ds = _resolve_explain_slot(d.id, 'SOL', version_priority, source_path)
            if not (dq or ds):
                continue
            label = part_position_label(d, relative_to=question) or d.qid
            if is_block(d):
                label = f'(shared text printed {label})'
            desc_entries.append((d, label, dq, ds))
        if desc_entries:
            has_part_ctx = True
            part_count = len(desc_entries)
            if own_que:
                que_sections.append(_make_section('stem', question, own_que))
            for d, label, dq, _ds in desc_entries:
                if dq:
                    que_sections.append(_make_section('part', d, dq, part_label=label))
            for d, label, _dq, ds in desc_entries:
                if ds:
                    sol_sections.append(_make_section('part', d, ds, part_label=label))
        else:
            if own_que:
                que_sections.append(_make_section('self', question, own_que))
    else:
        # Part flagged "uses earlier parts": include earlier siblings' QUE first.
        if getattr(question, 'needs_prev_parts', False):
            for sib in earlier_siblings(question):
                sq = _resolve_explain_slot(
                    sib.id, 'QUE', version_priority, source_path)
                if sq:
                    que_sections.append(_make_section(
                        'earlier_part', sib, sq,
                        part_label=part_position_label(sib) or sib.qid,
                    ))
        if own_que:
            que_sections.append(_make_section(
                'self', question, own_que,
                part_label=part_position_label(question) or '',
            ))

    if own_sol:
        sol_sections.append(_make_section(
            'self', question, own_sol,
            part_label=part_position_label(question) or '',
        ))

    return {
        'QUE': que_sections,
        'SOL': sol_sections,
        'has_part_ctx': has_part_ctx,
        'part_count': part_count,
        'has_ancestors': has_ancestors,
    }


def _materialize_explain_section(section, source_path, image_max_dim):
    """Turn one section from :func:`_collect_explain_sections` into
    ``(image_blocks, md_text)`` ready for the LLM message payload."""
    from app import llm_client
    kind = section['kind']
    if kind == 'doc_thumb':
        try:
            return [llm_client.prepare_image(section['thumb_path'], image_max_dim)], ''
        except Exception:
            current_app.logger.warning(
                'explain: ancestor DOC thumb prep failed for %s', section['qid'])
            return [], ''
    if kind == 'image':
        blocks = []
        for a in section['assets']:
            abs_path = os.path.join(
                source_path, *_forward_asset_path(a.file_path).split('/'))
            try:
                blocks.append(llm_client.prepare_image(abs_path, image_max_dim))
            except Exception:
                current_app.logger.warning(
                    'explain: image prep failed for %s', a.file_path)
        return blocks, ''
    if kind == 'md':
        for a in section['assets']:
            abs_path = os.path.join(
                source_path, *_forward_asset_path(a.file_path).split('/'))
            try:
                with open(abs_path, 'r', encoding='utf-8') as f:
                    return [], f.read()
            except OSError:
                continue
    return [], ''


def _explain_section_label(section, asset_type, total_sections):
    """Human-readable label for a section in the Explain preview modal."""
    role = section['role']
    qid = section['qid']
    plabel = section.get('part_label') or ''
    if role == 'ancestor':
        return _t('Shared background ({qid})', qid=qid)
    if role == 'earlier_part':
        return _t('Earlier part {label} (context only)', label=plabel or qid)
    if role == 'stem':
        return _t('Shared question text ({qid})', qid=qid)
    if role == 'part':
        if section.get('is_block'):
            return _t('Shared text ({qid})', qid=qid)
        if asset_type == 'SOL':
            return _t('Solution · Part {label}', label=plabel or qid)
        return _t('Part {label}', label=plabel or qid)
    # role == 'self'
    if asset_type == 'SOL':
        if plabel and total_sections > 1:
            return _t('Solution · {label}', label=plabel)
        return qid
    if plabel and total_sections > 1:
        return _t('This part {label}', label=plabel)
    return qid


def _explain_slot_context(question_id, asset_type, version_priority,
                          source_path, image_max_dim):
    """Gather context for one asset slot for the Explain prompt.

    Prefers IMG (sent to the vision model); falls back to the slot's Markdown
    text when no image exists. Returns ``(image_blocks, md_text)`` where
    ``image_blocks`` is a list of ``(b64, mime)`` pairs.
    """
    resolved = _resolve_explain_slot(
        question_id, asset_type, version_priority, source_path)
    if not resolved:
        return [], ''
    return _materialize_explain_section(
        {'qid': str(question_id), **resolved}, source_path, image_max_dim)


@dashboard_bp.route('/api/question/<int:question_id>/explain/preview/<asset_type>')
@login_required
def explain_preview(question_id, asset_type):
    """Preview the exact QUE or SOL context sent to the LLM by Explain.

    Uses :func:`_collect_explain_sections` — the exact same resolver as
    :func:`explain_question` — so parts show their shared background and
    earlier sibling parts (when ``needs_prev_parts`` is set), and stems show
    their shared text plus all descendant parts in order.
    """
    if asset_type not in ('QUE', 'SOL'):
        return jsonify({'error': _t('Invalid asset_type')}), 400

    question = Question.query.get_or_404(question_id)
    _require_question_subject(question)

    version_priority = parse_version_priority(
        request.args.get('version_priority'),
        legacy_preferred=request.args.get('lang'),
    )
    source_path = current_app.config['SOURCE_PATH']
    ctx = _collect_explain_sections(question, version_priority, source_path)
    raw_sections = ctx[asset_type]
    if not raw_sections:
        return jsonify({'error': _t('Nothing in this slot is sent to the AI.')}), 404

    total = len(raw_sections)
    out_sections = []
    for sec in raw_sections:
        entry = {
            'role': sec['role'],
            'question_id': sec['question_id'],
            'qid': sec['qid'],
            'label': _explain_section_label(sec, asset_type, total),
            'version': sec['version'],
        }
        if sec['kind'] == 'image':
            entry['mode'] = 'image'
            entry['parts'] = [{
                'id': a.id,
                'part_number': a.part_number,
                'url': f"/dashboard/files/{_forward_asset_path(a.file_path)}",
            } for a in sec['assets']]
        elif sec['kind'] == 'doc_thumb':
            doc = sec['assets'][0]
            entry['mode'] = 'image'
            entry['parts'] = [{
                'id': doc.id,
                'part_number': 1,
                'url': url_for('dashboard.doc_thumbnail', asset_id=doc.id),
            }]
        else:
            asset = sec['assets'][0]
            abs_path = _source_file(asset.file_path)
            entry['mode'] = 'html'
            entry['asset_id'] = asset.id
            entry['html'] = md_render.render_file(asset.id, abs_path) if abs_path else ''
            entry['url'] = f"/dashboard/files/{_forward_asset_path(asset.file_path)}"
        out_sections.append(entry)

    return jsonify({
        'asset_type': asset_type,
        'qid': question.qid,
        'sections': out_sections,
    })


@dashboard_bp.route('/api/question/<int:question_id>/explain/endpoints')
@login_required
def explain_endpoints(question_id):
    """List the LLM endpoints the caller is allowed to pick for this
    question's Explain modal, plus which preview slots actually have content
    (using the exact same context resolver as :func:`explain_question`).

    Super-admins / subject-admins of the question's subject get every
    enabled endpoint with a per-row ``supports_vision`` flag (so the
    frontend can grey out the Attach Image button when a non-vision model
    is selected). Regular users get an empty list and ``can_pick=False``;
    they always use the configured default endpoint.

    Returns ``{can_pick: bool, default_id: int|null, endpoints: [...],
    slots: {QUE: bool, ANS: bool, SOL: bool}}``.
    """
    if not current_app.config.get('AI_TOOLS_ENABLED', True):
        return jsonify({'can_pick': False, 'default_id': None, 'endpoints': []})

    question = Question.query.get_or_404(question_id)
    if not current_user.is_super_admin and not current_user.has_subject_access(question.subject):
        return jsonify({'error': _t('You do not have access to this question.')}), 403

    version_priority = parse_version_priority(
        request.args.get('version_priority'),
        legacy_preferred=request.args.get('lang'),
    )
    source_path = current_app.config['SOURCE_PATH']
    ctx = _collect_explain_sections(question, version_priority, source_path)
    slots = {
        'QUE': bool(ctx['QUE']),
        'ANS': bool(_resolve_preview_assets(question_id, 'ANS', version_priority)[2]),
        'SOL': bool(ctx['SOL']),
    }

    default_cfg = _default_explain_endpoint()
    default_id = default_cfg.id if default_cfg else None

    if not _can_pick_explain_endpoint(question):
        return jsonify({
            'can_pick': False,
            'default_id': default_id,
            'endpoints': [],
            'slots': slots,
        })

    from app.models import LLMConfig
    rows = (LLMConfig.query.filter_by(enabled=True)
            .order_by(LLMConfig.sort_order, LLMConfig.name).all())
    return jsonify({
        'can_pick': True,
        'default_id': default_id,
        'slots': slots,
        'endpoints': [{
            'id': c.id,
            'name': c.name,
            'model': c.model_name,
            'supports_vision': bool(c.supports_vision),
        } for c in rows],
    })


@dashboard_bp.route('/api/question/<int:question_id>/explain', methods=['POST'])
@login_required
def explain_question(question_id):
    """AI tutor chat for a single question — SSE-streamed.

    Sends the QUESTION image(s) (and the SOLUTION image(s) when present) to
    the chosen vision LLM and streams an explanation back as Server-Sent
    Events. Streaming keeps the response flowing through reverse proxies
    (no idle timeout) and lets the user watch the model think in real time.

    Body JSON:
      * ``turns``        — conversation AFTER the (server-built) initial
                           image turn. Each user turn may include an
                           ``images`` array of ``data:image/...;base64,...``
                           URLs (downscaled & re-encoded server-side via
                           :func:`llm_client.prepare_image_from_data_url`).
      * ``version_priority`` — overrides the user's default version order
                           when resolving QUE/SOL assets.
      * ``endpoint_id``  — admin-only (super-admin or subject-admin of the
                           question's subject) override of the default
                           Explain LLM endpoint. Silently ignored for
                           regular users.

    The server rebuilds turn 1 (system prompt + labelled QUE/SOL context)
    on every call so the question/solution images aren't re-uploaded by
    the client.

    Response is ``text/event-stream``; each event is one ``data: {...}\\n\\n``
    line of JSON:

    * ``{type: 'preamble'}`` — emitted immediately so proxies see bytes.
    * ``{type: 'delta', content?: str, reasoning?: str}`` — incremental tokens.
    * ``{type: 'done', reply, reply_html, model, endpoint, has_solution}`` —
      final, with the rendered Markdown HTML.
    * ``{type: 'error', message}`` — fatal error mid-stream.
    """
    # Permission / prep work happens here, in request context.
    if not current_app.config.get('AI_TOOLS_ENABLED', True):
        return jsonify({'error': _t('AI features are disabled.')}), 400

    question = Question.query.get_or_404(question_id)
    if not current_user.is_super_admin and not current_user.has_subject_access(question.subject):
        return jsonify({'error': _t('You do not have access to this question.')}), 403

    data = request.get_json(silent=True) or {}

    # Optional admin-only override of the default Explain endpoint. Super-
    # admins / subject-admins of the question's subject can pass an
    # ``endpoint_id`` to swap models on the fly without changing the
    # system-wide ``EXPLAIN_DEFAULT_LLM`` setting (e.g. compare two
    # reasoning models against the same question, or fall back to a faster
    # / cheaper model when the default is overloaded). Regular users'
    # ``endpoint_id`` is silently ignored.
    cfg = None
    override_id = data.get('endpoint_id')
    if override_id is not None and _can_pick_explain_endpoint(question):
        from app.models import LLMConfig
        try:
            oid = int(override_id)
        except (TypeError, ValueError):
            oid = None
        if oid:
            cfg = LLMConfig.query.filter_by(id=oid, enabled=True).first()
    if cfg is None:
        cfg = _default_explain_endpoint()
    if not cfg:
        return jsonify({'error': _t('No vision-capable LLM endpoint is configured. Ask an administrator to add one under Admin → LLM Endpoints.')}), 400

    from app import ai_prompts, llm_client

    version_priority = parse_version_priority(data.get('version_priority'))
    source_path = current_app.config['SOURCE_PATH']
    image_max_dim = int(current_app.config.get('LLM_IMAGE_MAX_DIM', 1600))
    chat_timeout = int(current_app.config.get('LLM_CHAT_TIMEOUT_SECONDS') or 0) or None

    # Parse the conversation transcript. Each user turn may carry an
    # ``images`` array of ``data:image/...;base64,...`` URLs (attached via
    # the modal's Attach button / paste / drag-drop). The same images are
    # re-sent on every follow-up turn so the model retains visual context
    # across the conversation; downscaling + JPEG re-encoding caps the
    # per-image bytes.
    turns = []
    total_image_bytes = 0
    for t in (data.get('turns') or [])[-20:]:
        if not isinstance(t, dict):
            continue
        role = t.get('role')
        if role not in ('user', 'assistant'):
            continue
        text_raw = t.get('content')
        text = text_raw[:8000] if isinstance(text_raw, str) else ''
        if role == 'assistant':
            if text.strip():
                turns.append({'role': 'assistant', 'content': text})
            continue
        # User turn — may have attached images.
        raw_images = t.get('images') if isinstance(t.get('images'), list) else []
        image_blocks = []
        if raw_images:
            if not cfg.supports_vision:
                return jsonify({
                    'error': _t("The selected LLM endpoint can't see images. Pick a vision-capable model from the dropdown, or remove the attached images."),
                }), 400
            for du in raw_images[:EXPLAIN_MAX_IMAGES_PER_TURN]:
                if not isinstance(du, str):
                    continue
                try:
                    b64, mime = llm_client.prepare_image_from_data_url(du, image_max_dim)
                except (ValueError, OSError) as e:
                    return jsonify({
                        'error': _t('Could not decode an attached image: {error}', error=e),
                    }), 400
                image_blocks.append((b64, mime))
                total_image_bytes += (len(b64) * 3) // 4
                if total_image_bytes > EXPLAIN_MAX_IMAGES_TOTAL_BYTES:
                    return jsonify({
                        'error': _t('Total attached-image size exceeds the 32 MB limit. Drop a few images and try again.'),
                    }), 413
        if not text.strip() and not image_blocks:
            continue
        if image_blocks:
            parts = []
            if text.strip():
                parts.append({'type': 'text', 'text': text})
            for (b64, mime) in image_blocks:
                parts.append(llm_client._image_block(b64, mime))
            turns.append({'role': 'user', 'content': parts})
        else:
            turns.append({'role': 'user', 'content': text})

    ctx = _collect_explain_sections(question, version_priority, source_path)
    if not (ctx['QUE'] or (ctx['has_part_ctx'] and ctx['SOL'])):
        return jsonify({'error': _t('This question has no image or Markdown to explain.')}), 400

    parts = []
    anc_imgs = []
    for sec in ctx['QUE']:
        if sec['role'] == 'ancestor':
            s_imgs, _ = _materialize_explain_section(sec, source_path, image_max_dim)
            anc_imgs.extend(s_imgs)
    if anc_imgs:
        n = len(anc_imgs)
        parts.append({'type': 'text', 'text': (
            f'Shared background image(s) (images 1–{n}; the part to work on follows):')})
        parts += [llm_client._image_block(b, m) for (b, m) in anc_imgs]

    has_solution = False
    if ctx['has_part_ctx']:
        parts.append({'type': 'text', 'text': (
            f'This question is split into {ctx["part_count"]} labelled part(s) that share the '
            'background below. Treat them as ONE question: explain the shared context '
            'once, then work through every part in order, keeping the part labels.')})
        for sec in ctx['QUE']:
            if sec['role'] == 'stem':
                q_imgs, q_text = _materialize_explain_section(sec, source_path, image_max_dim)
                if q_imgs:
                    parts.append({'type': 'text', 'text': (
                        'QUESTION shared text image(s) — the whole question follows as parts:')})
                    parts += [llm_client._image_block(b, m) for (b, m) in q_imgs]
                elif q_text:
                    parts.append({'type': 'text', 'text': (
                        'QUESTION shared text (Markdown) — the whole question follows as parts:\n'
                        + q_text[:6000])})
            elif sec['role'] == 'part':
                dq_imgs, dq_text = _materialize_explain_section(sec, source_path, image_max_dim)
                label = sec['part_label'] or sec['qid']
                if dq_imgs:
                    parts.append({'type': 'text', 'text': f'PART {label} image(s):'})
                    parts += [llm_client._image_block(b, m) for (b, m) in dq_imgs]
                elif dq_text:
                    parts.append({'type': 'text', 'text': f'PART {label} (Markdown):\n' + dq_text[:4000]})
        for sec in ctx['SOL']:
            if sec['role'] == 'part':
                ds_imgs, ds_text = _materialize_explain_section(sec, source_path, image_max_dim)
                label = sec['part_label'] or sec['qid']
                if ds_imgs:
                    has_solution = True
                    parts.append({'type': 'text', 'text': f'Official SOLUTION for part {label} image(s):'})
                    parts += [llm_client._image_block(b, m) for (b, m) in ds_imgs]
                elif ds_text:
                    has_solution = True
                    parts.append({'type': 'text', 'text': (
                        f'Official SOLUTION for part {label} (Markdown):\n' + ds_text[:4000])})
    else:
        has_earlier = False
        for sec in ctx['QUE']:
            if sec['role'] == 'earlier_part':
                s_imgs, s_text = _materialize_explain_section(sec, source_path, image_max_dim)
                label = sec['part_label'] or sec['qid']
                if s_imgs:
                    has_earlier = True
                    parts.append({'type': 'text', 'text': (
                        f'Earlier part {label} (context only; the part to work on follows) image(s):')})
                    parts += [llm_client._image_block(b, m) for (b, m) in s_imgs]
                elif s_text:
                    has_earlier = True
                    parts.append({'type': 'text', 'text': (
                        f'Earlier part {label} (context only, Markdown):\n' + s_text[:4000])})
            elif sec['role'] == 'self':
                q_imgs, q_text = _materialize_explain_section(sec, source_path, image_max_dim)
                if q_imgs:
                    parts.append({'type': 'text', 'text': ('QUESTION (this part) image(s):'
                                                           if (anc_imgs or has_earlier) else 'QUESTION image(s):')})
                    parts += [llm_client._image_block(b, m) for (b, m) in q_imgs]
                elif q_text:
                    parts.append({'type': 'text', 'text': 'QUESTION (Markdown):\n' + q_text[:6000]})

    for sec in ctx['SOL']:
        if sec['role'] == 'self':
            sol_imgs, sol_text = _materialize_explain_section(sec, source_path, image_max_dim)
            if sol_imgs:
                has_solution = True
                parts.append({'type': 'text', 'text': 'Official SOLUTION image(s):'})
                parts += [llm_client._image_block(b, m) for (b, m) in sol_imgs]
            elif sol_text:
                has_solution = True
                parts.append({'type': 'text', 'text': 'Official SOLUTION (Markdown):\n' + sol_text[:6000]})
    parts.append({'type': 'text',
                  'text': ai_prompts.build_explain_initial_user_text(cfg.id)})

    messages = [
        {'role': 'system',
         'content': ai_prompts.system_prompt('EXPLAIN_SYSTEM', cfg.id)},
        {'role': 'user', 'content': parts},
    ]
    messages.extend(turns)
    app = current_app._get_current_object()

    def generate():
        # Push an app context so DB / config access inside the generator
        # (md_render, normalize_inline_math, llm_client) keep working after
        # the request context tears down.
        with app.app_context():
            # Initial padding helps some proxies recognise this as a stream
            # and start forwarding bytes without buffering.
            yield ': stream-start\n\n'
            yield 'data: ' + json.dumps({'type': 'preamble'}) + '\n\n'

            full_text_parts: list[str] = []
            full_reasoning_parts: list[str] = []
            final_finish_reason = None

            try:
                for evt in llm_client.chat_messages_stream(
                        cfg, messages, timeout=chat_timeout):
                    etype = evt.get('type')
                    if etype == 'delta':
                        c = evt.get('content') or ''
                        r = evt.get('reasoning') or ''
                        if c:
                            full_text_parts.append(c)
                        if r:
                            full_reasoning_parts.append(r)
                        out = {'type': 'delta'}
                        if c:
                            out['content'] = c
                        if r:
                            out['reasoning'] = r
                        yield 'data: ' + json.dumps(out) + '\n\n'
                    elif etype == 'done':
                        final_finish_reason = evt.get('finish_reason')
                        # Some servers emit the full text only at done.
                        if not full_text_parts and evt.get('text'):
                            full_text_parts.append(evt['text'])
                        if not full_reasoning_parts and evt.get('reasoning'):
                            full_reasoning_parts.append(evt['reasoning'])
            except llm_client.LLMError as e:
                yield 'data: ' + json.dumps({
                    'type': 'error',
                    'message': f'LLM error: {e}',
                }) + '\n\n'
                return
            except Exception as e:
                app.logger.exception('Unhandled error streaming explain for q=%s', question_id)
                yield 'data: ' + json.dumps({
                    'type': 'error',
                    'message': f'Server error: {type(e).__name__}: {e}',
                }) + '\n\n'
                return

            full_text = ''.join(full_text_parts)
            full_reasoning = ''.join(full_reasoning_parts)
            reply = full_text.strip() or full_reasoning.strip()
            if not reply:
                yield 'data: ' + json.dumps({
                    'type': 'error',
                    'message': f'The model returned an empty reply '
                               f'(finish_reason={final_finish_reason}). '
                               'The endpoint may not be vision-capable or hit its token limit.',
                }) + '\n\n'
                return

            try:
                reply_norm = ai_prompts.normalize_inline_math(reply)
                reply_html = md_render.render_text(reply_norm)
            except Exception as e:
                app.logger.exception('Failed to render explain reply for q=%s', question_id)
                yield 'data: ' + json.dumps({
                    'type': 'error',
                    'message': f'Failed to render reply: {type(e).__name__}: {e}',
                }) + '\n\n'
                return

            yield 'data: ' + json.dumps({
                'type': 'done',
                'reply': reply_norm,
                'reply_html': reply_html,
                'model': cfg.model_name,
                'endpoint': cfg.name,
                'has_solution': has_solution,
            }) + '\n\n'

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',  # Tells nginx to not buffer the stream.
        'Connection': 'keep-alive',
    })


@dashboard_bp.route('/api/doc_thumbnail/<int:asset_id>.png')
@login_required
def doc_thumbnail(asset_id):
    """
    Serve the cached PNG thumbnail (every page stacked) for a DOC asset.

    Permission: any logged-in user who has access to the question's subject;
    an orphan asset (no question row) only for a super admin. Returns 404
    when the cached PNG isn't on disk (the frontend falls back to the
    existing download stub).
    """
    asset = QuestionAsset.query.get_or_404(asset_id)
    if asset.file_format != 'DOC':
        return abort(404)

    # Subject permission check (mirrors /dashboard/files/<path>).
    question = Question.query.get(asset.question_id)
    if question is None:
        if not authz.is_super_admin():
            return abort(404)
    elif not authz.has_level(current_user, question.subject, 'viewer'):
        return abort(403)

    from app import doc_thumbnails
    path = doc_thumbnails.thumbnail_path(asset_id)
    if not os.path.isfile(path):
        return abort(404)

    # `conditional=True` (the default for send_file) lets Flask emit
    # Last-Modified + ETag and return 304 when the browser already has the
    # current file. We pair it with `Cache-Control: no-cache` so the
    # browser revalidates every fetch — this is what makes the per-preview
    # "Re-render" button visibly update the thumbnail without a hard
    # refresh. Revalidation is cheap (a small 304 response) when nothing
    # has changed, so the dashboard stays fast.
    response = send_file(path, mimetype='image/png', conditional=True)
    response.headers['Cache-Control'] = 'private, no-cache, must-revalidate'
    return response
