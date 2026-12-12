# from __future__ import absolute_import
from collections import OrderedDict
from datetime import timedelta
from io import BytesIO, StringIO
import unittest
import unittest.mock
import shlex
import os
import random
import time
import codecs
from django.utils import timezone

# from compare import expect, ensure, matcher
import json
import tempfile
from pathlib import Path

import jwt

from django.test import TestCase, override_settings
from django.core.exceptions import ObjectDoesNotExist
from django.test.client import Client
from django.urls import reverse
from rest_framework.test import APIClient, RequestsClient

from laxy_backend import util
from ..util import ordereddicts_to_dicts, laxy_sftp_url
from ..util import reverse_querystring
from ..models import Job, File, FileSet, SampleCart, ComputeResource, AccessToken, job_path_on_compute
from ..jwt_helpers import (
    get_jwt_user_header_dict,
    make_jwt_header_dict,
    create_jwt_user_token,
)

# from ..models import User
from django.contrib.auth import get_user_model
from laxy_backend.views import add_sanitized_names_to_samplecart_json

tests_path = os.path.dirname(os.path.abspath(__file__))

User = get_user_model()


def get_tmp_dir():
    dir = os.path.join(tempfile.gettempdir(), util.generate_uuid())
    os.makedirs(dir, exist_ok=True)
    return dir


def _create_user_and_login(username="testuser", password="testpass", is_superuser=True):
    admin_user = User.objects.create_user(username, "", password)
    admin_user.is_superuser = is_superuser
    admin_user.save()

    client = APIClient(HTTP_CONTENT_TYPE="application/json")
    client.login(username=username, password=password)
    return (admin_user, client)


