from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings
from social_core.exceptions import AuthForbidden

from laxy_backend.auth.pipeline import auth_allowed

GOOGLE = SimpleNamespace(name="google-oauth2")
VERIFIED = {"email_verified": True}


@override_settings(
    DEBUG=False, ALLOWED_EMAIL_DOMAINS=["monash.edu"], ALLOWED_EMAILS=["me@gmail.com"]
)
class AuthAllowedTest(SimpleTestCase):
    def assertAllowed(self, email, response=VERIFIED, backend=GOOGLE):
        auth_allowed(backend, {"email": email}, response)

    def assertForbidden(self, email, response=VERIFIED, backend=GOOGLE):
        with self.assertRaises(AuthForbidden):
            auth_allowed(backend, {"email": email}, response)

    def test_allowed(self):
        self.assertAllowed("a@monash.edu")
        self.assertAllowed("A@Monash.EDU")
        self.assertAllowed("me@gmail.com")

    def test_forbidden(self):
        self.assertForbidden("a@gmail.com")
        self.assertForbidden("a@sub.monash.edu")
        self.assertForbidden("a@evilmonash.edu")
        self.assertForbidden("a@monash.edu.evil.com")

    def test_missing_email_forbidden(self):
        self.assertForbidden("")
        self.assertForbidden(None)
        self.assertForbidden("monash.edu")

    def test_unverified_google_email_forbidden(self):
        self.assertForbidden("a@monash.edu", response={})
        self.assertForbidden("a@monash.edu", response={"email_verified": False})
        self.assertForbidden("a@monash.edu", response={"email_verified": "true"})

    @override_settings(ALLOWED_EMAIL_DOMAINS=[], ALLOWED_EMAILS=[])
    def test_empty_allowlist_fails_closed_unless_debug(self):
        self.assertForbidden("a@monash.edu")
        with self.settings(DEBUG=True):
            self.assertAllowed("a@gmail.com")
