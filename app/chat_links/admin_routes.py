"""Super-admin pages for chat links: list, create / edit, enable, new URL,
delete, QR code, saved chats. Every route ``@login_required`` +
``@super_admin_required``; the feature switch answers 404."""
from __future__ import annotations

import io
import logging
import os
from datetime import datetime

from flask import (abort, current_app, flash, redirect, render_template, request, send_file,
                   url_for)
from flask_login import current_user, login_required

from app import db
from app.chat_links import chat_links_admin_bp as bp
from app.chat_links import service
from app.chat_links.messages import error_message
from app.i18n import t as _t
from app.models import ChatLink, ChatLinkSession
from app.utils import super_admin_required, utc_iso

log = logging.getLogger(__name__)


@bp.before_request
def _feature_gate():
    if not current_app.config.get('CHAT_LINKS_ENABLED', True):
        abort(404)


def public_url(link) -> str:
    """Absolute ``/chat/<token>`` URL: ``PUBLIC_ORIGIN`` when set, else the
    host this page was opened on."""
    from app.web_security import public_origin
    base = public_origin() or request.host_url.rstrip('/')
    return base + url_for('chat_links_public.chat_page', token=link.token)


def _load(link_id: int) -> ChatLink:
    link = db.session.get(ChatLink, link_id)
    if link is None:
        abort(404)
    return link


def _status(link, now) -> str:
    if not link.enabled:
        return 'disabled'
    if service.is_expired(link, now):
        return 'expired'
    return 'enabled'


@bp.route('/')
@login_required
@super_admin_required
def index():
    now = datetime.utcnow()
    try:
        service.purge_unsaved(now, current_app.config.get('CHAT_LINKS_UNSAVED_RETENTION_DAYS', 7))
    except Exception:
        db.session.rollback()
        log.exception('chat links: purge of unsaved chats failed')
    links = ChatLink.query.order_by(ChatLink.created_at.desc()).all()
    stats = service.link_stats([l.id for l in links])
    endpoints = {cid: name for cid, name, *_rest in service.endpoint_choices()}
    rows = [{
        'link': l,
        'url': public_url(l),
        'status': _status(l, now),
        'endpoint': endpoints.get(l.llm_config_id),
        'sessions': stats.get(l.id, (0, None))[0],
        'last_used': utc_iso(stats.get(l.id, (0, None))[1]),
        'expires': utc_iso(l.expires_at),
    } for l in links]
    return render_template('chat_links/admin_list.html', rows=rows)


def _render_form(link, form=None, status=200):
    current = link.llm_config_id if link else None
    return render_template(
        'chat_links/admin_edit.html', link=link, form=form,
        endpoints=service.endpoint_choices(include_id=current),
        expires_iso=utc_iso(link.expires_at) if link else None,
        url=public_url(link) if link else None,
        max_images=service.MAX_IMAGES_PER_TURN,
    ), status


def _save(link):
    endpoints = {cid: vision for cid, _n, _m, vision, _e in
                 service.endpoint_choices(include_id=link.llm_config_id if link else None)}
    try:
        values = service.parse_form(request.form, endpoints)
    except service.ChatLinkError as exc:
        flash(error_message(exc), 'danger')
        return _render_form(link, form=request.form, status=400)
    created = link is None
    if created:
        link = ChatLink(token=service.unique_token(), created_by=current_user.id,
                        password_version=0)
        db.session.add(link)
    service.apply_values(link, values)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('chat link save failed')
        flash(_t('Could not save the chat link.'), 'danger')
        return _render_form(None if created else link, form=request.form, status=500)
    flash(_t('Chat link created.') if created else _t('Chat link saved.'), 'success')
    return redirect(url_for('chat_links_admin.edit', link_id=link.id))


@bp.route('/new', methods=['GET', 'POST'])
@login_required
@super_admin_required
def new():
    if request.method == 'POST':
        return _save(None)
    return _render_form(None)


@bp.route('/<int:link_id>/edit', methods=['GET', 'POST'])
@login_required
@super_admin_required
def edit(link_id):
    link = _load(link_id)
    if request.method == 'POST':
        return _save(link)
    return _render_form(link)


@bp.route('/<int:link_id>/toggle', methods=['POST'])
@login_required
@super_admin_required
def toggle(link_id):
    link = _load(link_id)
    link.enabled = not link.enabled
    db.session.commit()
    flash(_t('Chat link turned on.') if link.enabled else _t('Chat link turned off.'), 'success')
    if request.form.get('back') == 'edit':
        return redirect(url_for('chat_links_admin.edit', link_id=link.id))
    return redirect(url_for('chat_links_admin.index'))