@override_settings(FILE_LOCATION_ROOT=tempfile.gettempdir())
class FileViewTest(TestCase):
    def setUp(self):
        user, user_client = _create_user_and_login(
            "user1", "userpass1", is_superuser=False
        )
        self.user = user
        self.user_client = user_client

        self.file_a = File(
            owner=self.user,
            # no name to test File.name() property serialization
            # name="file_a",
            location="file:///tmp/file_a",
        )
        self.file_b = File(
            owner=self.user, name="file_b", location="file:///tmp/file_b"
        )
        self.file_a.save()
        self.file_b.save()

        self.file_on_disk_content = b"test data\nline 2\n"
        self.file_on_disk_b64md5 = "nROVtwU1zae3eOK/dZyRZw=="
        self.job_dir = os.path.join(tempfile.gettempdir(), util.generate_uuid())
        self.job_output_dir = os.path.join(self.job_dir, "output")
        os.makedirs(self.job_output_dir, exist_ok=True)
        fd, fpath = tempfile.mkstemp(dir=self.job_output_dir)
        os.write(fd, self.file_on_disk_content)
        os.close(fd)

        self.file_on_disk = File(
            location=f"file://{fpath}",
            name=Path(fpath).name,
            path=Path(fpath).parent,
            checksum="md5:9d1395b70535cda7b778e2bf759c9167",
            type_tags=["text", "test"],
            owner_id=self.user.id,
        )
        self.file_on_disk.save()

    def tearDown(self):
        self.user.delete()
        self.file_a.delete()
        self.file_b.delete()
        self.file_on_disk.delete()

    def test_create_file(self):
        job_json = {
            "location": "http://example.com/file_examp.txt",
            "checksum": "xxh64:c70492d07ce72425",
            "metadata": {"tags": ["text", "interesting"]},
        }

        response = self.user_client.post(
            reverse("laxy_backend:create_file"),
            data=job_json,
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        file_id = response.data.get("id")
        new_file = File.objects.get(id=file_id)
        self.assertEqual(new_file.location, "http://example.com/file_examp.txt")
        # Note how the name get's automatically assigned based on the URL
        # (if possible)
        self.assertEqual(new_file.name, "file_examp.txt")
        self.assertEqual(new_file.checksum, "xxh64:c70492d07ce72425")
        self.assertEqual(new_file.owner, self.user)
        self.assertDictEqual(new_file.metadata, {"tags": ["text", "interesting"]})

    def test_create_file_with_scheme_file_rejected(self):
        response = self.user_client.post(
            reverse("laxy_backend:create_file"),
            data=json.dumps({"location": "file:///tmp/file_on_disk.txt"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_get_file_unauthenticated(self):
        client = APIClient()
        response = client.get(
            reverse("laxy_backend:file", args=[self.file_a.uuid()]),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_get_file(self):
        response = self.user_client.get(
            reverse("laxy_backend:file", args=[self.file_a.uuid()]),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        json_data = response.data
        self.assertEqual(json_data.get("id"), self.file_a.id)
        self.assertEqual(json_data.get("location"), "file:///tmp/file_a")
        self.assertEqual(json_data.get("checksum"), None)
        self.assertEqual(json_data.get("metadata"), {})

    def test_update_file_checksum(self):
        new_checksum = "md5:cbda22bcb41ab0151b438589aa4637e2"
        response = self.user_client.patch(
            reverse("laxy_backend:file", args=[self.file_a.uuid()]),
            data=json.dumps({"checksum": new_checksum}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 204)

        updated_file = File.objects.get(id=self.file_a.id)
        self.assertEqual(updated_file.checksum, new_checksum)

    def test_update_file_id_attempt(self):
        new_id = "some_UUID_string"
        response = self.user_client.patch(
            reverse("laxy_backend:file", args=[self.file_a.uuid()]),
            data=json.dumps({"id": new_id}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)

    def test_create_patch_file_metadata_RFC7386(self):
        file_c = File(
            owner=self.user,
            name="file_RFC7386",
            path="tmp",
            location="file:///tmp/file_RFC7386",
            metadata={"tags": ["A", "B"], "size": 3142},
        )
        file_c.save()

        original_metdata = dict(file_c.metadata)
        patch = json.loads('{"size": null, "tags": ["D"]}')
        response = self.user_client.patch(
            reverse("laxy_backend:file", args=[file_c.id]),
            data=json.dumps({"metadata": patch}),
            content_type="application/merge-patch+json",
        )

        self.assertEqual(response.status_code, 204)

        obj = File.objects.get(name="file_RFC7386")
        self.assertDictEqual(obj.metadata, {"tags": ["D"]})

    def test_create_patch_file_metadata_RFC6902(self):
        file_c = File(
            owner=self.user,
            name="file_RFC6902",
            path="tmp",
            location="file:///tmp/file_RFC6902",
            metadata={"tags": ["A", "B"], "size": 3142},
        )
        file_c.save()

        patch = json.loads('[{ "op": "add", "path": "/tags/2", "value": "C" }]')
        response = self.user_client.patch(
            reverse("laxy_backend:file", args=[file_c.id]),
            data=json.dumps({"metadata": patch}),
            content_type="application/json-patch+json",
        )

        self.assertEqual(response.status_code, 204)

        obj = File.objects.get(name="file_RFC6902")
        self.assertDictEqual(obj.metadata, {"size": 3142, "tags": ["A", "B", "C"]})

    def test_file_view_octet_stream(self):
        response = self.user_client.get(
            reverse("laxy_backend:file", args=[self.file_on_disk.uuid()]),
            content_type="application/octet-stream",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["content-disposition"], f"inline")
        self.assertEqual(response["digest"], f"MD5={self.file_on_disk_b64md5}")

        content = b"".join([chunk for chunk in response.streaming_content])
        self.assertEqual(content, self.file_on_disk_content)

    def test_file_download_octet_stream(self):
        url = reverse("laxy_backend:file", args=[self.file_on_disk.uuid()])
        response = self.user_client.get(
            f"{url}?download", content_type="application/octet-stream"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["content-disposition"],
            f'attachment; filename="{self.file_on_disk.name}"',
        )
        self.assertEqual(response["digest"], f"MD5={self.file_on_disk_b64md5}")

        content = b"".join([chunk for chunk in response.streaming_content])
        self.assertEqual(content, self.file_on_disk_content)

    def test_file_view_content(self):
        url = reverse(
            "laxy_backend:file_download",
            args=[self.file_on_disk.uuid(), self.file_on_disk.name],
        )
        response = self.user_client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["content-disposition"], f"inline")
        self.assertEqual(response["digest"], f"MD5={self.file_on_disk_b64md5}")

        content = b"".join([chunk for chunk in response.streaming_content])
        self.assertEqual(content, self.file_on_disk_content)

    def test_file_download_content(self):
        url = reverse(
            "laxy_backend:file_download",
            args=[self.file_on_disk.uuid(), self.file_on_disk.name],
        )
        response = self.user_client.get(f"{url}?download")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["content-disposition"],
            f'attachment; filename="{self.file_on_disk.name}"',
        )
        self.assertEqual(response["digest"], f"MD5={self.file_on_disk_b64md5}")

        content = b"".join([chunk for chunk in response.streaming_content])
        self.assertEqual(content, self.file_on_disk_content)

    def test_job_file_download_content(self):
        compute = ComputeResource(
            host="localhost", status="online", owner=self.user, disposable=False
        )
        compute.save()

        input_files = FileSet()
        input_files.save()
        output_files = FileSet()
        output_files.add(self.file_on_disk)
        output_files.save()

        job = Job(
            input_files=input_files,
            output_files=output_files,
            owner=self.user,
            compute_resource=compute,
        )
        job.save()

        url = reverse(
            "laxy_backend:job_file", args=[job.id, f"{self.file_on_disk.full_path}"]
        )
        response = self.user_client.get(f"{url}?download")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["content-disposition"],
            f'attachment; filename="{self.file_on_disk.name}"',
        )
        self.assertEqual(response["digest"], f"MD5={self.file_on_disk_b64md5}")

        content = b"".join([chunk for chunk in response.streaming_content])
        self.assertEqual(content, self.file_on_disk_content)

    def test_job_file_put(self):
        compute = ComputeResource(
            host="localhost", status="online", owner=self.user, disposable=False
        )
        compute.save()

        input_files = FileSet()
        input_files.save()
        output_files = FileSet()
        output_files.save()

        job = Job(
            input_files=input_files,
            output_files=output_files,
            owner=self.user,
            compute_resource=compute,
        )
        job.save()

        # On a compute node, we only specify the path relative to the
        # job directory.
        frelpath = Path(self.file_on_disk.full_path).relative_to(self.job_dir)
        url = reverse("laxy_backend:job_file", args=[job.id, frelpath])
        response = self.user_client.put(
            url,
            data=json.dumps(
                {  # no location field, will be generated by server
                    "checksum": self.file_on_disk.checksum_hash,
                    "metadata": {},
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201, response.content)
        f_obj = File.objects.get(id=response.data.get("id"))
        laxified_url = laxy_sftp_url(job, path=str(frelpath))
        self.assertEqual(f_obj.location, laxified_url)
        job = Job.objects.get(id=job.id)
        self.assertEqual(f_obj, job.output_files.get_files().first())

        # A second PUT should replace the File record generated in the previous
        # request.
        response = self.user_client.put(
            url,
            data=json.dumps(
                {"checksum": self.file_on_disk.checksum_hash, "metadata": {}}
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        job = Job.objects.get(id=job.id)
        self.assertEqual(laxified_url, job.output_files.get_files().first().location)


class JobViewTest(TestCase):
    def setUp(self):
        admin_user, authenticated_client = _create_user_and_login()
        self.admin_user = admin_user
        self.admin_authenticated_client = authenticated_client

        self.compute = ComputeResource(
            owner=self.admin_user,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.compute.save()

        self.admin_job = Job(owner=admin_user, params='{"bla":"foo"}')
        self.admin_job.save()

        self.job_to_cancel = Job(owner=admin_user, params='{"bla2":"foo"}')
        self.job_to_cancel.save()

        user, user_client = _create_user_and_login(
            "user1", "userpass1", is_superuser=False
        )
        self.user = user
        self.user_client = user_client

        self.user_job = Job(owner=user, params='{"bing":"bang"}')
        self.user_job.save()

        self.job_with_compute = Job(
            owner=user, params='{"bing":"bang"}', compute_resource=self.compute
        )
        self.job_with_compute.save()

    def tearDown(self):
        self.admin_job.delete()
        self.admin_user.delete()

    def test_unauthenticated_access(self):
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        response = client.get(reverse("laxy_backend:job", args=[self.admin_job.uuid()]))
        self.assertEqual(response.status_code, 401)

        response = client.patch(
            reverse("laxy_backend:job", args=[self.admin_job.uuid()]),
            data={"status": Job.STATUS_COMPLETE},
            format="json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.admin_job.status, Job.STATUS_CREATED)

    def test_admin_authenticated_access(self):
        response = self.admin_authenticated_client.get(
            reverse("laxy_backend:job", args=[self.admin_job.uuid()])
        )
        self.assertEqual(response.status_code, 200)

    def test_admin_authenticated_patch(self):
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.admin_job.uuid()]),
            data=json.dumps({"status": Job.STATUS_COMPLETE}),
            content_type="application/json",
        )

        # we need to re-get the job to see the changes made by the request
        j = Job.objects.get(id=self.admin_job.id)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(j.status, Job.STATUS_COMPLETE)

    def test_patch_cancel_job(self):
        # set job status as cancelled
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.job_to_cancel.uuid()]),
            data=json.dumps({"status": Job.STATUS_CANCELLED}),
            content_type="application/json",
        )

        # we need to re-get the job to see the changes made by the request
        j = Job.objects.get(id=self.job_to_cancel.id)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(j.status, Job.STATUS_CANCELLED)
        self.assertNotEqual(j.expiry_time, None)

        # try changing the status of a cancelled job (it shouldn't change)
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.job_to_cancel.uuid()]),
            data=json.dumps({"status": Job.STATUS_FAILED, "exit_code": 1}),
            content_type="application/json",
        )

        j = Job.objects.get(id=self.job_to_cancel.id)
        self.assertEqual(response.status_code, 204)
        # unchanged, even though we attempted to set it to FAILED
        self.assertEqual(j.status, Job.STATUS_CANCELLED)
        self.assertNotEqual(j.expiry_time, None)

    def test_patch_exit_code(self):

        # set only exit_code, status gets set automatically
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.admin_job.uuid()]),
            data=json.dumps({"exit_code": 0}),
            content_type="application/json",
        )

        j = Job.objects.get(id=self.admin_job.id)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(j.status, Job.STATUS_COMPLETE)
        self.assertEqual(j.exit_code, 0)
        self.assertNotEqual(j.expiry_time, None)
        self.assertGreater(j.expiry_time, timezone.now())

        # set only non-zero exit_code, status gets set to failed automatically
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.admin_job.uuid()]),
            data=json.dumps({"exit_code": 1}),
            content_type="application/json",
        )

        j = Job.objects.get(id=self.admin_job.id)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(j.status, Job.STATUS_FAILED)
        self.assertEqual(j.exit_code, 1)
        self.assertNotEqual(j.expiry_time, None)
        self.assertGreater(j.expiry_time, timezone.now())

    def test_patch_compute_resource(self):
        other_compute = ComputeResource(
            owner=self.admin_user,
            host="127.0.0.2",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="other",
            extra={"base_dir": get_tmp_dir()},
        )
        other_compute.save()

        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.job_with_compute.uuid()]),
            data=json.dumps({"compute_resource": other_compute.id}),
            content_type="application/json",
        )

        j = Job.objects.get(id=self.job_with_compute.id)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(j.compute_resource_id, other_compute.id)

        # clearing compute_resource via PATCH should also work
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.job_with_compute.uuid()]),
            data=json.dumps({"compute_resource": None}),
            content_type="application/json",
        )

        j = Job.objects.get(id=self.job_with_compute.id)
        self.assertEqual(response.status_code, 204)
        self.assertIsNone(j.compute_resource_id)

        # a non-existent compute_resource id should be a clean validation
        # error, not an unhandled exception
        response = self.admin_authenticated_client.patch(
            reverse("laxy_backend:job", args=[self.job_with_compute.uuid()]),
            data=json.dumps({"compute_resource": "doesnotexist12345678910"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_verify_jwt_token(self):
        token = create_jwt_user_token("testuser")[0]
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        response = client.post(
            reverse("laxy_backend:jwt-verify-token"),
            data={"token": token},
            format="json",
        )
        self.assertEqual(response.status_code, 200)

    @unittest.skip("Feature not implemented")
    def test_jwt_object_level_access(self):
        # TODO: This intention of this feature is that
        #       a JWT encodes the id and ContentType of an object
        #       (eg, a Job UUID and ContentType 'job'), but no
        #       specific user. The bearer of the token can modify the
        #       named object (until the token expires).
        #
        #       The goal is to allow remote compute resources to make /job/
        #       API calls to modify only the job they have been given access
        #       to. The alternative would be to do this via /event/ API call,
        #       possibily using the JWT as the secret (and encoding
        #       Authorization to modify a target object as a side effect).
        from ..jwt_helpers import create_object_access_jwt

        jwt_header = make_jwt_header_dict(create_object_access_jwt(self.user_job))
        # jwt_header = {'HTTP_AUTHORIZATION': jwt_header['Authorization']}
        # jwt_client = Client()

        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        client.credentials(HTTP_AUTHORIZATION=jwt_header["Authorization"])

        response = client.get(
            reverse("laxy_backend:job", args=[self.user_job.uuid()]), format="json"
        )
        self.assertEqual(response.status_code, 200)

        response = client.patch(
            reverse("laxy_backend:job", args=[self.user_job.uuid()]),
            {"status": Job.STATUS_COMPLETE},
            format="json",
        )
        self.assertEqual(response.status_code, 204)

        response = client.patch(
            reverse("laxy_backend:job", args=[self.admin_job.uuid()]),
            {"status": Job.STATUS_COMPLETE},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

        client.credentials(HTTP_AUTHORIZATION="Bearer __invalid_jwt__")
        with self.assertRaises(jwt.exceptions.DecodeError):
            response = client.patch(
                reverse("laxy_backend:job", args=[self.admin_job.uuid()]),
                {"status": Job.STATUS_COMPLETE},
                format="json",
            )

    def test_jwt_auth_access(self):
        jwt_header = get_jwt_user_header_dict("user1")
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        client.credentials(HTTP_AUTHORIZATION=jwt_header["Authorization"])
        url = reverse("laxy_backend:job", args=[self.user_job.uuid()])
        response = client.get(url, format="json")
        self.assertEqual(response.status_code, 200)

    def test_jwt_auth_access_user_attempt_unowned(self):
        jwt_header = get_jwt_user_header_dict("user1")
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        client.credentials(HTTP_AUTHORIZATION=jwt_header["Authorization"])
        # Attempt access to job owned by admin
        url = reverse("laxy_backend:job", args=[self.admin_job.uuid()])
        response = client.get(url, format="json")
        self.assertEqual(response.status_code, 404)

    def test_jwt_auth_access_non_existant_user(self):
        with self.assertRaises(User.DoesNotExist):
            jwt_header = get_jwt_user_header_dict("easterbunny")

    @unittest.skip("JobSerializer functionality incomplete")
    def test_jobserializer(self):
        raise NotImplementedError()
        # The JobSerializer should:
        # * allow either an array of file objects via input_files OR an existing
        #   input_fileset_id, but not both.
        # * when specifying an input_fileset_id, a non-empty input_files
        #   value should raise an error (ValidationError).
        # * when specifying input_files, also setting input_fileset_id
        #   should raise an error (ValidationError).
        # * when input_fileset_id is not specified, a new fileset containing the
        #   is files in input_files should be created.
        # * file objects specified in input_files should have only the id set,
        #   OR only other fields set (name, checksum, location). If both id and
        #   another field are set, an error should be raised (ValidationError).
        # * file objects specified by id only must exist in the database
        # * file objects specified without an id, but with other fields
        #   (name, checksum, location) should be created.

    def test_job_files_from_csv(self):
        csv = [
            b"checksum,filepath,metadata,type_tags\n",
            b'md5:7d9960c77b363e2c2f41b77733cf57d4,input/some_dir/table.txt,{},"text,csv,google-sheets"\n',
            b"md5:d0cfb796d371b0182cd39d589b1c1ce3,input/some_dir/sample1_R2.fastq.gz,{},fastq\n",
            b"md5:a97e04b6d1a0be20fcd77ba164b1206f,input/some_dir/sample2_R2.fastq.gz,{},fastq\n",
            b'md5:7c9f22c433ae679f0d82b12b9a71f5d3,output/sample2/alignments/sample2.bam,{"some": "metdatas"},"bam ,alignment, bam.sorted, jbrowse"\n',
            b'md5:e57ea180602b69ab03605dad86166fa7,output/sample2/alignments/sample2.bai,{},"bai,jbrowse"\n',
        ]
        csv = b"".join(csv)

        client = Client()
        login_url = reverse("laxy_backend:api_login")
        response = client.post(
            login_url, {"username": self.user.username, "password": "userpass1"}
        )

        # client = APIClient(HTTP_CONTENT_TYPE='text/csv')
        # client.force_authenticate(self.user.username)
        url = reverse("laxy_backend:job_file_bulk", args=[self.job_with_compute.id])
        response = client.post(url, data=csv, content_type="text/csv; charset=utf-8")
        self.assertEqual(response.status_code, 200)
        job = Job.objects.get(id=self.job_with_compute.id)
        self.assertEqual(job.input_files.files.count(), 3)
        self.assertEqual(job.output_files.files.count(), 2)
        self.assertListEqual(
            sorted([c.checksum for c in job.input_files.get_files()]),
            sorted(
                [
                    "md5:7d9960c77b363e2c2f41b77733cf57d4",
                    "md5:d0cfb796d371b0182cd39d589b1c1ce3",
                    "md5:a97e04b6d1a0be20fcd77ba164b1206f",
                ]
            ),
        )
        # FileSet.get_files() returns sorted by path/name, so the second file
        # is 'sample2_R2.fastq.gz'.
        s2_r2 = job.input_files.get_files()[1]
        self.assertEqual(s2_r2.name, "sample2_R2.fastq.gz")
        self.assertEqual(s2_r2.path, "input/some_dir")
        self.assertListEqual(
            job.output_files.get_files()[0].type_tags, ["bai", "jbrowse"]
        )

    def test_job_files_from_csv_with_location(self):
        csv = [
            b"checksum,filepath,location,metadata,type_tags\n",
            b'md5:f38d1191da1380c7aea5f6e800f05a68,input/SRR5963436_1.fastq.gz,ftp://ftp.sra.ebi.ac.uk/vol1/fastq/SRR596/006/SRR5963436/SRR5963436_1.fastq.gz,{},"fastq,ena"\n',
        ]
        csv = b"".join(csv)

        client = Client()
        login_url = reverse("laxy_backend:api_login")
        response = client.post(
            login_url, {"username": self.user.username, "password": "userpass1"}
        )

        # client = APIClient(HTTP_CONTENT_TYPE='text/csv')
        # client.force_authenticate(self.user.username)
        url = reverse("laxy_backend:job_file_bulk", args=[self.job_with_compute.id])
        response = client.post(url, data=csv, content_type="text/csv; charset=utf-8")
        self.assertEqual(response.status_code, 200)
        job = Job.objects.get(id=self.job_with_compute.id)
        self.assertEqual(job.input_files.files.count(), 1)
        self.assertEqual(job.output_files.files.count(), 0)
        self.assertListEqual(
            [c.location for c in job.input_files.get_files()],
            [
                "ftp://ftp.sra.ebi.ac.uk/vol1/fastq/SRR596/006/SRR5963436/SRR5963436_1.fastq.gz"
            ],
        )
        f_one = job.input_files.get_files()[0]
        self.assertEqual(f_one.name, "SRR5963436_1.fastq.gz")
        self.assertEqual(f_one.path, "input")
        self.assertListEqual(job.input_files.get_files()[0].type_tags, ["fastq", "ena"])

    def test_add_sanitized_filenames(self):
        jsonstr = """{"id": "lTKTI4LU2A8u75Nx33UBc", "name": "Sample set created on 2020-07-02T09:28:57.197356", "owner": "3n0KJX6w5XBqIlbmgJeAKK", 
         "samples": [{"name": "I'm an ugly [#2] (L002_1) sample-NAME__r1", 
                      "files": [
                        {"R1": {"name": "I'm an ugly [#2] (L002_1) sample-NAME__r1_R1.fastq.gz", "tags": [], 
                                "location": "https://bioinformatics.erc.monash.edu/home/andrewperry/test/sample_data2/nasty%20dir%20with%20%23%20...%20spaces%20!/I'm%20an%20ugly%20%5b%232%5d%20(L002_1)%20sample-NAME__r1_R1.fastq.gz"}, 
                         "R2": {"name": "I'm an ugly [#2] (L002_1) sample-NAME__r1_R2.fastq.gz", "tags": [], 
                                "location": "https://bioinformatics.erc.monash.edu/home/andrewperry/test/sample_data2/nasty%20dir%20with%20%23%20...%20spaces%20!/I'm%20an%20ugly%20%5b%232%5d%20(L002_1)%20sample-NAME__r1_R2.fastq.gz"}
                        }
                      ]}
                    ]
        }
        """
        orig_params = json.loads(jsonstr)
        with_sane_names = add_sanitized_names_to_samplecart_json(orig_params)

        self.assertEqual(
            with_sane_names["samples"][0]["files"][0]["R1"]["sanitized_filename"],
            "Im_an_ugly_2_L002_1_sample-NAME__r1_R1.fastq.gz",
        )
        self.assertEqual(
            with_sane_names["samples"][0]["files"][0]["R2"]["sanitized_filename"],
            "Im_an_ugly_2_L002_1_sample-NAME__r1_R2.fastq.gz",
        )

        self.assertEqual(
            with_sane_names["samples"][0]["sanitized_name"],
            "Im_an_ugly_2_L002_1_sample-NAME__r1",
        )

    def test_add_sanitized_filenames_accepts_url_strings(self):
        cart = {
            "samples": [
                {
                    "name": "sample",
                    "files": [
                        {
                            "R1": "ftp://example.com/reads/sample_R1.fastq.gz",
                            "R2": "ftp://example.com/reads/sample_R2.fastq.gz",
                        }
                    ],
                }
            ]
        }
        with_sane_names = add_sanitized_names_to_samplecart_json(cart)
        r1 = with_sane_names["samples"][0]["files"][0]["R1"]
        self.assertEqual(r1["location"], "ftp://example.com/reads/sample_R1.fastq.gz")
        self.assertEqual(r1["sanitized_filename"], "sample_R1.fastq.gz")
        self.assertEqual(
            with_sane_names["samples"][0]["files"][0]["R2"]["sanitized_filename"],
            "sample_R2.fastq.gz",
        )


class SampleCartViewTest(TestCase):
    def setUp(self):
        # admin_user, authenticated_client = _create_user_and_login()
        # self.admin_user = admin_user
        # self.admin_authenticated_client = authenticated_client

        self.username, self.password = ("user1", "userpass1")
        user, user_json_client = _create_user_and_login(
            self.username, self.password, is_superuser=False
        )
        self.user = user
        self.user_json_client = user_json_client

        self.csv_text = """SampleA,ftp://ftp.example.com/pub/bla_lane1_R1.fastq.gz,ftp://ftp.example.com/pub/bla_lane1_R2.fastq.gz
SampleA, ftp://ftp.example.com/pub/bla_lane2_R1.fastq.gz, ftp://ftp.example.com/pub/bla_lane2_R2.fastq.gz
SampleB,ftp://ftp.example.com/pub/bla2_R1_001.fastq.gz,ftp://ftp.example.com/pub/bla2_R2_001.fastq.gz
       ,ftp://ftp.example.com/pub/bla2_R1_002.fastq.gz,ftp://ftp.example.com/pub/bla2_R2_002.fastq.gz
SampleC,ftp://ftp.example.com/pub/foo2_lane4_1.fastq.gz,ftp://ftp.example.com/pub/foo2_lane4_2.fastq.gz
SampleC,ftp://ftp.example.com/pub/foo2_lane5_1.fastq.gz,ftp://ftp.example.com/pub/foo2_lane5_2.fastq.gz

"""
        # Text beginning with a byte order mark (BOM) `\ufeff`, sometimes seen in the wild for
        # specific Unicode encodings or UTF-8 from Windows Notepad.
        # Equivalent to prepending `\ufeff` (codecs.BOM_UTF8) is this:
        self.csv_text_with_bom_utf8 = self.csv_text.encode("utf-8-sig")

        self.sample_list = [
            {
                "name": "SampleA",
                "files": [
                    OrderedDict(
                        R1={
                            "location": "ftp://ftp.example.com/pub/bla_lane1_R1.fastq.gz",
                            "name": "bla_lane1_R1.fastq.gz",
                        },
                        R2={
                            "location": "ftp://ftp.example.com/pub/bla_lane1_R2.fastq.gz",
                            "name": "bla_lane1_R2.fastq.gz",
                        },
                    ),
                    OrderedDict(
                        R1={
                            "location": "ftp://ftp.example.com/pub/bla_lane2_R1.fastq.gz",
                            "name": "bla_lane2_R1.fastq.gz",
                        },
                        R2={
                            "location": "ftp://ftp.example.com/pub/bla_lane2_R2.fastq.gz",
                            "name": "bla_lane2_R2.fastq.gz",
                        },
                    ),
                ],
            },
            {
                "name": "SampleB",
                "files": [
                    OrderedDict(
                        R1={
                            "location": "ftp://ftp.example.com/pub/bla2_R1_001.fastq.gz",
                            "name": "bla2_R1_001.fastq.gz",
                        },
                        R2={
                            "location": "ftp://ftp.example.com/pub/bla2_R2_001.fastq.gz",
                            "name": "bla2_R2_001.fastq.gz",
                        },
                    ),
                    OrderedDict(
                        R1={
                            "location": "ftp://ftp.example.com/pub/bla2_R1_002.fastq.gz",
                            "name": "bla2_R1_002.fastq.gz",
                        },
                        R2={
                            "location": "ftp://ftp.example.com/pub/bla2_R2_002.fastq.gz",
                            "name": "bla2_R2_002.fastq.gz",
                        },
                    ),
                ],
            },
            {
                "name": "SampleC",
                "files": [
                    OrderedDict(
                        R1={
                            "location": "ftp://ftp.example.com/pub/foo2_lane4_1.fastq.gz",
                            "name": "foo2_lane4_1.fastq.gz",
                        },
                        R2={
                            "location": "ftp://ftp.example.com/pub/foo2_lane4_2.fastq.gz",
                            "name": "foo2_lane4_2.fastq.gz",
                        },
                    ),
                    OrderedDict(
                        R1={
                            "location": "ftp://ftp.example.com/pub/foo2_lane5_1.fastq.gz",
                            "name": "foo2_lane5_1.fastq.gz",
                        },
                        R2={
                            "location": "ftp://ftp.example.com/pub/foo2_lane5_2.fastq.gz",
                            "name": "foo2_lane5_2.fastq.gz",
                        },
                    ),
                ],
            },
        ]

    def tearDown(self):
        pass

    def test_create_with_csv(self):
        client = APIClient(HTTP_CONTENT_TYPE="multipart/form-data")
        # client = APIClient(HTTP_CONTENT_TYPE="text/csv")
        client.login(username=self.username, password=self.password)
        # response = client.post(reverse("laxy_backend:create_samplecart"),
        #                         data=self.csv_text, content_type="text/csv; charset=utf-8")
        response = client.post(
            reverse("laxy_backend:create_samplecart"),
            data={"name": "somefile.csv", "file": StringIO(self.csv_text)},
        )

        self.assertEqual(response.status_code, 200)
        cart_id = response.data.get("id")
        self.assertEqual(response.data.get("samples"), self.sample_list)

    def test_create_with_csv_bom_utf8(self):
        client = APIClient(HTTP_CONTENT_TYPE="multipart/form-data")

        client.login(username=self.username, password=self.password)

        response = client.post(
            reverse("laxy_backend:create_samplecart"),
            data={"name": "somefile.csv", "file": BytesIO(self.csv_text_with_bom_utf8)},
        )

        self.assertEqual(response.status_code, 200)
        cart_id = response.data.get("id")
        self.assertEqual(response.data.get("samples"), self.sample_list)

    def test_create_with_csv_bom_utf8__contenttype_text_csv(self):
        client = APIClient(HTTP_CONTENT_TYPE="text/csv")
        client.login(username=self.username, password=self.password)
        response = client.post(
            reverse("laxy_backend:create_samplecart"),
            data=self.csv_text_with_bom_utf8,
            # We CANNOT use charset=utf-8 here since the csv_text_with_bom_utf8
            # bytes will be decoded (by APIClient ?) as utf-8 before they hit
            # the view function, resulting in a '\ufeff' prefix in text
            # content_type="text/csv; charset=utf-8",
            content_type="text/csv",
        )

        self.assertEqual(response.status_code, 200)
        cart_id = response.data.get("id")
        self.assertEqual(response.data.get("samples"), self.sample_list)


class JobAccessTokenViewTest(TestCase):
    def setUp(self):
        self.admin_user, self.admin_client = _create_user_and_login(
            "admin", "adminpass", is_superuser=True
        )
        self.user, self.user_client = _create_user_and_login(
            "user1", "userpass1", is_superuser=False
        )
        self.other_user, self.other_user_client = _create_user_and_login(
            "user2", "userpass2", is_superuser=False
        )

        self.compute = ComputeResource(
            owner=self.admin_user,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.compute.save()

        self.user_job = Job(owner=self.user, params='{"test":"data"}')
        self.user_job.save()

        self.admin_job = Job(owner=self.admin_user, params='{"admin":"job"}')
        self.admin_job.save()

    def tearDown(self):
        self.user_job.delete()
        self.admin_job.delete()
        self.compute.delete()
        self.user.delete()
        self.other_user.delete()
        self.admin_user.delete()

    def test_create_access_token_for_owned_job(self):
        """User can create an access token for a job they own."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])
        response = self.user_client.put(
            url,
            data=json.dumps({"expiry_time": None}),
            content_type="application/json",
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("token", response.data)
        self.assertIn("id", response.data)
        self.assertEqual(response.data.get("object_id"), self.user_job.id)

    def test_get_access_token_for_owned_job(self):
        """User can retrieve an existing access token for their job."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])
        self.user_client.put(
            url,
            data=json.dumps({"expiry_time": None}),
            content_type="application/json",
            secure=True,
        )

        response = self.user_client.get(
            url, content_type="application/json", secure=True
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("token", response.data)
        self.assertEqual(response.data.get("object_id"), self.user_job.id)

    def test_get_nonexistent_access_token_returns_204(self):
        """GET on a job with no access token returns 204 No Content."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])
        response = self.user_client.get(
            url, content_type="application/json", secure=True
        )

        self.assertEqual(response.status_code, 204)

    def test_create_access_token_for_unowned_job_forbidden(self):
        """User cannot create an access token for a job they don't own."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.admin_job.id])
        response = self.user_client.put(
            url,
            data=json.dumps({"expiry_time": None}),
            content_type="application/json",
            secure=True,
        )

        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_access_token_creation(self):
        """Unauthenticated users cannot create access tokens."""
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])
        response = client.put(
            url,
            data=json.dumps({"expiry_time": None}),
            content_type="application/json",
            secure=True,
        )

        # Returns 403 Forbidden (not 401) as the permission check runs first
        self.assertEqual(response.status_code, 403)

    def test_update_existing_access_token(self):
        """PUT on existing token updates it rather than creating a new one."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])

        response1 = self.user_client.put(
            url,
            data=json.dumps({"expiry_time": None}),
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response1.status_code, 200)
        token_id_1 = response1.data.get("id")
        token_1 = response1.data.get("token")

        response2 = self.user_client.put(
            url,
            data=json.dumps({"expiry_time": "2030-01-01T00:00:00Z"}),
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response2.status_code, 200)
        token_id_2 = response2.data.get("id")

        self.assertEqual(token_id_1, token_id_2)
        self.assertEqual(response2.data.get("token"), token_1)

    def test_superuser_can_create_token_for_any_job(self):
        """Superuser can create access tokens for jobs they don't own."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])
        response = self.admin_client.put(
            url,
            data=json.dumps({"expiry_time": None}),
            content_type="application/json",
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("token", response.data)

    def test_update_cannot_retarget_token(self):
        """object_id / content_type in a PUT are ignored for an existing token."""
        url = reverse("laxy_backend:job_accesstoken", args=[self.user_job.id])
        self.user_client.put(url, data=json.dumps({"expiry_time": None}),
                             content_type="application/json", secure=True)
        response = self.user_client.put(
            url,
            data=json.dumps({"expiry_time": None, "object_id": self.admin_job.id, "content_type": "job"}),
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("object_id"), self.user_job.id)
        self.assertFalse(AccessToken.objects.filter(object_id=self.admin_job.id).exists())

    def test_token_list_only_shows_own_tokens(self):
        for client, job in ((self.user_client, self.user_job), (self.admin_client, self.admin_job)):
            client.put(reverse("laxy_backend:job_accesstoken", args=[job.id]),
                       data=json.dumps({"expiry_time": None}),
                       content_type="application/json", secure=True)
        url = reverse("laxy_backend:list_accesstokens")

        response = self.other_user_client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

        response = self.user_client.get(url)
        self.assertEqual([t["object_id"] for t in response.data["results"]], [self.user_job.id])

        response = self.admin_client.get(url)
        self.assertEqual(response.data["count"], 2)


class AccessTokenUsageTest(TestCase):
    def setUp(self):
        self.owner, self.owner_client = _create_user_and_login(
            "owner", "ownerpass", is_superuser=False
        )
        self.other_user, self.other_client = _create_user_and_login(
            "other", "otherpass", is_superuser=False
        )

        self.compute = ComputeResource(
            owner=self.owner,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.compute.save()

        # Create a Job with associated FileSets so FileSetHasAccessTokenForJob can find it.
        self.job = Job(owner=self.owner, params='{"test":"data"}')
        self.job.save()
        self.job._init_filesets(save=True)

        self.input_fileset = self.job.input_files

    def tearDown(self):
        # Order matters due to foreign key constraints.
        self.job.delete()
        if self.input_fileset:
            self.input_fileset.delete()
        self.compute.delete()
        self.owner.delete()
        self.other_user.delete()

    def _create_access_token_for_job(self, expiry_time=None) -> AccessToken:
        token = AccessToken.objects.create(
            object_id=self.job.id,
            expiry_time=expiry_time,
        )
        return token

    def test_job_view_unauthenticated_with_valid_access_token(self):
        token = self._create_access_token_for_job().token

        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job", args=[self.job.uuid()])
        response = client.get(f"{url}?access_token={token}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("id"), self.job.id)

    def test_job_view_unauthenticated_with_expired_access_token(self):
        expired_at = timezone.now() - timedelta(days=1)
        token = self._create_access_token_for_job(expiry_time=expired_at).token

        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job", args=[self.job.uuid()])
        response = client.get(f"{url}?access_token={token}")

        self.assertEqual(response.status_code, 401)

    def test_job_view_authenticated_owner_without_access_token(self):
        url = reverse("laxy_backend:job", args=[self.job.uuid()])
        response = self.owner_client.get(url, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("id"), self.job.id)

    def test_fileset_view_unauthenticated_with_valid_access_token(self):
        token = self._create_access_token_for_job().token

        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:fileset", args=[self.input_fileset.uuid()])
        response = client.get(f"{url}?access_token={token}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("id"), self.input_fileset.id)

    def test_fileset_view_unauthenticated_with_expired_access_token(self):
        expired_at = timezone.now() - timedelta(days=1)
        token = self._create_access_token_for_job(expiry_time=expired_at).token

        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:fileset", args=[self.input_fileset.uuid()])
        response = client.get(f"{url}?access_token={token}")

        self.assertEqual(response.status_code, 401)

    def test_fileset_view_authenticated_owner_without_access_token(self):
        url = reverse("laxy_backend:fileset", args=[self.input_fileset.uuid()])
        response = self.owner_client.get(url, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("id"), self.input_fileset.id)


class JobInputOutputTarballDownloadTest(TestCase):
    def setUp(self):
        self.owner, self.owner_client = _create_user_and_login(
            "owner", "ownerpass", is_superuser=False
        )
        self.other_user, self.other_client = _create_user_and_login(
            "other", "otherpass", is_superuser=False
        )
        self.admin_user, self.admin_client = _create_user_and_login(
            "admin", "adminpass", is_superuser=True
        )

        self.compute = ComputeResource(
            owner=self.owner,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.compute.save()

        self.job = Job(
            owner=self.owner,
            params='{"test":"data"}',
            compute_resource=self.compute,
        )
        self.job.save()
        self.job._init_filesets(save=True)

    def tearDown(self):
        self.job.delete()
        self.compute.delete()
        self.owner.delete()
        self.other_user.delete()
        self.admin_user.delete()

    def test_download_input_tarball_returns_503_without_ssh(self):
        """Input tarball download returns 503 when SSH is unavailable."""
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.id])
        response = self.owner_client.get(url)
        self.assertEqual(response.status_code, 503)

    def test_download_output_tarball_returns_503_without_ssh(self):
        """Output tarball download returns 503 when SSH is unavailable."""
        url = reverse("laxy_backend:job_output_tarball_download", args=[self.job.id])
        response = self.owner_client.get(url)
        self.assertEqual(response.status_code, 503)

    def test_download_input_tarball_unauthenticated(self):
        """Unauthenticated users cannot download input tarball."""
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.id])
        response = client.get(url)
        self.assertEqual(response.status_code, 401)

    def test_download_output_tarball_unauthenticated(self):
        """Unauthenticated users cannot download output tarball."""
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job_output_tarball_download", args=[self.job.id])
        response = client.get(url)
        self.assertEqual(response.status_code, 401)

    def test_download_input_tarball_forbidden_for_non_owner(self):
        """Non-owners cannot download input tarball."""
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.id])
        response = self.other_client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_download_output_tarball_forbidden_for_non_owner(self):
        """Non-owners cannot download output tarball."""
        url = reverse("laxy_backend:job_output_tarball_download", args=[self.job.id])
        response = self.other_client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_download_input_tarball_allowed_for_superuser(self):
        """Superusers can download input tarball."""
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.id])
        response = self.admin_client.get(url)
        self.assertEqual(response.status_code, 503)

    def test_download_output_tarball_allowed_for_superuser(self):
        """Superusers can download output tarball."""
        url = reverse("laxy_backend:job_output_tarball_download", args=[self.job.id])
        response = self.admin_client.get(url)
        self.assertEqual(response.status_code, 503)

    def test_download_input_tarball_direct_url(self):
        """Input tarball can be downloaded via direct .tar.gz URL."""
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.id])
        self.assertIn("/download/input/", url)

    def test_download_output_tarball_direct_url(self):
        """Output tarball can be downloaded via direct .tar.gz URL."""
        url = reverse("laxy_backend:job_output_tarball_download", args=[self.job.id])
        self.assertIn("/download/output/", url)


