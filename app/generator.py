"""
Word document generation module
"""
from flask import Blueprint, render_template, request, send_file, current_app, flash, redirect, url_for, session, jsonify, abort
from flask_login import login_required, current_user
from docx import Document
from docx.shared import Inches, Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docxcompose.composer import Composer
from PIL import Image
import os
import re
import json
import logging
import shutil
import subprocess
import threading
import uuid
import zipfile
import tempfile
from datetime import datetime
from collections import OrderedDict

logger = logging.getLogger(__name__)
from app import authz, db
from app import files_policy
from app.models import Question, QuestionAsset, GeneratedFile, Topic, Subtopic
from app.utils import (natural_sort, apply_multi_sort, SORT_FIELDS, enumerate_sort_groups,
                       GROUPING_FIELDS, parse_version_priority, DEFAULT_VERSION_PRIORITY,
                       number_taxonomy, parse_format_priority, preview_format_priority)
from app.hierarchy import (
    HIERARCHY_MODE_SELECTED, HIERARCHY_MODE_WHOLE, ancestors, breadcrumb_parts,
    eager_load_tree, is_stem, part_position_label, resolve_render_plan, root as hier_root,
    question_marks, question_root,
)
from app import word_com
from app import ai_prompts
from app import marks_spacing
from app.i18n import HEADING_LANGS, doc_lang, doc_label, doc_name, t as _t

generator_bp = Blueprint('generator', __name__, url_prefix='/generate')


def _require_generate_permission():
    """Check that current user can generate documents (not view-only). Aborts with 403 if not."""
    if not current_user.can_generate():
        abort(403)


def narrow_question_ids(current, requested):
    """Ids from ``requested`` that already belong to ``current``.

    Order follows ``requested``. Duplicates, blanks, and anything not already
    on the paper are dropped, so a client can remove questions from the
    generation session without adding new ones.
    """
    allowed = {str(qid) for qid in (current or [])}
    seen = set()
    kept = []
    for qid in requested or []:
        key = str(qid).strip()
        if not key or key not in allowed or key in seen:
            continue
        seen.add(key)
        kept.append(key)
    return kept


def filter_allowed_question_ids(question_ids, questions, is_allowed):
    """Keep ids from ``question_ids`` that exist in ``questions`` and satisfy
    ``is_allowed(question)``, preserving the posted order.

    ``Question.query.filter(Question.id.in_(...)).all()`` returns rows in
    primary-key order, so building the list by iterating the query result
    silently breaks Manual Sort (``sort_mode='selection'``) for non-super-admins.
    """
    by_id = {str(q.id): q for q in questions}
    seen = set()
    kept = []
    for raw_id in question_ids or []:
        key = str(raw_id).strip()
        if not key or key in seen:
            continue
        q = by_id.get(key)
        if q is not None and is_allowed(q):
            seen.add(key)
            kept.append(key)
    return kept


def _bounded_int(value, default, minimum, maximum, allow_none=False):
    """Parse and clamp an integer form value."""
    if value is None or str(value).strip() == '':
        return None if allow_none else default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None if allow_none else default
    return max(minimum, min(maximum, parsed))


def _normalize_hierarchy_mode(value):
    mode = str(value if value is not None else HIERARCHY_MODE_SELECTED).strip().lower()
    if mode not in (HIERARCHY_MODE_SELECTED, HIERARCHY_MODE_WHOLE):
        return HIERARCHY_MODE_SELECTED
    return mode


def _question_has_content(question, asset_type):
    """Whether *question* can supply *asset_type* (asset row and/or answer text).

    Test stubs without an integer ``id`` skip the DB: QUE is assumed present,
    ANS follows ``question.answer``.
    """
    qid = getattr(question, 'id', None)
    if isinstance(qid, int):
        try:
            if QuestionAsset.query.filter_by(
                question_id=qid, asset_type=asset_type
            ).first() is not None:
                return True
        except Exception:
            pass
    if asset_type == 'ANS' and getattr(question, 'answer', None):
        return True
    if not isinstance(qid, int):
        return asset_type != 'ANS'
    return False


def _pick_asset_source(question, asset_type, emitted_ids):
    """Leaf's own content, else nearest ancestor, at most once per ancestor id."""
    if _question_has_content(question, asset_type):
        return question
    for anc in reversed(ancestors(question)):
        if not _question_has_content(anc, asset_type):
            continue
        aid = getattr(anc, 'id', None)
        if aid is not None and aid in emitted_ids:
            return question
        if aid is not None:
            emitted_ids.add(aid)
        return anc
    return question


ANSWER_PLACEMENTS = ('none', 'inline', 'end')
ANSWER_TYPES_MC = ('none', 'ANS', 'SOL', 'KEY')
ANSWER_TYPES_CQ = ('none', 'ANS', 'SOL')
# Legacy single-select answer_mode -> (placement, answer type for MC and CQ).
_LEGACY_ANSWER_MODES = {
    'QUE_ONLY': ('none', 'ANS'),
    'QUE_ANS': ('inline', 'ANS'),
    'QUE_SOL': ('inline', 'SOL'),
    'QUE_THEN_ANS': ('end', 'ANS'),
    'QUE_THEN_SOL': ('end', 'SOL'),
}
_OTHER_ANSWER_TYPE = {'ANS': 'SOL', 'SOL': 'ANS'}


def _truthy(value):
    if isinstance(value, bool):
        return value
    return str(value or '').strip().lower() in ('on', '1', 'true', 'yes')


def _normalize_answer_config(value=None, form=None):
    """Return ``{'placement', 'mc', 'cq', 'fallback'}``.

    *value* is an already-normalised dict, a legacy ``answer_mode`` string, or
    None. With None, *form* (request form or saved ``generation_options``) is
    read: the ``answer_placement`` / ``answer_type_mc`` / ``answer_type_cq`` /
    ``answer_fallback`` keys when present, else its legacy ``answer_mode``.
    Legacy modes map MC to ``KEY`` when ``compact_mc_answers`` is set and keep
    fallback off unless ``answer_fallback`` is given, so old files regenerate
    unchanged.
    """
    form = form or {}
    if isinstance(value, dict):
        placement = value.get('placement')
        mc = value.get('mc')
        cq = value.get('cq')
        fallback = _truthy(value.get('fallback', True))
    elif value is None and form.get('answer_placement'):
        placement = form.get('answer_placement')
        mc = form.get('answer_type_mc')
        cq = form.get('answer_type_cq')
        fallback = _truthy(form.get('answer_fallback'))
    else:
        mode = value if value is not None else form.get('answer_mode')
        placement, atype = _LEGACY_ANSWER_MODES.get(mode, ('none', 'ANS'))
        mc = cq = atype
        if placement == 'end' and atype == 'ANS' and _truthy(form.get('compact_mc_answers')):
            mc = 'KEY'
        fallback = _truthy(form.get('answer_fallback'))

    if placement not in ANSWER_PLACEMENTS:
        placement = 'none'
    if mc not in ANSWER_TYPES_MC or (mc == 'KEY' and placement != 'end'):
        mc = 'ANS'
    if cq not in ANSWER_TYPES_CQ:
        cq = 'ANS'
    return {'placement': placement, 'mc': mc, 'cq': cq, 'fallback': fallback}


def _is_mc(question):
    return (getattr(question, 'q_type', '') or '').strip().upper() == 'MC'


def _chain_has_content(question, asset_type):
    """Whether the leaf or any ancestor can supply *asset_type*."""
    return any(
        _question_has_content(node, asset_type)
        for node in [question, *ancestors(question)]
    )


def _pick_answer_source(question, primary, fallback_on, emitted):
    """Return ``(source_question, asset_type)`` for an ANS / SOL slot.

    The requested type wins anywhere in the leaf's chain (including an
    ancestor already printed for this stem run, which counts as covered).
    Only when no node has it and *fallback_on* is set is the other type tried;
    Answer Text counts as ANS content. ``emitted`` maps ``'ANS'`` / ``'SOL'``
    to the per-type sets used by `_pick_asset_source`.
    """
    if not fallback_on or _chain_has_content(question, primary):
        return _pick_asset_source(question, primary, emitted[primary]), primary
    other = _OTHER_ANSWER_TYPE[primary]
    if _chain_has_content(question, other):
        return _pick_asset_source(question, other, emitted[other]), other
    return question, primary


def _plan_document_entries(questions, hierarchy_mode, seq_start, show_seq_no):
    """Expand *questions* into stem/leaf entries with assigned sequence numbers."""
    plan = resolve_render_plan(questions, mode=_normalize_hierarchy_mode(hierarchy_mode))
    seq_map = {}
    next_seq = seq_start
    entries = []
    for item in plan:
        if item.role == 'stem':
            # A stem belongs to the heading group of its root so the single
            # "N. QID" line can sit on the shared background when it has one.
            r = hier_root(item.question)
            entries.append({
                'question': item.question,
                'role': 'stem',
                'seq_no': None,
                'owner': getattr(r, 'id', None) if getattr(r, 'id', None) is not None else id(r),
            })
            continue
        owner = item.seq_owner_id
        if owner is None:
            # Unsaved / fixture objects without a primary key: fall back to
            # object identity so distinct questions never share one seq.
            owner = id(item.question)
        if owner not in seq_map:
            seq_map[owner] = next_seq
            next_seq += 1
        entries.append({
            'question': item.question,
            'role': 'leaf',
            'seq_no': seq_map[owner] if show_seq_no else None,
            'owner': owner,
        })
    # Group number visible to every member (stems included) once all leaves
    # have been numbered. Range preambles (Q23-24) own no seq: their MC leaves
    # number themselves, so the stem keeps a QID-only heading.
    for e in entries:
        e['group_seq'] = seq_map.get(e['owner']) if show_seq_no else None
    return entries


def _assign_headings(entries):
    """Return copies of *entries* flagged so each heading group prints one ID line.

    The first entry of every ``owner`` group (normally the stem; the first
    part when the stem has no QUE) gets ``heading_qid=True`` and
    ``heading_seq=group_seq``; every later member (parts, nested stems such as
    Q1c, earlier parts pulled in by ``needs_prev_parts``) gets neither, since
    the crop already shows its own part letter. Part-less leaves own their own
    seq and therefore keep one heading each. Pure; safe on any entry list
    (QUE pass, answers section) independently.
    """
    seen = set()
    out = []
    for e in entries:
        owner = e.get('owner')
        first = owner not in seen
        seen.add(owner)
        out.append({
            **e,
            'heading_qid': first,
            'heading_seq': e.get('group_seq') if first else None,
        })
    return out


def _stem_que_spacing(spacing_config):
    cq = (spacing_config or {}).get('cq') or {}
    return {
        'before_mode': cq.get('before_mode', 'page'),
        'before_lines': cq.get('before_lines', 0),
        'after_mode': 'lines',
        'after_lines': 0,
    }


def _parse_mc_answer_key_options(form, answer_config, show_seq_no):
    """Return normalized compact-MC answer-key settings from form-like data.

    *answer_config* is a normalised config dict or a legacy ``answer_mode``
    string (read together with the form's ``compact_mc_answers``).
    """
    config = _normalize_answer_config(answer_config, form)
    enabled = config['placement'] == 'end' and config['mc'] == 'KEY'
    layout = form.get('mc_key_layout', 'table')
    if layout not in {'table', 'tabs'}:
        layout = 'table'
    return {
        'enabled': enabled,
        'layout': layout,
        'columns': _bounded_int(form.get('mc_key_columns'), 5, 1, 20),
        'max_rows': _bounded_int(
            form.get('mc_key_max_rows'), None, 1, 100, allow_none=True
        ),
        'include_seq': (
            enabled
            and show_seq_no
            and form.get('mc_key_include_seq') == 'on'
        ),
        'range_title': (
            enabled
            and show_seq_no
            and form.get('mc_key_range_title') == 'on'
        ),
    }


@generator_bp.route('/', methods=['GET', 'POST'])
@login_required
def index():
    """Generation options page"""
    _require_generate_permission()
    # Accept question IDs from POST form data (preferred) or GET query params (fallback)
    filter_data = ''
    generation_options = {}
    
    if request.method == 'POST':
        question_ids = request.form.getlist('question_ids')
        filter_data = request.form.get('filter_data', '')
        # Store in session so page refreshes still work
        if question_ids:
            session['generator_question_ids'] = question_ids
            session['generator_filter_data'] = filter_data
            sort_config_str = request.form.get('sort_config')
            if sort_config_str:
                try:
                    session['sort_config'] = json.loads(sort_config_str)
                except json.JSONDecodeError:
                    pass
            # Manual block ordering carried from the dashboard (optional)
            sort_group_order_str = request.form.get('sort_group_order')
            if sort_group_order_str:
                try:
                    session['sort_group_order'] = json.loads(sort_group_order_str)
                except (json.JSONDecodeError, TypeError):
                    session['sort_group_order'] = None
    else:
        question_ids = request.args.getlist('question_ids')
        if not question_ids:
            # Fallback to session (e.g. page refresh)
            question_ids = session.get('generator_question_ids', [])
        filter_data = session.get('generator_filter_data', '')
    
    # Check if regenerating from a saved file
    regen_file_id = request.args.get('regen_file_id') or request.form.get('regen_file_id')
    regen_display_name = ''
    is_regen = False
    # Track whether question IDs were explicitly provided via POST (user chose dashboard selection)
    has_explicit_qids = request.method == 'POST' and bool(request.form.getlist('question_ids'))
    if regen_file_id:
        try:
            gen_file = GeneratedFile.query.get(int(regen_file_id))
            if gen_file and (gen_file.user_id == current_user.id or current_user.is_super_admin):
                is_regen = True
                # Load generation options
                if gen_file.generation_options:
                    try:
                        generation_options = json.loads(gen_file.generation_options)
                    except (json.JSONDecodeError, TypeError):
                        pass
                # Load question IDs from saved options
                # Only override if user didn't explicitly provide IDs (e.g. chose dashboard selection)
                saved_qids = generation_options.get('question_ids', [])
                if saved_qids and not has_explicit_qids:
                    question_ids = [str(qid) for qid in saved_qids]
                    session['generator_question_ids'] = question_ids
                # Load filter data — always use the original file's filter, overriding any stale session value
                if gen_file.filter_data:
                    filter_data = gen_file.filter_data
                    session['generator_filter_data'] = filter_data
                # Load sort config
                saved_sort = generation_options.get('sort_config')
                if saved_sort:
                    try:
                        session['sort_config'] = json.loads(saved_sort) if isinstance(saved_sort, str) else saved_sort
                    except (json.JSONDecodeError, TypeError):
                        pass
                # Load manual block ordering
                saved_group_order = generation_options.get('sort_group_order')
                if saved_group_order:
                    try:
                        session['sort_group_order'] = (json.loads(saved_group_order)
                                                       if isinstance(saved_group_order, str)
                                                       else saved_group_order)
                    except (json.JSONDecodeError, TypeError):
                        session['sort_group_order'] = None
                else:
                    session['sort_group_order'] = None
                # Get display name for pre-filling
                if gen_file.display_name:
                    regen_display_name = re.sub(r'_\d{8}_\d{6}$', '', gen_file.display_name)
        except (ValueError, TypeError):
            pass
    
    if not question_ids:
        flash(_t('No questions selected'), 'warning')
        return redirect(url_for('dashboard.index'))
    
    # Get questions - preserve the selection order by using a dict
    questions_dict = {
        str(q.id): q
        for q in eager_load_tree(Question.query.filter(Question.id.in_(question_ids))).all()
    }
    questions = [questions_dict[qid] for qid in question_ids if qid in questions_dict]
    allowed = [q for q in questions if authz.has_level(current_user, q.subject, 'user')]
    if len(allowed) < len(questions):
        flash(_t('{n} question(s) in subjects you cannot generate from were removed.',
                 n=len(questions) - len(allowed)), 'warning')
        questions = allowed
        question_ids = [str(q.id) for q in questions]
        session['generator_question_ids'] = question_ids
        if not questions:
            return redirect(url_for('dashboard.index'))
    
    # Get sort config from session (from dashboard)
    sort_config = session.get('sort_config', [{"field": "qid", "direction": "asc"}])
    # Get manual block ordering from session (from dashboard / regen), if any
    sort_group_order = session.get('sort_group_order')
    
    # Get available sort fields for the UI
    sort_fields = [{"value": key, "label": info["label"]} for key, info in SORT_FIELDS.items()]
    marks_subjects = _marks_subjects_for(questions)
    
    return render_template('generate.html', 
                          marks_subjects=marks_subjects,
                          questions=questions,
                          question_ids=question_ids,
                          sort_config=sort_config,
                          sort_group_order=sort_group_order,
                          sort_fields=sort_fields,
                          filter_data=filter_data,
                          generation_options=generation_options,
                          regen_display_name=regen_display_name,
                          is_regen=is_regen)

