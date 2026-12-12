#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "text-unidecode",
# ]
# ///

import argparse
import logging
import csv
import io
import subprocess
import sys
from pathlib import Path
from typing import Sequence, Union

import json
import os
import re
import string
import unicodedata

try:
    from text_unidecode import unidecode
except ImportError:
    logging.warning("text_unidecode not installed, skipping unicode to ascii conversion")

    # Since this dependency may not be there, we monkey patch it to do
    # nothing when missing
    def unidecode(s):
        return s


from urllib.parse import unquote

extensions = [
    ".fastq.gz",  # Typical Illumina extension
    ".fq.gz",  # BGI currently uses .fq.gz. See, MGI isn't just a copy of Illumina tech !
    ".fastq",  # IonTorrent tarballs contain uncompressed fastqs
    ".fq",  # Someone will do this one day
    ".fasta.gz",  # Very occasionally, we get FASTA format reads
    ".fa.gz",  # ... and this
    ".fasta",
    ".fa",
]

samplename_suffixes = [
    r"_001\.fastq\.gz$",  # Default Illumina
    r"\.fastq\.gz$",  # ENA/SRA
    r"\.fasta\.gz$",  # occasionally we get FASTA format reads
    r"\.fq\.gz$",  # BGI does this, it seems
    r"\.fastq$",  # Occasionally we need to take uncompressed fastqs
    r"\.fasta$",  # why not
]

samplename_suffix_regex = r"_(R)?[1-2]$|_L[0-9][0-9][0-9]_(R)?[1-2]$"

archive_extensions = [".tar.gz", ".tar", ".zip"]

pair_suffixes = [
    ("_R1_001", "_R2_001"),  # Illumina instrument default
    ("_r1_001", "_r2_001"),  # Synapse bulk downloader renames to lowercase ?
    ("_R1", "_R2"),
    ("_1", "_2"),  # ENA/SRA
]

r1_suffixes = [r1 for r1, r2 in pair_suffixes]


def is_valid_reads_extension(fn) -> bool:
    return any([fn.endswith(ext) for ext in extensions])


def read_extension(fn) -> Union[None, str]:
    for ext in extensions:
        if fn.endswith(ext):
            return ext
    return None


# NOTE: This is duplicated code from laxy_backend/util.py since we'd like this script
# to be standalone without unusual dependencies. The unicode_to_ascii option is disabled
# for this reason, since it required the third-party library text_unidecode.
# If in the future we end up with a shared compute-side library, it should be moved there.
def sanitize_filename(
    filename: str,
    valid_filename_chars: str = None,
    replace: dict = None,
    max_length: int = 255,
    unicode_to_ascii=True,
    unquote_urlencoding=True,
) -> str:
    """
    Adapted from: https://gist.github.com/wassname/1393c4a57cfcbf03641dbc31886123b8

    Replaces or removes characters that aren't filename safe on most platforms (or often
    cause issues in shell commmands when left unescaped), spaces to underscores,
    truncates the filename length and replaces a subset of Unicode characters with
    US-ASCII transliterations (eg à -> a, 蛇 -> She).
    """
    if valid_filename_chars is None:
        # valid_filename_chars = "-_.() %s%s" % (string.ascii_letters, string.digits)
        # Brackets often cause issue with improperly escaped shell commands, so we disallow those too ..
        valid_filename_chars = f"-_. {string.ascii_letters}{string.digits}"

    if replace is None:
        replace = {r"\s+": "_"}

    if unquote_urlencoding:
        filename = unquote(filename)

    if unicode_to_ascii:
        filename = unidecode(filename)

    # replace spaces or other characters in the replacement dict
    for old, new in replace.items():
        filename = re.sub(old, new, filename)

    # keep only valid ascii chars
    cleaned_filename = (
        unicodedata.normalize("NFKD", filename).encode("ASCII", "ignore").decode()
    )

    # keep only valid chars
    cleaned_filename = "".join(c for c in cleaned_filename if c in valid_filename_chars)

    # A leading '-' reads as a command option, and '', '.' and '..' aren't usable filenames.
    return cleaned_filename[:max_length].lstrip("-.") or "unnamed"


# NOTE: This is duplicated code from laxy_backend/util.py since we'd like this script
# to be standalone without unusual dependencies. If in the future we end up with a
# shared compute-side library, it should be moved there.
def truncate_fastq_to_pair_suffix(fn: str) -> str:
    """
    Turn a XXXBLAFOO_R1.fastq.gz filename into XXXBLAFOO_R1.
    """
    # Try removing all of these extensions
    for ext in samplename_suffixes:
        fn = re.sub(ext, "", fn, 1)

    return fn


