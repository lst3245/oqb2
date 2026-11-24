"""Chat links (docs/modules/chat-links.md): pre-defined prompt chats shared
by URL. Standalone — nothing else in OQB imports this package except the
blueprint registration in ``create_app()``.

* ``chat_links_admin_bp`` — ``/admin/chat-links``, super admins only.
* ``chat_links_public_bp`` — ``/chat/<token>``, gated per link (public,
  password and / or OQB sign-in) by ``service.link_state``.
"""
from flask import Blueprint

chat_links_admin_bp = Blueprint('chat_links_admin', __name__, url_prefix='/admin/chat-links')
chat_links_public_bp = Blueprint('chat_links_public', __name__, url_prefix='/chat')

from app.chat_links import admin_routes, public_routes  # noqa: E402,F401  (register routes)
