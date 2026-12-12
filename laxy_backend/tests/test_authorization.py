import json

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from ..models import (
    AccessToken,
    ComputeResource,
    File,
    Job,
    PipelineRun,
    SampleCart,
)
from .test_views import _create_user_and_login, get_tmp_dir


class CrossUserAuthorizationTest(TestCase):
    """Users can't read, change or reference other users' objects, and share tokens are read-only."""

    def setUp(self):
        self.owner, self.owner_client = _create_user_and_login("owner", "ownerpass", is_superuser=False)
        self.other, self.other_client = _create_user_and_login("other", "otherpass", is_superuser=False)
        ComputeResource.objects.create(
            owner=self.owner,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.cart = SampleCart.objects.create(owner=self.owner, name="cart")
        self.run = PipelineRun.objects.create(owner=self.owner, sample_cart=self.cart, params={})
        self.job = Job(owner=self.owner, params={"pipelinerun_id": self.run.id})
        self.job.save()
        self.fileset = self.job.input_files
        self.file = File.objects.create(
            owner=self.owner, name="a.txt", location="https://example.com/a.txt", fileset=self.fileset
        )
        self.token = AccessToken.objects.create(object_id=self.job.id).token

    def _create_job(self, client, query="", **extra):
        return client.post(
            reverse("laxy_backend:create_job") + query,
            data=json.dumps({"status": "hold", "params": json.dumps({"pipeline": "nf-core-rnaseq", **extra})}),
            content_type="application/json",
        )

    def test_share_token_is_read_only(self):
        anon = APIClient()
        q = f"?access_token={self.token}"
        fs_url = reverse("laxy_backend:fileset", args=[self.fileset.id]) + q
        file_url = reverse("laxy_backend:file", args=[self.file.id]) + q
        self.assertEqual(anon.get(fs_url).status_code, 200)
        self.assertEqual(anon.get(file_url).status_code, 200)
        for url in (fs_url, file_url):
            self.assertIn(anon.delete(url).status_code, (401, 403))
            self.assertIn(
                anon.patch(url, data=json.dumps({"name": "x"}), content_type="application/json").status_code,
                (401, 403),
            )
        self.assertTrue(File.objects.filter(id=self.file.id).exists())

    def test_other_user_cannot_access_owned_objects(self):
        for name, obj in (("fileset", self.fileset), ("samplecart", self.cart), ("pipelinerun", self.run)):
            url = reverse(f"laxy_backend:{name}", args=[obj.id])
            self.assertEqual(self.owner_client.get(url).status_code, 200, name)
            self.assertIn(self.other_client.get(url).status_code, (403, 404), name)
            self.assertIn(self.other_client.delete(url).status_code, (403, 404), name)
        self.assertIn(
            self.other_client.put(
                reverse("laxy_backend:samplecart", args=[self.cart.id]),
                data=json.dumps({"name": "mine", "samples": []}),
                content_type="application/json",
            ).status_code,
            (403, 404),
        )
        self.assertEqual(SampleCart.objects.get(id=self.cart.id).owner, self.owner)

    def test_create_endpoints_reject_other_users_ids(self):
        r = self.other_client.post(
            reverse("laxy_backend:create_pipelinerun"),
            data=json.dumps({"sample_cart": self.cart.id, "params": {}}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400, r.content)

        r = self.other_client.post(
            reverse("laxy_backend:create_file"),
            data=json.dumps({"name": "b.txt", "location": "https://example.com/b.txt", "fileset": self.fileset.id}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400, r.content)

        self.assertEqual(self._create_job(self.other_client, f"?pipeline_run_id={self.run.id}").status_code, 400)
        r = self._create_job(self.other_client, sample_cart={"id": self.cart.id})
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIsNone(SampleCart.objects.get(id=self.cart.id).job)

        r = self.other_client.post(
            reverse("laxy_backend:create_job"),
            data=json.dumps({"status": "hold", "params": "{}", "input_fileset_id": self.fileset.id}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400, r.content)

    def test_job_created_via_api_owns_its_filesets(self):
        r = self._create_job(self.owner_client)
        self.assertEqual(r.status_code, 200, r.content)
        job = Job.objects.get(id=r.data["id"])
        self.assertEqual(job.input_files.owner, self.owner)
        self.assertEqual(job.output_files.owner, self.owner)

    def test_clone_rejects_other_users_pipelinerun(self):
        other_job = Job(owner=self.other, params={"pipelinerun_id": self.run.id})
        other_job.save()
        r = self.other_client.post(reverse("laxy_backend:job_clone", args=[other_job.id]))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PipelineRun.objects.count(), 1)
        self.assertEqual(
            self.owner_client.post(reverse("laxy_backend:job_clone", args=[self.job.id])).status_code, 200
        )

    def test_job_share_token_only_visible_to_owner(self):
        url = reverse("laxy_backend:job_accesstoken", args=[self.job.id])
        self.assertEqual(self.owner_client.get(url).status_code, 204)
        self.assertEqual(self.other_client.get(url).status_code, 403)
        self.assertIn(APIClient().get(url).status_code, (401, 403))
        self.assertEqual(
            self.other_client.get(reverse("laxy_backend:job_accesstoken", args=["nonexistentjobid"])).status_code,
            403,
        )

    def test_backfill_fileset_owner_migration(self):
        from importlib import import_module
        from django.apps import apps

        migration = import_module("laxy_backend.migrations.0030_backfill_fileset_owner")
        FileSet = apps.get_model("laxy_backend", "FileSet")
        FileSet.objects.filter(id__in=[self.job.input_files_id, self.job.output_files_id]).update(owner=None)
        orphan = FileSet.objects.create(name="orphan")
        migration.backfill_fileset_owner(apps, None)
        self.job.refresh_from_db()
        self.assertEqual(self.job.input_files.owner, self.owner)
        self.assertEqual(self.job.output_files.owner, self.owner)
        self.assertIsNone(FileSet.objects.get(id=orphan.id).owner)

    def test_share_token_can_open_cached_degust_session_but_not_force_new(self):
        counts = File.objects.create(
            owner=self.owner,
            name="counts.tsv",
            location="https://example.com/counts.tsv",
            fileset=self.job.output_files,
            metadata={"degust_url": f"{settings.DEGUST_URL}/config.html?code=abc"},
        )
        url = reverse("laxy_backend:send_to_degust", args=[counts.id]) + f"?access_token={self.token}"
        r = APIClient().post(url)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["redirect"], counts.metadata["degust_url"])
        self.assertIn(APIClient().post(url + "&force_new=1").status_code, (401, 403))

    def test_compute_resource_choice_limited_to_top_ranked(self):
        top = ComputeResource.objects.get(name="default")
        top.priority = 10
        top.save()
        low = ComputeResource.objects.create(
            owner=self.owner, host="127.0.0.2", status=ComputeResource.STATUS_ONLINE,
            name="low", priority=1, extra={"base_dir": get_tmp_dir()},
        )
        url = reverse("laxy_backend:create_job")

        def create(client, compute_id):
            body = {"status": "hold", "params": json.dumps({"pipeline": "nf-core-rnaseq"}), "compute_resource": compute_id}
            return client.post(url, data=json.dumps(body), content_type="application/json")

        self.assertEqual(create(self.owner_client, low.id).status_code, 400)
        self.assertEqual(create(self.owner_client, "doesnotexist1234567890").status_code, 400)
        r = create(self.owner_client, top.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Job.objects.get(id=r.json()["id"]).compute_resource_id, top.id)

        admin, admin_client = _create_user_and_login("admin", "adminpass", is_superuser=True)
        r = create(admin_client, low.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Job.objects.get(id=r.json()["id"]).compute_resource_id, low.id)

        job_url = reverse("laxy_backend:job", args=[self.job.id])
        r = self.owner_client.patch(job_url, data=json.dumps({"compute_resource": low.id}), content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(Job.objects.get(id=self.job.id).compute_resource_id)