# NOTE: This is duplicated code from laxy_backend/util.py since we'd like this script
# to be standalone without unusual dependencies. If in the future we end up with a
# shared compute-side library, it should be moved there.
def simplify_fastq_name(filename: str) -> str:
    """
    Given a FASTQ filename XXXBLAFOO_R1.fastq.gz, return something like
    the 'sample name' XXXBLAFOO. Should work with typical naming used by
    Illumina instrument and SRA/ENA FASTQ files.
    """
    fn = truncate_fastq_to_pair_suffix(filename)
    # eg remove suffix _L002_R1 or L003_2 or _2, or just _R2
    fn = re.sub(samplename_suffix_regex, "", fn, 1)
    return fn


def get_expected_pair_filename(fn) -> Union[None, str]:
    """
    Detect the pair suffix + extension for a read file, and generate it's matching R1/R2 pair filename
    Return the filename for expected paired file.
    """

    for suf in pair_suffixes:
        extn = read_extension(fn)
        r1 = f"{suf[0]}{extn}"
        r2 = f"{suf[1]}{extn}"
        if str(fn).endswith(f"{r1}"):
            return re.sub(f"{re.escape(r1)}$", f"{r2}", fn)
        if str(fn).endswith(f"{r2}"):
            return re.sub(f"{re.escape(r2)}$", f"{r1}", fn)

    return None


def get_name_for_readfile(fn) -> str:
    return simplify_fastq_name(sanitize_filename(fn))


def is_R1(fn) -> bool:
    extn = read_extension(fn)
    if extn is None:
        return False
    return any([fn.endswith(f"{suf}{extn}") for suf in r1_suffixes])


def is_contained(p, reads_path) -> bool:
    """Reads must live under reads_path, or be laxydl symlinks into the download cache."""
    roots = [os.path.realpath(reads_path)]
    if os.environ.get("DOWNLOAD_CACHE_PATH"):
        roots.append(os.path.realpath(os.environ["DOWNLOAD_CACHE_PATH"]))
    real = os.path.realpath(p)
    return any(os.path.commonpath([real, root]) == root for root in roots)


def to_csv(rows) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def get_filelist_from_filesystem(path, strandedness="auto") -> Sequence[str]:
    """
    Recursively search a path for NGS read files and return nf-core
    samplesheet lines of pairs.
    """
    sheetlines = []
    seen_pairs = set()
    for root, _d, fs in os.walk(path):
        for f in fs:
            if is_valid_reads_extension(f):
                name = get_name_for_readfile(f)
                f_path = Path(root, f)
                pair_name = get_expected_pair_filename(f)

                pair_path = None
                if pair_name is not None:
                    pair_path = Path(root, pair_name)

                if f_path in seen_pairs or pair_path in seen_pairs:
                    continue

                seen_pairs.add(f_path)
                if pair_path:
                    seen_pairs.add(pair_path)

                if not is_contained(f_path, path):
                    sys.stderr.write(f"Skipping {f_path}: outside {path}\n")
                    continue

                if (
                    pair_path is not None
                    and pair_path.exists()
                    and is_contained(pair_path, path)
                ):
                    if is_R1(str(f_path)):
                        sheetlines.append(
                            [name, str(f_path), str(pair_path), strandedness]
                        )
                    else:
                        sheetlines.append(
                            [name, str(pair_path), str(f_path), strandedness]
                        )

                else:
                    sheetlines.append([name, str(f_path), "", strandedness])

    return sheetlines


def gzip_uncompressed(path):
    """[summary]
    nf-core/rnaseq only takes gzipped reads. Recursively walk path and
    if we find any uncompressed fastqs, compress them before proceeding.

    Args:
        path ([type]): Path to recursively search for uncompressed fastqs.

    Returns:
        List[Tuple[str, str]]: List of tuples of original fastq paths and
                               new gzipped fastq paths.
    """
    gzipped_files = []
    for root, _d, fs in os.walk(path):
        for f in fs:
            if f.endswith(".fastq") or f.endswith(".fq"):
                f_path = str(Path(root, f))
                subprocess.run(["gzip", f_path])
                gzipped_files.append((f_path, f"{f_path}.gz"))

    return gzipped_files


