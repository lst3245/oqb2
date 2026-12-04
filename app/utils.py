"""
Utility functions for the application
"""
import re
from functools import wraps, cmp_to_key
from flask import abort, request
from flask_login import current_user
from natsort import natsorted, natsort_keygen

from app import authz
from app.hierarchy import sort_key as hierarchy_sort_key, qno_sort_key, question_marks
from app.i18n import display_name, t as _t
from app.tax_numbers import numbered_name


# ==================== Asset Versions ====================
#
# `QuestionAsset.version` replaces the old "language" concept. The canonical
# list below is ALSO the default priority order (highest priority first). The
# ENO / CHO versions are official public-exam scans and therefore sit last by
# default. This is the single source of truth — import it from here rather
# than re-hardcoding the codes anywhere else.

VERSIONS = ['EN', 'CH', 'BI', 'ENO', 'CHO']

VERSION_LABELS = {
    'EN': 'English',
    'CH': 'Chinese',
    'BI': 'Bilingual',
    'ENO': 'English (Official)',
    'CHO': 'Chinese (Official)',
}

# "Typed" versions are the ones we author and proofread; their per-asset
# check_state drives the per-question asset-status rollup in the admin list.
# ENO/CHO are official public-exam scans used only as the proofreading
# REFERENCE, so they are excluded from the status indicator/rollup.
TYPED_VERSIONS = ['EN', 'CH', 'BI']
OFFICIAL_VERSIONS = ['ENO', 'CHO']

# Default priority order = canonical list order.
DEFAULT_VERSION_PRIORITY = list(VERSIONS)


# ==================== Asset Formats ====================
#
# `QuestionAsset.file_format` values. List order is the built-in pick order
# when a slot has more than one format (Generate's Format Priority widget,
# dashboard / Present previews when the subject has no default).

FORMATS = ['IMG', 'MD', 'DOC']
DEFAULT_FORMAT_PRIORITY = list(FORMATS)


def parse_format_priority(raw):
    """Comma list (or list) -> every format once, supplied order first.
    Unknown tokens are dropped; missing formats follow in default order."""
    if isinstance(raw, (list, tuple)):
        parts = [str(p).strip().upper() for p in raw]
    else:
        parts = [p.strip().upper() for p in (raw or '').split(',')]
    out = []
    for p in parts:
        if p in FORMATS and p not in out:
            out.append(p)
    for p in DEFAULT_FORMAT_PRIORITY:
        if p not in out:
            out.append(p)
    return out


