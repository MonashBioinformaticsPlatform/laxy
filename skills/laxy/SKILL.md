---
name: laxy
description: >
  Interact with the Laxy bioinformatics pipeline platform via its REST API or laxycli.
  Use this skill whenever the user wants to run an RNA-seq pipeline (nf-core/rnaseq)
  on Laxy, submit FASTQ files for processing, check job status, download results,
  send count matrices to Degust, view BAM files in IGV, or troubleshoot a failed
  Laxy job. Also use when the user mentions Laxy, laxycli, nf-core/rnaseq pipelines,
  bulk RNA-seq analysis, or wants to process FASTQ URLs through an automated pipeline.
  This covers the full lifecycle: authentication, job creation, monitoring, result
  retrieval, downstream analysis (Degust, IGV), and debugging failed runs.
---

# Laxy API Skill

This skill enables interaction with [Laxy](https://laxy.io), a web platform for running
bioinformatics pipelines (primarily nf-core/rnaseq for bulk RNA-seq analysis).

## Table of Contents

1. [Authentication Setup](#authentication-setup)
2. [Configuration](#configuration)
3. [Submitting a Job](#submitting-a-job)
4. [Monitoring Job Progress](#monitoring-job-progress)
5. [Downloading Results](#downloading-results)
6. [Sending Counts to Degust](#sending-counts-to-degust)
7. [Viewing BAM Files in IGV](#viewing-bam-files-in-igv)
8. [Troubleshooting Failed Runs](#troubleshooting-failed-runs)

For detailed API reference, read `references/api_reference.md` in this skill directory.

---

## Authentication Setup

Before making any API calls, ensure the user has set `LAXY_API_KEY` (or the
legacy name `LAXY_API_TOKEN` — both are supported, `LAXY_API_KEY` takes precedence).

**If neither is set**, guide the user through these steps:

1. Log in to https://laxy.io (Google login is supported)
2. Open https://laxy.io/#/api-keys (avatar menu → **API Keys**)
3. Create a named API key and copy the secret (it is shown only once)
4. Add it to their shell config:

```bash
# Add to ~/.bashrc or ~/.zshrc
export LAXY_API_KEY="laxy_..."
```

Then `source ~/.bashrc` (or restart their shell).

**Always check** for `LAXY_API_KEY` / `LAXY_API_TOKEN` before attempting API calls.
If neither is set, stop and guide the user through the above steps before proceeding.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `LAXY_API_URL` | `https://api.laxy.io/api/v1` | Base URL for the Laxy REST API |
| `LAXY_API_KEY` | *(none — required)* | Named API key from the **API Keys** page |
| `LAXY_API_TOKEN` | *(legacy alias)* | Also accepted if `LAXY_API_KEY` is not set |

The frontend is at https://laxy.io — the API at https://api.laxy.io/api/v1.

For all curl examples below, set these first:
```bash
LAXY_API_URL="${LAXY_API_URL:-https://api.laxy.io/api/v1}"
LAXY_TOKEN="${LAXY_API_KEY:-${LAXY_API_TOKEN}}"
AUTH_HEADER="Authorization: Bearer ${LAXY_TOKEN}"
```

Laxy also provides an MCP server at `https://api.laxy.io/api/v1/mcp/` (same named API
key, as a Bearer token) with tools for jobs, files, genomes, sharing and Degust. See
`docs/mcp.md` in the Laxy repository. The REST steps below work without it.

## Submitting a Job

Submitting a job is a three-step process: create a SampleCart, create a PipelineRun,
then create the Job from the PipelineRun.

### Step 1: Create a SampleCart

The SampleCart holds sample metadata and file URLs. Input files are paired-end FASTQ
URLs (R1/R2 per sample). Each sample can have multiple "merge groups" (e.g., technical
replicates across lanes).

```bash
curl -s -X POST "${LAXY_API_URL}/samplecart/" \
  -H "${AUTH_HEADER}" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "My Samples",
    "samples": [
      {
        "name": "sample_control",
        "files": [
          {
            "R1": {"name": "sample_control_R1.fastq.gz", "location": "https://example.com/sample_control_R1.fastq.gz"},
            "R2": {"name": "sample_control_R2.fastq.gz", "location": "https://example.com/sample_control_R2.fastq.gz"}
          }
        ],
        "metadata": {"condition": "control"}
      },
      {
        "name": "sample_treated",
        "files": [
          {
            "R1": {"name": "sample_treated_R1.fastq.gz", "location": "https://example.com/sample_treated_R1.fastq.gz"},
            "R2": {"name": "sample_treated_R2.fastq.gz", "location": "https://example.com/sample_treated_R2.fastq.gz"}
          }
        ],
        "metadata": {"condition": "treated"}
      }
    ]
  }'
```

The response includes `"id": "<samplecart_id>"` — save this for the next step.

**For single-end reads**, omit the `R2` field.

### Step 2: Create a PipelineRun

The job downloads its inputs from `params.fetch_files`, so **every read file must be
listed there** (the SampleCart only describes how files group into samples). Tag reads
with `["ngs_reads", "fastq"]` and set `metadata.read_pair` to `R1` or `R2`:

```bash
curl -s -X POST "${LAXY_API_URL}/pipelinerun/" \
  -H "${AUTH_HEADER}" \
  -H "Content-Type: application/json" \
  -d '{
    "pipeline": "nf-core-rnaseq",
    "sample_cart": "<samplecart_id>",
    "description": "My RNA-seq analysis",
    "params": {
      "pipeline_version": "3.18.0",
      "description": "My RNA-seq analysis",
      "genome": "Homo_sapiens/Ensembl/GRCh38.release-109",
      "nf-core-rnaseq": {"strandedness": "auto"},
      "fetch_files": [
        {"name": "sample_control_R1.fastq.gz", "location": "https://example.com/sample_control_R1.fastq.gz",
         "type_tags": ["ngs_reads", "fastq"], "metadata": {"read_pair": "R1"}},
        {"name": "sample_control_R2.fastq.gz", "location": "https://example.com/sample_control_R2.fastq.gz",
         "type_tags": ["ngs_reads", "fastq"], "metadata": {"read_pair": "R2"}},
        {"name": "sample_treated_R1.fastq.gz", "location": "https://example.com/sample_treated_R1.fastq.gz",
         "type_tags": ["ngs_reads", "fastq"], "metadata": {"read_pair": "R1"}},
        {"name": "sample_treated_R2.fastq.gz", "location": "https://example.com/sample_treated_R2.fastq.gz",
         "type_tags": ["ngs_reads", "fastq"], "metadata": {"read_pair": "R2"}}
      ]
    }
  }'
```

The response includes `"id": "<pipelinerun_id>"`.

Optional `params["nf-core-rnaseq"]` settings (as set by the web UI):
- `strandedness`: `auto` (default, nf-core/rnaseq 3.7+), `unstranded`, `forward` or `reverse`
- `skip_trimming`, `skip_alignment` (Salmon only, faster, no BAM files), `has_umi`,
  `save_reference_genome`, `save_genome_index`: booleans
- `min_mapped_reads`: non-negative integer (percentage)

**Custom reference genome**: set `"genome": null`, add
`"user_genome": {"fasta_url": "...", "annotation_url": "..."}`, and add both files to
`fetch_files` with type tags `["reference_genome", "genome_sequence", "fasta"]` and
`["reference_genome", "genome_annotation", "gtf"]` (or `"gff"`).

**Available pipelines** (`GET ${LAXY_API_URL}/pipelines/` lists those the user can run,
with versions in `metadata.versions`):
- `nf-core-rnaseq` — standard bulk RNA-seq (primary pipeline). Versions `3.10.1`,
  `3.12.0`, `3.18.0`; use the latest (`3.18.0`) unless the user needs an older one.
- `nf-core-rnaseq-brbseq` — BRB-seq variant; only available to users granted access.

**Common reference genome IDs** (format: `Organism/Source/Assembly`):

| Organism | Recommended Genome ID |
|----------|----------------------|
| Human | `Homo_sapiens/Ensembl/GRCh38.release-109` |
| Mouse (GRCm39) | `Mus_musculus/Ensembl/GRCm39.release-109` |
| Mouse (GRCm38) | `Mus_musculus/Ensembl/GRCm38.release-102` |
| Zebrafish | `Danio_rerio/Ensembl/GRCz11.97-noalt` |
| Yeast | `Saccharomyces_cerevisiae/Ensembl/R64-1-1` |
| Fruit fly | `Drosophila_melanogaster/Ensembl/BDGP6` |
| Arabidopsis | `Arabidopsis_thaliana/Ensembl/TAIR10` |
| Chicken | `Gallus_gallus/Ensembl/Galgal4` |
| C. elegans | `Caenorhabditis_elegans/Ensembl/WBcel235` |

Ask the user what organism their samples are from, and suggest the recommended genome.
If they need a genome not on this list, check `references/api_reference.md` for
more IDs, or use a custom reference genome (above).

### Step 3: Create the Job

```bash
curl -s -X POST "${LAXY_API_URL}/job/?pipeline_run_id=<pipelinerun_id>" \
  -H "${AUTH_HEADER}" \
  -H "Content-Type: application/json"
```

The job takes its configuration from the PipelineRun and starts immediately.
The response includes:
- `"id": "<job_id>"` — the job identifier
- `"status": "created"` — initial status

Save the `job_id` for monitoring and downloading results.

### Using laxycli (alternative)

If the user has `laxycli` available (`laxycli/laxycli.py` in the Laxy repo), it builds
the SampleCart, PipelineRun (including `fetch_files`) and Job in one command. The user
needs a text file with FASTQ URLs, one per line. Samples and R1/R2 pairs are worked out
from the file names (`_R1`/`_R2`, `_1`/`_2` before the extension); files with no pair
token are treated as single-end:

```bash
# urls.txt — paired-end, R1 then R2 for each sample
https://example.com/sampleA_R1.fastq.gz
https://example.com/sampleA_R2.fastq.gz
https://example.com/sampleB_R1.fastq.gz
https://example.com/sampleB_R2.fastq.gz
```

```bash
python laxycli.py job create \
  --pipeline_name=nf-core-rnaseq \
  --pipeline_version=3.18.0 \
  --job_description="My RNA-seq analysis" \
  --reference_genome_id="Homo_sapiens/Ensembl/GRCh38.release-109" \
  --urls_file urls.txt
```

laxycli prints the job ID, then polls until the job finishes (add `--no-wait` to return
immediately). Other useful options: `--genome_fasta_url` / `--genome_annotation_url` for
a custom reference, and `--pipeline_params_json '{"nf-core-rnaseq": {...}}'`.

```bash
python laxycli.py job status <job_id> --watch
python laxycli.py job download <job_id>
python laxycli.py file download <job_id> output/results/featureCounts/counts.star_featureCounts.tsv
```

Note: laxycli uses `LAXY_API_KEY` (or `LAXY_API_TOKEN`) env var for authentication.
The `--api_base_url` flag overrides `LAXY_API_URL`.

## Monitoring Job Progress

### Check job status

```bash
curl -s "${LAXY_API_URL}/job/<job_id>/" \
  -H "${AUTH_HEADER}" | jq '{id, status, exit_code, created_time, completed_time}'
```

**Job statuses**: `created` → `starting` → `running` → `complete` (or `failed`/`cancelled`).
A typical small nf-core/rnaseq job takes 20 minutes or more; large jobs can take hours.

### Poll until completion

When monitoring a running job, poll every 30-60 seconds:

```bash
while true; do
  STATUS=$(curl -s "${LAXY_API_URL}/job/<job_id>/" \
    -H "${AUTH_HEADER}" | jq -r '.status')
  echo "$(date): Job status: ${STATUS}"
  if [[ "${STATUS}" == "complete" || "${STATUS}" == "failed" || "${STATUS}" == "cancelled" ]]; then
    break
  fi
  sleep 30
done
```

### List all jobs

```bash
curl -s "${LAXY_API_URL}/jobs/?page_size=20" \
  -H "${AUTH_HEADER}" \
  -H "Accept: application/json" | jq '.results[] | {id, status, created_time}'
```

The list is paginated (`count`, `next`, `results`), newest first.

### Cancel a job

```bash
curl -s -X PATCH "${LAXY_API_URL}/job/<job_id>/" \
  -H "${AUTH_HEADER}" -H "Content-Type: application/json" \
  -d '{"status": "cancelled"}'
```

### View the job in the web UI

Direct the user to: `https://laxy.io/#/job/<job_id>`

## Downloading Results

### List output files

First get the output fileset ID:
```bash
OUTPUT_FILESET=$(curl -s "${LAXY_API_URL}/job/<job_id>/" \
  -H "${AUTH_HEADER}" | jq -r '.output_fileset_id')

curl -s "${LAXY_API_URL}/fileset/${OUTPUT_FILESET}/" \
  -H "${AUTH_HEADER}" | jq '.files[] | {name: .name, path: .path, id: .id, type_tags: .type_tags}'
```

Each file's `path` starts with `output/` (or `input/` for the input fileset), and the
download path below is `<path>/<name>`.

### Download specific files

By file path (relative to job directory). Without `?download` the file is shown inline
rather than downloaded as an attachment:
```bash
curl -fL -o output_file.txt \
  "${LAXY_API_URL}/job/<job_id>/files/output/path/to/file?download" \
  -H "${AUTH_HEADER}"
```

Paths must be exact (no wildcards); list the fileset first to find names that include
timestamps or sample names.

### Download the entire job (or part of it) as a tarball

```bash
# Whole job
curl -fL -o <job_id>.tar.gz "${LAXY_API_URL}/job/<job_id>.tar.gz" -H "${AUTH_HEADER}"

# Only the output (or input) directory
curl -fL -o <job_id>_output.tar.gz "${LAXY_API_URL}/job/<job_id>_output.tar.gz" -H "${AUTH_HEADER}"

# Selected files and directories (repeat ?path=, relative to the job directory)
curl -fL -o selection.tar.gz \
  "${LAXY_API_URL}/job/<job_id>.tar.gz?path=output/results/featureCounts&path=output/results/multiqc" \
  -H "${AUTH_HEADER}"
```

Older job files may be stored on archive (tape-backed) storage. The first download can
stall for several minutes, or fail with HTTP 504, while the files are recalled; retry
after a few minutes.

Or using laxycli:
```bash
python laxycli.py job download <job_id>
```

### Common files users want

For RNA-seq results, the key output files are typically:

| File | Description | Path |
|------|-------------|------|
| `counts.star_featureCounts.tsv` | Gene count matrix with gene names (the main counts file) | `output/results/featureCounts/` |
| `salmon.merged.gene_counts.tsv` (and `_scaled`, `_length_scaled`, `.biotypes` variants) | Salmon gene counts | `output/results/star_salmon/` (or `output/results/salmon/` for Salmon-only runs) |
| `<sample>.markdup.sorted.bam` | Aligned reads | `output/results/star_salmon/` |
| `<sample>.markdup.sorted.bam.bai` | BAM index | Same directory as BAM |
| `multiqc_report.html` | Quality control summary | `output/results/multiqc/star_salmon/` |
| `execution_report_<timestamp>.html` | Nextflow execution report | `output/results/pipeline_info/` |

When the user asks for "counts" or "count matrix", download
`counts.star_featureCounts.tsv` (files tagged `counts` in `type_tags`).
When they ask for BAM files, download both `.bam` and `.bam.bai` together.

## Sending Counts to Degust

[Degust](https://degust.erc.monash.edu/) is a web tool for interactive differential
expression analysis. Laxy has a built-in endpoint to send count matrices directly.

### Via the API

First, find the file ID of the counts file from the output fileset listing (see above).
Count files that can be sent to Degust have `degust` in `type_tags`; prefer
`counts.star_featureCounts.tsv`. Then:

```bash
curl -s -X POST "${LAXY_API_URL}/action/send-to/degust/<file_id>/" \
  -H "${AUTH_HEADER}" \
  -H "Content-Type: application/json" \
  -d '{}'
```

The response includes a `redirect` URL to the Degust session:
```json
{
  "status": 200,
  "redirect": "https://degust.erc.monash.edu/degust/config.html?code=abfa3b7a2b726bfadcf3076f6feb3ecd"
}
```

Open this URL in a browser. The count matrix will be pre-loaded in Degust for
configuring and running differential expression analysis.

### Via the web UI

Alternatively, the user can go to `https://laxy.io/#/job/<job_id>` and use the
"Send to Degust" button on the job page (or on a counts file in the file list).

### Manual upload to Degust

If the API method doesn't work (e.g., the counts file is from a local download),
the user can go to https://degust.erc.monash.edu/ directly and upload a TSV/CSV
count matrix. The file should have:
- First column: gene identifiers
- Subsequent columns: sample counts
- A header row with sample names

## Viewing BAM Files in IGV

[IGV](https://igv.org/) (Integrative Genomics Viewer) can visualise aligned reads
from BAM files against a reference genome.

### Steps

1. **Download the BAM and BAI files** (see "Downloading Results" above). Both files
   must be in the same directory, with the `.bai` named as `<file>.bam.bai`.

2. **Open IGV** (install from https://igv.org/doc/desktop/#DownloadPage/ if needed).

3. **Select the reference genome** in IGV:
   - `Genomes` → `Select a Genome...`
   - Choose the matching genome (map from Laxy genome IDs):

   | Laxy Genome ID | IGV Genome |
   |---------------|------------|
   | `Homo_sapiens/Ensembl/GRCh38*` | `Human (GRCh38/hg38)` |
   | `Homo_sapiens/Ensembl/GRCh37` | `Human (GRCh37/hg19)` |
   | `Mus_musculus/Ensembl/GRCm39*` | `Mouse (GRCm39/mm39)` |
   | `Mus_musculus/Ensembl/GRCm38*` | `Mouse (GRCm38/mm10)` |
   | `Danio_rerio/Ensembl/GRCz11*` | `Zebrafish (GRCz11/danRer11)` |
   | `Drosophila_melanogaster/Ensembl/BDGP6` | `D. melanogaster (dm6)` |
   | `Saccharomyces_cerevisiae/Ensembl/R64-1-1` | `S. cerevisiae (sacCer3)` |

4. **Load the BAM file**: `File` → `Load from File...` → select the `.bam` file.
   IGV will automatically use the `.bam.bai` index if it's in the same directory.

5. **Navigate** to a gene of interest using the search box.

### Loading from a URL (if files are accessible via HTTP)

IGV can't send the API key, so loading by URL needs a share link token. Create one
(owner only) with:

```bash
curl -s -X PUT "${LAXY_API_URL}/job/<job_id>/accesstoken/" \
  -H "${AUTH_HEADER}" -H "Content-Type: application/json" \
  -d '{"expiry_time": null}' | jq -r '.token'
```

Then in IGV use `File` → `Load from URL...` with:
- File URL: `${LAXY_API_URL}/job/<job_id>/files/output/results/star_salmon/<sample>.markdup.sorted.bam?access_token=<token>`
- Index URL: the same with `.bam.bai`

Anyone with the token can read the job's files, so set an `expiry_time` (ISO 8601) or
delete the token afterwards (`DELETE ${LAXY_API_URL}/accesstoken/<token_id>/`).

## Troubleshooting Failed Runs

When a job has `"status": "failed"`, investigate the logs to determine the cause.
Read `references/troubleshooting.md` in this skill directory for detailed guidance
on interpreting each log file.

### Key log files to examine

| File | Path | What it tells you |
|------|------|-------------------|
| `run_job.out` | `output/run_job.out` | Main wrapper script output — start here |
| `nextflow.log` / `nextflow.err` | `output/` | Nextflow console output and errors |
| `.nextflow.log` | `output/.nextflow.log` | Nextflow engine log — pipeline-level errors |
| `post_nextflow.log` / `.err` | `output/` | Post-processing after the pipeline (counts, file registration) |
| `execution_trace_<timestamp>.txt` | `output/results/pipeline_info/` | Per-process execution stats (runtime, memory, exit codes) |
| `execution_report_<timestamp>.html` | `output/results/pipeline_info/` | Visual execution report |

### Quick diagnostic steps

1. **Check the exit code**:
   ```bash
   curl -s "${LAXY_API_URL}/job/<job_id>/" \
     -H "${AUTH_HEADER}" | jq '{status, exit_code}'
   ```

2. **Download and examine `run_job.out`** (the main log):
   ```bash
   curl -L -o run_job.out \
     "${LAXY_API_URL}/job/<job_id>/files/output/run_job.out?download" \
     -H "${AUTH_HEADER}"
   tail -100 run_job.out
   ```

3. **Check the Nextflow log**:
   ```bash
   curl -L -o nextflow.log \
     "${LAXY_API_URL}/job/<job_id>/files/output/.nextflow.log?download" \
     -H "${AUTH_HEADER}"
   grep -i "error\|fail\|exception" nextflow.log | tail -20
   ```

4. **Check the trace file** for per-process failures. Its name includes a timestamp,
   so find it in the output fileset first:
   ```bash
   OUTPUT_FILESET=$(curl -s "${LAXY_API_URL}/job/<job_id>/" -H "${AUTH_HEADER}" | jq -r '.output_fileset_id')
   TRACE=$(curl -s "${LAXY_API_URL}/fileset/${OUTPUT_FILESET}/" -H "${AUTH_HEADER}" |
     jq -r '.files[] | select(.name | startswith("execution_trace_")) | .path + "/" + .name' | tail -1)
   curl -L -o trace.txt "${LAXY_API_URL}/job/<job_id>/files/${TRACE}?download" -H "${AUTH_HEADER}"
   # Show processes that didn't complete (looks up the status column by name)
   awk -F'\t' 'NR==1{for(i=1;i<=NF;i++) if($i=="status") s=i; print; next} $s!="COMPLETED" && $s!="CACHED"' trace.txt
   ```

### Common failure causes

- **Download failures**: Input FASTQ URLs were inaccessible or returned errors. Check
  `run_job.out` for curl/wget errors.
- **Out of memory**: A process exceeded its memory allocation. Check trace.txt for
  processes with status `KILLED` or high `%mem` usage. The Nextflow log may show
  `Process exceeded memory limit`.
- **Disk space**: The compute node ran out of disk. Look for `No space left on device`
  in the logs.
- **Reference genome issues**: Wrong genome ID or missing reference files. Check
  `run_job.out` for errors related to genome/annotation downloads.
- **Annotation problems** (custom genomes): FASTA and GTF/GFF sequence names that don't
  match, or annotations without the expected features. Laxy checks for this early and
  reports it in `run_job.out`.
- **Pipeline bugs**: Rare but possible. Check the nf-core/rnaseq GitHub issues.

---

## OpenAPI Schema Reference

The full OpenAPI schema is available at:
- Swagger UI: https://api.laxy.io/api/v1/schema/swagger-ui/
- ReDoc: https://api.laxy.io/api/v1/schema/redoc/
- Raw schema: https://api.laxy.io/api/v1/schema/