def main():
    """Main function to generate nf-core/rnaseq samplesheet from Laxy pipeline config."""
    parser = argparse.ArgumentParser(
        description="Generate nf-core/rnaseq samplesheet from Laxy pipeline configuration JSON",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s pipeline_config.json /path/to/reads
  %(prog)s pipeline_config.json /path/to/reads forward
  %(prog)s pipeline_config.json /path/to/reads reverse --output samplesheet.csv

This script processes a Laxy pipeline configuration JSON file and generates a samplesheet
compatible with nf-core/rnaseq. It handles both individual FASTQ files and archive
files (tar.gz, tar, zip) that have been pre-extracted.

The script automatically detects paired-end reads and handles various naming conventions
used by Illumina instruments, SRA/ENA, and other sequencing platforms.
        """,
    )
    
    parser.add_argument(
        "config_file",
        type=str,
        help="Path to the Laxy pipeline configuration JSON file (pipeline_config.json)"
    )
    
    parser.add_argument(
        "reads_path",
        type=str,
        help="Path to the directory containing the input read files"
    )
    
    parser.add_argument(
        "strandedness",
        nargs="?",
        default="auto",
        choices=["auto", "forward", "reverse", "unstranded"],
        help="Strandedness setting for RNA-seq analysis (default: auto)"
    )
    
    parser.add_argument(
        "--output", "-o",
        type=str,
        help="Output file path. If not specified, prints to stdout. Use '-' for stdout."
    )
    
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable verbose logging"
    )

    args = parser.parse_args()

    # Set up logging
    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(levelname)s: %(message)s",
        stream=sys.stderr
    )

    # Validate input files
    if not Path(args.config_file).exists():
        logging.error(f"Configuration file not found: {args.config_file}")
        sys.exit(1)
    
    if not Path(args.reads_path).exists():
        logging.error(f"Reads path not found: {args.reads_path}")
        sys.exit(1)

    try:
        with open(args.config_file, "r") as fh:
            jblob = json.load(fh)
    except json.JSONDecodeError as e:
        logging.error(f"Invalid JSON in configuration file: {e}")
        sys.exit(1)
    except Exception as e:
        logging.error(f"Error reading configuration file: {e}")
        sys.exit(1)

    outlines = []
    outlines.append(["sample", "fastq_1", "fastq_2", "strandedness"])

    # check if an input file is a tar archive - if so, we use the files
    # on the filesystem to generate the samplesheet rather than the
    # pipeline_config.json. tar archives should need to be pre-extracted
    # before this script is run (eg via laxydl)
    is_archive = False
    for sample in jblob["sample_cart"].get("samples", []):
        if is_archive:
            break
        for f in sample["files"]:
            r1_fn = f.get("R1", {}).get("sanitized_filename", "")
            tags = f.get("R1", {}).get("tags", [])
            if "archive" in tags or any(
                [r1_fn.endswith(ext) for ext in archive_extensions]
            ):
                is_archive = True
                break

    if is_archive:
        logging.info("Archive files detected, processing filesystem")
        gzip_uncompressed(args.reads_path)
        sheetlines = get_filelist_from_filesystem(
            args.reads_path, strandedness=args.strandedness
        )
        outlines.extend(sheetlines)
    else:
        logging.info("Processing individual files from configuration")
        for sample in jblob["sample_cart"].get("samples", []):
            name = sample.get("sanitized_name", sample["name"])
            for f in sample["files"]:
                r1_fn = f.get("R1", {}).get("sanitized_filename", "")
                r2_fn = f.get("R2", {}).get("sanitized_filename", "")
                if r1_fn:
                    r1_fn = Path(args.reads_path, r1_fn)
                if r2_fn:
                    r2_fn = Path(args.reads_path, r2_fn)
                for fn in (r1_fn, r2_fn):
                    if fn and not is_contained(fn, args.reads_path):
                        raise ValueError(f"Read file {fn} is outside {args.reads_path}")

                outlines.append([name, str(r1_fn), str(r2_fn), args.strandedness])

    output_content = to_csv(outlines)
    
    # Handle output
    if args.output and args.output != "-":
        try:
            with open(args.output, "w") as fh:
                fh.write(output_content)
            logging.info(f"Samplesheet written to: {args.output}")
        except Exception as e:
            logging.error(f"Error writing output file: {e}")
            sys.exit(1)
    else:
        sys.stdout.write(output_content)


if __name__ == "__main__":
    main()
