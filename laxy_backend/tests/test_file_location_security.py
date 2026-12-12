import json
import socket
from unittest.mock import patch, MagicMock

from django.test import TestCase, SimpleTestCase
from django.urls import reverse

from ..models import ComputeResource, File, Job
from ..util import assert_public_url, check_redirect_is_public
from .test_views import _create_user_and_login


def _resolves_to(*addresses):
    return lambda host, port, *a, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, port or 0))
        for addr in addresses
    ]


class AssertPublicUrlTest(SimpleTestCase):
    def test_public_host_allowed(self):
        with patch("laxy_backend.util.socket.getaddrinfo", _resolves_to("93.184.215.14")):
            assert_public_url("https://example.com/x")

    def test_internal_hosts_refused(self):
        for addr in ["127.0.0.1", "10.1.2.3", "172.18.0.5", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1", "fe80::1"]:
            with patch("laxy_backend.util.socket.getaddrinfo", _resolves_to(addr)):
                with self.assertRaises(ValueError, msg=addr):
                    assert_public_url("http://some.host/x")

    def test_any_internal_address_refused(self):
        with patch("laxy_backend.util.socket.getaddrinfo", _resolves_to("93.184.215.14", "10.0.0.1")):
            with self.assertRaises(ValueError):
                assert_public_url("http://some.host/x")

    def test_non_http_schemes_refused(self):
        for url in ["file:///etc/passwd", "ftp://example.com/x", "gopher://x/", "http:///nohost"]:
            with self.assertRaises(ValueError, msg=url):
                assert_public_url(url)

    def test_redirect_to_internal_refused(self):
        response = MagicMock(is_redirect=True, url="https://example.com/a")
        response.headers = {"location": "http://169.254.169.254/latest/meta-data/"}
        with patch("laxy_backend.util.socket.getaddrinfo", _resolves_to("169.254.169.254")):
            with self.assertRaises(ValueError):
                check_redirect_is_public(response)


class FileLocationValidationTest(TestCase):
    def setUp(self):
        self.user, self.client = _create_user_and_login(is_superuser=False)
        self.other, _ = _create_user_and_login("other", "otherpass", is_superuser=False)
        self.compute = ComputeResource(
            owner=self.user, host="127.0.0.1", name="default", extra={"base_dir": "/scratch/jobs"}
        )
        self.compute.save()
        self.my_job = Job(owner=self.user, compute_resource=self.compute, params={})
        self.my_job.save()
        self.other_job = Job(owner=self.other, compute_resource=self.compute, params={})
        self.other_job.save()

    def _create(self, location: str):
        return self.client.post(
            reverse("laxy_backend:create_file"),
            data=json.dumps({"location": location, "name": "x.txt", "path": "output"}),
            content_type="application/json",
        )

    def _sftp(self, job_id: str, path: str) -> str:
        return f"laxy+sftp://{self.compute.id}/{job_id}/{path}"

    def test_own_job_location_allowed(self):
        response = self._create(self._sftp(self.my_job.id, "output/x.txt"))
        self.assertEqual(response.status_code, 200, response.content)

    def test_other_users_job_refused(self):
        response = self._create(self._sftp(self.other_job.id, "output/x.txt"))
        self.assertEqual(response.status_code, 400, response.content)

    def test_traversal_refused(self):
        for path in ["output/../../etc/passwd", f"output/../../{self.other_job.id}/output/x.txt"]:
            response = self._create(self._sftp(self.my_job.id, path))
            self.assertEqual(response.status_code, 400, path)

    def test_unsupported_schemes_refused(self):
        for location in ["file:///proc/self/environ", "gopher://example.com/x"]:
            self.assertEqual(self._create(location).status_code, 400, location)

    def test_abs_path_on_compute_refuses_traversal(self):
        f = File(owner=self.user, name="x", path="output")
        with self.assertRaises(ValueError):
            f._abs_path_on_compute(self._sftp(self.my_job.id, "../../etc/passwd"))
        self.assertEqual(
            f._abs_path_on_compute(self._sftp(self.my_job.id, "output/x.txt")),
            f"/scratch/jobs/{self.my_job.id}/output/x.txt",
        )

    def test_file_scheme_confined_to_root(self):
        from django.core.exceptions import SuspiciousFileOperation
        from django.test import override_settings

        with override_settings(FILE_LOCATION_ROOT=None):
            with self.assertRaises(NotImplementedError):
                File(owner=self.user, location="file:///etc/hostname").file
        with override_settings(FILE_LOCATION_ROOT="/tmp"):
            for location in ["file:///etc/hostname", "file:///tmp/../etc/hostname"]:
                with self.assertRaises(SuspiciousFileOperation, msg=location):
                    File(owner=self.user, location=location).file
