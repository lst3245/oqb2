"""Translated text for ``service.ChatLinkError`` codes (one literal per
``_t`` call so the catalogue coverage test sees every string)."""
from app.i18n import t as _t


def error_message(exc) -> str:
    code = exc.code
    if code == 'title_required':
        return _t('Enter a title.')
    if code == 'title_too_long':
        return _t('Title must be 200 characters or fewer.')
    if code == 'prompt_required':
        return _t('Enter the system prompt.')
    if code == 'prompt_too_long':
        return _t('The system prompt is too long.')
    if code == 'no_input_allowed':
        return _t('Allow text, images or both.')
    if code == 'bad_number':
        return _t('Check the number in "{field}".', field=exc.params.get('field', ''))
    if code == 'bad_expiry':
        return _t('Could not read the expiry date.')
    if code == 'endpoint_required':
        return _t('Choose an LLM endpoint.')
    if code == 'endpoint_no_vision':
        return _t('The chosen LLM endpoint cannot see images. Choose a vision endpoint or turn images off.')
    if code == 'password_too_short':
        return _t('The password must be at least 4 characters.')
    if code == 'not_found':
        return _t('This chat is not available.')
    if code == 'expired':
        return _t('This chat has ended.')
    if code == 'login':
        return _t('Sign in to use this chat.')
    if code == 'password':
        return _t('Enter the password to use this chat.')
    if code == 'session_not_found':
        return _t('This chat could not be found. Start a new chat.')
    if code == 'session_purged':
        return _t('This chat is no longer kept on the server. Start a new chat.')
    if code == 'name_required':
        return _t('Enter your name to start.')
    if code == 'empty_message':
        return _t('Type a message or attach an image.')
    if code == 'text_not_allowed':
        return _t('This chat accepts images only.')
    if code == 'images_not_allowed':
        return _t('This chat does not accept images.')
    if code == 'too_many_images':
        return _t('Attach at most {n} images per message.', n=exc.params.get('n', 0))
    if code == 'images_too_large':
        return _t('The attached images are too large. Send fewer or smaller images.')
    if code == 'bad_image':
        return _t('Could not read an attached image.')
    if code == 'limit_reached':
        return _t('You have used all the replies for this chat.')
    if code == 'daily_cap':
        return _t('This chat has reached its limit for today. Try again tomorrow.')
    if code == 'rate_limited':
        return _t('Too many messages. Wait {seconds} seconds and try again.', seconds=exc.params.get('seconds', 60))
    if code == 'busy':
        return _t('A reply is still being written. Wait for it to finish.')
    if code == 'no_endpoint':
        return _t('This chat is not set up yet. Ask the person who shared it.')
    if code == 'endpoint_no_vision_live':
        return _t("This chat's model cannot see images. Send text only.")
    return _t('Something went wrong. Try again.')
