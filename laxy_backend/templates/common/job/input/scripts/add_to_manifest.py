#!/usr/bin/env python3
from typing import List, Callable, Generator
import os
import sys
import csv
import stat
import subprocess
from fnmatch import fnmatch
import hashlib
import re
import json
import argparse

"""
Appends row to a manifest.csv file, with the columns: 
checksum,filepath,type_tags,metadata

Run like:
python3 add_to_manifest.py /path/to/job/manifest.csv '*.html' 'html,report' '{"foo": "bar"}'
"""


def lstrip_dotslash(path):
    return re.sub("^./", "", path)


def find(base_paths: List, f: Callable) -> Generator[str, None, None]:
    for path in base_paths:
        for root, dirs, files in os.walk(path):
            root = root.lstrip("./")
            for fi in files:
                fpath = os.path.join(root, fi)
                if f(fpath):
                    yield fpath


def is_contained(relpath: str, allowed_roots: List[str]) -> bool:
    real = os.path.realpath(relpath)
    return any(os.path.commonpath([real, root]) == root for root in allowed_roots)


def get_md5(file_path, blocksize=512):
    md5 = hashlib.md5()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(blocksize)
            if not chunk:
                break
            md5.update(chunk)
    return md5.hexdigest()


def md5sum(file_path: str, md5sum_executable: str = "/usr/bin/md5sum"):
    """[summary]
    Uses the system md5sum binary to generate an MD5 checksum for a file.
    While using Python's internal hashlib.md5 implementation is more portable
    and reliable this function may be faster in some cases.

    Args:
        file_path (str): Path to the file.
        md5sum_executable (str, optional): Path to the md5sum binary Defaults to "/usr/bin/md5sum".

    Raises:
        ValueError: Raised if attempting to run md5sum appeared to fail.

    Returns:
        str: The MD5 checksum (typical hex encoded string).
    """
    out = subprocess.check_output([md5sum_executable, file_path])
    checksum = out.split()[0]
    if len(checksum) == 32:
        return checksum
    else:
        raise ValueError(f"md5sum failed: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "manifest_file", default="manifest.csv", help="The path to the manifest.csv"
    )
    parser.add_argument(
        "glob_pattern",
        nargs="?",
        default="*",
        help='A (quoted) glob pattern for filtering filenames (eg "*.bam")',
    )
    parser.add_argument(
        "tags",
        nargs="?",
        default="",
        help='A comma seperated list of tags (eg "html,report,multiqc")',
    )
    parser.add_argument(
        "metadata",
        nargs="?",
        default="{}",
        help='A JSON blob of extra metadata (eg \'{"metadata":{"bla":"foo"}}\')',
    )
    parser.add_argument(
        "--location-base",
        default=None,
        help="Register files as located with this URL prefix "
        "(eg a \n\t--location-base=laxy+sftp://someComputeID/someJobID\nwill add a location column with values like "
        "'laxy+sftp://someComputeID/someJobID/output/somefile.txt'). The Laxy backend will usually infer the"
        "location based on the compute resource associated with the job this manifest is uploaded for, however "
        "there are cases where you may need to explicitly specify this (eg if files were moved to an archive "
        "location manually rather than via a Laxy backend task)",
    )
    args = parser.parse_args()

    manifest_file = args.manifest_file

    # exclude_files = [".private_request_headers", "manifest.csv", "job.pids", "slurm.jids"]

    base_path = "."
    glob_pattern = args.glob_pattern  # "*.bam"
    tags = args.tags  # "html,report,multiqc"
    metadata = args.metadata  # {"some_file": "extra_data"}
    location_base = args.location_base

    if metadata.strip() == "":
        metadata = "{}"
    metadata = json.dumps(json.loads(metadata))

    # Job inputs are symlinks into the laxydl download cache; any other link
    # leading outside the job directory must not be registered as a job file.
    cache_path = os.environ.get("DOWNLOAD_CACHE_PATH") or "../../cache"
    allowed_roots = [os.path.realpath("."), os.path.realpath(cache_path)]

    existing_paths = []
    if os.path.exists(manifest_file):
        with open(manifest_file, "r", newline="") as fh:
            existing_paths = [row[1] for row in csv.reader(fh) if len(row) > 1]

    write_header = not os.path.exists(manifest_file)

    with open(manifest_file, "a", newline="") as fh:
        writer = csv.writer(fh, quoting=csv.QUOTE_ALL)
        if write_header:
            if location_base:
                writer.writerow(
                    ["checksum", "filepath", "location", "type_tags", "metadata"]
                )
            else:
                writer.writerow(["checksum", "filepath", "type_tags", "metadata"])

        for hit in find([base_path], lambda fn: fnmatch(fn, glob_pattern)):
            relpath = lstrip_dotslash(hit)
            # if relpath in exclude_files:
            #   continue
            # if not (relpath.startswith("output") or relpath.startswith("input")):
            #   continue
            if relpath in existing_paths:
                continue
            if not os.path.exists(relpath):
                continue
            if not is_contained(relpath, allowed_roots):
                print(f"Skipping {relpath!r}: resolves outside the job", file=sys.stderr)
                continue
            checksum = f"md5:{get_md5(relpath)}"
            if location_base:
                writer.writerow(
                    [checksum, relpath, f"{location_base}/{relpath}", tags, metadata]
                )
            else:
                writer.writerow([checksum, relpath, tags, metadata])
            existing_paths.append(relpath)
