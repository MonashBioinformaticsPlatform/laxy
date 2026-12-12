import logging
import json

from django.conf import settings
from social_core.exceptions import AuthForbidden

from ..view_auth import gravatar_url, create_or_get_userprofile

logger = logging.getLogger(__name__)


def auth_allowed(backend, details, response, *args, **kwargs):
    """
    Replaces social_core.pipeline.social_auth.auth_allowed, which lets everyone in
    when no allow-list is configured, and also when the provider returns no email
    (eg a Google login that didn't request the email scope).
    """
    domains = settings.ALLOWED_EMAIL_DOMAINS
    emails = settings.ALLOWED_EMAILS
    if not domains and not emails:
        if settings.DEBUG:
            return
        logger.error(
            "Refusing social login: LAXY_ALLOWED_EMAIL_DOMAINS and LAXY_ALLOWED_EMAILS are empty"
        )
        raise AuthForbidden(backend)

    email = (details.get("email") or "").strip().lower()
    if backend.name.startswith("google") and response.get("email_verified") is not True:
        raise AuthForbidden(backend)
    if "@" not in email:
        raise AuthForbidden(backend)
    if email not in emails and email.rsplit("@", 1)[1] not in domains:
        raise AuthForbidden(backend)


def ensure_user_profile_exists(func):
    def wrapper(*args, **kwargs):
        user = kwargs.get('user', None)
        if user:
            create_or_get_userprofile(user)

        func(*args, **kwargs)

    return wrapper


@ensure_user_profile_exists
def set_social_avatar(backend, strategy, details, response, user=None, *args, **kwargs):
    url = None
    logger.debug("set_social_avatar response data: " + json.dumps(response))
    if backend.name == 'twitter':
        url = response.get('profile_image_url', '').replace('_normal', '')
    if backend.name == 'google-oauth2':
        url = response.get('picture', None)
    if url:
        user.profile.image_url = url
        user.save()
    else:
        user.profile.image_url = gravatar_url(user.email)
        user.save()
