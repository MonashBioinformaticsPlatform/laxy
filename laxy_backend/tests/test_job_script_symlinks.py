import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

REPO = Path(__file__).resolve().parents[2]
ADD_TO_MANIFEST = REPO / "laxy_backend/templates/common/job/input/scripts/add_to_manifest.py"
LAXY_LIB = ADD_TO_MANIFEST.parent / "laxy.lib.sh"
SAMPLESHEET = (
    REPO
    / "laxy_pipeline_apps/nf-core-rnaseq/templates/job_scripts/nf-core-rnaseq/default/input/scripts/laxy2nfcore_samplesheet.py"
)


class JobScriptSymlinkTest(TestCase):
    """Job helper scripts must not register or read files outside the job via symlinks."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cache = self.tmp / "cache"
        self.job = self.tmp / "jobs" / "J1"
        self.reads = self.job / "input" / "reads"
        (self.tmp / "outside").mkdir()
        self.cache.mkdir()
        self.reads.mkdir(parents=True)
        (self.tmp / "outside" / "evil_R1.fastq.gz").write_text("secret")
        (self.cache / "abc").write_text("cached")
        (self.reads / "cached_R1.fastq.gz").symlink_to(self.cache / "abc")
        (self.reads / "leak_R1.fastq.gz").symlink_to(self.tmp / "outside" / "evil_R1.fastq.gz")
        (self.reads / "escape").symlink_to(self.tmp / "outside")
        (self.reads / "s,1_R1.fastq.gz").write_text("r1")
        self.env = {**os.environ, "DOWNLOAD_CACHE_PATH": str(self.cache)}

    def test_add_to_manifest(self):
        subprocess.run(
            [sys.executable, ADD_TO_MANIFEST, "manifest.csv", "input/*", "fastq", '{"a": "b, c"}'],
            cwd=self.job, env=self.env, check=True, capture_output=True,
        )
        with open(self.job / "manifest.csv", newline="") as fh:
            rows = list(csv.reader(fh))
        paths = sorted(r[1] for r in rows[1:])
        self.assertEqual(paths, ["input/reads/cached_R1.fastq.gz", "input/reads/s,1_R1.fastq.gz"])
        self.assertEqual(rows[1][3], '{"a": "b, c"}')

    def test_add_to_manifest_shell_function_with_readonly_cache_path(self):
        # Several run_job.sh scripts declare DOWNLOAD_CACHE_PATH readonly. Use a cache outside
        # the ../../cache fallback so the test fails if the value doesn't reach the script.
        alt_cache = self.tmp / "alt-cache"
        alt_cache.mkdir()
        (alt_cache / "def").write_text("cached")
        (self.reads / "alt_R1.fastq.gz").symlink_to(alt_cache / "def")
        script = (
            f'cd "{self.job}"; readonly DOWNLOAD_CACHE_PATH="{alt_cache}"; JOB_PATH="{self.job}"; '
            f'INPUT_SCRIPTS_PATH="{ADD_TO_MANIFEST.parent}"; source "{LAXY_LIB}"; '
            'add_to_manifest "input/*" fastq'
        )
        env = {k: v for k, v in os.environ.items() if k != "DOWNLOAD_CACHE_PATH"}
        result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("readonly variable", result.stderr)
        self.assertIn("input/reads/alt_R1.fastq.gz", (self.job / "manifest.csv").read_text())

    def _samplesheet(self, files):
        config = self.tmp / "config.json"
        config.write_text(json.dumps({"sample_cart": {"samples": [{"name": "a", "files": files}]}}))
        return subprocess.run(
            [sys.executable, SAMPLESHEET, config, self.reads, "auto"],
            env=self.env, capture_output=True, text=True,
        )

    def test_samplesheet_archive_mode(self):
        result = self._samplesheet([{"R1": {"sanitized_filename": "reads.tar", "tags": ["archive"]}}])
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = list(csv.reader(result.stdout.splitlines()))
        files = sorted(Path(r[1]).name for r in rows[1:])
        self.assertEqual(files, ["cached_R1.fastq.gz", "s,1_R1.fastq.gz"])

    def test_samplesheet_rejects_traversal(self):
        result = self._samplesheet([{"R1": {"sanitized_filename": "../../../../outside/evil_R1.fastq.gz"}}])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside", result.stderr)