@generator_bp.route('/viewer', methods=['GET', 'POST'])
@login_required
def viewer():
    """Full-screen viewer/presentation mode page"""
    # Accept question IDs from POST form data (preferred) or GET query params (fallback)
    if request.method == 'POST':
        question_ids = request.form.getlist('question_ids')
        sort_config_str = request.form.get('sort_config')
        # Store in session so page refreshes still work
        if question_ids:
            session['viewer_question_ids'] = question_ids
        if sort_config_str:
            try:
                sort_config = json.loads(sort_config_str)
                session['viewer_sort_config'] = sort_config
            except json.JSONDecodeError:
                sort_config = session.get('sort_config', [{"field": "qid", "direction": "asc"}])
        else:
            sort_config = session.get('sort_config', [{"field": "qid", "direction": "asc"}])
    else:
        question_ids = request.args.getlist('question_ids')
        if not question_ids:
            # Fallback to session (e.g. page refresh)
            question_ids = session.get('viewer_question_ids', [])
        sort_config_str = request.args.get('sort_config')
        if sort_config_str:
            try:
                sort_config = json.loads(sort_config_str)
            except json.JSONDecodeError:
                sort_config = session.get('sort_config', [{"field": "qid", "direction": "asc"}])
        else:
            sort_config = session.get('viewer_sort_config', 
                         session.get('sort_config', [{"field": "qid", "direction": "asc"}]))
    
    if not question_ids:
        flash(_t('No questions selected'), 'warning')
        return redirect(url_for('dashboard.index'))
    
    # Get questions - preserve the selection order by using a dict
    questions_dict = {
        str(q.id): q
        for q in eager_load_tree(Question.query.filter(Question.id.in_(question_ids))).all()
    }
    questions_list = [questions_dict[qid] for qid in question_ids if qid in questions_dict]
    questions_list = [q for q in questions_list if current_user.has_subject_access(q.subject)]
    
    # Optional manual block ordering (carried from dashboard via form or session)
    sgo_str = request.form.get('sort_group_order') or request.args.get('sort_group_order')
    if sgo_str:
        try:
            sort_group_order = json.loads(sgo_str)
        except (json.JSONDecodeError, TypeError):
            sort_group_order = session.get('sort_group_order')
    else:
        sort_group_order = session.get('sort_group_order')

    hierarchy_mode = _normalize_hierarchy_mode(
        request.form.get('hierarchy_mode') or request.args.get('hierarchy_mode')
    )

    # Apply sort if custom sort mode
    questions_list = apply_multi_sort(questions_list, sort_config, group_order=sort_group_order)
    plan = resolve_render_plan(questions_list, mode=hierarchy_mode)
    leaf_questions = [item.question for item in plan if item.role == 'leaf']

    # Prepare question data with assets (slides / drawer = leaves only)
    questions_data = []
    for q in leaf_questions:
        assets = QuestionAsset.query.filter_by(question_id=q.id).all()
        que_assets = [a for a in assets if a.asset_type == 'QUE']
        ans_assets = [a for a in assets if a.asset_type == 'ANS']
        sol_assets = [a for a in assets if a.asset_type == 'SOL']
        r = hier_root(q)
        stem = r if (is_stem(r) and getattr(r, 'id', None) != q.id) else None
        stem_has_que = False
        if stem is not None:
            stem_has_que = QuestionAsset.query.filter_by(
                question_id=stem.id, asset_type='QUE'
            ).first() is not None
        # Root-only WHOLE archive: offered as an optional "Whole question"
        # view in Present (never a slide, never used by the .docx).
        whole_root_id = None
        if stem is not None and QuestionAsset.query.filter_by(
                question_id=stem.id, asset_type='WHOLE', file_format='IMG').first() is not None:
            whole_root_id = stem.id
        # Full background for this slide: every `stem`-role item that
        # resolve_render_plan would print before the leaf on its own (root
        # stem, nested stems such as Q1c, earlier parts when
        # needs_prev_parts). Same rule as the .docx, so Present matches Generate.
        context = []
        anc_ids = {getattr(a, 'id', None) for a in ancestors(q)}
        for item in resolve_render_plan([q], mode=HIERARCHY_MODE_SELECTED):
            if item.role != 'stem' or getattr(item.question, 'id', None) == q.id:
                continue
            node = item.question
            if QuestionAsset.query.filter_by(question_id=node.id, asset_type='QUE').first() is None:
                continue
            crumb = breadcrumb_parts(node)
            context.append({
                'id': node.id,
                'qid': node.qid,
                'label': (part_position_label(node)
                          or (crumb[-1]['label'] if crumb else node.qid)),
                'kind': 'stem' if node.id in anc_ids else 'earlier',
            })
        # A shared block is not a printed label: Q7 › (c), not Q7 › before (c) › (c).
        crumbs = [c for c in breadcrumb_parts(q) if c['kind'] != 'block']
        questions_data.append({
            'id': q.id,
            'qid': q.qid,
            'subject': q.subject,
            'year': q.year,
            'level': q.level,
            'q_type': q.q_type,
            'part': q.part,
            'parent_id': q.parent_id,
            'root_id': getattr(r, 'id', q.id) if r is not None else q.id,
            'stem_qid': stem.qid if stem is not None else None,
            'stem_id': stem.id if stem is not None else None,
            'stem_has_que': stem_has_que,
            'whole_root_id': whole_root_id,
            'context': context,
            'breadcrumb': crumbs,
            'has_que': len(que_assets) > 0,
            'has_ans': len(ans_assets) > 0,
            'has_sol': len(sol_assets) > 0,
            'answer': q.answer,
            'comment': q.comment,
            'has_answer_text': bool(q.answer),
            'has_comment': bool(q.comment)
        })
    
    return render_template('viewer.html', 
                          questions=questions_data,
                          question_ids=question_ids)

@generator_bp.route('/api/viewer_asset/<int:question_id>/<asset_type>')
@login_required
def get_viewer_asset(question_id, asset_type):
    """Get asset URLs for viewer mode with version preference.
    Returns an array of parts for multi-image questions.

    Accepts `?version_priority=EN,CH,BI,ENO,CHO` (ordered, highest first).
    The legacy `?lang=EN` param is still honoured as a fallback preferred
    version when no explicit priority list is supplied.
    `?format_priority=&format_subject=` is the viewer's own format order for
    that subject; otherwise the subject default applies. Format still ranks
    before version here, as in the generated paper.
    """
    # WHOLE is allowed here only for the Present "Whole question" view; it is
    # read by asset id, never planned into slides or papers.
    if asset_type not in ('QUE', 'ANS', 'SOL', 'WHOLE'):
        return jsonify({'error': _t('Invalid asset_type')}), 400

    question = Question.query.get_or_404(question_id)
    if not current_user.has_subject_access(question.subject):
        abort(403)

    version_priority = parse_version_priority(
        request.args.get('version_priority'),
        legacy_preferred=request.args.get('lang'),
    )
    _VER_RANK = {v: i for i, v in enumerate(version_priority)}
    
    # Get all assets for this question and type
    assets = QuestionAsset.query.filter_by(
        question_id=question_id,
        asset_type=asset_type
    ).all()
    
    if not assets:
        # If SOL not found, try ANS and vice versa
        fallback_type = 'ANS' if asset_type == 'SOL' else 'SOL' if asset_type == 'ANS' else None
        if fallback_type:
            assets = QuestionAsset.query.filter_by(
                question_id=question_id,
                asset_type=fallback_type
            ).all()
            if assets:
                asset_type = fallback_type  # Update to indicate the fallback
    
    if not assets:
        return jsonify({'error': _t('Asset not found'), 'asset_type': asset_type}), 404
    
    # Sort by format preference, then version.
    def version_order(asset):
        return _VER_RANK.get(asset.version, len(version_priority))

    format_priority = preview_format_priority(
        question.subject,
        request.args.get('format_priority'),
        request.args.get('format_subject'),
    )
    _FMT_RANK = {f: i for i, f in enumerate(format_priority)}
    def format_order(asset):
        return _FMT_RANK.get(asset.file_format, 99)

    sorted_assets = sorted(assets, key=lambda a: (format_order(a), version_order(a), a.part_number))

    # Pick the best version+format group, then return all parts for that group
    best = sorted_assets[0]
    selected = [a for a in sorted_assets
                if a.file_format == best.file_format and a.version == best.version]
    # Ensure ordered by part_number
    selected.sort(key=lambda a: a.part_number)

    parts = []
    for a in selected:
        parts.append({
            'id': a.id,
            'type': a.asset_type,
            'format': a.file_format,
            'version': a.version,
            'part_number': a.part_number,
            'url': f"/dashboard/files/{a.file_path.replace('\\', '/')}"
        })

    # Return parts array + backward-compat top-level fields from first part
    result = {
        'parts': parts,
        'id': parts[0]['id'],
        'question_id': question_id,
        'type': parts[0]['type'],
        'format': parts[0]['format'],
        'version': parts[0]['version'],
        'url': parts[0]['url'],
        'asset_type': asset_type,
    }

    # For MD assets, also include the rendered HTML so the viewer can show
    # the markdown inline (no download required).
    if best.file_format == 'MD':
        from app import md_render
        from app.storage import safe_join
        abs_path = safe_join(
            current_app.config['SOURCE_PATH'],
            *best.file_path.replace('\\', '/').split('/'))
        result['html'] = md_render.render_file(best.id, abs_path) if abs_path else ''

    # For DOC assets, attach a server-rendered first-page PNG thumbnail when
    # available so the viewer can render a real preview instead of a bare
    # "download" stub. If no PNG is cached yet, schedule one asynchronously
    # so it appears on the next viewer load.
    if best.file_format == 'DOC':
        from app import doc_thumbnails
        if doc_thumbnails.ensure_thumbnail(best.id):
            from flask import url_for as _url_for
            result['thumbnail_url'] = _url_for(
                'dashboard.doc_thumbnail', asset_id=best.id
            )

    return jsonify(result)

@generator_bp.route('/api/selection', methods=['POST'])
@login_required
def update_selection():
    """Remember a shorter question list after a removal on the Generate page.

    Only ids already stored in ``session['generator_question_ids']`` are kept,
    in the posted order. An empty list clears the paper (the next GET of
    ``/generate/`` redirects to the dashboard).
    """
    _require_generate_permission()
    kept = narrow_question_ids(
        session.get('generator_question_ids') or [],
        request.form.getlist('question_ids'),
    )
    session['generator_question_ids'] = kept
    return jsonify({'success': True, 'count': len(kept), 'question_ids': kept})


@generator_bp.route('/api/sort-groups', methods=['POST'])
@login_required
def get_sort_groups():
    """
    Enumerate the grouping-blocks (Topic / Subtopic / Chapter / Subchapter
    combinations) present in the current generation selection, so the frontend
    can present them for manual drag-reordering.

    Accepts ``question_ids`` (repeated form field) + ``group_fields`` (JSON array
    or comma list). Returns ``{group_fields, blocks: [{key, labels, count}]}`` in
    the saved taxonomy order (admin Topics / Chapters lists).
    """
    _require_generate_permission()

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

    question_ids = request.form.getlist('question_ids')
    if not question_ids:
        return jsonify({'group_fields': group_fields, 'blocks': []})

    questions = Question.query.filter(Question.id.in_(question_ids)).all()
    # Scope to subjects the user can access
    if not current_user.is_super_admin:
        questions = [q for q in questions if current_user.has_subject_access(q.subject)]

    blocks = enumerate_sort_groups(questions, group_fields)
    return jsonify({'group_fields': group_fields, 'blocks': blocks})


@generator_bp.route('/api/marks-rules/check', methods=['POST'])
@login_required
def check_marks_rules():
    """Validate marks spacing rules edited for one paper (no write). JSON
    ``{rules}`` -> ``{success, rules}`` (canonical, or null when empty);
    400 ``{success: false, error}``."""
    _require_generate_permission()
    data = request.get_json(silent=True) or {}
    try:
        rules = marks_spacing.normalize_rules(data.get('rules'))
    except marks_spacing.MarksSpacingError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'rules': rules})


