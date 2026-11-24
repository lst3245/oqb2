"""Chat links: pre-defined prompt chats shared by URL (docs/modules/chat-links.md).

Standalone feature: it reads only its own tables and ``llm_configs``, never the
question library. The server holds every conversation and rebuilds the model
history from the database on each turn, so a browser cannot rewrite earlier
turns, fake assistant replies or reset its reply limit.

Pure helpers (``link_state``, ``allowed_turns``, ``remaining_turns``,
``parse_form``, ``build_messages``) take plain values and are unit-tested
without an app. Everything else needs an app context. Errors are English
codes; the routes translate them.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone

from werkzeug.security import check_password_hash, generate_password_hash

MAX_TEXT_CHARS = 8000
MAX_IMAGES_PER_TURN = 6
# Images re-sent to the model per call; older ones become a text marker.
MAX_IMAGES_IN_CONTEXT = 12
MAX_TURN_IMAGE_BYTES = 24 * 1024 * 1024
TITLE_MAX = 200
NAME_MAX = 120
NAME_LABEL_MAX = 120
PROMPT_MAX = 100_000
BUSY_STALE_SECONDS = 600
PURGE_INTERVAL_SECONDS = 3600
IMAGE_NAME_RE = re.compile(r'^[a-f0-9]{16}\.jpg$')
OMITTED_IMAGE_NOTE = '[An earlier image was sent here; it is no longer attached.]'

AVAILABLE = 'ok'
NOT_FOUND = 'not_found'
EXPIRED = 'expired'
NEEDS_LOGIN = 'login'
NEEDS_PASSWORD = 'password'


class ChatLinkError(Exception):
    """A refused request. ``code`` is a stable English key the route maps to
    a translated message; ``status`` is the HTTP status."""

    def __init__(self, code: str, status: int = 400, **params):
        super().__init__(code)
        self.code, self.status, self.params = code, status, params


# ------------------------------------------------------------------ pure

def new_token() -> str:
    return secrets.token_urlsafe(12)


def new_session_id() -> str:
    return secrets.token_urlsafe(18)


def is_expired(link, now: datetime) -> bool:
    return link.expires_at is not None and now >= link.expires_at


def link_state(link, now: datetime, *, authenticated: bool, unlocked_version,
               is_super_admin: bool = False):
    """``(state, preview)`` for one visitor. A super admin may open a
    disabled or expired link as a preview and skips the password."""
    if link is None:
        return NOT_FOUND, False
    preview = False
    if not link.enabled or is_expired(link, now):
        if not is_super_admin:
            return (NOT_FOUND if not link.enabled else EXPIRED), False
        preview = True
    if link.require_login and not authenticated:
        return NEEDS_LOGIN, preview
    if link.password_hash and not is_super_admin and unlocked_version != link.password_version:
        return NEEDS_PASSWORD, preview
    return AVAILABLE, preview


def allowed_turns(link, hard_cap: int) -> int:
    """User messages one chat may send: the first message plus
    ``max_followups`` replies, never above ``hard_cap``."""
    cap = max(1, int(hard_cap or 1))
    if link.max_followups is None:
        return cap
    return max(1, min(cap, 1 + int(link.max_followups)))


def remaining_turns(link, user_turns: int, hard_cap: int) -> int:
    return max(0, allowed_turns(link, hard_cap) - int(user_turns or 0))


def _flag(form, key) -> bool:
    return str(form.get(key) or '').strip().lower() in ('1', 'on', 'true', 'yes')


def _opt_int(form, key, low, high):
    raw = str(form.get(key) or '').strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        raise ChatLinkError('bad_number', field=key)
    if value < low or value > high:
        raise ChatLinkError('bad_number', field=key)
    return value


def parse_utc(raw):
    """``2026-11-09T12:00:00.000Z`` (browser ``toISOString``) -> naive UTC."""
    raw = str(raw or '').strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        raise ChatLinkError('bad_expiry')
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(microsecond=0)


def parse_form(form, endpoints: dict) -> dict:
    """Validate the edit form. ``endpoints`` maps endpoint id to
    ``supports_vision``. Returns the column values plus ``password`` (new
    password or '') and ``clear_password``."""
    title = str(form.get('title') or '').strip()
    if not title:
        raise ChatLinkError('title_required')
    if len(title) > TITLE_MAX:
        raise ChatLinkError('title_too_long')
    prompt = str(form.get('system_prompt') or '').strip()
    if not prompt:
        raise ChatLinkError('prompt_required')
    if len(prompt) > PROMPT_MAX:
        raise ChatLinkError('prompt_too_long')
    allow_text = _flag(form, 'allow_text')
    allow_images = _flag(form, 'allow_images')
    if not (allow_text or allow_images):
        raise ChatLinkError('no_input_allowed')
    max_images = _opt_int(form, 'max_images_per_turn', 1, MAX_IMAGES_PER_TURN) or 3
    followups = None
    if str(form.get('followups_mode') or 'unlimited') == 'limited':
        followups = _opt_int(form, 'max_followups', 0, 1000)
        if followups is None:
            followups = 0
    try:
        endpoint_id = int(form.get('llm_config_id') or 0)
    except (TypeError, ValueError):
        endpoint_id = 0
    if endpoint_id not in endpoints:
        raise ChatLinkError('endpoint_required')
    if allow_images and not endpoints[endpoint_id]:
        raise ChatLinkError('endpoint_no_vision')
    name_label = str(form.get('name_label') or '').strip()[:NAME_LABEL_MAX]
    password = str(form.get('password') or '')
    if password and len(password) < 4:
        raise ChatLinkError('password_too_short')
    return {
        'title': title,
        'description': str(form.get('description') or '').strip() or None,
        'system_prompt': prompt,
        'welcome_message': str(form.get('welcome_message') or '').strip() or None,
        'allow_text': allow_text,
        'allow_images': allow_images,
        'max_images_per_turn': max_images,
        'max_followups': followups,
        'save_chats': _flag(form, 'save_chats'),
        'ask_name': _flag(form, 'ask_name'),
        'name_label': name_label or None,
        'llm_config_id': endpoint_id,
        'max_output_tokens': _opt_int(form, 'max_output_tokens', 1, 200_000),
        'daily_message_cap': _opt_int(form, 'daily_message_cap', 1, 1_000_000),
        'require_login': _flag(form, 'require_login'),
        'expires_at': parse_utc(form.get('expires_at_utc')),
        'enabled': _flag(form, 'enabled'),
        'password': password,
        'clear_password': _flag(form, 'clear_password'),
    }


def apply_values(link, values: dict) -> None:
    """Copy parsed form values onto ``link``. A new or cleared password bumps
    ``password_version`` so earlier unlocks stop working."""
    for key, value in values.items():
        if key in ('password', 'clear_password'):
            continue
        setattr(link, key, value)
    if values.get('password'):
        link.password_hash = generate_password_hash(values['password'])
        link.password_version = (link.password_version or 0) + 1
    elif values.get('clear_password') and link.password_hash:
        link.password_hash = None
        link.password_version = (link.password_version or 0) + 1


def check_password(link, password: str) -> bool:
    return bool(link.password_hash) and check_password_hash(link.password_hash, password or '')


def system_text(link) -> str:
    """The super admin's prompt, plus the greeting the user already saw (kept
    in the system message: some providers refuse an assistant turn first)."""
    text = link.system_prompt or ''
    if link.welcome_message:
        text += ('\n\nThe conversation opened with you showing the user this '
                 'message:\n' + link.welcome_message)
    return text


def build_messages(system: str, history, new_text: str, new_images, image_block):
    """Model messages: system, then stored turns, then the new user turn.

    ``history`` is ``[(role, text, [(b64, mime) | None, ...]), ...]`` oldest
    first; ``None`` images could not be read. ``new_images`` is
    ``[(b64, mime), ...]``. Only the newest ``MAX_IMAGES_IN_CONTEXT`` images
    are attached; older ones become ``OMITTED_IMAGE_NOTE``.
    """
    turns = list(history) + [('user', new_text or '', list(new_images or []))]
    budget = MAX_IMAGES_IN_CONTEXT
    keep = []
    for role, _text, images in reversed(turns):
        flags = []
        for img in reversed(images or []):
            ok = img is not None and budget > 0
            if ok:
                budget -= 1
            flags.append(ok)
        keep.append(list(reversed(flags)))
    keep.reverse()

    messages = [{'role': 'system', 'content': system}]
    for (role, text, images), flags in zip(turns, keep):
        if role == 'assistant':
            if text:
                messages.append({'role': 'assistant', 'content': text})
            continue
        if not images:
            messages.append({'role': 'user', 'content': text})
            continue
        parts = [{'type': 'text', 'text': text}] if text else []
        omitted = 0
        for img, ok in zip(images, flags):
            if ok:
                parts.append(image_block(img[0], img[1]))
            else:
                omitted += 1
        if omitted:
            parts.append({'type': 'text', 'text': OMITTED_IMAGE_NOTE})
        if not parts:
            parts = [{'type': 'text', 'text': OMITTED_IMAGE_NOTE}]
        messages.append({'role': 'user', 'content': parts})
    return messages


def image_names(raw) -> list:
    try:
        names = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [n for n in names if isinstance(n, str) and IMAGE_NAME_RE.match(n)]


# ------------------------------------------------------- in-process guards

_busy_lock = threading.Lock()
_busy: dict = {}


def acquire_busy(session_id: int) -> bool:
    """One stream per chat. Entries older than ``BUSY_STALE_SECONDS`` are
    ignored (a response that never started cannot release its slot)."""
    now = time.monotonic()
    with _busy_lock:
        started = _busy.get(session_id)
        if started is not None and now - started < BUSY_STALE_SECONDS:
            return False
        _busy[session_id] = now
        return True


def release_busy(session_id: int) -> None:
    with _busy_lock:
        _busy.pop(session_id, None)


_limiters: dict = {}
_limiters_lock = threading.Lock()


def rate_limited(bucket: str, key: str, limit: int, window_seconds: int) -> int:
    """Seconds to wait, or 0. One limiter per (bucket, limit, window) so a
    changed setting takes effect at once."""
    from app.rate_limit import RateLimiter
    ident = (bucket, int(limit), int(window_seconds))
    with _limiters_lock:
        limiter = _limiters.get(ident)
        if limiter is None:
            limiter = _limiters[ident] = RateLimiter(int(limit), int(window_seconds))
    return limiter.hit(key)


# ------------------------------------------------------------- app context

def _db():
    from app import db
    return db


def _models():
    from app.models import ChatLink, ChatLinkMessage, ChatLinkSession
    return ChatLink, ChatLinkSession, ChatLinkMessage


def get_by_token(token: str):
    ChatLink, _s, _m = _models()
    if not token or len(token) > 32:
        return None
    return ChatLink.query.filter_by(token=token).first()


def unique_token() -> str:
    ChatLink, _s, _m = _models()
    for _ in range(10):
        token = new_token()
        if not ChatLink.query.filter_by(token=token).first():
            return token
    raise RuntimeError('could not generate a unique chat link token')


def endpoint_choices(include_id=None):
    """``[(id, name, model, supports_vision, enabled)]`` enabled endpoints by
    sort order, plus ``include_id`` (the link's current one) if disabled."""
    from app.models import LLMConfig
    rows = LLMConfig.query.order_by(LLMConfig.sort_order, LLMConfig.name).all()
    return [(r.id, r.name, r.model_name, bool(r.supports_vision), bool(r.enabled))
            for r in rows if r.enabled or r.id == include_id]


def load_endpoint(link):
    from app.models import LLMConfig
    if not link.llm_config_id:
        return None
    cfg = _db().session.get(LLMConfig, link.llm_config_id)
    return cfg if cfg is not None and cfg.enabled else None


def link_stats(link_ids) -> dict:
    """``{link_id: (sessions, last_message_at)}``, purged chats excluded."""
    from sqlalchemy import func
    _l, ChatLinkSession, _m = _models()
    if not link_ids:
        return {}
    rows = (_db().session.query(ChatLinkSession.link_id, func.count(ChatLinkSession.id),
                                func.max(ChatLinkSession.last_message_at))
            .filter(ChatLinkSession.link_id.in_(list(link_ids)),
                    ChatLinkSession.purged_at.is_(None))
            .group_by(ChatLinkSession.link_id).all())
    return {lid: (count, last) for lid, count, last in rows}


def messages_today(link_id: int, now: datetime) -> int:
    _l, ChatLinkSession, ChatLinkMessage = _models()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return (ChatLinkMessage.query.join(ChatLinkSession, ChatLinkSession.id == ChatLinkMessage.session_id)
            .filter(ChatLinkSession.link_id == link_id, ChatLinkMessage.role == 'user',
                    ChatLinkMessage.created_at >= start).count())


# --------------------------------------------------------------- images

def session_dir(link_id, public_id) -> str | None:
    from app import storage
    if not public_id or not re.match(r'^[A-Za-z0-9_-]{8,40}$', str(public_id)):
        return None
    return storage.safe_join(storage.chat_links_path(), str(int(link_id)), str(public_id))


def image_path(chat_session, name: str) -> str | None:
    if not IMAGE_NAME_RE.match(name or ''):
        return None
    folder = session_dir(chat_session.link_id, chat_session.public_id)
    if folder is None:
        return None
    from app import storage
    return storage.safe_join(folder, name)


def read_image(chat_session, name: str):
    path = image_path(chat_session, name)
    if not path or not os.path.isfile(path):
        return None
    with open(path, 'rb') as fh:
        return base64.b64encode(fh.read()).decode('ascii'), 'image/jpeg'


def save_images(chat_session, images) -> list:
    """Write prepared ``(b64, mime)`` JPEGs; returns the stored names."""
    folder = session_dir(chat_session.link_id, chat_session.public_id)
    if folder is None:
        raise RuntimeError('chat session folder outside the chat links root')
    os.makedirs(folder, exist_ok=True)
    names = []
    for b64, _mime in images:
        name = secrets.token_hex(8) + '.jpg'
        with open(os.path.join(folder, name), 'wb') as fh:
            fh.write(base64.b64decode(b64))
        names.append(name)
    return names


def remove_session_files(link_id, public_id) -> None:
    folder = session_dir(link_id, public_id)
    if folder and os.path.isdir(folder):
        shutil.rmtree(folder, ignore_errors=True)


def remove_link_files(link_id) -> None:
    from app import storage
    folder = storage.safe_join(storage.chat_links_path(), str(int(link_id)))
    if folder and os.path.isdir(folder):
        shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------- history

def history(chat_session):
    _l, _s, ChatLinkMessage = _models()
    return (ChatLinkMessage.query.filter_by(session_id=chat_session.id)
            .order_by(ChatLinkMessage.id).all())


def history_for_model(chat_session):
    out = []
    for msg in history(chat_session):
        imgs = [read_image(chat_session, n) for n in image_names(msg.images)]
        out.append((msg.role, msg.content or '', imgs))
    return out


def render_reply(text: str) -> str:
    from app import ai_prompts, md_render
    return md_render.render_text(ai_prompts.normalize_inline_math(text or ''))


def record_turn(chat_session, user_text: str, images, reply: str, model: str, now: datetime):
    """Store the user turn and the reply together (a failed stream costs no
    turn). Commits."""
    db = _db()
    _l, _s, ChatLinkMessage = _models()
    names = save_images(chat_session, images) if images else []
    db.session.add(ChatLinkMessage(session_id=chat_session.id, role='user', content=user_text or '',
                                   images=json.dumps(names) if names else None, created_at=now))
    db.session.add(ChatLinkMessage(session_id=chat_session.id, role='assistant', content=reply,
                                   model=model, created_at=now))
    chat_session.user_turns = (chat_session.user_turns or 0) + 1
    chat_session.last_message_at = now
    db.session.commit()
    return names


# ------------------------------------------------------------- deletion

def delete_link(link) -> None:
    """Delete the link, its chats and their images. Commits, then removes
    the files."""
    db = _db()
    _l, ChatLinkSession, ChatLinkMessage = _models()
    link_id = link.id
    session_ids = [sid for (sid,) in db.session.query(ChatLinkSession.id).filter_by(link_id=link_id)]
    if session_ids:
        ChatLinkMessage.query.filter(ChatLinkMessage.session_id.in_(session_ids)).delete(
            synchronize_session=False)
    ChatLinkSession.query.filter_by(link_id=link_id).delete(synchronize_session=False)
    db.session.delete(link)
    db.session.commit()
    remove_link_files(link_id)


_last_purge = 0.0


def purge_unsaved(now: datetime, retention_days: int, *, force: bool = False) -> int:
    """Delete the messages and images of idle chats on links with "Save
    chats" off. Runs at most once per ``PURGE_INTERVAL_SECONDS`` per process
    unless ``force``. The session row stays (marked ``purged_at``, name /
    address cleared) so its turn count still holds."""
    global _last_purge
    mono = time.monotonic()
    if not force and mono - _last_purge < PURGE_INTERVAL_SECONDS:
        return 0
    _last_purge = mono
    from sqlalchemy import func
    db = _db()
    ChatLink, ChatLinkSession, ChatLinkMessage = _models()
    cutoff = now - timedelta(days=max(1, int(retention_days or 1)))
    rows = (db.session.query(ChatLinkSession)
            .join(ChatLink, ChatLink.id == ChatLinkSession.link_id)
            .filter(ChatLink.save_chats.is_(False), ChatLinkSession.purged_at.is_(None),
                    func.coalesce(ChatLinkSession.last_message_at, ChatLinkSession.created_at) < cutoff)
            .all())
    if not rows:
        return 0
    targets = [(r.link_id, r.public_id) for r in rows]
    ChatLinkMessage.query.filter(ChatLinkMessage.session_id.in_([r.id for r in rows])).delete(
        synchronize_session=False)
    for r in rows:
        r.purged_at = now
        r.display_name = r.ip = r.user_agent = None
    db.session.commit()
    for link_id, public_id in targets:
        remove_session_files(link_id, public_id)
    return len(rows)