def stored_format_priority(raw):
    """Value to save in `Subject.preview_format_priority`: None for blank or
    the built-in order, so a later change of the built-in reaches it."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    order = parse_format_priority(raw)
    return None if order == DEFAULT_FORMAT_PRIORITY else ','.join(order)


def preview_format_priority(subject_id, override=None, override_subject=None):
    """Preview format order for a question of `subject_id`.

    `override` is the viewer's own order (browser-saved, per subject); it
    applies only when `override_subject` names this subject. Otherwise the
    subject default, else the built-in order."""
    if override and override_subject and override_subject == subject_id:
        return parse_format_priority(override)
    from app.models import Subject
    row = Subject.query.with_entities(Subject.preview_format_priority) \
        .filter_by(id=subject_id).first() if subject_id else None
    return parse_format_priority(row[0] if row else None)


def utc_iso(dt):
    """Serialize a naive UTC ``datetime`` for JSON/API (ISO 8601 with ``Z``)."""
    if dt is None:
        return None
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


MAX_MARKS = 999


def parse_marks(raw):
    """Form / CSV / LLM value -> int ``0..MAX_MARKS`` or None when blank.
    Accepts ``'4'``, ``4``, ``'4.0'``; raises ``ValueError`` on junk, a
    fraction or an out-of-range number."""
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    if s == '' or s.lower() in ('none', 'null'):
        return None
    try:
        f = float(s)
    except ValueError:
        raise ValueError(f'Marks must be a whole number, got {s!r}') from None
    if not f.is_integer():
        raise ValueError(f'Marks must be a whole number, got {s!r}')
    val = int(f)
    if not 0 <= val <= MAX_MARKS:
        raise ValueError(f'Marks must be between 0 and {MAX_MARKS}')
    return val


def parse_version_priority(raw, legacy_preferred=None):
    """Parse a comma-separated `version_priority` value into a complete ordered
    list of every known version (highest priority first).

    - Keeps only known version codes, de-duplicated, in the supplied order.
    - Appends any versions still missing in `DEFAULT_VERSION_PRIORITY` order so
      the result always contains all of `VERSIONS`.
    - When `raw` is empty/None but `legacy_preferred` is supplied (an old
      `preferred_language` / `preview_language` value such as 'EN' or 'CH'),
      seeds the list with the legacy "preferred -> BI -> other" semantics:
      `[preferred, 'BI']` followed by the remaining defaults.
    """
    valid = set(VERSIONS)
    parts = [p.strip().upper() for p in (raw or '').split(',') if p.strip()]
    out = []
    for p in parts:
        if p in valid and p not in out:
            out.append(p)
    if not out and legacy_preferred:
        pref = str(legacy_preferred).strip().upper()
        for p in (pref, 'BI'):
            if p in valid and p not in out:
                out.append(p)
    for p in DEFAULT_VERSION_PRIORITY:
        if p not in out:
            out.append(p)
    return out


# ==================== Username Validation ====================
#
# Usernames double as filesystem folder names under the User storage tree
# (User/<username>/...), so they must be safe path segments. The folder name
# is derived by `app.storage.safe_username`; for names that pass this
# validator the folder equals the username verbatim.

USERNAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,80}$')
_RESERVED_USERNAMES = {
    'generated', 'con', 'prn', 'aux', 'nul',
    'com1', 'com2', 'com3', 'com4', 'lpt1', 'lpt2', 'lpt3',
}


def validate_username(username):
    """Validate a username for use both as a login and as a filesystem folder
    name. Returns ``(ok: bool, error_message: str | None)``.

    Allowed: ASCII letters, digits, dot, underscore, hyphen; 1-80 chars; no
    leading/trailing dot; not a reserved device/keyword name.
    """
    name = (username or '').strip()
    if not name:
        return False, 'Username is required.'
    if not USERNAME_RE.match(name):
        return False, ('Username may only contain letters, digits, dot (.), '
                       'underscore (_) and hyphen (-), up to 80 characters.')
    if name.startswith('.') or name.endswith('.'):
        return False, 'Username cannot start or end with a dot.'
    if name.lower() in _RESERVED_USERNAMES:
        return False, 'That username is reserved. Please choose another.'
    return True, None


# ==================== Permission Decorators ====================

def admin_required(f):
    """Admin on at least one subject (or super admin). A floor only: routes
    that touch one subject's data still check that subject."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(403)
        if not authz.any_level(current_user, 'admin'):
            authz.deny()
        return f(*args, **kwargs)
    return decorated_function


def super_admin_required(f):
    """Decorator to require super admin access"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(403)
        if not authz.is_super_admin(current_user):
            authz.deny()
        return f(*args, **kwargs)
    return decorated_function


def request_subject_id(kwargs):
    """``subject_id`` from the URL, query string, form, or JSON body."""
    subject_id = kwargs.get('subject_id') or request.args.get('subject_id') or request.form.get('subject_id')
    if not subject_id and request.is_json:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            subject_id = data.get('subject_id')
    return subject_id


def _subject_level_decorator(minimum, source):
    def wrap(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(403)
            if authz.is_super_admin(current_user):
                return f(*args, **kwargs)
            subject_id = source(kwargs) if source else request_subject_id(kwargs)
            # Fail closed: no resolvable subject means no access.
            if not authz.has_level(current_user, subject_id, minimum):
                authz.deny()
            return f(*args, **kwargs)
        return decorated_function
    return wrap


def subject_level_required(minimum, source=None):
    """Require ``minimum`` ('viewer' | 'user' | 'admin') on the request's
    subject. ``source(kwargs) -> subject_id`` overrides the default lookup."""
    return _subject_level_decorator(minimum, source)


def subject_access_required(f=None, *, source=None):
    """Viewer or above on the request's subject; 403 when none is found.
    Use bare or as ``@subject_access_required(source=...)``."""
    if f is None:
        return _subject_level_decorator('viewer', source)
    return _subject_level_decorator('viewer', None)(f)


def subject_admin_required(f=None, *, source=None):
    """Subject admin on the request's subject; 403 when none is found."""
    if f is None:
        return _subject_level_decorator('admin', source)
    return _subject_level_decorator('admin', None)(f)


# ==================== Permission Helper Functions ====================

def get_user_accessible_subjects():
    """Get subjects the current user can access"""
    from app.models import Subject
    
    if not current_user.is_authenticated:
        return []
    
    if current_user.is_super_admin:
        return Subject.query.all()
    
    accessible_ids = current_user.get_accessible_subjects()
    if not accessible_ids:
        return []
    
    return Subject.query.filter(Subject.id.in_(accessible_ids)).all()