class FileSetTarballDownloadTest(TestCase):
    def setUp(self):
        self.owner, self.owner_client = _create_user_and_login(
            "owner", "ownerpass", is_superuser=False
        )
        self.other_user, self.other_client = _create_user_and_login(
            "other", "otherpass", is_superuser=False
        )

        self.compute = ComputeResource(
            owner=self.owner,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.compute.save()

        self.job = Job(
            owner=self.owner,
            params='{"test":"data"}',
            compute_resource=self.compute,
        )
        self.job.save()
        self.job._init_filesets(save=True)

        self.input_fileset = self.job.input_files
        self.output_fileset = self.job.output_files

    def tearDown(self):
        self.job.delete()
        self.compute.delete()
        self.owner.delete()
        self.other_user.delete()

    def test_download_fileset_tarball_returns_503_without_ssh(self):
        """FileSet tarball download returns 503 when SSH is unavailable."""
        url = reverse(
            "laxy_backend:fileset_tarball_download", args=[self.input_fileset.uuid()]
        )
        response = self.owner_client.get(url)
        self.assertEqual(response.status_code, 503)

    def test_download_fileset_tarball_unauthenticated(self):
        """Unauthenticated users cannot download FileSet tarball."""
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse(
            "laxy_backend:fileset_tarball_download", args=[self.input_fileset.uuid()]
        )
        response = client.get(url)
        self.assertEqual(response.status_code, 401)

    def test_download_fileset_tarball_forbidden_for_non_owner(self):
        """Non-owners cannot download FileSet tarball."""
        url = reverse(
            "laxy_backend:fileset_tarball_download", args=[self.output_fileset.uuid()]
        )
        response = self.other_client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_download_fileset_tarball_direct_url(self):
        """FileSet tarball can be downloaded via direct .tar.gz URL."""
        url = reverse(
            "laxy_backend:fileset_tarball_download", args=[self.input_fileset.uuid()]
        )
        self.assertIn("/download/", url)

    def test_fileset_tarball_ignores_fileset_path(self):
        """The tarball command is built from the job directory, never FileSet.path."""
        FileSet.objects.filter(id=self.output_fileset.id).update(path='x" ; id ; "')
        client = unittest.mock.MagicMock()
        client.exec_command.return_value = (None, BytesIO(b""), None)
        url = reverse(
            "laxy_backend:fileset_tarball_download", args=[self.output_fileset.uuid()]
        )
        with unittest.mock.patch(
            "laxy_backend.views.get_primary_compute_location_for_files",
            return_value=self.compute,
        ), unittest.mock.patch.object(ComputeResource, "ssh_client", return_value=client):
            response = self.owner_client.get(url)
        self.assertEqual(response.status_code, 200)
        job_dir = job_path_on_compute(self.job, self.compute)
        client.exec_command.assert_called_once_with(
            shlex.join(["tar", "-chzf", "-", "-C", job_dir, "output"])
        )

    def _tar_command_for(self, url):
        """Return (response, remote command, names sent on stdin) for a tarball request."""
        client = unittest.mock.MagicMock()
        stdin = unittest.mock.MagicMock()
        client.exec_command.return_value = (stdin, BytesIO(b""), None)
        with unittest.mock.patch(
            "laxy_backend.views.get_primary_compute_location_for_files",
            return_value=self.compute,
        ), unittest.mock.patch.object(ComputeResource, "ssh_client", return_value=client):
            response = self.owner_client.get(url)
        if not client.exec_command.called:
            return response, None, None
        for _ in range(100):
            if stdin.channel.shutdown_write.called:
                break
            time.sleep(0.01)
        names = (
            sorted(n.decode() for n in stdin.write.call_args[0][0].split(b"\0") if n)
            if stdin.write.called
            else None
        )
        return response, client.exec_command.call_args[0][0], names

    def test_job_tarball_selected_files(self):
        """?files= and ?path= tar only the selected input and output files of the job."""
        made = {}
        for fs, path, name in (
            (self.input_fileset, "input", "x.txt"),
            (self.output_fileset, "output", "x.txt"),
            (self.output_fileset, "output/sub", "y.txt"),
            (self.output_fileset, "outputs", "z.txt"),
        ):
            f = File(
                location=laxy_sftp_url(self.job, path=f"{path}/{name}"),
                owner=self.owner, path=path, name=name,
            )
            f.save()
            fs.add(f)
            made[f"{path}/{name}"] = f
        url = reverse("laxy_backend:job_tarball_download", args=[self.job.id])
        job_dir = job_path_on_compute(self.job, self.compute)
        selected_cmd = shlex.join(["tar", "-chzf", "-", "-C", job_dir, "--null", "-T", "-"])

        for query, expected in (
            (f"files={made['input/x.txt'].id},{made['output/x.txt'].id}",
             ["input/x.txt", "output/x.txt"]),
            ("path=output", ["output/sub/y.txt", "output/x.txt"]),
            ("path=output/sub/&path=input/x.txt", ["input/x.txt", "output/sub/y.txt"]),
            (f"files={made['input/x.txt'].id}&path=input", ["input/x.txt"]),
        ):
            response, cmd, names = self._tar_command_for(f"{url}?{query}")
            self.assertEqual(response.status_code, 200, query)
            self.assertEqual(cmd, selected_cmd)
            self.assertEqual(names, expected, query)

        response, cmd, names = self._tar_command_for(url)
        self.assertEqual(
            cmd, shlex.join(["tar", "-chzf", "-", "-C", self.compute.jobs_dir, "--", self.job.id])
        )
        self.assertIsNone(names)

        other_job = Job(owner=self.other_user, params="{}", compute_resource=self.compute)
        other_job.save()
        other_file = File(location=laxy_sftp_url(other_job, path="output/y.txt"),
                          owner=self.other_user, path="output", name="y.txt")
        other_file.save()
        other_job.output_files.add(other_file)
        for query, code in (
            (f"files={made['input/x.txt'].id},{other_file.id}", 404),
            ("path=outp", 404),
            ("path=output/missing", 404),
            ("path=../x", 400),
            ("path=/etc", 400),
            ("path=-x", 400),
            ("path=.", 400),
        ):
            response, cmd, _ = self._tar_command_for(f"{url}?{query}")
            self.assertEqual(response.status_code, code, query)
            self.assertIsNone(cmd)

        for bad_path in ("input/../..", "-x"):
            File.objects.filter(id=made["input/x.txt"].id).update(path=bad_path)
            response, cmd, _ = self._tar_command_for(f"{url}?files={made['input/x.txt'].id}")
            self.assertEqual(response.status_code, 400, bad_path)
            self.assertIsNone(cmd)

    def test_fileset_path_not_writable(self):
        url = reverse("laxy_backend:fileset", args=[self.input_fileset.uuid()])
        self.owner_client.patch(url, {"path": "/"}, format="json")
        self.input_fileset.refresh_from_db()
        self.assertNotEqual(self.input_fileset.path, "/")


class JobInputOutputTarballAccessTokenTest(TestCase):
    def setUp(self):
        self.owner, self.owner_client = _create_user_and_login(
            "owner", "ownerpass", is_superuser=False
        )

        self.compute = ComputeResource(
            owner=self.owner,
            host="127.0.0.1",
            disposable=False,
            status=ComputeResource.STATUS_ONLINE,
            name="default",
            extra={"base_dir": get_tmp_dir()},
        )
        self.compute.save()

        self.job = Job(
            owner=self.owner,
            params='{"test":"data"}',
            compute_resource=self.compute,
        )
        self.job.save()
        self.job._init_filesets(save=True)

    def tearDown(self):
        self.job.delete()
        self.compute.delete()
        self.owner.delete()

    def _create_access_token_for_job(self, expiry_time=None) -> AccessToken:
        token = AccessToken.objects.create(
            object_id=self.job.id,
            expiry_time=expiry_time,
        )
        return token

    def test_input_tarball_with_valid_access_token(self):
        """Input tarball download works with valid access token."""
        token = self._create_access_token_for_job().token
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.uuid()])
        response = client.get(f"{url}?access_token={token}")
        self.assertEqual(response.status_code, 503)

    def test_output_tarball_with_valid_access_token(self):
        """Output tarball download works with valid access token."""
        token = self._create_access_token_for_job().token
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse(
            "laxy_backend:job_output_tarball_download", args=[self.job.uuid()]
        )
        response = client.get(f"{url}?access_token={token}")
        self.assertEqual(response.status_code, 503)

    def test_input_tarball_with_expired_access_token(self):
        """Input tarball download fails with expired access token."""
        expired_at = timezone.now() - timedelta(days=1)
        token = self._create_access_token_for_job(expiry_time=expired_at).token
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse("laxy_backend:job_input_tarball_download", args=[self.job.uuid()])
        response = client.get(f"{url}?access_token={token}")
        self.assertEqual(response.status_code, 401)

    def test_output_tarball_with_expired_access_token(self):
        """Output tarball download fails with expired access token."""
        expired_at = timezone.now() - timedelta(days=1)
        token = self._create_access_token_for_job(expiry_time=expired_at).token
        client = APIClient(HTTP_CONTENT_TYPE="application/json")
        url = reverse(
            "laxy_backend:job_output_tarball_download", args=[self.job.uuid()]
        )
        response = client.get(f"{url}?access_token={token}")
        self.assertEqual(response.status_code, 401)