@generator_bp.route('/create', methods=['POST'])
@login_required
def create_document():
    """Start background generation of Word document from selected questions"""
    _require_generate_permission()
    
    # Get parameters
    question_ids = request.form.getlist('question_ids')
    sort_mode = request.form.get('sort_mode', 'custom')
    sort_config_str = request.form.get('sort_config', '')
    sort_group_order_str = request.form.get('sort_group_order', '')
    answer_config = _normalize_answer_config(None, request.form)
    display_name = request.form.get('display_name', '').strip()
    filter_data = request.form.get('filter_data', '')
    
    # MC spacing settings
    # Modes: lines / page / marks (per-subject rules; the lines value is the fallback).
    mc_before_mode = _spacing_mode(request.form.get('mc_before_mode'))
    mc_before_lines = int(request.form.get('mc_before_lines', 0))
    mc_after_mode = _spacing_mode(request.form.get('mc_after_mode'))
    mc_after_lines = int(request.form.get('mc_after_lines', 1))
    
    # CQ spacing settings
    cq_before_mode = _spacing_mode(request.form.get('cq_before_mode'))
    cq_before_lines = int(request.form.get('cq_before_lines', 0))
    cq_after_mode = _spacing_mode(request.form.get('cq_after_mode'))
    cq_after_lines = int(request.form.get('cq_after_lines', 1))
    # After-lines style: blank / ruled (answer lines, question pass only)
    mc_after_style = _spacing_style(request.form.get('mc_after_style'))
    cq_after_style = _spacing_style(request.form.get('cq_after_style'))
    
    # Show QID options
    show_qid = request.form.get('show_qid') == 'on'
    show_qid_answer = request.form.get('show_qid_answer') == 'on'
    show_correct_pct = request.form.get('show_correct_pct') == 'on'
    show_seq_no = request.form.get('show_seq_no') == 'on'
    seq_start = max(1, int(request.form.get('seq_start', 1) or 1))
    mc_answer_key_options = _parse_mc_answer_key_options(
        request.form, answer_config, show_seq_no
    )
    show_page_no = request.form.get('show_page_no') == 'on'
    keep_together = request.form.get('keep_together') == 'on'
    apply_spacing_to_ans = request.form.get('apply_spacing_to_ans') == 'on'
    denote_cross_topic = request.form.get('denote_cross_topic') == 'on'
    hierarchy_mode = _normalize_hierarchy_mode(request.form.get('hierarchy_mode'))
    
    # Topic/Chapter display options
    info_fields = {
        'topic': request.form.get('info_topic') == 'on',
        'subtopic': request.form.get('info_subtopic') == 'on',
        'chapter': request.form.get('info_chapter') == 'on',
        'subchapter': request.form.get('info_subchapter') == 'on',
    }
    section_fields = {
        'topic': request.form.get('section_topic') == 'on',
        'subtopic': request.form.get('section_subtopic') == 'on',
        'chapter': request.form.get('section_chapter') == 'on',
        'subchapter': request.form.get('section_subchapter') == 'on',
    }
    split_fields = {
        'topic': request.form.get('split_topic') == 'on',
        'subtopic': request.form.get('split_subtopic') == 'on',
        'chapter': request.form.get('split_chapter') == 'on',
        'subchapter': request.form.get('split_subchapter') == 'on',
    }
    # Section heading / split filename decorations (topics & subtopics only)
    number_topics = request.form.get('number_topics') == 'on'
    number_pad_topic = request.form.get('number_pad_topic') == 'on'
    number_pad_subtopic = request.form.get('number_pad_subtopic') == 'on'
    type_suffix = request.form.get('type_suffix') == 'on'
    
    # Version priority is an ordered list (highest priority first). Accepts the
    # new `version_priority` field and falls back to the legacy single-value
    # `preferred_language` for older clients / saved presets.
    version_priority = parse_version_priority(
        request.form.get('version_priority'),
        legacy_preferred=request.form.get('preferred_language'),
    )
    answer_preference = request.form.get('answer_preference', 'image_first')
    format_priority = _parse_format_priority(request.form.get('format_priority', ''))
    image_scale = _normalize_image_scale(form=request.form)
    # Language of headings / info lines / answers title; `auto` follows the
    # top version (i18n.doc_lang). Unknown values fall back to auto.
    heading_lang = request.form.get('heading_lang', 'auto')
    if heading_lang not in HEADING_LANGS:
        heading_lang = 'auto'

    # Output format is always DOCX at generation time. Users opt in to PDF
    # on demand from My Files via `GET /generate/<id>/pdf` (which lazily
    # builds the sibling PDF / PDF-zip and caches it on disk). This keeps
    # the generation step format-agnostic and avoids holding the Word COM
    # lock during interactive generation when no PDF was actually wanted.
    output_format = 'DOCX'

    if not question_ids:
        return jsonify({'error': _t('No questions selected')}), 400

    # Generation needs `user` level on every question's subject.
    # Preserve the posted order (Manual Sort relies on it; SQL IN(...) returns PK order).
    if not authz.is_super_admin():
        qs = Question.query.filter(Question.id.in_(question_ids)).all()
        question_ids = filter_allowed_question_ids(
            question_ids,
            qs,
            lambda q: authz.has_level(current_user, q.subject, 'user'),
        )
        if not question_ids:
            return jsonify({'error': _t('No questions available for generation with your permissions')}), 403

    # Per-paper edits of the subjects' marks rules (anyone who can generate; never saved)
    marks_rules_override = {}
    if request.form.get('marks_rules_override'):
        selection_subjects = {
            sid for (sid,) in db.session.query(Question.subject)
            .filter(Question.id.in_(question_ids)).distinct()
        }
        try:
            marks_rules_override = parse_marks_rules_override(
                request.form.get('marks_rules_override'), selection_subjects)
        except marks_spacing.MarksSpacingError as exc:
            return jsonify({'error': _t('Marks spacing rules: {error}', error=exc)}), 400

    # Build generation options for storage
    generation_options = {
        'sort_mode': sort_mode,
        'sort_config': sort_config_str,
        'sort_group_order': sort_group_order_str,
        'answer_placement': answer_config['placement'],
        'answer_type_mc': answer_config['mc'],
        'answer_type_cq': answer_config['cq'],
        'answer_fallback': answer_config['fallback'],
        'mc_before_mode': mc_before_mode, 'mc_before_lines': mc_before_lines,
        'mc_after_mode': mc_after_mode, 'mc_after_lines': mc_after_lines,
        'cq_before_mode': cq_before_mode, 'cq_before_lines': cq_before_lines,
        'cq_after_mode': cq_after_mode, 'cq_after_lines': cq_after_lines,
        'mc_after_style': mc_after_style, 'cq_after_style': cq_after_style,
        'marks_rules_override': marks_rules_override,
        'show_qid': show_qid, 'show_qid_answer': show_qid_answer,
        'show_correct_pct': show_correct_pct,
        'show_seq_no': show_seq_no, 'seq_start': seq_start, 'show_page_no': show_page_no,
        'compact_mc_answers': mc_answer_key_options['enabled'],
        'mc_key_layout': mc_answer_key_options['layout'],
        'mc_key_columns': mc_answer_key_options['columns'],
        'mc_key_max_rows': mc_answer_key_options['max_rows'],
        'mc_key_include_seq': mc_answer_key_options['include_seq'],
        'mc_key_range_title': mc_answer_key_options['range_title'],
        'keep_together': keep_together,
        'apply_spacing_to_ans': apply_spacing_to_ans,
        'denote_cross_topic': denote_cross_topic,
        'hierarchy_mode': hierarchy_mode,
        'info_fields': info_fields, 'section_fields': section_fields,
        'split_fields': split_fields,
        'number_topics': number_topics, 'type_suffix': type_suffix,
        'number_pad_topic': number_pad_topic, 'number_pad_subtopic': number_pad_subtopic,
        'version_priority': ','.join(version_priority),
        'heading_lang': heading_lang,
        'answer_preference': answer_preference,
        'format_priority': ','.join(format_priority),
        'image_scale_mode': image_scale['mode'],
        'image_scale_pct': image_scale['pct'],
        'image_scale_answers': image_scale['scale_answers'],
        'output_format': output_format,
        'question_ids': question_ids,
    }
    
    # Create filename
    any_split = any(split_fields.values())
    if any_split:
        file_ext = '.zip'
    elif output_format == 'PDF':
        file_ext = '.pdf'
    else:
        file_ext = '.docx'
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    if not display_name:
        display_name = f'questions_{timestamp}'
        filename = f'{display_name}{file_ext}'
    else:
        filename = f'{display_name}_{timestamp}{file_ext}'
    # Sanitize filename
    filename = "".join(c for c in filename if c.isalnum() or c in '._- ').strip()
    if not filename.endswith(file_ext):
        filename += file_ext
    
    # Create GeneratedFile record
    # Lazy-resolve the user's default ("Latest") section so newly generated
    # files have a home from the get-go. Avoids a circular import by
    # routing through app.user's helper.
    from app.user import _get_or_create_default_section
    default_section = _get_or_create_default_section(current_user.id)

    gen_file = GeneratedFile(
        user_id=current_user.id,
        display_name=display_name,
        filename=filename,
        status='pending',
        filter_data=filter_data if filter_data else None,
        generation_options=json.dumps(generation_options),
        question_count=len(question_ids),
        section_id=default_section.id,
    )
    db.session.add(gen_file)
    db.session.commit()
    gen_file_id = gen_file.id
    
    # Build spacing config
    spacing_config = {
        'mc': {
            'before_mode': mc_before_mode, 'before_lines': mc_before_lines,
            'after_mode': mc_after_mode, 'after_lines': mc_after_lines,
            'after_style': mc_after_style,
        },
        'cq': {
            'before_mode': cq_before_mode, 'before_lines': cq_before_lines,
            'after_mode': cq_after_mode, 'after_lines': cq_after_lines,
            'after_style': cq_after_style,
        },
        'marks_rules_override': marks_rules_override,
    }
    
    # Spawn background thread
    app = current_app._get_current_object()
    thread = threading.Thread(
        target=_generate_in_background,
        args=(app, gen_file_id, question_ids, sort_mode, sort_config_str,
              answer_config, spacing_config, show_qid, show_qid_answer,
              version_priority, show_correct_pct, answer_preference,
              show_seq_no, seq_start, show_page_no, keep_together,
              apply_spacing_to_ans, denote_cross_topic,
              info_fields, section_fields, split_fields, filename,
              format_priority, output_format, sort_group_order_str,
              mc_answer_key_options, hierarchy_mode),
        kwargs={'number_topics': number_topics, 'type_suffix': type_suffix,
                'number_pad_topic': number_pad_topic,
                'number_pad_subtopic': number_pad_subtopic,
                'heading_lang': heading_lang,
                'image_scale': image_scale},
    )
    thread.daemon = True
    thread.start()
    
    return jsonify({'id': gen_file_id, 'status': 'pending', 'filename': filename})