def get_user_admin_subjects():
    """Get subjects the current user has admin access to"""
    from app.models import Subject
    
    if not current_user.is_authenticated:
        return []
    
    if current_user.is_super_admin:
        return Subject.query.all()
    
    admin_ids = current_user.get_admin_subjects()
    if not admin_ids:
        return []
    
    return Subject.query.filter(Subject.id.in_(admin_ids)).all()

def natural_sort_key(qid):
    """
    Generate a sort key for natural sorting of question IDs
    Handles Q1, Q2, Q10 correctly (not Q1, Q10, Q2)
    """
    def convert(text):
        return int(text) if text.isdigit() else text.lower()
    
    return [convert(c) for c in re.split('([0-9]+)', qid)]

def natural_sort(items, key_func=None):
    """
    Natural sort a list of items
    """
    if key_func:
        return natsorted(items, key=key_func)
    return natsorted(items)


# ==================== Taxonomy order ====================
#
# Topics / subtopics / chapters / subchapters sort by the order saved in the
# admin lists (`sort_order`, ties broken by `id`), never by name. A child is
# ordered under its parent first, so "subtopic" sorts follow the topic list.
# Untagged returns None, which `apply_multi_sort` puts last (ascending).

def taxonomy_order(node):
    """(sort_order, id) of a Topic / Subtopic / Chapter / Subchapter row."""
    return (node.sort_order or 0, node.id or 0)


def number_taxonomy(topics, subtopics, pad_topic=True, pad_subtopic=False):
    """
    Number one subject's topic list in saved (sort_order, id) order: topics
    ``01`` (``1`` unpadded), visible subtopics ``1.1`` (``01.01`` padded).
    Hidden topics / subtopics get no number and do not consume one; children
    of a hidden topic are unnumbered too. Generated documents (section
    headings, split names), the admin Topics page and the UI name prefix
    (``app.tax_numbers``, ``Subject.topic_number_prefix`` /
    ``subtopic_number_prefix``) all use this.
    Returns ``({topic_id: str}, {subtopic_id: str})``.
    """
    topic_nums, sub_nums, topic_index, counters = {}, {}, {}, {}
    n = 0
    for t in sorted(topics, key=taxonomy_order):
        if getattr(t, 'hidden', False):
            continue
        n += 1
        topic_nums[t.id] = f'{n:02d}' if pad_topic else str(n)
        topic_index[t.id] = n
    for s in sorted(subtopics, key=taxonomy_order):
        if getattr(s, 'hidden', False) or s.topic_id not in topic_index:
            continue
        k = counters[s.topic_id] = counters.get(s.topic_id, 0) + 1
        tn = topic_index[s.topic_id]
        sub_nums[s.id] = f'{tn:02d}.{k:02d}' if pad_subtopic else f'{tn}.{k}'
    return topic_nums, sub_nums


def topic_order_key(q):
    t = q.major_topic
    return taxonomy_order(t) if t else None


def subtopic_order_key(q):
    s = q.major_subtopic
    if not s:
        return None
    parent = s.topic
    return (taxonomy_order(parent) if parent else (0, 0)) + taxonomy_order(s)


def chapter_order_key(q):
    c = q.chapter
    return taxonomy_order(c) if c else None


def subchapter_order_key(q):
    sc = q.subchapter
    if not sc:
        return None
    parent = sc.chapter
    return (taxonomy_order(parent) if parent else (0, 0)) + taxonomy_order(sc)


# Sort field definitions with their key functions
SORT_FIELDS = {
    'qid': {
        'label': 'Question ID',
        # Tuple from app.hierarchy.sort_key (paper + qno + stem-before-parts).
        # Not a string, so natural=False — natsort of the raw QID string
        # cannot order Q3ci / Q3civ / Q23-24 correctly.
        'key': hierarchy_sort_key,
        'natural': False
    },
    'qno': {
        'label': 'Question Number',
        'key': qno_sort_key,
        'natural': False
    },
    'year': {
        'label': 'Year',
        'key': lambda q: q.year if q.year else 0,
        'natural': False
    },
    'level': {
        'label': 'Level',
        'key': lambda q: q.level,
        'natural': False
    },
    'topic': {
        'label': 'Topic',
        'key': topic_order_key,
        'natural': False
    },
    'subtopic': {
        'label': 'Subtopic',
        'key': subtopic_order_key,
        'natural': False
    },
    'created_time': {
        'label': 'Created Time',
        'key': lambda q: q.created_at,
        'natural': False
    },
    'source': {
        'label': 'Source',
        'key': lambda q: q.source,
        'natural': False
    },
    'section': {
        'label': 'Section',
        'key': lambda q: q.section if q.section else '',
        'natural': False
    },
    'q_type': {
        'label': 'Question Type',
        'key': lambda q: q.q_type,
        'natural': False
    },
    'correct_percentage': {
        'label': 'Correct %',
        'key': lambda q: (0, q.correct_percentage) if q.correct_percentage is not None else (1, 0),
        'natural': False
    },
    'marks': {
        'label': 'Marks (part)',
        'key': lambda q: getattr(q, 'marks', None),
        'natural': False
    },
    'total_marks': {
        # Root total (sum of leaf marks), so every part of a 12-mark
        # question sorts as 12. A range leaf is its own question.
        'label': 'Marks (whole question)',
        'key': lambda q: question_marks(q),
        'natural': False
    },
    'chapter': {
        'label': 'Chapter',
        'key': chapter_order_key,
        'natural': False
    },
    'subchapter': {
        'label': 'Subchapter',
        'key': subchapter_order_key,
        'natural': False
    }
}

