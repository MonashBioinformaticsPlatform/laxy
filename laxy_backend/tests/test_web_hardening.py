import logging
import os
import tempfile
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from ..models import AccessToken, File, Job
from .test_views import _create_user_and_login

SANDBOX = "sandbox allow-scripts"


@override_settings(FILE_LOCATION_ROOT=tempfile.gettempdir())
class WebHardeningTest(TestCase):
    def setUp(self):
        self.owner, self.owner_client = _create_user_and_login("owner", "ownerpass", is_superuser=False)
        self.other, self.other_client = _create_user_and_login("other", "otherpass", is_superuser=False)
        self.job = Job(owner=self.owner, params={"params": {}})
        self.job.save()
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.files = {}
        for name, content in (("report.html", b"<script>alert(1)</script>"), ("doc.pdf", b"%PDF-1.4"),
                              ("counts.tsv", b"gene\ta\tb\ng1\t1\t2\n")):
            path = os.path.join(tmpdir.name, name)
            with open(path, "wb") as fh:
                fh.write(content)
            self.files[name] = File.objects.create(
                owner=self.owner, name=name, path=tmpdir.name, location=f"file://{path}",
                fileset=self.job.output_files,
            )

    def test_profile_has_no_tokens(self):
        data = self.owner_client.get(reverse("laxy_backend:user-profile")).json()
        self.assertEqual(data["username"], "owner")
        self.assertFalse({"token", "drf_authtoken"} & set(data))

    def test_inline_file_content_is_sandboxed_except_pdf(self):
        html = self.files["report.html"]
        r = self.owner_client.get(reverse("laxy_backend:file_download", args=[html.id, html.name]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "text/html")
        self.assertTrue(r["Content-Security-Policy"].startswith(SANDBOX))
        r = self.owner_client.get(reverse("laxy_backend:file", args=[html.id]))
        self.assertTrue(r["Content-Security-Policy"].startswith(SANDBOX))
        pdf = self.files["doc.pdf"]
        r = self.owner_client.get(reverse("laxy_backend:file_download", args=[pdf.id, pdf.name]))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Content-Security-Policy", r)

    def test_file_view_checks_permission_before_reading_content(self):
        from ..views import StreamFileMixin

        with mock.patch.object(StreamFileMixin, "_stream_response") as stream:
            r = self.other_client.get(reverse("laxy_backend:file", args=[self.files["report.html"].id]))
        self.assertIn(r.status_code, (403, 404))
        stream.assert_not_called()

    def test_list_views_require_authentication(self):
        anon = APIClient()
        for name in ("list_jobs", "pipelines", "list_eventlogs"):
            self.assertIn(anon.get(reverse(f"laxy_backend:{name}")).status_code, (401, 403), name)
        token = AccessToken.objects.create(object_id=self.job.id).token
        r = anon.get(reverse("laxy_backend:list_eventlogs"), {"object_id": self.job.id, "access_token": token})
        self.assertEqual(r.status_code, 200)

    def test_admin_register_files_trigger_rejects_get(self):
        admin, admin_client = _create_user_and_login("admin", "adminpass", is_superuser=True)
        admin.is_staff = True
        admin.save()
        url = reverse("laxy_backend:task_register_job_files", args=[self.job.id])
        self.assertEqual(admin_client.get(url).status_code, 405)

    def test_cached_degust_url_must_be_on_degust_host(self):
        counts = self.files["counts.tsv"]
        counts.metadata = {"degust_url": "https://evil.example.com/phish"}
        counts.save()
        url = reverse("laxy_backend:send_to_degust", args=[counts.id])
        with mock.patch("laxy_backend.views.requests.post", side_effect=requests.exceptions.ConnectionError):
            r = self.owner_client.post(url)
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn("evil.example.com", r.content.decode())

    def test_tokens_are_redacted_in_logs(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoiYWJjIn0.Sig_nature-123456"
        with self.assertLogs("laxy_backend.test", level="INFO") as logs:
            logging.getLogger("laxy_backend.test").info(
                "result: %s", {"job_auth_header": f"Authorization: Bearer {jwt}",
                               "url": "/api/v1/job/x/?access_token=af4a9c52-1dd7-4c69&x=1"})
        line = logs.output[0]
        self.assertNotIn(jwt, line)
        self.assertIn("<JWT ...123456>", line)
        self.assertIn("access_token=af4a9c...&x=1", line)