def _generate_in_background(app, gen_file_id, question_ids, sort_mode, sort_config_str,
                            answer_config, spacing_config, show_qid, show_qid_answer,
                            version_priority, show_correct_pct, answer_preference,
                            show_seq_no, seq_start, show_page_no, keep_together,
                            apply_spacing_to_ans, denote_cross_topic,
                            info_fields, section_fields, split_fields, filename,
                            format_priority=None, output_format='DOCX',
                            sort_group_order_str='', mc_answer_key_options=None,
                            hierarchy_mode=HIERARCHY_MODE_SELECTED,
                            number_topics=False, type_suffix=False,
                            number_pad_topic=True, number_pad_subtopic=False,
                            heading_lang='auto', image_scale=None):
    """Background thread function to generate the Word document(s) (and PDF)"""
    format_priority = format_priority or list(_DEFAULT_FORMAT_PRIORITY)
    output_format = (output_format or 'DOCX').upper()
    with app.app_context():
        gen_file = GeneratedFile.query.get(gen_file_id)
        if not gen_file:
            return
        
        gen_file.status = 'generating'
        db.session.commit()
        
        try:
            # Get questions
            questions_dict = {
                str(q.id): q
                for q in eager_load_tree(
                    Question.query.filter(Question.id.in_(question_ids))
                ).all()
            }
            
            if not questions_dict:
                gen_file.status = 'failed'
                gen_file.error_message = 'No valid questions found'
                db.session.commit()
                return
            
            # Sort questions
            if sort_mode == 'selection':
                questions = [questions_dict[qid] for qid in question_ids if qid in questions_dict]
            else:
                try:
                    sort_config = json.loads(sort_config_str) if sort_config_str else [{"field": "qid", "direction": "asc"}]
                except json.JSONDecodeError:
                    sort_config = [{"field": "qid", "direction": "asc"}]
                # Optional manual block ordering (Topic/Subtopic/Chapter/Subchapter)
                try:
                    sort_group_order = json.loads(sort_group_order_str) if sort_group_order_str else None
                except (json.JSONDecodeError, TypeError):
                    sort_group_order = None
                questions = list(questions_dict.values())
                questions = apply_multi_sort(questions, sort_config, group_order=sort_group_order)

            if _uses_marks_spacing(spacing_config):
                marks_rules = _load_marks_rules(q.subject for q in questions)
                marks_rules.update(spacing_config.get('marks_rules_override') or {})
                spacing_config = dict(spacing_config, marks_rules=marks_rules)
            
            label_opts = {
                'numbering': (
                    _build_topic_numbering((q.subject for q in questions),
                                           number_pad_topic, number_pad_subtopic)
                    if number_topics else None
                ),
                'type_suffix': type_suffix,
                'lang': doc_lang(heading_lang, version_priority),
            }

            any_split = split_fields and any(split_fields.values())
            # New generated files live under the owner's per-user
            # User/<name>/generated folder (created on demand).
            from app import storage
            output_path = storage.ensure_user_generated_dir(gen_file.user)
            filepath = os.path.join(output_path, filename)

            # Collected DOC merging requests across all groups in this job.
            # Structure: list of (intermediate_docx_path, {marker: src_abs_path}, final_output_path_or_None)
            # For single doc: one entry, final_output_path is set.
            # For split: one entry per group, written to tmpdir.

            if any_split:
                # Split questions into groups based on split_fields
                groups = _split_questions_into_groups(questions, split_fields, label_opts)

                # Generate one doc per group and zip them. For PDF output, each
                # docx is exported to PDF inside the same Word session.
                per_group_ext = '.pdf' if output_format == 'PDF' else '.docx'

                with tempfile.TemporaryDirectory() as tmpdir:
                    # docx_files: list of (final_name_in_zip, abs_path_on_disk)
                    docx_files = []
                    # merge_jobs: list of (intermediate_docx_path, marker_map, final_path)
                    #   final_path is the .docx if output_format == DOCX, else
                    #   None — we still produce .docx first, then convert to PDF.
                    merge_jobs = []
                    used_names = set()

                    for group_label, group_questions in groups:
                        doc, group_insertions = create_word_document(
                            group_questions, answer_config, spacing_config,
                            show_qid, show_qid_answer, version_priority,
                            show_correct_pct, answer_preference,
                            show_seq_no, seq_start, show_page_no, keep_together,
                            info_fields, section_fields,
                            apply_spacing_to_ans=apply_spacing_to_ans,
                            denote_cross_topic=denote_cross_topic,
                            format_priority=format_priority,
                            mc_answer_key_options=mc_answer_key_options,
                            hierarchy_mode=hierarchy_mode,
                            label_opts=label_opts,
                            image_scale=image_scale,
                        )

                        safe_label = _sanitize_filename(group_label)
                        in_zip_name = f'{safe_label}{per_group_ext}'
                        counter = 2
                        while in_zip_name in used_names:
                            in_zip_name = f'{safe_label} ({counter}){per_group_ext}'
                            counter += 1
                        used_names.add(in_zip_name)

                        # Always save the intermediate .docx first.
                        intermediate_docx = os.path.join(tmpdir, f'{safe_label}_{len(merge_jobs):03d}.docx')
                        doc.save(intermediate_docx)
                        merge_jobs.append((intermediate_docx, group_insertions, in_zip_name))

                    # If any group has DOC insertions OR we need PDF, drive Word now.
                    needs_word = output_format == 'PDF' or any(insert for _, insert, _ in merge_jobs)
                    if needs_word:
                        _run_word_postprocess_split(
                            app, merge_jobs, tmpdir, output_format
                        )

                    # Build the final list of (in-zip-name, on-disk-path) for zipping.
                    for intermediate_docx, _insertions, in_zip_name in merge_jobs:
                        if output_format == 'PDF':
                            # PDF was written next to the intermediate docx with same stem.
                            pdf_path = os.path.splitext(intermediate_docx)[0] + '.pdf'
                            docx_files.append((in_zip_name, pdf_path))
                        else:
                            docx_files.append((in_zip_name, intermediate_docx))

                    with zipfile.ZipFile(filepath, 'w', zipfile.ZIP_DEFLATED) as zf:
                        for archive_name, on_disk in docx_files:
                            zf.write(on_disk, archive_name)
            else:
                # Single document
                doc, doc_insertions = create_word_document(
                    questions, answer_config, spacing_config,
                    show_qid, show_qid_answer, version_priority,
                    show_correct_pct, answer_preference,
                    show_seq_no, seq_start, show_page_no, keep_together,
                    info_fields, section_fields,
                    apply_spacing_to_ans=apply_spacing_to_ans,
                    denote_cross_topic=denote_cross_topic,
                    format_priority=format_priority,
                    mc_answer_key_options=mc_answer_key_options,
                    hierarchy_mode=hierarchy_mode,
                    label_opts=label_opts,
                    image_scale=image_scale,
                )

                # If we'll need Word for either DOC merging or PDF export, write
                # the intermediate docx to a tmp location so we can swap to .pdf
                # cleanly at the end.
                needs_word = bool(doc_insertions) or output_format == 'PDF'

                if needs_word:
                    with tempfile.TemporaryDirectory() as tmpdir:
                        intermediate_docx = os.path.join(tmpdir, 'master.docx')
                        doc.save(intermediate_docx)

                        _run_word_postprocess_single(
                            app, intermediate_docx, doc_insertions, output_format, filepath
                        )
                else:
                    doc.save(filepath)
            
            gen_file.status = 'completed'
            gen_file.completed_at = datetime.utcnow()
            db.session.commit()
            
        except Exception as e:
            logger.exception('Generation failed for gen_file_id=%s', gen_file_id)
            gen_file.status = 'failed'
            gen_file.error_message = str(e)
            db.session.commit()


def _run_word_postprocess_single(app, intermediate_docx, doc_insertions, output_format, final_path):
    """
    Open Word once: merge DOC source files (if any), then optionally export to
    PDF. Write the final artifact to `final_path` (which already has the
    correct extension matching `output_format`).
    """
    if not word_com.IS_AVAILABLE:
        # No Word available. If we have DOC insertions, they were already
        # rendered as placeholder text on the python-docx side (the DOC
        # branch checks IS_AVAILABLE before emitting a marker). So we just
        # move the intermediate to final.
        if output_format == 'PDF':
            raise RuntimeError(
                'PDF output requested but Word COM is not available on this server.'
            )
        shutil.move(intermediate_docx, final_path)
        return

    lock_timeout = float(app.config.get('WORD_COM_LOCK_TIMEOUT', 600))
    with word_com.word_session(lock_timeout=lock_timeout) as word:
        if doc_insertions:
            word_com.merge_doc_into_master(word, intermediate_docx, doc_insertions)

        if output_format == 'PDF':
            word_com.export_to_pdf(word, intermediate_docx, final_path)
        else:
            shutil.move(intermediate_docx, final_path)


def _run_word_postprocess_split(app, merge_jobs, tmpdir, output_format):
    """
    Per-group post-processing inside a single Word session.

    merge_jobs: list of (intermediate_docx_path, marker_map, in_zip_name).
    For each entry, merge DOC sources (if marker_map is non-empty), and if
    output_format == 'PDF', export the result to a sibling .pdf file in tmpdir.
    """
    if not word_com.IS_AVAILABLE:
        if output_format == 'PDF':
            raise RuntimeError(
                'PDF output requested but Word COM is not available on this server.'
            )
        # DOC insertions already rendered as placeholders by the generator.
        return

    lock_timeout = float(app.config.get('WORD_COM_LOCK_TIMEOUT', 600))
    with word_com.word_session(lock_timeout=lock_timeout) as word:
        for intermediate_docx, marker_map, _in_zip_name in merge_jobs:
            if marker_map:
                word_com.merge_doc_into_master(word, intermediate_docx, marker_map)
            if output_format == 'PDF':
                pdf_path = os.path.splitext(intermediate_docx)[0] + '.pdf'
                word_com.export_to_pdf(word, intermediate_docx, pdf_path)


def _split_questions_into_groups(questions, split_fields, label_opts=None):
    """
    Split questions into ordered groups based on split_fields.
    Returns a list of (group_label, [questions]) in first-appearance order.
    The label is built by `_format_section_label` (e.g. "01 Algebra - 1.2 Indices MC"),
    with the type suffix taken from that group's own questions.
    """
    groups = OrderedDict()
    for question in questions:
        key = _get_section_key(question, split_fields)
        groups.setdefault(key, []).append(question)

    label_opts = label_opts or {}
    lang = label_opts.get('lang') or 'en'
    result = []
    for group_questions in groups.values():
        suffix = _type_suffix(group_questions) if label_opts.get('type_suffix') else ''
        label = _format_section_label(
            group_questions[0], split_fields, label_opts.get('numbering'), suffix,
            missing=doc_label('unknown', lang), group_sep=' _ ', lang=lang,
        ) or doc_label('uncategorized', lang)
        result.append((label, group_questions))
    return result


def _sanitize_filename(name):
    """Sanitize a string for use as a filename. Letters in any script are
    kept (``str.isalnum`` is true for CJK), so Chinese split labels survive."""
    # Replace characters not safe for filenames
    safe = "".join(c for c in name if c.isalnum() or c in '._- ').strip()
    return safe if safe else 'Untitled'


@generator_bp.route('/status/<int:file_id>')
@login_required
def generation_status(file_id):
    """Check generation status (for polling)"""
    gen_file = GeneratedFile.query.get_or_404(file_id)
    
    # Only owner or super admin
    if gen_file.user_id != current_user.id and not current_user.is_super_admin:
        return jsonify({'error': _t('Access denied')}), 403
    
    return jsonify({
        'id': gen_file.id,
        'status': gen_file.status,
        'error_message': gen_file.error_message,
        'display_name': gen_file.display_name,
        'filename': gen_file.filename,
    })


@generator_bp.route('/download/<int:file_id>')
@login_required
def download_file(file_id):
    """Download a completed generated file (``files_policy.can_download``)."""
    _require_generate_permission()
    gen_file = GeneratedFile.query.get_or_404(file_id)
    
    if not files_policy.can_download(gen_file, current_user):
        flash(_t('Access denied'), 'danger')
        return redirect(url_for('user.files'))
    
    if gen_file.status != 'completed':
        flash(_t('File is not ready for download'), 'warning')
        return redirect(url_for('user.files'))
    
    output_path = generated_file_dir(gen_file)
    filepath = os.path.join(output_path, gen_file.filename)
    
    if not os.path.exists(filepath):
        flash(_t('File not found on disk'), 'danger')
        return redirect(url_for('user.files'))
    
    # Determine mimetype based on file extension
    lower = gen_file.filename.lower()
    if lower.endswith('.zip'):
        mimetype = 'application/zip'
    elif lower.endswith('.pdf'):
        mimetype = 'application/pdf'
    else:
        mimetype = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    
    return send_file(
        filepath,
        as_attachment=True,
        download_name=gen_file.filename,
        mimetype=mimetype
    )


# ===========================================================================
# Lazy PDF generation — build a PDF (or ZIP-of-PDFs) sibling on demand from
# the existing DOCX artefact. Generation is synchronous and serialised by
# the Word COM lock. The sibling is cached on disk so repeat clicks become
# instant downloads.
# ===========================================================================

def generated_file_dir(gen_file) -> str:
    """Directory holding ``gen_file``'s on-disk artefacts (the source file and
    any cached PDF sibling).

    New files live under the owner's ``User/<name>/generated`` folder;
    pre-migration rows may still be in the legacy ``OUTPUT_PATH``. Resolution:
    prefer the per-user dir when the source exists there; fall back to
    ``OUTPUT_PATH`` when the source exists there instead; otherwise default to
    the per-user dir (so brand-new writes and not-found errors point at the new
    layout). Must be called inside an app/request context.
    """
    from app import storage
    legacy = current_app.config['OUTPUT_PATH']
    owner = getattr(gen_file, 'user', None)
    if owner is None:
        return legacy
    per_user = storage.user_generated_dir(owner)
    name = getattr(gen_file, 'filename', None)
    try:
        if name and os.path.exists(os.path.join(per_user, name)):
            return per_user
    except OSError:
        pass
    try:
        if name and os.path.exists(os.path.join(legacy, name)):
            return legacy
    except OSError:
        pass
    return per_user


def _pdf_sibling_filename(filename: str) -> str | None:
    """Map a GeneratedFile.filename → the on-disk filename of its PDF sibling.

    `*.docx`  → `*.pdf`
    `*.zip`   → `*.pdf.zip`   (contains the same group structure, but each
                                inner `.docx` is replaced with its `.pdf`)
    anything else → `None` (no PDF concept; e.g. an already-PDF row)
    """
    if not filename:
        return None
    lower = filename.lower()
    stem, ext = os.path.splitext(filename)
    if lower.endswith('.docx'):
        return stem + '.pdf'
    if lower.endswith('.zip'):
        return stem + '.pdf.zip'
    return None


def _pdf_sibling_exists(output_path: str, gen_file) -> bool:
    sib = _pdf_sibling_filename(gen_file.filename)
    if not sib:
        return False
    return os.path.exists(os.path.join(output_path, sib))


# In-process PDF builds. The HTTP handlers only schedule and report;
# Word runs on a daemon thread so a reverse proxy never sits on a silent
# request for the whole export (that is the 504 on a large set).
_pdf_build_lock = threading.Lock()
_pdf_builds = {}  # file_id -> {'status': 'building'|'failed', 'error': str|None}


def _pdf_build_state(file_id):
    """``(status, error)`` where status is ``building``, ``failed`` or ``absent``."""
    with _pdf_build_lock:
        job = _pdf_builds.get(file_id)
        if not job:
            return 'absent', None
        return job['status'], job.get('error')


def _mark_pdf_build(file_id, status, error=None):
    with _pdf_build_lock:
        if status == 'ready':
            _pdf_builds.pop(file_id, None)
        else:
            _pdf_builds[file_id] = {'status': status, 'error': error}


def _begin_pdf_build(file_id) -> bool:
    """Reserve the job. False when a build for this file is already running."""
    with _pdf_build_lock:
        job = _pdf_builds.get(file_id)
        if job and job['status'] == 'building':
            return False
        _pdf_builds[file_id] = {'status': 'building', 'error': None}
        return True


def _build_pdf_from_docx(app, src_docx_path: str, dst_pdf_path: str) -> None:
    """Convert one DOCX to PDF using the shared Word session. Caller already
    owns the COM lock; this is just the per-file step.
    """
    if not word_com.IS_AVAILABLE:
        raise RuntimeError(
            'PDF generation requires Microsoft Word + pywin32 on the server, '
            'which is not available.'
        )
    lock_timeout = float(app.config.get('WORD_COM_LOCK_TIMEOUT', 600))
    with word_com.word_session(lock_timeout=lock_timeout) as word:
        word_com.export_to_pdf(word, src_docx_path, dst_pdf_path)


def _build_pdf_zip_from_docx_zip(app, src_zip_path: str, dst_zip_path: str) -> None:
    """Convert a ZIP-of-DOCX into a ZIP-of-PDF with matching internal names.

    Holds the Word lock for the whole batch so we open Word exactly once
    per request. Non-`.docx` entries inside the source ZIP are copied
    through unchanged (useful for the rare "<group>.txt" extras).
    """
    if not word_com.IS_AVAILABLE:
        raise RuntimeError(
            'PDF generation requires Microsoft Word + pywin32 on the server, '
            'which is not available.'
        )
    lock_timeout = float(app.config.get('WORD_COM_LOCK_TIMEOUT', 600))

    with tempfile.TemporaryDirectory() as tmpdir:
        out_entries = []  # list of (arcname, abs_path)
        with zipfile.ZipFile(src_zip_path, 'r') as src_zf:
            src_zf.extractall(tmpdir)
            names = src_zf.namelist()

        with word_com.word_session(lock_timeout=lock_timeout) as word:
            for arcname in names:
                abs_in = os.path.join(tmpdir, arcname)
                if not os.path.isfile(abs_in):
                    continue
                if arcname.lower().endswith('.docx'):
                    pdf_arc = os.path.splitext(arcname)[0] + '.pdf'
                    abs_out = os.path.join(tmpdir, pdf_arc)
                    word_com.export_to_pdf(word, abs_in, abs_out)
                    out_entries.append((pdf_arc, abs_out))
                else:
                    out_entries.append((arcname, abs_in))

        with zipfile.ZipFile(dst_zip_path, 'w', zipfile.ZIP_DEFLATED) as out_zf:
            for arcname, abs_path in out_entries:
                out_zf.write(abs_path, arcname)