# ==================== Manual Block Reordering ====================
#
# A subset of the sort fields can be "grouped" — when one or more of these
# appear in a sort_config, the distinct combinations of their values form
# blocks that the user can drag into a custom flat order (see
# `enumerate_sort_groups` + `apply_multi_sort(..., group_order=...)`).
#
# Block keys are tuples of integer IDs (0 = NULL / untagged) so a rename of a
# topic/subtopic/chapter/subchapter never invalidates a saved manual order.

GROUPING_FIELDS = ['topic', 'subtopic', 'chapter', 'subchapter']

# Integer-id accessors for each grouping field (0 when untagged).
GROUP_ID_KEYS = {
    'topic': lambda q: q.major_topic_id or 0,
    'subtopic': lambda q: q.major_subtopic_id or 0,
    'chapter': lambda q: q.chapter_id or 0,
    'subchapter': lambda q: q.subchapter_id or 0,
}

# Human-readable name accessors (None when untagged), in the request's
# taxonomy display mode (app.i18n.display_name), topics / subtopics with the
# subject's number prefix (app.tax_numbers).
GROUP_NAME_KEYS = {
    'topic': lambda q: numbered_name(q.major_topic),
    'subtopic': lambda q: numbered_name(q.major_subtopic),
    'chapter': lambda q: display_name(q.chapter),
    'subchapter': lambda q: display_name(q.subchapter),
}

# Saved-order accessors (None when untagged); default block order.
GROUP_ORDER_KEYS = {
    'topic': topic_order_key,
    'subtopic': subtopic_order_key,
    'chapter': chapter_order_key,
    'subchapter': subchapter_order_key,
}

GROUP_NONE_LABELS = {
    'topic': '(No topic)',
    'subtopic': '(No subtopic)',
    'chapter': '(No chapter)',
    'subchapter': '(No subchapter)',
}


def grouping_fields_in_config(sort_config):
    """Return the grouping fields present in a sort_config, in priority order."""
    if not sort_config:
        return []
    return [c.get('field') for c in sort_config if c.get('field') in GROUPING_FIELDS]


def enumerate_sort_groups(questions, group_fields):
    """
    Enumerate the distinct grouping-blocks present in `questions`.

    Args:
        questions: list of Question objects
        group_fields: ordered list of grouping field names (subset of GROUPING_FIELDS)

    Returns:
        Ordered list of dicts (default: saved taxonomy order, untagged last):
        [{"key": [int, ...], "labels": {field: name}, "count": int}, ...]
    """
    group_fields = [f for f in (group_fields or []) if f in GROUPING_FIELDS]
    if not group_fields or not questions:
        return []

    blocks = {}

    for q in questions:
        key_tuple = tuple(int(GROUP_ID_KEYS[f](q)) for f in group_fields)
        block = blocks.get(key_tuple)
        if block is None:
            labels = {}
            sort_components = []
            for f in group_fields:
                name = GROUP_NAME_KEYS[f](q)
                labels[f] = name if name is not None else _t(GROUP_NONE_LABELS[f])
                order = GROUP_ORDER_KEYS[f](q)
                sort_components.append((1, ()) if order is None else (0, order))
            block = {
                'key': list(key_tuple),
                'labels': labels,
                'count': 0,
                '_sort': sort_components,
            }
            blocks[key_tuple] = block
        block['count'] += 1

    ordered = sorted(blocks.values(), key=lambda b: b['_sort'])
    for b in ordered:
        b.pop('_sort', None)
    return ordered


