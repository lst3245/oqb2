"""Public chat-link pages: ``/chat/<token>`` and its JSON / SSE API.

No ``@login_required``: each request passes ``service.link_state`` (enabled,
not expired, OQB sign-in if the link needs it, password unlock if it has
one). CSRF applies as everywhere (no exemption). The server rebuilds the
model history from the database; the browser only sends the new turn.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime

from flask import (Response, abort, current_app, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from flask_login import current_user

from app import authz, db
from app.chat_links import chat_links_public_bp as bp
from app.chat_links import service
from app.chat_links.messages import error_message
from app.i18n import t as _t
from app.models import ChatLinkSession
from app.utils import utc_iso

log = logging.getLogger(__name__)

UNLOCK_KEY = 'chat_link_unlock'
UNLOCK_LIMIT, UNLOCK_WINDOW = 10, 300
GATE_STATUS = {service.NOT_FOUND: 404, service.EXPIRED: 410,
               service.NEEDS_LOGIN: 401, service.NEEDS_PASSWORD: 403}


@bp.before_request
def _feature_gate():
    if not current_app.config.get('CHAT_LINKS_ENABLED', True):
        abort(404)


def _ip() -> str:
    from app.web_security import client_ip
    return client_ip(request) or 'unknown'


def _state(link):
    unlocked = (session.get(UNLOCK_KEY) or {}).get(str(link.id)) if link else None
    return service.link_state(
        link, datetime.utcnow(), authenticated=bool(current_user.is_authenticated),
        unlocked_version=unlocked, is_super_admin=authz.is_super_admin(current_user))


def _err(exc: service.ChatLinkError):
    return jsonify({'error': error_message(exc), 'code': exc.code}), exc.status


def _api_link(token):
    link = service.get_by_token(token)
    state, _preview = _state(link)
    if state != service.AVAILABLE:
        raise service.ChatLinkError(state, GATE_STATUS.get(state, 404))
    return link


def _api_session(link, sid):
    chat = ChatLinkSession.query.filter_by(public_id=str(sid or '')[:40], link_id=link.id).first()
    if chat is None:
        raise service.ChatLinkError('session_not_found', 404)
    if chat.user_id or link.require_login:
        if not current_user.is_authenticated or current_user.id != chat.user_id:
            raise service.ChatLinkError('session_not_found', 404)
    if chat.purged_at is not None:
        raise service.ChatLinkError('session_purged', 410)
    return chat


def _hard_cap() -> int:
    return int(current_app.config.get('CHAT_LINKS_MAX_TURNS_PER_SESSION') or 50)


def _image_url(link, chat, name):
    return url_for('chat_links_public.session_image', token=link.token, sid=chat.public_id, name=name)


def _unavailable(state):
    status = 410 if state == service.EXPIRED else 404
    return render_template('chat_links/unavailable.html', state=state), status


def _page(link, preview, mode, error=None, status=200):
    cfg = service.load_endpoint(link)
    config = {
        'token': link.token,
        'allowText': bool(link.allow_text),
        'allowImages': bool(link.allow_images),
        'maxImagesPerTurn': int(link.max_images_per_turn or 1),
        'askName': bool(link.ask_name),
        'allowedTurns': service.allowed_turns(link, _hard_cap()),
        'limited': link.max_followups is not None,
        'endpointOk': cfg is not None,
        'vision': bool(cfg and cfg.supports_vision),
        'username': current_user.username if current_user.is_authenticated else None,
        'sessionsUrl': url_for('chat_links_public.start_session', token=link.token),
    }
    return render_template(
        'chat_links/chat.html', link=link, preview=preview, mode=mode, error=error,
        config=config, welcome_html=service.render_reply(link.welcome_message) if link.welcome_message else '',
        name_label=link.name_label,
    ), status


@bp.route('/<token>')
def chat_page(token):
    now = datetime.utcnow()
    try:
        service.purge_unsaved(now, current_app.config.get('CHAT_LINKS_UNSAVED_RETENTION_DAYS', 7))
    except Exception:
        db.session.rollback()
        log.exception('chat links: purge of unsaved chats failed')
    link = service.get_by_token(token)
    state, preview = _state(link)
    if state in (service.NOT_FOUND, service.EXPIRED):
        return _unavailable(state)
    if state == service.NEEDS_LOGIN:
        return redirect(url_for('auth.login', next=request.path))
    if state == service.NEEDS_PASSWORD:
        return _page(link, preview, 'password')
    return _page(link, preview, 'chat')


@bp.route('/<token>/unlock', methods=['POST'])
def unlock(token):
    link = service.get_by_token(token)
    state, preview = _state(link)
    if state in (service.NOT_FOUND, service.EXPIRED):
        return _unavailable(state)
    if state == service.NEEDS_LOGIN:
        return redirect(url_for('auth.login', next=url_for('chat_links_public.chat_page', token=token)))
    if state == service.AVAILABLE:
        return redirect(url_for('chat_links_public.chat_page', token=token))
    wait = service.rate_limited('unlock', f'{_ip()}|{link.id}', UNLOCK_LIMIT, UNLOCK_WINDOW)
    if wait:
        return _page(link, preview, 'password', status=429,
                     error=_t('Too many attempts. Wait {seconds} seconds and try again.', seconds=wait))
    if not service.check_password(link, request.form.get('password') or ''):
        return _page(link, preview, 'password', status=401, error=_t('Wrong password.'))
    unlocked = dict(session.get(UNLOCK_KEY) or {})
    unlocked[str(link.id)] = link.password_version
    session[UNLOCK_KEY] = unlocked
    return redirect(url_for('chat_links_public.chat_page', token=token))


@bp.route('/<token>/sessions', methods=['POST'])
def start_session(token):
    try:
        link = _api_link(token)
        wait = service.rate_limited('start', _ip(), int(current_app.config.get(
            'CHAT_LINKS_RATE_LIMIT_PER_MINUTE') or 10), 60)
        if wait:
            raise service.ChatLinkError('rate_limited', 429, seconds=wait)
        data = request.get_json(silent=True) or {}
        name = str(data.get('name') or '').strip()[:service.NAME_MAX]
        if link.ask_name and not name:
            raise service.ChatLinkError('name_required')
    except service.ChatLinkError as exc:
        return _err(exc)
    authed = current_user.is_authenticated
    if not name and authed:
        name = current_user.username
    chat = ChatLinkSession(
        link_id=link.id, public_id=service.new_session_id(),
        user_id=current_user.id if authed else None, display_name=name or None,
        ip=_ip()[:64], user_agent=(request.headers.get('User-Agent') or '')[:255],
        user_turns=0, created_at=datetime.utcnow())
    db.session.add(chat)
    db.session.commit()
    return jsonify({
        'session_id': chat.public_id,
        'display_name': chat.display_name,
        'created_at': utc_iso(chat.created_at),
        'remaining': service.remaining_turns(link, 0, _hard_cap()),
    })


@bp.route('/<token>/sessions/<sid>')
def get_session(token, sid):
    try:
        link = _api_link(token)
        chat = _api_session(link, sid)
    except service.ChatLinkError as exc:
        return _err(exc)
    messages = [{
        'role': m.role,
        'content': m.content,
        'html': service.render_reply(m.content) if m.role == 'assistant' else None,
        'images': [_image_url(link, chat, n) for n in service.image_names(m.images)],
    } for m in service.history(chat)]
    return jsonify({
        'session_id': chat.public_id,
        'display_name': chat.display_name,
        'created_at': utc_iso(chat.created_at),
        'remaining': service.remaining_turns(link, chat.user_turns, _hard_cap()),
        'messages': messages,
    })


@bp.route('/<token>/sessions/<sid>/img/<name>')
def session_image(token, sid, name):
    try:
        link = _api_link(token)
        chat = _api_session(link, sid)
    except service.ChatLinkError:
        abort(404)
    path = service.image_path(chat, name)
    if not path or not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype='image/jpeg', max_age=0)


def _sse(payload) -> str:
    return 'data: ' + json.dumps(payload) + '\n\n'


def _parse_turn(link, cfg, data):
    """``(text, prepared_images)`` for the new user turn, or raise."""
    from app import llm_client
    text_raw = data.get('text')
    text = text_raw.strip()[:service.MAX_TEXT_CHARS] if isinstance(text_raw, str) else ''
    raw_images = data.get('images') if isinstance(data.get('images'), list) else []
    raw_images = [du for du in raw_images if isinstance(du, str) and du]
    if text and not link.allow_text:
        raise service.ChatLinkError('text_not_allowed')
    if raw_images and not link.allow_images:
        raise service.ChatLinkError('images_not_allowed')
    if not text and not raw_images:
        raise service.ChatLinkError('empty_message')
    limit = int(link.max_images_per_turn or 1)
    if len(raw_images) > limit:
        raise service.ChatLinkError('too_many_images', n=limit)
    if raw_images and not cfg.supports_vision:
        raise service.ChatLinkError('endpoint_no_vision_live')
    if sum(len(du) for du in raw_images) * 3 // 4 > service.MAX_TURN_IMAGE_BYTES:
        raise service.ChatLinkError('images_too_large', 413)
    max_dim = int(current_app.config.get('LLM_IMAGE_MAX_DIM', 1600))
    prepared = []
    for du in raw_images:
        try:
            prepared.append(llm_client.prepare_image_from_data_url(du, max_dim))
        except (ValueError, OSError):
            raise service.ChatLinkError('bad_image')
    return text, prepared


@bp.route('/<token>/sessions/<sid>/message', methods=['POST'])
def send_message(token, sid):
    """One user turn, answered as SSE: ``preamble``, ``delta*`` then
    ``done {reply, reply_html, remaining, images}`` or ``error {message}``."""
    from app import llm_client
    now = datetime.utcnow()
    try:
        link = _api_link(token)
        chat = _api_session(link, sid)
        hard_cap = _hard_cap()
        if service.remaining_turns(link, chat.user_turns, hard_cap) <= 0:
            raise service.ChatLinkError('limit_reached', 409)
        cfg = service.load_endpoint(link)
        if cfg is None:
            raise service.ChatLinkError('no_endpoint', 503)
        text, prepared = _parse_turn(link, cfg, request.get_json(silent=True) or {})
        wait = service.rate_limited('message', _ip(), int(current_app.config.get(
            'CHAT_LINKS_RATE_LIMIT_PER_MINUTE') or 10), 60)
        if wait:
            raise service.ChatLinkError('rate_limited', 429, seconds=wait)
        if link.daily_message_cap and service.messages_today(link.id, now) >= link.daily_message_cap:
            raise service.ChatLinkError('daily_cap', 429)
        if not service.acquire_busy(chat.id):
            raise service.ChatLinkError('busy', 409)
    except service.ChatLinkError as exc:
        return _err(exc)

    chat_id, cfg_id = chat.id, cfg.id
    try:
        messages = service.build_messages(service.system_text(link), service.history_for_model(chat),
                                          text, prepared, llm_client._image_block)
    except Exception:
        service.release_busy(chat_id)
        log.exception('chat link %s: could not build the history', link.id)
        return jsonify({'error': _t('Something went wrong. Try again.'), 'code': 'server'}), 500
    max_tokens = link.max_output_tokens or None
    timeout = int(current_app.config.get('LLM_CHAT_TIMEOUT_SECONDS') or 0) or None
    remaining_after = service.remaining_turns(link, chat.user_turns + 1, hard_cap)
    img_url = _image_url(link, chat, '__NAME__')
    msg_failed = _t('The assistant could not reply. Try again.')
    msg_empty = _t('The assistant returned an empty reply. Try again.')
    link_id = link.id
    app = current_app._get_current_object()

    def generate():
        try:
            with app.app_context():
                yield ': stream-start\n\n'
                yield _sse({'type': 'preamble'})
                from app.models import LLMConfig
                endpoint = db.session.get(LLMConfig, cfg_id)
                parts, reasoning = [], []
                try:
                    for evt in llm_client.chat_messages_stream(endpoint, messages, max_tokens=max_tokens,
                                                               timeout=timeout):
                        if evt.get('type') == 'delta':
                            c, r = evt.get('content') or '', evt.get('reasoning') or ''
                            if c:
                                parts.append(c)
                                yield _sse({'type': 'delta', 'content': c})
                            if r:
                                reasoning.append(r)
                        elif evt.get('type') == 'done' and not parts and evt.get('text'):
                            parts.append(evt['text'])
                except Exception as exc:
                    app.logger.warning('chat link %s: LLM call failed: %s', link_id, exc)
                    yield _sse({'type': 'error', 'message': msg_failed})
                    return
                reply = ''.join(parts).strip() or ''.join(reasoning).strip()
                if not reply:
                    yield _sse({'type': 'error', 'message': msg_empty})
                    return
                try:
                    current = db.session.get(ChatLinkSession, chat_id)
                    names = service.record_turn(current, text, prepared, reply, endpoint.model_name,
                                                datetime.utcnow())
                    reply_html = service.render_reply(reply)
                except Exception:
                    db.session.rollback()
                    app.logger.exception('chat link %s: could not store the turn', link_id)
                    yield _sse({'type': 'error', 'message': msg_failed})
                    return
                yield _sse({
                    'type': 'done',
                    'reply': reply,
                    'reply_html': reply_html,
                    'remaining': remaining_after,
                    'images': [img_url.replace('__NAME__', n) for n in names],
                })
        finally:
            service.release_busy(chat_id)

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })
