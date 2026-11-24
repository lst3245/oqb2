"""Pure tests for app/chat_links/service.py (no create_app, no DB).
Spec: docs/modules/chat-links.md."""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from werkzeug.datastructures import MultiDict

from app.chat_links import service as svc

NOW = datetime(2026, 11, 9, 12, 0, 0)


def _link(**kw):
    base = dict(enabled=True, expires_at=None, require_login=False, password_hash=None,
                password_version=0, max_followups=None, system_prompt='Be kind.',
                welcome_message=None)
    base.update(kw)
    return NS(**base)


def _form(**kw):
    base = dict(title='Writing coach', system_prompt='Advise only.', allow_text='1',
                llm_config_id='3', followups_mode='unlimited', enabled='1')
    base.update(kw)
    return MultiDict(base)


def _block(b64, mime):
    return {'type': 'image_url', 'image_url': {'url': f'data:{mime};base64,{b64}'}}


class LinkStateTests(unittest.TestCase):
    def state(self, link, **kw):
        args = dict(authenticated=False, unlocked_version=None, is_super_admin=False)
        args.update(kw)
        return svc.link_state(link, NOW, **args)

    def test_missing_and_disabled_look_the_same(self):
        self.assertEqual(self.state(None), (svc.NOT_FOUND, False))
        self.assertEqual(self.state(_link(enabled=False)), (svc.NOT_FOUND, False))

    def test_expired(self):
        self.assertEqual(self.state(_link(expires_at=NOW)), (svc.EXPIRED, False))
        self.assertEqual(self.state(_link(expires_at=NOW + timedelta(minutes=1))), (svc.AVAILABLE, False))

    def test_public(self):
        self.assertEqual(self.state(_link()), (svc.AVAILABLE, False))

    def test_login_then_password(self):
        link = _link(require_login=True, password_hash='h', password_version=2)
        self.assertEqual(self.state(link)[0], svc.NEEDS_LOGIN)
        self.assertEqual(self.state(link, authenticated=True)[0], svc.NEEDS_PASSWORD)
        self.assertEqual(self.state(link, authenticated=True, unlocked_version=2)[0], svc.AVAILABLE)

    def test_password_change_invalidates_unlock(self):
        link = _link(password_hash='h', password_version=3)
        self.assertEqual(self.state(link, unlocked_version=2)[0], svc.NEEDS_PASSWORD)

    def test_super_admin_preview_skips_password_not_login(self):
        link = _link(enabled=False, password_hash='h', password_version=1)
        self.assertEqual(self.state(link, authenticated=True, is_super_admin=True), (svc.AVAILABLE, True))
        expired = _link(expires_at=NOW - timedelta(days=1))
        self.assertEqual(self.state(expired, authenticated=True, is_super_admin=True), (svc.AVAILABLE, True))


class TurnLimitTests(unittest.TestCase):
    def test_unlimited_uses_hard_cap(self):
        self.assertEqual(svc.allowed_turns(_link(), 50), 50)
        self.assertEqual(svc.remaining_turns(_link(), 49, 50), 1)
        self.assertEqual(svc.remaining_turns(_link(), 60, 50), 0)

    def test_zero_followups_is_one_message(self):
        link = _link(max_followups=0)
        self.assertEqual(svc.allowed_turns(link, 50), 1)
        self.assertEqual(svc.remaining_turns(link, 1, 50), 0)

    def test_followups_never_exceed_hard_cap(self):
        self.assertEqual(svc.allowed_turns(_link(max_followups=3), 50), 4)
        self.assertEqual(svc.allowed_turns(_link(max_followups=99), 10), 10)


class ParseFormTests(unittest.TestCase):
    endpoints = {3: True, 4: False}

    def test_valid(self):
        v = svc.parse_form(_form(allow_images='1', max_images_per_turn='2',
                                 followups_mode='limited', max_followups='2',
                                 expires_at_utc='2026-12-01T04:00:00.000Z', password='abcd'), self.endpoints)
        self.assertEqual(v['title'], 'Writing coach')
        self.assertTrue(v['allow_text'] and v['allow_images'])
        self.assertEqual(v['max_images_per_turn'], 2)
        self.assertEqual(v['max_followups'], 2)
        self.assertEqual(v['expires_at'], datetime(2026, 12, 1, 4, 0, 0))
        self.assertIsNone(v['expires_at'].tzinfo)
        self.assertTrue(v['enabled'])
        self.assertFalse(v['save_chats'])

    def test_unlimited_followups_are_none(self):
        self.assertIsNone(svc.parse_form(_form(max_followups='5'), self.endpoints)['max_followups'])

    def test_refusals(self):
        cases = [
            (dict(title=''), 'title_required'),
            (dict(title='x' * 201), 'title_too_long'),
            (dict(system_prompt='  '), 'prompt_required'),
            (dict(allow_text=''), 'no_input_allowed'),
            (dict(llm_config_id='9'), 'endpoint_required'),
            (dict(llm_config_id='4', allow_images='1'), 'endpoint_no_vision'),
            (dict(max_images_per_turn='7'), 'bad_number'),
            (dict(daily_message_cap='abc'), 'bad_number'),
            (dict(expires_at_utc='tomorrow'), 'bad_expiry'),
            (dict(password='abc'), 'password_too_short'),
        ]
        for overrides, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(svc.ChatLinkError) as ctx:
                    svc.parse_form(_form(**overrides), self.endpoints)
                self.assertEqual(ctx.exception.code, code)

    def test_text_only_endpoint_ok_without_images(self):
        self.assertEqual(svc.parse_form(_form(llm_config_id='4'), self.endpoints)['llm_config_id'], 4)


class PasswordTests(unittest.TestCase):
    def test_new_and_cleared_password_bump_version(self):
        link = NS(password_hash=None, password_version=0)
        svc.apply_values(link, {'title': 't', 'password': 'secret', 'clear_password': False})
        self.assertEqual(link.title, 't')
        self.assertEqual(link.password_version, 1)
        self.assertTrue(svc.check_password(link, 'secret'))
        self.assertFalse(svc.check_password(link, 'wrong'))
        svc.apply_values(link, {'password': '', 'clear_password': False})
        self.assertEqual(link.password_version, 1)
        svc.apply_values(link, {'password': '', 'clear_password': True})
        self.assertIsNone(link.password_hash)
        self.assertEqual(link.password_version, 2)
        self.assertFalse(svc.check_password(link, 'secret'))


class BuildMessagesTests(unittest.TestCase):
    def test_order_and_shapes(self):
        history = [('user', 'Hi', []), ('assistant', 'Hello', [])]
        msgs = svc.build_messages('SYS', history, 'Look', [('b64', 'image/jpeg')], _block)
        self.assertEqual([m['role'] for m in msgs], ['system', 'user', 'assistant', 'user'])
        self.assertEqual(msgs[0]['content'], 'SYS')
        self.assertEqual(msgs[1]['content'], 'Hi')
        self.assertEqual(msgs[3]['content'][0], {'type': 'text', 'text': 'Look'})
        self.assertEqual(msgs[3]['content'][1]['type'], 'image_url')

    def test_old_images_beyond_budget_become_a_note(self):
        old = [('img', 'image/jpeg')] * svc.MAX_IMAGES_IN_CONTEXT
        history = [('user', 'first', [('old', 'image/jpeg')]), ('assistant', 'ok', [])]
        msgs = svc.build_messages('S', history, 'next', old, _block)
        first = msgs[1]['content']
        self.assertEqual(first[-1], {'type': 'text', 'text': svc.OMITTED_IMAGE_NOTE})
        self.assertFalse(any(p.get('type') == 'image_url' for p in first))
        self.assertEqual(sum(p.get('type') == 'image_url' for p in msgs[-1]['content']),
                         svc.MAX_IMAGES_IN_CONTEXT)

    def test_unreadable_image_is_a_note(self):
        msgs = svc.build_messages('S', [('user', '', [None])], 'x', [], _block)
        self.assertEqual(msgs[1]['content'], [{'type': 'text', 'text': svc.OMITTED_IMAGE_NOTE}])

    def test_welcome_goes_into_the_system_text(self):
        text = svc.system_text(_link(system_prompt='Rules.', welcome_message='Send a photo.'))
        self.assertTrue(text.startswith('Rules.'))
        self.assertIn('Send a photo.', text)
        self.assertEqual(svc.system_text(_link(system_prompt='Rules.')), 'Rules.')


class SmallHelperTests(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(len(svc.new_token()), 16)
        self.assertNotEqual(svc.new_token(), svc.new_token())
        self.assertEqual(len(svc.new_session_id()), 24)

    def test_image_names_filter(self):
        good = 'a' * 16 + '.jpg'
        self.assertEqual(svc.image_names('["%s", "../x.jpg", 3]' % good), [good])
        self.assertEqual(svc.image_names('not json'), [])
        self.assertEqual(svc.image_names(None), [])

    def test_busy_slot(self):
        self.assertTrue(svc.acquire_busy(-1))
        self.assertFalse(svc.acquire_busy(-1))
        svc.release_busy(-1)
        self.assertTrue(svc.acquire_busy(-1))
        svc.release_busy(-1)

    def test_rate_limit_buckets(self):
        self.assertEqual(svc.rate_limited('test', 'ip', 2, 60), 0)
        self.assertEqual(svc.rate_limited('test', 'ip', 2, 60), 0)
        self.assertGreater(svc.rate_limited('test', 'ip', 2, 60), 0)
        self.assertEqual(svc.rate_limited('test', 'other', 2, 60), 0)


if __name__ == '__main__':
    unittest.main()