@bp.route('/<int:link_id>/regenerate-token', methods=['POST'])
@login_required
@super_admin_required
def regenerate_token(link_id):
    link = _load(link_id)
    link.token = service.unique_token()
    db.session.commit()
    flash(_t('New link created. The old link and QR code no longer work.'), 'success')
    return redirect(url_for('chat_links_admin.edit', link_id=link.id))


@bp.route('/<int:link_id>/delete', methods=['POST'])
@login_required
@super_admin_required
def delete(link_id):
    link = _load(link_id)
    if (request.form.get('confirm') or '').strip() != link.title.strip():
        flash(_t('Type the title exactly to delete this chat link.'), 'danger')
        return redirect(url_for('chat_links_admin.edit', link_id=link.id))
    try:
        service.delete_link(link)
    except Exception:
        db.session.rollback()
        log.exception('chat link delete failed')
        flash(_t('Could not delete the chat link.'), 'danger')
        return redirect(url_for('chat_links_admin.edit', link_id=link_id))
    flash(_t('Chat link deleted.'), 'success')
    return redirect(url_for('chat_links_admin.index'))


def _qr(link, svg: bool):
    import qrcode
    url = public_url(link)
    buf = io.BytesIO()
    if svg:
        from qrcode.image.svg import SvgPathImage
        qrcode.make(url, image_factory=SvgPathImage, border=4).save(buf)
        mimetype, ext = 'image/svg+xml', 'svg'
    else:
        qrcode.make(url, box_size=12, border=4).save(buf, format='PNG')
        mimetype, ext = 'image/png', 'png'
    buf.seek(0)
    name = f'chat-link-{link.id}-qr.{ext}'
    return send_file(buf, mimetype=mimetype, as_attachment=request.args.get('download') == '1',
                     download_name=name, max_age=0)


@bp.route('/<int:link_id>/qr.png')
@login_required
@super_admin_required
def qr_png(link_id):
    return _qr(_load(link_id), svg=False)


@bp.route('/<int:link_id>/qr.svg')
@login_required
@super_admin_required
def qr_svg(link_id):
    return _qr(_load(link_id), svg=True)


@bp.route('/<int:link_id>/sessions')
@login_required
@super_admin_required
def sessions(link_id):
    link = _load(link_id)
    rows = []
    if link.save_chats:
        rows = (ChatLinkSession.query.filter_by(link_id=link.id)
                .filter(ChatLinkSession.purged_at.is_(None))
                .order_by(ChatLinkSession.id.desc()).limit(1000).all())
    from app.models import User
    names = {}
    uids = {r.user_id for r in rows if r.user_id}
    if uids:
        names = {u.id: u.username for u in User.query.filter(User.id.in_(uids))}
    items = [{
        's': r,
        'username': names.get(r.user_id),
        'created': utc_iso(r.created_at),
        'last': utc_iso(r.last_message_at),
    } for r in rows]
    return render_template('chat_links/admin_sessions.html', link=link, items=items)


def _load_session(session_id: int):
    chat = db.session.get(ChatLinkSession, session_id)
    if chat is None or chat.purged_at is not None:
        abort(404)
    link = db.session.get(ChatLink, chat.link_id)
    if link is None or not link.save_chats:
        abort(404)
    return chat, link


@bp.route('/sessions/<int:session_id>')
@login_required
@super_admin_required
def session_view(session_id):
    chat, link = _load_session(session_id)
    username = None
    if chat.user_id:
        from app.models import User
        user = db.session.get(User, chat.user_id)
        username = user.username if user else None
    messages = [{
        'role': m.role,
        'content': m.content,
        'html': service.render_reply(m.content) if m.role == 'assistant' else None,
        'images': [url_for('chat_links_admin.session_image', session_id=chat.id, name=n)
                   for n in service.image_names(m.images)],
        'model': m.model,
        'at': utc_iso(m.created_at),
    } for m in service.history(chat)]
    return render_template('chat_links/admin_session.html', link=link, chat=chat,
                           username=username, messages=messages,
                           created=utc_iso(chat.created_at))


@bp.route('/sessions/<int:session_id>/img/<name>')
@login_required
@super_admin_required
def session_image(session_id, name):
    chat, _link = _load_session(session_id)
    path = service.image_path(chat, name)
    if not path or not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype='image/jpeg', max_age=0)