@override_settings(SECURE_SSL_REDIRECT=False)
class ComputeResourceListTest(TestCase):
    def setUp(self):
        self.staff, self.staff_client = _create_user_and_login(
            "staff", "staffpass", is_superuser=False
        )
        self.staff.is_staff = True
        self.staff.save()

        self.user, self.user_client = _create_user_and_login(
            "plain", "plainpass", is_superuser=False
        )
        self.url = reverse("laxy_backend:compute_resource")

        ComputeResource.objects.create(
            name="low",
            host="low.example",
            priority=1,
            status=ComputeResource.STATUS_OFFLINE,
        )
        ComputeResource.objects.create(
            name="high",
            host="high.example",
            priority=10,
            status=ComputeResource.STATUS_ONLINE,
            extra={
                "private_key": "SHOULD_NOT_LEAK",
                "username": "laxy",
                "queue_type": "slurm",
            },
        )

    def test_staff_lists_ordered_by_priority(self):
        response = self.staff_client.get(self.url)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 2)
        self.assertEqual([row["name"] for row in body["results"]], ["high", "low"])
        self.assertEqual(body["results"][0]["host"], "high.example")
        self.assertNotIn("extra", body["results"][0])
        self.assertEqual(body["results"][0]["queue_type"], "slurm")
        self.assertNotIn("SHOULD_NOT_LEAK", response.content.decode())

    def test_page_size(self):
        response = self.staff_client.get(self.url, {"page_size": 1})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 2)
        self.assertEqual(len(body["results"]), 1)
        self.assertEqual(body["results"][0]["name"], "high")

    def test_non_staff_is_hidden(self):
        response = self.user_client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_anonymous_is_unauthorized(self):
        response = APIClient().get(self.url)
        self.assertEqual(response.status_code, 401)
