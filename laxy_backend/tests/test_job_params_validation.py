import json

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from django.urls import reverse

from laxy_genomes.data.genomes import REFERENCE_GENOMES

from ..models import Job
from .test_views import _create_user_and_login

GENOME = next(iter(REFERENCE_GENOMES))

HOSTILE_STRINGS = ["$(touch x)", "`id`", 'star\\"; id #', "a;b", "a b", "a\nb"]


def _params(**inner) -> dict:
    return {"pipeline": "nf-core-rnaseq", "params": inner}


class JobParamsValidationTest(TestCase):
    def setUp(self):
        self.user, self.client = _create_user_and_login()

    def _save(self, params: dict) -> Job:
        job = Job(owner=self.user, params=params)
        job.save()
        return job

    def assertRejected(self, params: dict):
        with self.assertRaises(DjangoValidationError, msg=json.dumps(params)):
            self._save(params)

    def test_valid_params_accepted(self):
        self._save(
            _params(
                genome=GENOME,
                pipeline_version="3.18.0",
                pipeline_aligner="star_salmon",
                **{"nf-core-rnaseq": {"min_mapped_reads": 5, "min_trimmed_reads": "0"}},
            )
        )
        self._save(_params(genome=None, pipeline_aligner=None))

    def test_hostile_strings_rejected(self):
        for bad in HOSTILE_STRINGS:
            self.assertRejected(_params(genome=bad))
            self.assertRejected(_params(pipeline_aligner=bad))
            self.assertRejected(_params(pipeline_version=bad))
            for app in ("nf-core-rnaseq", "nf-core-rnaseq-brbseq"):
                for key in ("min_mapped_reads", "min_trimmed_reads"):
                    self.assertRejected(_params(**{app: {key: bad}}))

    def test_unknown_genome_rejected_even_with_user_genome_urls(self):
        self.assertRejected(
            _params(
                genome="Not/A/Genome",
                user_genome={"fasta_url": "https://x/g.fa", "annotation_url": "https://x/g.gtf"},
            )
        )

    def test_dot_pipeline_versions_rejected(self):
        self.assertRejected(_params(pipeline_version=".."))
        self.assertRejected(_params(pipeline_version="."))

    def test_negative_min_reads_rejected(self):
        self.assertRejected(_params(**{"nf-core-rnaseq": {"min_mapped_reads": -1}}))

    def test_fetch_files_sanitized_filename_is_server_derived(self):
        job = self._save(
            _params(
                fetch_files=[
                    {
                        "name": "g.fa -c ../input/reference/evil.config",
                        "sanitized_filename": "../scripts/add_to_manifest.py",
                        "location": "https://x/g.fa",
                        "type_tags": ["genome_sequence"],
                    },
                    {"sanitized_filename": "../../x", "location": "https://x/y.fa"},
                ]
            )
        )
        files = Job.objects.get(id=job.id).params["params"]["fetch_files"]
        self.assertEqual(files[0]["sanitized_filename"], "g.fa_-c_..inputreferenceevil.config")
        self.assertNotIn("sanitized_filename", files[1])

    def test_create_job_api_returns_400(self):
        response = self.client.post(
            reverse("laxy_backend:create_job"),
            data=json.dumps(
                {"status": "hold", "params": json.dumps(_params(pipeline_aligner="$(id)"))}
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