def _pdf_json(payload, status=200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def _pdf_precheck(file_id):
    """Shared gate for the lazy-PDF routes.

    Returns ``((gen_file, src_path, pdf_path), None)`` or ``(None, response)``.
    """
    gen_file = GeneratedFile.query.get_or_404(file_id)
    if not files_policy.can_download(gen_file, current_user):
        return None, _pdf_json({'error': _t('Access denied')}, 403)
    if gen_file.status != 'completed':
        return None, _pdf_json({
            'error': _t('File is not ready yet — wait for generation to finish.'),
        }, 409)
    sibling_filename = _pdf_sibling_filename(gen_file.filename)
    if sibling_filename is None:
        return None, _pdf_json({
            'error': _t('This file is not convertible to PDF (already a PDF or unsupported type).'),
        }, 400)
    output_path = generated_file_dir(gen_file)
    src_path = os.path.join(output_path, gen_file.filename)
    pdf_path = os.path.join(output_path, sibling_filename)
    if not os.path.exists(src_path):
        return None, _pdf_json({'error': _t('Source file not found on disk.')}, 404)
    return (gen_file, src_path, pdf_path), None


def _schedule_pdf_build(file_id):
    if not _begin_pdf_build(file_id):
        return
    app = current_app._get_current_object()
    threading.Thread(
        target=_run_pdf_build,
        args=(app, file_id),
        daemon=True,
        name=f'pdf-build-{file_id}',
    ).start()


def _run_pdf_build(app, file_id):
    """Build the PDF sibling off the request thread. Writes ``*.part`` then renames."""
    tmp_path = None
    with app.app_context():
        try:
            gen_file = GeneratedFile.query.get(file_id)
            if gen_file is None:
                _mark_pdf_build(file_id, 'failed', 'File not found.')
                return
            sibling = _pdf_sibling_filename(gen_file.filename)
            if not sibling:
                _mark_pdf_build(file_id, 'failed', 'This file is not convertible to PDF.')
                return
            output_path = generated_file_dir(gen_file)
            src_path = os.path.join(output_path, gen_file.filename)
            pdf_path = os.path.join(output_path, sibling)
            if os.path.exists(pdf_path):
                _mark_pdf_build(file_id, 'ready')
                return
            if not os.path.exists(src_path):
                _mark_pdf_build(file_id, 'failed', 'Source file not found on disk.')
                return
            if not word_com.IS_AVAILABLE:
                _mark_pdf_build(
                    file_id, 'failed',
                    'PDF generation requires Microsoft Word + pywin32 on the server, '
                    'which is not available.',
                )
                return
            tmp_path = pdf_path + '.part'
            if gen_file.filename.lower().endswith('.zip'):
                _build_pdf_zip_from_docx_zip(app, src_path, tmp_path)
            else:
                _build_pdf_from_docx(app, src_path, tmp_path)
            os.replace(tmp_path, pdf_path)
            tmp_path = None
            _mark_pdf_build(file_id, 'ready')
        except Exception as e:
            logger.exception('PDF build failed for gen_file_id=%s', file_id)
            _mark_pdf_build(file_id, 'failed', str(e))
        finally:
            if tmp_path:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


@generator_bp.route('/pdf/<int:file_id>/build', methods=['POST'])
@login_required
def build_pdf(file_id):
    """Start a background Word export. Returns immediately.

    ``{status: ready}`` when the sibling is already on disk, otherwise
    ``{status: building}``. The browser polls ``pdf_status`` and then
    downloads with ``download_pdf``.
    """
    ctx, err = _pdf_precheck(file_id)
    if err:
        return err
    gen_file, _src, pdf_path = ctx
    if os.path.exists(pdf_path):
        _mark_pdf_build(gen_file.id, 'ready')
        return _pdf_json({'status': 'ready'})
    if not word_com.IS_AVAILABLE:
        return _pdf_json({
            'error': _t('PDF generation requires Microsoft Word + pywin32 on the server, which is not available.'),
        }, 503)
    _schedule_pdf_build(gen_file.id)
    return _pdf_json({'status': 'building'})


@generator_bp.route('/pdf/<int:file_id>/status')
@login_required
def pdf_status(file_id):
    """``{status: ready|building|failed|absent}``. ``failed`` carries ``error``."""
    ctx, err = _pdf_precheck(file_id)
    if err:
        return err
    gen_file, _src, pdf_path = ctx
    if os.path.exists(pdf_path):
        _mark_pdf_build(gen_file.id, 'ready')
        return _pdf_json({'status': 'ready'})
    status, error = _pdf_build_state(gen_file.id)
    if status == 'failed':
        return _pdf_json({
            'status': 'failed',
            'error': _t('PDF generation failed: {error}', error=error or ''),
        })
    return _pdf_json({'status': status})


@generator_bp.route('/pdf/<int:file_id>')
@login_required
def download_pdf(file_id):
    """Send the cached PDF sibling. Does not run Word.

    A missing sibling is 409 — the build is ``POST .../build``. Holding
    Word inside this request is what made the reverse proxy return 504
    on a large set (no bytes until every document was exported).

    Permission: ``files_policy.can_download`` (owner, super admin, or a share
    recipient who can read every subject of the file's questions).
    """
    ctx, err = _pdf_precheck(file_id)
    if err:
        return err
    gen_file, _src, pdf_path = ctx
    if not os.path.exists(pdf_path):
        return _pdf_json({'error': _t('PDF is not ready yet.')}, 409)

    pretty_ext = '.pdf.zip' if gen_file.filename.lower().endswith('.zip') else '.pdf'
    download_name = (gen_file.display_name or 'document') + pretty_ext
    mimetype = 'application/zip' if pretty_ext == '.pdf.zip' else 'application/pdf'
    return send_file(
        pdf_path,
        as_attachment=True,
        download_name=download_name,
        mimetype=mimetype,
    )


def get_question_spacing_config(question, spacing_config):
    """
    Get spacing settings for a question based on its type (MC or CQ)
    Returns dict with before_mode, before_lines, after_mode, after_lines
    """
    q_type = question.q_type.upper() if question.q_type else 'CQ'  # Default to CQ if not set
    
    if q_type == 'MC':
        return spacing_config['mc']
    else:
        # CQ or any other type uses CQ settings
        return spacing_config['cq']


_SPACING_MODES = ('lines', 'page', 'marks')


def _spacing_mode(raw, default='lines'):
    """Form value -> ``lines`` / ``page`` / ``marks`` (unknown -> default)."""
    raw = (raw or '').strip().lower()
    return raw if raw in _SPACING_MODES else default


_SPACING_STYLES = ('blank', 'ruled')


def _spacing_style(raw):
    """Form value -> ``blank`` (empty lines) / ``ruled`` (answer lines)."""
    raw = (raw or '').strip().lower()
    return raw if raw in _SPACING_STYLES else 'blank'


def _uses_marks_spacing(spacing_config):
    return any((spacing_config.get(t) or {}).get(k) == 'marks'
               for t in ('mc', 'cq') for k in ('before_mode', 'after_mode'))


def _marks_subjects_for(questions):
    """Subjects of the selection for the Generate page's marks-rules row."""
    from app.models import Subject
    ids = sorted({q.subject for q in questions if q.subject})
    if not ids:
        return []
    return [{
        'id': s.id,
        'name': s.name,
        'name_zh': s.name_zh,
        'has_rules': marks_spacing.load_rules(s.marks_spacing) is not None,
        'can_edit': bool(current_user.is_subject_admin(s.id)),
    } for s in Subject.query.filter(Subject.id.in_(ids)).order_by(Subject.id).all()]


def parse_marks_rules_override(raw, allowed_subjects):
    """Generate-form ``marks_rules_override`` (JSON ``{subject_id: rules |
    null}``) -> ``{subject_id: canonical rules | None}``. Per-paper edits of
    the subject rules; never saved to the subject. Subjects outside
    ``allowed_subjects`` are dropped; ``None`` means "no rules for this
    paper". Raises ``MarksSpacingError`` (user-facing message)."""
    if raw in (None, ''):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise marks_spacing.MarksSpacingError('Edited marks rules are not valid JSON') from None
    if not isinstance(raw, dict):
        raise marks_spacing.MarksSpacingError('Edited marks rules must be an object')
    allowed = set(allowed_subjects)
    out = {}
    for sid, rules in raw.items():
        if sid not in allowed:
            continue
        try:
            out[sid] = marks_spacing.normalize_rules(rules)
        except marks_spacing.MarksSpacingError as exc:
            raise marks_spacing.MarksSpacingError(f'{sid}: {exc}') from None
    return out


def _load_marks_rules(subject_ids):
    """``{subject_id: rules | None}`` from ``Subject.marks_spacing``."""
    from app.models import Subject
    ids = sorted({s for s in subject_ids if s})
    if not ids:
        return {}
    return {s.id: marks_spacing.load_rules(s.marks_spacing)
            for s in Subject.query.filter(Subject.id.in_(ids)).all()}


def _spacing_action(side, action, fallback_lines):
    if action and action[0] == 'pages':
        return {f'{side}_mode': 'page', f'{side}_pages': action[1]}
    return {f'{side}_mode': 'lines',
            f'{side}_lines': action[1] if action else (fallback_lines or 0)}


def resolve_entry_spacing(question, spacing_config, *, stem_entry=False,
                          starts_question=True, ends_question=True, marks_memo=None):
    """Concrete spacing for one render-plan entry.

    Manual modes pass through unchanged. ``marks`` mode resolves the
    question's subject rules (``spacing_config['marks_rules']``): *before*
    on the whole-question total, only on the entry that starts a whole
    question; *after* on the leaf's own marks (a stem has no after
    spacing), or, when the subject's after rule is ``per: question``, on
    the whole-question total only on the entry that ends the question. No
    rule / unknown marks / a later part's *before* falls back to the
    card's manual lines value; with ``per: question`` the entries before the
    last one get no after space."""
    base = _stem_que_spacing(spacing_config) if stem_entry \
        else get_question_spacing_config(question, spacing_config)
    if base.get('before_mode') != 'marks' and base.get('after_mode') != 'marks':
        return base
    out = dict(base)
    rules = (spacing_config.get('marks_rules') or {}).get(getattr(question, 'subject', None))
    if base.get('before_mode') == 'marks':
        action = (marks_spacing.resolve(rules, 'before', question_marks(question, marks_memo))
                  if starts_question else None)
        out.update(_spacing_action('before', action, base.get('before_lines')))
    if base.get('after_mode') == 'marks':
        if marks_spacing.after_per(rules) == 'question':
            # Parts run on with no gap; the space comes once, after the last one.
            action = (marks_spacing.resolve(rules, 'after', question_marks(question, marks_memo))
                      if ends_question else ('lines', 0))
        else:
            action = None if stem_entry else marks_spacing.resolve(
                rules, 'after', getattr(question, 'marks', None))
        out.update(_spacing_action('after', action, base.get('after_lines')))
    return out


_MC_KEY_MAX_ANSWER_LENGTH = 80


def _compact_mc_answer_text(question):
    """Return normalized compact answer text, or None when full rendering is needed."""
    q_type = (getattr(question, 'q_type', '') or '').strip().upper()
    if q_type != 'MC':
        return None
    answer = str(getattr(question, 'answer', '') or '').strip()
    if (
        not answer
        or '\n' in answer
        or '\r' in answer
        or len(answer) > _MC_KEY_MAX_ANSWER_LENGTH
    ):
        return None
    return answer


def _partition_mc_answer_runs(questions, seq_start=1, seq_nos=None):
    """
    Partition document-order answers into compact MC runs and normal entries.

    Each compact entry retains its zero-based document index and generated
    sequential number so labels always match the question section.
    ``seq_nos`` (optional) is a parallel list of already-assigned numbers;
    used when parts share a seq or stems were stripped from the list.
    """
    segments = []
    mc_run = []

    def flush_mc_run():
        nonlocal mc_run
        if mc_run:
            segments.append({'type': 'mc', 'entries': mc_run})
            mc_run = []

    for index, question in enumerate(questions):
        if seq_nos is not None and index < len(seq_nos) and seq_nos[index] is not None:
            seq_no = seq_nos[index]
        else:
            seq_no = seq_start + index
        answer = _compact_mc_answer_text(question)
        if answer is not None:
            mc_run.append({
                'question': question,
                'index': index,
                'seq_no': seq_no,
                'answer': answer,
            })
        else:
            flush_mc_run()
            segments.append({
                'type': 'normal',
                'question': question,
                'index': index,
                'seq_no': seq_no,
            })

    flush_mc_run()
    return segments


def _split_mc_answer_run(entries, columns, max_rows=None):
    """Split a contiguous MC run into physical blocks using optional capacity."""
    if not entries:
        return []
    columns = max(1, int(columns or 1))
    if not max_rows:
        return [entries]
    capacity = columns * max(1, int(max_rows))
    return [entries[i:i + capacity] for i in range(0, len(entries), capacity)]


def _mc_key_cell_text(entry, include_seq):
    if include_seq:
        return f"{entry['seq_no']}. {entry['answer']}"
    return entry['answer']


def _add_mc_answer_key_block(doc, entries, options):
    """Render one compact MC answer-key block as a table or tabbed text."""
    if not entries:
        return

    columns = max(1, int(options.get('columns') or 5))
    include_seq = bool(options.get('include_seq'))
    if options.get('range_title'):
        first_seq = entries[0]['seq_no']
        last_seq = entries[-1]['seq_no']
        title = f"Q{first_seq}" if first_seq == last_seq else f"Q{first_seq}–Q{last_seq}"
        doc.add_paragraph(title, style='OQB Question ID')

    rows = [
        entries[i:i + columns]
        for i in range(0, len(entries), columns)
    ]

    if options.get('layout') == 'tabs':
        printable_width_cm = PRINTABLE_WIDTH_CM
        for row in rows:
            paragraph = doc.add_paragraph(style='OQB Body Text')
            tab_stops = paragraph.paragraph_format.tab_stops
            for column_index in range(1, columns):
                tab_stops.add_tab_stop(
                    Cm((printable_width_cm / columns) * column_index)
                )
            paragraph.add_run(
                '\t'.join(_mc_key_cell_text(entry, include_seq) for entry in row)
            )
    else:
        table = doc.add_table(rows=len(rows), cols=columns)
        table.style = 'Table Grid'
        table.autofit = True
        for row_index, row in enumerate(rows):
            for column_index in range(columns):
                cell = table.cell(row_index, column_index)
                paragraph = cell.paragraphs[0]
                paragraph.style = 'OQB Body Text'
                if column_index < len(row):
                    paragraph.add_run(
                        _mc_key_cell_text(row[column_index], include_seq)
                    )


def add_before_spacing(doc, spacing, last_had_page_break, is_first):
    """
    Add spacing before a question based on settings.
    Returns whether we effectively have a page break before this question.
    
    Smart logic: If previous question added page break, don't add another one
    even if "start from new page" is selected.
    """
    if is_first:
        # First question - no spacing before
        return False
    
    if spacing['before_mode'] == 'page':
        # Want to start from new page; extra pages (marks rules) are blank
        # pages before the question.
        count = max(1, int(spacing.get('before_pages') or 1))
        for _ in range(count - 1 if last_had_page_break else count):
            doc.add_page_break()
        # Either way, we're now at a new page
        return True
    else:
        # Skip lines before
        for _ in range(spacing['before_lines']):
            doc.add_paragraph()
        return False


PRINTABLE_WIDTH_CM = 18.46  # A4 width minus the document's two 1.27 cm margins
ANSWER_LINE_HEIGHT_PT = 22  # about 0.78 cm, the pitch of exam answer-book lines


def add_answer_line(doc):
    """One full-width ruled writing line: a right tab at the margin with an
    underscore leader, at a fixed exam-book line pitch."""
    paragraph = doc.add_paragraph()
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(0)
    fmt.space_after = Pt(0)
    fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    fmt.line_spacing = Pt(ANSWER_LINE_HEIGHT_PT)
    fmt.tab_stops.add_tab_stop(Cm(PRINTABLE_WIDTH_CM - 0.06), WD_TAB_ALIGNMENT.RIGHT,
                               WD_TAB_LEADER.LINES)
    paragraph.add_run('\t')
    return paragraph


def add_after_spacing(doc, spacing, allow_ruled=False):
    """
    Add spacing after a question based on settings.
    Returns whether we added a page break.

    ``allow_ruled``: the caller is the question pass with no inline answer,
    where ``after_style == 'ruled'`` turns the skipped lines into answer
    lines. Page breaks always give blank pages.
    """
    if spacing['after_mode'] == 'page':
        # N breaks = rest of this page plus N-1 blank answer pages.
        for _ in range(max(1, int(spacing.get('after_pages') or 1))):
            doc.add_page_break()
        return True
    else:
        ruled = allow_ruled and spacing.get('after_style') == 'ruled'
        for _ in range(spacing['after_lines']):
            if ruled:
                add_answer_line(doc)
            else:
                doc.add_paragraph()
        return False


_EAST_ASIAN_FONT = 'PMingLiU'  # 新細明體, ships with Windows / Office


def _define_oqb_styles(doc):
    """
    Create (or ensure) the four OQB custom paragraph styles used throughout the document.
    Defining them here keeps the visual defaults in one place and allows users to
    override them inside Word after generation.

    Styles created
    ──────────────
    OQB Section Heading  → centred, bold, 14 pt  (topic/chapter change headings)
    OQB Question ID      → bold, 12 pt            (question number / QID / % line)
    OQB Question Info    → italic, 10 pt, grey     (topic-chapter info line)
    OQB Body Text        → 11 pt                   (answer text fallbacks, placeholders)
    """
    styles = doc.styles

    def _make(name, font_size_pt, bold=False, italic=False,
              align=None, colour_rgb=None, base_style='Normal'):
        # Re-use if the style already exists (e.g. from a template)
        if name in [s.name for s in styles]:
            return styles[name]
        style = styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = styles[base_style]
        style.quick_style = True           # appear in the Styles gallery in Word
        font = style.font
        font.size = Pt(font_size_pt)
        font.bold = bold
        font.italic = italic
        if colour_rgb:
            font.color.rgb = colour_rgb
        # Chinese headings / info lines; Latin text keeps the theme font.
        style.element.get_or_add_rPr().get_or_add_rFonts().set(
            qn('w:eastAsia'), _EAST_ASIAN_FONT)
        pf = style.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        if align:
            pf.alignment = align
        return style

    _make('OQB Section Heading', 14, bold=True,
          align=WD_ALIGN_PARAGRAPH.CENTER)
    _make('OQB Question ID',     12, bold=True)
    _make('OQB Question Info',   10, italic=True,
          colour_rgb=RGBColor(100, 100, 100))
    _make('OQB Body Text',       11)


def _add_page_numbers(doc):
    """Add auto-generated page numbers at the bottom centre of every page."""
    for section in doc.sections:
        footer = section.footer
        footer.is_linked_to_previous = False
        paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        
        # Build the PAGE field XML: renders as the current page number
        run = paragraph.add_run()
        fldChar_begin = OxmlElement('w:fldChar')
        fldChar_begin.set(qn('w:fldCharType'), 'begin')
        run._r.append(fldChar_begin)
        
        instrText = OxmlElement('w:instrText')
        instrText.set(qn('xml:space'), 'preserve')
        instrText.text = ' PAGE '
        run._r.append(instrText)
        
        fldChar_end = OxmlElement('w:fldChar')
        fldChar_end.set(qn('w:fldCharType'), 'end')
        run._r.append(fldChar_end)
        
        run.font.size = Pt(10)


def _get_section_key(question, section_fields):
    """Section key tuple for the enabled section fields. Keyed by node id,
    not name, so the grouping cannot change with the heading language."""
    key = []
    if section_fields.get('topic'):
        key.append(('topic', question.major_topic.id if question.major_topic else None))
    if section_fields.get('subtopic'):
        key.append(('subtopic', question.major_subtopic.id if question.major_subtopic else None))
    if section_fields.get('chapter'):
        key.append(('chapter', question.chapter.id if question.chapter else None))
    if section_fields.get('subchapter'):
        key.append(('subchapter', question.subchapter.id if question.subchapter else None))
    return tuple(key)


_QUESTION_TYPES = ('MC', 'CQ')


def _build_topic_numbering(subject_ids, pad_topic=True, pad_subtopic=False):
    """Numbering maps ``{'topic': {...}, 'subtopic': {...}}`` from the saved
    topic lists (`utils.number_taxonomy`)."""
    numbering = {'topic': {}, 'subtopic': {}}
    subject_ids = [s for s in set(subject_ids) if s]
    if not subject_ids:
        return numbering
    topics = Topic.query.filter(Topic.subject_id.in_(subject_ids)).all()
    subtopics = (
        Subtopic.query.filter(Subtopic.topic_id.in_([t.id for t in topics])).all()
        if topics else []
    )
    for sid in subject_ids:
        subject_topics = [t for t in topics if t.subject_id == sid]
        ids = {t.id for t in subject_topics}
        t_nums, s_nums = number_taxonomy(
            subject_topics, [s for s in subtopics if s.topic_id in ids],
            pad_topic=pad_topic, pad_subtopic=pad_subtopic,
        )
        numbering['topic'].update(t_nums)
        numbering['subtopic'].update(s_nums)
    return numbering


def _type_suffix(questions):
    """``'MC'``, ``'CQ'``, ``'MC CQ'`` or ``''`` for the question types present."""
    present = {q.q_type for q in questions}
    return ' '.join(t for t in _QUESTION_TYPES if t in present)


def _format_section_label(question, fields, numbering=None, suffix='',
                          missing=None, group_sep=' | ', lang='en'):
    """
    Section heading / split filename label, e.g.
    ``01 Basic Algebra - 1.1 Law of Indices MC CQ | Chapter 3``.

    ``numbering`` comes from `_build_topic_numbering` (topics / subtopics only).
    ``suffix`` is appended to the last topic-side part. Untagged fields are
    skipped, or shown as ``missing`` when given. Names are printed in the
    resolved heading language ``lang`` (`i18n.doc_lang`: en / zh / both).
    Returns None when empty.
    """
    numbering = numbering or {}

    def name(node, field):
        if node is None:
            return missing
        num = numbering.get(field, {}).get(node.id)
        text = doc_name(node, lang)
        return f'{num} {text}' if num else text

    topic_parts = []
    if fields.get('topic'):
        topic_parts.append(name(question.major_topic, 'topic'))
    if fields.get('subtopic'):
        topic_parts.append(name(question.major_subtopic, 'subtopic'))
    topic_parts = [p for p in topic_parts if p]
    chapter_parts = []
    if fields.get('chapter'):
        chapter_parts.append(name(question.chapter, 'chapter'))
    if fields.get('subchapter'):
        chapter_parts.append(name(question.subchapter, 'subchapter'))
    chapter_parts = [p for p in chapter_parts if p]

    if suffix and topic_parts:
        topic_parts[-1] = f'{topic_parts[-1]} {suffix}'
    parts = []
    if topic_parts:
        parts.append(' - '.join(topic_parts))
    if chapter_parts:
        parts.append(' - '.join(chapter_parts))
    return group_sep.join(parts) if parts else None


def _section_run_suffixes(questions, section_fields):
    """
    Type suffix per question, computed over each consecutive run that shares a
    section key (the span one section heading covers).
    """
    suffixes = [''] * len(questions)
    start = 0
    while start < len(questions):
        key = _get_section_key(questions[start], section_fields)
        end = start + 1
        while end < len(questions) and _get_section_key(questions[end], section_fields) == key:
            end += 1
        suffix = _type_suffix(questions[start:end])
        for i in range(start, end):
            suffixes[i] = suffix
        start = end
    return suffixes


def _add_section_heading(doc, question, prev_key, section_fields, keep_together=False,
                         numbering=None, suffix='', lang='en'):
    """
    If any tracked section field changed, insert a centered bold heading.
    Returns the new key.
    """
    current_key = _get_section_key(question, section_fields)
    if current_key == prev_key:
        return prev_key  # no change
    
    heading_text = _format_section_label(question, section_fields, numbering, suffix,
                                         lang=lang)
    
    if heading_text:
        heading = doc.add_paragraph(style='OQB Section Heading')
        heading.add_run(heading_text)
        if keep_together:
            heading.paragraph_format.keep_with_next = True
    
    return current_key


_DPI = 96  # assumed screen DPI for image size conversion
_AUTO_IMAGE_MAX_WIDTH_IN = 6.0

PRINTABLE_HEIGHT_CM = 27.16  # A4 height minus the document's two 1.27 cm margins
IMAGE_SCALE_MODES = ('auto', 'full', 'custom')
DEFAULT_IMAGE_SCALE_PCT = 85
IMAGE_SCALE_PCT_MIN = 10
IMAGE_SCALE_PCT_MAX = 100


def _truthy(value):
    return value is True or (isinstance(value, str) and value.strip().lower() in ('on', 'true', '1', 'yes'))


def _normalize_image_scale(config=None, form=None):
    """IMG width settings ``{'mode', 'pct', 'scale_answers'}`` from a saved /
    direct dict (``mode`` / ``pct`` / ``scale_answers`` or the stored
    ``image_scale_*`` keys) or a request form. Missing or unknown = ``auto``."""
    src = form if form is not None else (config or {})
    if not hasattr(src, 'get'):
        src = {}

    def pick(*keys):
        for key in keys:
            value = src.get(key)
            if value is not None:
                return value
        return None

    mode = str(pick('mode', 'image_scale_mode') or 'auto').strip().lower()
    if mode not in IMAGE_SCALE_MODES:
        mode = 'auto'
    try:
        pct = int(float(pick('pct', 'image_scale_pct')))
    except (TypeError, ValueError):
        pct = DEFAULT_IMAGE_SCALE_PCT
    pct = max(IMAGE_SCALE_PCT_MIN, min(IMAGE_SCALE_PCT_MAX, pct))
    scale_answers = _truthy(pick('scale_answers', 'image_scale_answers'))
    return {'mode': mode, 'pct': pct, 'scale_answers': scale_answers}


def _compute_image_width(img_width, img_height, asset_type, image_scale=None):
    """Picture width for ``doc.add_picture``. ``auto`` (and ANS / SOL unless
    ``scale_answers``) keeps the 96-DPI size capped at 6 in; ``full`` /
    ``custom`` take that share of the printable width, shrunk so the height
    still fits one page."""
    scale = _normalize_image_scale(image_scale)
    if scale['mode'] == 'auto' or (asset_type != 'QUE' and not scale['scale_answers']):
        return Inches(min(_AUTO_IMAGE_MAX_WIDTH_IN, img_width / _DPI))
    pct = 100 if scale['mode'] == 'full' else scale['pct']
    target_cm = PRINTABLE_WIDTH_CM * pct / 100.0
    if img_width > 0 and img_height > 0:
        target_cm = min(target_cm, PRINTABLE_HEIGHT_CM * img_width / img_height)
    return Cm(target_cm)


# Default format priority for picking which asset to render when a question
# has multiple file_format options (IMG, MD, DOC). Lower index = preferred.
_DEFAULT_FORMAT_PRIORITY = ('IMG', 'MD', 'DOC')


def _parse_format_priority(raw):
    """Parse a comma-separated `format_priority` form value into a 3-element
    list. Defaults to ('IMG', 'MD', 'DOC') and tolerates missing / unknown
    tokens by appending the defaults in order."""
    return parse_format_priority(raw)


# Match $$...$$ blocks (display math), greedy across newlines but non-greedy
# between two consecutive `$$` so adjacent blocks don't merge.
_MD_DISPLAY_MATH_RE = re.compile(r'\$\$([\s\S]+?)\$\$', re.MULTILINE)


def _preprocess_md_for_pandoc(src):
    """
    Normalise a user-authored .md file so pandoc renders it the way the
    in-browser preview does.

    1. Collapse blank lines INSIDE $$...$$ display-math blocks. Pandoc's
       `tex_math_dollars` extension treats a blank line as a paragraph break,
       so `$$\\n\\nformula\\n\\n$$` becomes three separate <p> elements and the
       math never renders. The live editor doesn't care (we KaTeX-render the
       blocks ourselves), but pandoc does, so we squash the blank lines here.
    2. Tighten padded inline math (`$ x $` -> `$x$`). `tex_math_dollars` only
       treats `$...$` as math when there's no space right inside the dollars,
       so spaced delimiters would otherwise render as literal text in the
       .docx even though the live preview shows them as math. This fixes both
       legacy/AI-generated files in place at generation time.
    """
    def _collapse_blank_lines(match):
        inner = match.group(1)
        # Replace any run of (newline + whitespace-only line(s) + newline) with
        # a single newline so the math content is one contiguous paragraph.
        inner = re.sub(r'\n[ \t]*\n+', '\n', inner)
        return '$$' + inner + '$$'
    src = _MD_DISPLAY_MATH_RE.sub(_collapse_blank_lines, src)
    return ai_prompts.normalize_inline_math(src)


def _resolve_pandoc_binary():
    """Return an absolute path to a usable pandoc binary, or the configured
    string (`pandoc`) when we couldn't resolve it but expect it on PATH.

    Lifted out of `_append_md_via_pandoc` so other modules (batch image gen)
    can share the same fallbacks. `shutil.which` only checks the PATH that
    was set when the process started, so on Windows a freshly-installed
    pandoc is often invisible even though it works fine in a new terminal.
    Fall through to well-known install locations.
    """
    pandoc = current_app.config.get('PANDOC_PATH', 'pandoc')
    pandoc_bin = shutil.which(pandoc)
    if not pandoc_bin and pandoc == 'pandoc':
        candidates = [
            r'C:\Program Files\Pandoc\pandoc.exe',
            r'C:\Program Files (x86)\Pandoc\pandoc.exe',
            os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Pandoc', 'pandoc.exe'),
            os.path.join(os.environ.get('APPDATA', ''), 'Pandoc', 'pandoc.exe'),
        ]
        for candidate in candidates:
            if candidate and os.path.isfile(candidate):
                pandoc_bin = candidate
                break
    return pandoc_bin or pandoc


def md_to_docx_via_pandoc(md_abs_path, out_docx_path):
    """
    Convert a single self-contained Markdown file to a .docx fragment via
    pandoc and write it to `out_docx_path`. Shared between the generation
    pipeline (which then splices via docxcompose) and the batch image gen
    pipeline (which renders the docx via Word COM).

    Raises RuntimeError on any pandoc failure so callers can fall back.
    """
    pandoc_bin = _resolve_pandoc_binary()

    # Read the source and pre-process. We write to a tmp file because pandoc
    # accepts a path more reliably than stdin on Windows (no encoding fuss).
    try:
        with open(md_abs_path, 'r', encoding='utf-8') as src_f:
            src = src_f.read()
    except OSError as e:
        raise RuntimeError(f'failed to read md file: {e}') from e
    except UnicodeDecodeError as e:
        raise RuntimeError(
            f'md file is not valid UTF-8 ({e.reason} at byte {e.start})'
        ) from e
    src = _preprocess_md_for_pandoc(src)

    out_dir = os.path.dirname(os.path.abspath(out_docx_path))
    os.makedirs(out_dir, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix='oqb_md_') as tmpdir:
        prepped_md = os.path.join(tmpdir, 'input.md')
        with open(prepped_md, 'w', encoding='utf-8') as out_f:
            out_f.write(src)

        cmd = [
            pandoc_bin,
            '--from=markdown+tex_math_dollars+tex_math_double_backslash-implicit_figures',
            '--to=docx',
            '-o', out_docx_path,
            prepped_md,
        ]
        try:
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
        except FileNotFoundError as e:
            raise RuntimeError(
                f'pandoc not found at {pandoc_bin!r}. Install pandoc or set PANDOC_PATH.'
            ) from e
        except subprocess.TimeoutExpired as e:
            raise RuntimeError('pandoc timed out converting Markdown') from e

        if result.returncode != 0:
            err = (result.stderr or b'').decode('utf-8', errors='replace').strip()
            raise RuntimeError(f'pandoc failed (rc={result.returncode}): {err[:400]}')

        if not os.path.exists(out_docx_path):
            raise RuntimeError('pandoc produced no output file')


def _append_md_via_pandoc(master_doc, md_abs_path):
    """
    Convert a single self-contained Markdown file to .docx via pandoc, then
    splice it into `master_doc` using docxcompose. Raises on any failure so
    the caller can fall back to a placeholder.

    The Markdown file is expected to be self-contained (LaTeX math via
    `$...$` / `$$...$$` and base64-embedded images). Pandoc converts dollar
    math to native Word OMML equations.
    """
    with tempfile.TemporaryDirectory(prefix='oqb_md_compose_') as tmpdir:
        out_docx = os.path.join(tmpdir, 'fragment.docx')
        md_to_docx_via_pandoc(md_abs_path, out_docx)

        if not os.path.exists(out_docx):
            raise RuntimeError('pandoc produced no output file')

        try:
            fragment = Document(out_docx)
        except Exception as e:
            raise RuntimeError(f'failed to open pandoc output: {e}') from e

        # docxcompose appends the fragment's body elements into the master,
        # remapping styles, numbering, and media references.
        Composer(master_doc).append(fragment)


def create_word_document(questions, answer_config, spacing_config, show_qid, show_qid_answer, version_priority=None, show_correct_pct=False, answer_preference='image_first', show_seq_no=False, seq_start=1, show_page_no=False, keep_together=False, info_fields=None, section_fields=None, apply_spacing_to_ans=False, denote_cross_topic=False, format_priority=None, mc_answer_key_options=None, hierarchy_mode=HIERARCHY_MODE_SELECTED, label_opts=None, image_scale=None):
    """
    Create Word document with questions.

    Returns:
        (doc, doc_insertions) tuple where:
          * doc is the python-docx Document
          * doc_insertions is a dict {marker_string: abs_path_to_source_docx}
            of placeholder markers emitted for DOC source assets. The caller
            (after saving the docx) should hand this off to Word COM via
            word_com.merge_doc_into_master() to replace each marker paragraph
            with the actual source DOCX content. If Word COM is unavailable,
            this dict is always empty — DOC parts fall back to placeholder
            text inline (see the DOC branch in add_question_content_to_doc).

    Args:
        questions: List of Question objects (the generation selection, pre-expansion)
        answer_config: ``{'placement': none|inline|end, 'mc': none|ANS|SOL|KEY,
            'cq': none|ANS|SOL, 'fallback': bool}`` (see `_normalize_answer_config`),
            or a legacy answer_mode string (QUE_ONLY, QUE_ANS, QUE_SOL,
            QUE_THEN_ANS, QUE_THEN_SOL); a legacy QUE_THEN_ANS uses the compact
            key for MC when ``mc_answer_key_options['enabled']``.
        spacing_config: Dict with mc and cq sub-dicts containing before_mode, before_lines, after_mode, after_lines, after_style (blank / ruled)
        show_qid: Show question ID for questions
        show_qid_answer: Show question ID for answers/solutions
        version_priority: ordered list of version codes (highest priority first),
            e.g. ['EN','CH','BI','ENO','CHO']. None => DEFAULT_VERSION_PRIORITY.
        show_correct_pct: Show correct percentage with question ID (format: "QID [X%]")
        answer_preference: 'image_first' or 'text_first' - for ANS content, prefer image or text
        show_seq_no: Show sequential question number (1. 2. 3. ...)
        seq_start: Starting number for sequential numbering (default 1)
        show_page_no: Show page numbers at bottom centre
        keep_together: Keep question info with image (prevent page split)
        info_fields: Dict of bools for per-question info line (topic/subtopic/chapter/subchapter)
        section_fields: Dict of bools for section heading on change (topic/subtopic/chapter/subchapter)
        apply_spacing_to_ans: If True, apply the same MC/CQ spacing to ANS/SOL in THEN modes.
                              If False (default), use minimal spacing (1 line between items).
        denote_cross_topic: If True and a question has minor topics, force info line to show
                            major topic with "[Cross Topic: ...]" annotation.
        format_priority: Ordered list (or tuple) of file_format strings — subset
                         of {'IMG','MD','DOC'}. When a question has multiple
                         available formats for the same asset type/language,
                         the first format in this list wins. Defaults to
                         ('IMG','MD','DOC').
        mc_answer_key_options: Normalized compact MC answer-key settings (layout,
                               columns, numbering). Used when the MC answer
                               type is ``KEY`` (placement ``end`` only).
        hierarchy_mode: ``selected`` (default) or ``whole``. See
            ``app.hierarchy.resolve_render_plan``.
        label_opts: ``{'numbering': {...} | None, 'type_suffix': bool,
            'lang': 'en'|'zh'|'both'}`` for section headings, the info line
            and the answers title (see `_format_section_label`, `i18n.doc_lang`).
        image_scale: IMG width settings ``{'mode': auto|full|custom, 'pct',
            'scale_answers'}`` (see `_normalize_image_scale`); None = ``auto``.
    """
    label_opts = label_opts or {}
    label_lang = label_opts.get('lang') or 'en'
    image_scale = _normalize_image_scale(image_scale)
    if not format_priority:
        format_priority = list(_DEFAULT_FORMAT_PRIORITY)
    # Normalise version_priority into a full ordered list (accepts list, comma
    # string, or None).
    if isinstance(version_priority, str):
        version_priority = parse_version_priority(version_priority)
    elif version_priority:
        version_priority = parse_version_priority(','.join(version_priority))
    else:
        version_priority = list(DEFAULT_VERSION_PRIORITY)
    if info_fields is None:
        info_fields = {}
    if section_fields is None:
        section_fields = {}

    # Collect DOC source insertion markers across all calls to
    # add_question_content_to_doc(). The caller drives Word COM merge after
    # python-docx has saved the master file.
    doc_insertions: dict = {}
    
    any_section_heading = any(section_fields.values())
    
    # Minimal spacing for ANS/SOL when apply_spacing_to_ans is False:
    # 0 lines before, 1 line after, no page breaks.
    minimal_ans_spacing = {
        'before_mode': 'lines', 'before_lines': 0,
        'after_mode': 'lines', 'after_lines': 1,
    }
    
    doc = Document()
    
    # Define OQB custom styles (must be done before any content is added)
    _define_oqb_styles(doc)
    
    # Set page size to A4
    section = doc.sections[0]
    section.page_height = Cm(29.7)  # A4 height
    section.page_width = Cm(21.0)   # A4 width
    
    # Set narrow margins (0.5 inches = 1.27 cm)
    section.top_margin = Cm(1.27)
    section.bottom_margin = Cm(1.27)
    section.left_margin = Cm(1.27)
    section.right_margin = Cm(1.27)
    
    # Add page numbers if requested
    if show_page_no:
        _add_page_numbers(doc)
    
    source_path = current_app.config['SOURCE_PATH']
    
    # Track if last question ended with a page break
    last_had_page_break = False
    # Track section heading key for change detection
    prev_section_key = None

    entries = _plan_document_entries(questions, hierarchy_mode, seq_start, show_seq_no)
    # One "N. QID" heading per whole question: the first QUE-bearing member of
    # each group carries it (stem, or first part when the stem has no QUE);
    # later parts print without a heading. The answers section is flagged
    # separately over its own (leaf-only) list.
    que_entries = _assign_headings([
        e for e in entries
        if not (e['role'] == 'stem' and not _question_has_content(e['question'], 'QUE'))
    ])
    answer_config = _normalize_answer_config(
        answer_config,
        {'compact_mc_answers': (mc_answer_key_options or {}).get('enabled')},
    )
    placement = answer_config['placement']

    def answer_type_for(question):
        return answer_config['mc'] if _is_mc(question) else answer_config['cq']

    # Leaves whose type has no answer are left out before flagging, so the
    # first answered part of a question carries the answer heading.
    leaf_entries = _assign_headings([
        e for e in entries
        if e['role'] == 'leaf' and answer_type_for(e['question']) != 'none'
    ])
    ans_heading_by_q = {
        id(e['question']): (e['heading_qid'], e['heading_seq'])
        for e in leaf_entries
    }
    emitted = {'ANS': set(), 'SOL': set()}

    def emit_answer(question, atype, answer_show_qid, seq_no):
        """Print *question*'s answer of *atype* (``KEY`` renders as ANS)."""
        primary = 'ANS' if atype == 'KEY' else atype
        source, used_type = _pick_answer_source(
            question, primary, answer_config['fallback'], emitted
        )
        add_question_content_to_doc(
            doc, source, used_type, answer_show_qid, source_path,
            version_priority, show_correct_pct, answer_preference,
            seq_no=seq_no, keep_together=keep_together,
            denote_cross_topic=denote_cross_topic,
            format_priority=format_priority, doc_insertions=doc_insertions,
            label_lang=label_lang, image_scale=image_scale,
        )

    heading_suffix_by_entry = {}
    if any_section_heading and label_opts.get('type_suffix'):
        heading_entries = [e for e in que_entries if e['role'] != 'stem']
        suffixes = _section_run_suffixes(
            [e['question'] for e in heading_entries], section_fields
        )
        heading_suffix_by_entry = {
            id(e): s for e, s in zip(heading_entries, suffixes)
        }

    marks_memo = {}

    def _root_key(question):
        r = question_root(question)
        return getattr(r, 'id', id(r))

    def _ends_question_flags(questions):
        keys = [_root_key(q) for q in questions]
        return [i + 1 == len(keys) or keys[i + 1] != keys[i] for i in range(len(keys))]

    def emit_que_pass(with_inline_answer=False):
        """Render stem + leaf QUE items, each leaf followed by its answer when inline."""
        nonlocal last_had_page_break, prev_section_key
        prev_root = None
        que_ends = _ends_question_flags([e['question'] for e in que_entries])
        for i, entry in enumerate(que_entries):
            question = entry['question']
            entry_show_qid = show_qid and entry['heading_qid']
            entry_seq = entry['heading_seq']
            root_key = _root_key(question)
            starts_question = root_key != prev_root
            ends_question = que_ends[i]
            prev_root = root_key
            if entry['role'] == 'stem':
                stem_spacing = resolve_entry_spacing(
                    question, spacing_config, stem_entry=True,
                    starts_question=starts_question, marks_memo=marks_memo)
                add_before_spacing(doc, stem_spacing, last_had_page_break, i == 0)
                add_question_content_to_doc(
                    doc, question, 'QUE', entry_show_qid, source_path, version_priority,
                    show_correct_pct, seq_no=entry_seq, info_fields={},
                    keep_together=keep_together, denote_cross_topic=False,
                    format_priority=format_priority, doc_insertions=doc_insertions,
                    image_scale=image_scale,
                )
                last_had_page_break = add_after_spacing(doc, stem_spacing)
                continue

            spacing = resolve_entry_spacing(
                question, spacing_config, starts_question=starts_question,
                ends_question=ends_question, marks_memo=marks_memo)
            if any_section_heading:
                prev_section_key = _add_section_heading(
                    doc, question, prev_section_key, section_fields, keep_together,
                    numbering=label_opts.get('numbering'),
                    suffix=heading_suffix_by_entry.get(id(entry), ''),
                    lang=label_lang,
                )
            add_before_spacing(doc, spacing, last_had_page_break, i == 0)
            add_question_content_to_doc(
                doc, question, 'QUE', entry_show_qid, source_path, version_priority,
                show_correct_pct, seq_no=entry_seq, info_fields=info_fields,
                keep_together=keep_together, denote_cross_topic=denote_cross_topic,
                format_priority=format_priority, doc_insertions=doc_insertions,
                label_lang=label_lang, image_scale=image_scale,
            )
            if with_inline_answer:
                atype = answer_type_for(question)
                if atype != 'none':
                    emit_answer(
                        question, atype,
                        show_qid_answer and entry['heading_qid'], entry_seq,
                    )
            last_had_page_break = add_after_spacing(
                doc, spacing, allow_ruled=not with_inline_answer)

    # Placement: none = questions only; inline = each question followed by its
    # answer; end = all questions, then one answers section. MC and CQ leaves
    # each use their own answer type (none / ANS / SOL; MC may be KEY at end).
    if placement == 'end':
        emit_que_pass()
        if not leaf_entries:
            return doc, doc_insertions

        used_types = {
            'SOL' if answer_type_for(e['question']) == 'SOL' else 'ANS'
            for e in leaf_entries
        }
        if used_types == {'SOL'}:
            section_title = doc_label('solutions', label_lang)
        elif used_types == {'ANS'}:
            section_title = doc_label('answers', label_lang)
        else:
            section_title = doc_label('answers_solutions', label_lang)

        # Then add all answers - always start on new page
        doc.add_page_break()
        doc.add_paragraph(section_title, style='OQB Section Heading')
        doc.add_paragraph()
        last_had_page_break = False

        compact_options = mc_answer_key_options or {}
        leaf_questions = [e['question'] for e in leaf_entries]
        leaf_seq_nos = [e['seq_no'] if e['seq_no'] is not None else (seq_start + i)
                        for i, e in enumerate(leaf_entries)]
        prev_ans_root = None
        ans_ends = dict(zip(map(id, leaf_questions), _ends_question_flags(leaf_questions)))

        def answer_spacing(question):
            nonlocal prev_ans_root
            if not apply_spacing_to_ans:
                return minimal_ans_spacing
            root_key = _root_key(question)
            starts = root_key != prev_ans_root
            prev_ans_root = root_key
            return resolve_entry_spacing(question, spacing_config, starts_question=starts,
                                         ends_question=ans_ends.get(id(question), True),
                                         marks_memo=marks_memo)

        if answer_config['mc'] == 'KEY':
            answer_content_started = False
            for segment in _partition_mc_answer_runs(
                leaf_questions, seq_start, seq_nos=leaf_seq_nos
            ):
                if segment['type'] == 'mc':
                    blocks = _split_mc_answer_run(
                        segment['entries'],
                        compact_options.get('columns', 5),
                        compact_options.get('max_rows'),
                    )
                    for block in blocks:
                        _add_mc_answer_key_block(doc, block, compact_options)
                        doc.add_paragraph()
                        answer_content_started = True
                        last_had_page_break = False
                    continue

                question = segment['question']
                spacing = answer_spacing(question)
                add_before_spacing(
                    doc, spacing, last_had_page_break, not answer_content_started
                )
                q_type = (question.q_type or '').strip().upper()
                # In compact mode the Question-ID answer heading is ignored for
                # every MC item, including an invalid key rendered normally.
                # Lettered parts share one heading (first part of the group).
                head_qid, head_seq = ans_heading_by_q.get(
                    id(question), (True, segment['seq_no'] if show_seq_no else None))
                answer_show_qid = show_qid_answer and q_type != 'MC' and head_qid
                seq_no = head_seq if show_seq_no else None
                emit_answer(question, answer_type_for(question), answer_show_qid, seq_no)
                last_had_page_break = add_after_spacing(doc, spacing)
                answer_content_started = True
        else:
            for i, entry in enumerate(leaf_entries):
                question = entry['question']
                spacing = answer_spacing(question)
                add_before_spacing(doc, spacing, last_had_page_break, i == 0)
                emit_answer(
                    question, answer_type_for(question),
                    show_qid_answer and entry['heading_qid'], entry['heading_seq'],
                )
                last_had_page_break = add_after_spacing(doc, spacing)
    else:
        emit_que_pass(with_inline_answer=(placement == 'inline'))

    return doc, doc_insertions

def add_question_content_to_doc(doc, question, asset_type, show_qid, source_path, version_priority=None, show_correct_pct=False, answer_preference='image_first', seq_no=None, info_fields=None, keep_together=False, denote_cross_topic=False, format_priority=None, doc_insertions=None, label_lang='en', image_scale=None):
    """
    Add a question (or answer/solution) content to the document.
    Spacing is handled separately by add_before_spacing and add_after_spacing.
    
    Args:
        version_priority: ordered list of version codes (highest priority first);
            None => DEFAULT_VERSION_PRIORITY. Picks the best (format, version) group.
        show_correct_pct: Show correct percentage (format: "QID [X%]" or just "[X%]" if no QID)
                          Only shown for QUE type, not for ANS or SOL
        answer_preference: 'image_first' or 'text_first' - for ANS content, prefer image or text
        seq_no: Sequential question number (int) or None to skip
        info_fields: Dict of bools for per-question info line (topic/subtopic/chapter/subchapter)
        keep_together: Set keep_with_next on heading/info paragraphs
        denote_cross_topic: If True and a question has minor topics, force info line to show
                            major topic with "[Cross Topic: ...]" annotation.
        doc_insertions: Optional dict (mutated in place). For each DOC asset
                        the function emits a marker paragraph and records
                        `{marker: abs_path}` here. The caller then drives
                        Word COM to replace each marker with the inserted
                        source file. Pass None on platforms / setups where
                        Word COM is unavailable; the function then falls back
                        to an italic placeholder line.
        label_lang: resolved heading language (en / zh / both) for the info
                    line and the Cross Topic note.
        image_scale: IMG width settings (see `_normalize_image_scale`);
                     None = ``auto``.
    """
    if info_fields is None:
        info_fields = {}
    # Normalise version_priority into a full ordered list (accepts list / comma
    # string / None) so direct callers and create_word_document both work.
    if isinstance(version_priority, str):
        version_priority = parse_version_priority(version_priority)
    elif version_priority:
        version_priority = parse_version_priority(','.join(version_priority))
    else:
        version_priority = list(DEFAULT_VERSION_PRIORITY)
    
    # Build heading: "{seq_no}. {QID} [{pct}%]" — each part optional
    has_seq = seq_no is not None
    has_qid = show_qid
    has_pct = show_correct_pct and asset_type == 'QUE' and question.correct_percentage is not None
    
    if has_seq or has_qid or has_pct:
        parts = []
        if has_seq:
            parts.append(f"{seq_no}.")
        if has_qid:
            parts.append(question.qid)
        if has_pct:
            parts.append(f"[{question.correct_percentage}%]")
        
        heading_text = " ".join(parts)
        if heading_text:
            heading = doc.add_paragraph(style='OQB Question ID')
            heading.add_run(heading_text)
            if keep_together:
                heading.paragraph_format.keep_with_next = True
    
    # Add per-question info line (QUE only): "Topic - Subtopic | Chapter - Subchapter"
    # If denote_cross_topic is on AND question has minor topics, force the info line
    # to show the major topic with "[Cross Topic: <minor topics>]" suffix.
    if asset_type == 'QUE':
        # Determine if this question is cross-topic (has minor topics)
        minor_topic_names = []
        if denote_cross_topic:
            try:
                minor_topic_names = [doc_name(mt, label_lang) for mt in question.minor_topics]
            except Exception:
                minor_topic_names = []
        is_cross_topic = denote_cross_topic and bool(minor_topic_names)
        
        # Show info line if any info_field is enabled OR cross-topic is being denoted
        if any(info_fields.values()) or is_cross_topic:
            topic_part = []
            chapter_part = []
            
            # If cross-topic is being denoted, force major topic to be shown
            show_major_topic = info_fields.get('topic') or is_cross_topic
            
            if show_major_topic and question.major_topic:
                topic_part.append(doc_name(question.major_topic, label_lang))
            if info_fields.get('subtopic') and question.major_subtopic:
                topic_part.append(doc_name(question.major_subtopic, label_lang))
            if info_fields.get('chapter') and question.chapter:
                chapter_part.append(doc_name(question.chapter, label_lang))
            if info_fields.get('subchapter') and question.subchapter:
                chapter_part.append(doc_name(question.subchapter, label_lang))
            
            cross_note = (f'[{doc_label("cross_topic", label_lang)}: '
                          f'{", ".join(minor_topic_names)}]') if is_cross_topic else ''
            info_parts = []
            if topic_part:
                topic_str = ' - '.join(topic_part)
                # Append cross-topic annotation if applicable
                if is_cross_topic:
                    topic_str += f' {cross_note}'
                info_parts.append(topic_str)
            elif is_cross_topic:
                # No topic_part but still cross-topic — show the annotation alone
                info_parts.append(cross_note)
            if chapter_part:
                info_parts.append(' - '.join(chapter_part))
            
            info_text = ' | '.join(info_parts)
            if info_text:
                info_para = doc.add_paragraph(style='OQB Question Info')
                info_para.add_run(info_text)
                if keep_together:
                    info_para.paragraph_format.keep_with_next = True
    
    # For ANS type, handle answer_preference (text_first vs image_first)
    if asset_type == 'ANS' and answer_preference == 'text_first':
        # Text first: use answer text if available, fall back to image
        if question.answer:
            para = doc.add_paragraph(style='OQB Body Text')
            para.add_run(question.answer)
            return
        # Fall through to image if no text
    
    # Get all available assets for this question and type
    assets = QuestionAsset.query.filter_by(
        question_id=question.id,
        asset_type=asset_type
    ).all()
    
    if not assets:
        # No image asset found
        if asset_type == 'ANS' and answer_preference == 'image_first' and question.answer:
            # Image first but no image available — fall back to answer text
            para = doc.add_paragraph(style='OQB Body Text')
            para.add_run(question.answer)
            return
        # No asset found, add placeholder
        para = doc.add_paragraph(style='OQB Body Text')
        run = para.add_run(f'[{asset_type} not available for {question.qid}]')
        run.italic = True
        return
    
    # Sort assets by version preference and format.
    # Version order: caller-supplied priority list (highest priority first).
    _VER_RANK = {v: i for i, v in enumerate(version_priority)}
    def version_order(asset):
        return _VER_RANK.get(asset.version, len(version_priority))

    # Format order: caller-supplied priority (default IMG > MD > DOC).
    _fp = format_priority or list(_DEFAULT_FORMAT_PRIORITY)
    _FMT_RANK = {fmt: i for i, fmt in enumerate(_fp)}
    def format_order(asset):
        return _FMT_RANK.get(asset.file_format, 99)

    # Sort by format first (per priority), then by version, then by part_number
    sorted_assets = sorted(assets, key=lambda a: (format_order(a), version_order(a), a.part_number))

    if not sorted_assets:
        # No asset found, add placeholder
        para = doc.add_paragraph(style='OQB Body Text')
        run = para.add_run(f'[{asset_type} not available for {question.qid}]')
        run.italic = True
        return

    # Pick the best version+format group, then include all parts for that group
    best = sorted_assets[0]
    selected_assets = [a for a in sorted_assets
                       if a.file_format == best.file_format and a.version == best.version]
    selected_assets.sort(key=lambda a: a.part_number)

    # Add all selected assets to the document
    for asset in selected_assets:
        file_path = os.path.join(source_path, asset.file_path)

        if not os.path.exists(file_path):
            para = doc.add_paragraph(style='OQB Body Text')
            run = para.add_run(f'[File not found: {asset.file_path}]')
            run.italic = True
            continue

        if asset.file_format == 'IMG':
            try:
                # Open image to get dimensions
                with Image.open(file_path) as img:
                    img_width, img_height = img.size
                doc.add_picture(file_path, width=_compute_image_width(
                    img_width, img_height, asset_type, image_scale))

            except Exception as e:
                para = doc.add_paragraph(style='OQB Body Text')
                run = para.add_run(f'[Error loading image: {str(e)}]')
                run.italic = True

        elif asset.file_format == 'MD':
            # Markdown: convert via pandoc -> .docx, then splice into the master doc.
            try:
                _append_md_via_pandoc(doc, file_path)
            except Exception as e:
                para = doc.add_paragraph(style='OQB Body Text')
                run = para.add_run(
                    f'[Error rendering Markdown {asset.file_path}: {e}]'
                )
                run.italic = True

        elif asset.file_format == 'DOC':
            # Word source files: emit a unique marker paragraph that the
            # post-save Word COM step will find and replace with the actual
            # inserted content via Selection.InsertFile. This preserves
            # MathType OLE objects, embedded images, native tables, etc.
            #
            # If Word COM isn't available on this platform (or no
            # doc_insertions dict was passed), fall back to the legacy
            # italic placeholder so generation still completes.
            if doc_insertions is not None and word_com.IS_AVAILABLE:
                marker = f'__OQB_DOC_INSERT_{uuid.uuid4().hex}__'
                para = doc.add_paragraph(style='OQB Body Text')
                para.add_run(marker)
                doc_insertions[marker] = file_path
            else:
                para = doc.add_paragraph(style='OQB Body Text')
                run = para.add_run(f'[Word document: {asset.file_path}]')
                run.italic = True