def _build_manual_block_index(group_order, group_fields):
    """
    Build a {block_key_tuple: position} index from a stored group_order, but
    only when it was built for exactly the grouping fields currently in effect.

    Returns (index_dict, sentinel_pos) or (None, 0) when no valid manual order.
    """
    if not group_order or not isinstance(group_order, dict):
        return None, 0
    go_fields = [f for f in (group_order.get('fields') or []) if f in GROUPING_FIELDS]
    go_order = group_order.get('order') or []
    # Stale guard: the manual order only applies if it was built for the exact
    # set + order of grouping fields currently active.
    if go_fields != group_fields or not go_order:
        return None, 0

    index = {}
    for pos, block_key in enumerate(go_order):
        try:
            t = tuple(int(x) for x in block_key)
        except (TypeError, ValueError):
            continue
        if t not in index:
            index[t] = pos
    if not index:
        return None, 0
    # Unlisted blocks sort after every listed one.
    return index, len(go_order)


def apply_multi_sort(items, sort_config, group_order=None):
    """
    Apply multi-level sorting based on sort configuration.
    
    Args:
        items: List of Question objects to sort
        sort_config: List of dicts like [{"field": "qid", "direction": "asc"}, ...]
        group_order: Optional manual block ordering, shaped as
            {"fields": ["topic", "subtopic"], "order": [[12, 45], [13, 0], ...]}.
            When provided AND its `fields` match the grouping fields present in
            `sort_config`, questions are first ordered by their block's manual
            position; within a block they keep sorting by the remaining fields.
            Unlisted blocks fall back to saved taxonomy order at the end.
    
    Returns:
        Sorted list of items
    """
    if not items or not sort_config:
        return items
    
    # Create a natural sort key generator for qid-like fields
    nat_key = natsort_keygen()

    # Resolve optional manual block ordering.
    group_fields = grouping_fields_in_config(sort_config)
    manual_index, manual_sentinel = _build_manual_block_index(group_order, group_fields)
    
    def make_sort_key(item):
        """Generate a tuple key for multi-level sorting"""
        keys = []
        # Manual block position takes top priority when active. The grouping
        # fields remain in the per-config loop below as a stable saved-order
        # fallback (constant within a listed block; orders unlisted blocks).
        if manual_index is not None:
            block_tuple = tuple(int(GROUP_ID_KEYS[f](item)) for f in group_fields)
            pos = manual_index.get(block_tuple, manual_sentinel)
            keys.append((pos, False))
        for config in sort_config:
            field = config.get('field', 'qid')
            direction = config.get('direction', 'asc')
            
            field_info = SORT_FIELDS.get(field, SORT_FIELDS['qid'])
            raw_value = field_info['key'](item)
            
            # For natural sort fields, use natsort key
            if field_info.get('natural', False) and isinstance(raw_value, str):
                key_value = nat_key(raw_value)
            else:
                key_value = raw_value
            
            keys.append((key_value, direction == 'desc'))
        
        return keys
    
    key_cache = {}

    def cached_key(item):
        k = key_cache.get(id(item))
        if k is None:
            k = key_cache[id(item)] = make_sort_key(item)
        return k

    def compare_items(a, b):
        """Compare two items based on multi-level sort"""
        keys_a = cached_key(a)
        keys_b = cached_key(b)
        
        for (val_a, desc_a), (val_b, desc_b) in zip(keys_a, keys_b):
            # Handle None values
            if val_a is None and val_b is None:
                continue
            if val_a is None:
                return 1 if not desc_a else -1
            if val_b is None:
                return -1 if not desc_a else 1
            
            # Compare values
            try:
                if val_a < val_b:
                    result = -1
                elif val_a > val_b:
                    result = 1
                else:
                    continue  # Equal, move to next sort level
            except TypeError:
                # Handle comparison errors by converting to strings
                str_a, str_b = str(val_a), str(val_b)
                if str_a < str_b:
                    result = -1
                elif str_a > str_b:
                    result = 1
                else:
                    continue
            
            # Apply direction
            return -result if desc_a else result
        
        return 0  # All sort levels are equal
    
    return sorted(items, key=cmp_to_key(compare_items))


def get_file_extension(filename):
    """Get file extension from filename"""
    return filename.rsplit('.', 1)[1].lower() if '.' in filename else ''

def is_image_file(filename):
    """Check if file is an image"""
    image_extensions = {'png', 'jpg', 'jpeg', 'gif', 'bmp', 'tiff'}
    return get_file_extension(filename) in image_extensions

def is_doc_file(filename):
    """Check if file is a Word document"""
    doc_extensions = {'doc', 'docx'}
    return get_file_extension(filename) in doc_extensions
