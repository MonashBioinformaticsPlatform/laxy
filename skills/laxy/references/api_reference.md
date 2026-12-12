# Laxy API Reference

This is a condensed reference for the Laxy REST API endpoints most relevant to
job submission and result retrieval.

**Base URL**: `https://api.laxy.io/api/v1` (override with `LAXY_API_URL` env var)

**Authentication**: All endpoints require an `Authorization: Bearer <API_KEY>` header,
using a named API key created at https://laxy.io/#/api-keys (avatar menu → **API Keys**),
set as the `LAXY_API_KEY` or `LAXY_API_TOKEN` env var.

Full interactive docs: https://api.laxy.io/api/v1/schema/swagger-ui/

---

## Endpoints

### Ping / Health Check

```
GET /api/v1/ping/
```

Returns system status. No auth required. Use to verify the API is reachable.

---

### User Profile

```
GET /api/v1/user/profile/
```

Returns the authenticated user's profile (`id`, `username`, `full_name`, `email`,
`profile_pic`). It does not return any tokens; use a named API key instead.

---

### SampleCart

#### Create

```
POST /api/v1/samplecart/
Content-Type: application/json
```

Body:
```json
{
  "name": "Optional cart name",
  "samples": [
    {
      "name": "sample_name",
      "files": [
        {
          "R1": {"name": "filename_R1.fastq.gz", "location": "https://..."},
          "R2": {"name": "filename_R2.fastq.gz", "location": "https://..."}
        }
      ],
      "metadata": {"condition": ""}
    }
  ]
}
```

Also accepts CSV via `Content-Type: text/csv`:
```
SampleA,ftp://bla_R1.fastq.gz,ftp://bla_R2.fastq.gz
SampleB,ftp://bla2_R1.fastq.gz,ftp://bla2_R2.fastq.gz
```
Columns: sampleName, R1 URL, R2 URL. Repeated sample names = merge groups.

Response: `{"id": "<samplecart_id>", "samples": [...], ...}`

#### Retrieve

```
GET /api/v1/samplecart/{uuid}/
```

#### Delete

```
DELETE /api/v1/samplecart/{uuid}/
```

---

### PipelineRun

#### Create

```
POST /api/v1/pipelinerun/
Content-Type: application/json
```

Body:
```json
{
  "pipeline": "nf-core-rnaseq",
  "sample_cart": "<samplecart_id>",
  "description": "Job description",
  "params": {
    "pipeline_version": "3.18.0",
    "description": "Job description",
    "genome": "Homo_sapiens/Ensembl/GRCh38.release-109",
    "nf-core-rnaseq": {"strandedness": "auto"},
    "fetch_files": [
      {"name": "s1_R1.fastq.gz", "location": "https://...", "type_tags": ["ngs_reads", "fastq"],
       "metadata": {"read_pair": "R1"}},
      {"name": "s1_R2.fastq.gz", "location": "https://...", "type_tags": ["ngs_reads", "fastq"],
       "metadata": {"read_pair": "R2"}}
    ]
  }
}
```

`sample_cart` must be one of the caller's own SampleCarts. The `params` object is
copied into the Job and validated when the Job is created (invalid values return 400).
Key fields:
- `pipeline_version`: one of the pipeline's `metadata.versions` (see `GET /api/v1/pipelines/`)
- `genome`: Reference genome ID (see below), or `null` with `user_genome`
  (`{"fasta_url": ..., "annotation_url": ...}`) for a custom reference
- `description`: Human-readable description (also set the top-level `description`, which
  the job list shows)
- `fetch_files`: **every input file the job downloads**: all read files, plus the custom
  genome FASTA and annotation if used (tagged `reference_genome` + `genome_sequence`/`fasta`
  or `genome_annotation`/`gtf`|`gff`). `sanitized_filename` is set by the server.
- `nf-core-rnaseq`: pipeline options, eg `strandedness` (`auto`, `unstranded`, `forward`,
  `reverse`), `skip_trimming`, `skip_alignment`, `has_umi`, `min_mapped_reads`

Response: `{"id": "<pipelinerun_id>", ...}`

#### Retrieve

```
GET /api/v1/pipelinerun/{uuid}/
```

---

### Pipelines

```
GET /api/v1/pipelines/
```

Lists the pipelines the user can run, with available versions in `metadata.versions`.
`nf-core-rnaseq` is public; others (eg `nf-core-rnaseq-brbseq`) need access granted.

---

### Job

#### Create

```
POST /api/v1/job/?pipeline_run_id=<pipelinerun_id>
```

Creates and starts the job. The `pipeline_run_id` query parameter links to the
PipelineRun (which must belong to the caller) that provides all the configuration.
Send an empty JSON body (`{}`).

Response includes:
```json
{
  "id": "<job_id>",
  "status": "created",
  "input_fileset_id": "...",
  "output_fileset_id": "...",
  "created_time": "...",
  "exit_code": null
}
```

#### Retrieve

```
GET /api/v1/job/{uuid}/
```

Returns full job details including `status`, `exit_code`, `input_fileset_id`,
`output_fileset_id`, `created_time`, `completed_time`.

**Job statuses**: `created`, `hold`, `starting`, `running`, `failed`, `cancelled`, `complete`

#### Cancel (PATCH)

```
PATCH /api/v1/job/{uuid}/
Content-Type: application/json

{"status": "cancelled"}
```

Other job fields are updated by the job itself on the compute host; users should
only use PATCH to cancel.

#### Delete

```
DELETE /api/v1/job/{uuid}/
```

#### Clone

```
POST /api/v1/job/{job_id}/clone/
```

Copies the job's PipelineRun and SampleCart (it does not create or start a Job).
Response: `{"pipelinerun_id": ..., "samplecart_id": ..., "pipeline": ...}`. To re-run,
optionally edit them (`PUT`/`PATCH /api/v1/pipelinerun/{id}/`), then
`POST /api/v1/job/?pipeline_run_id=<pipelinerun_id>`.

---

### Job Files

#### List files

Get the fileset ID from the job, then:
```
GET /api/v1/fileset/{fileset_id}/
```

Returns `{"files": [...]}` with each file having `id`, `name`, `path`, `location`,
`checksum`, `type_tags`, `metadata`. `path` starts with `input/` or `output/`.
Useful `type_tags`: `counts`, `degust`, `bam`, `bai`, `report`, `multiqc`.

#### Get file by path

```
GET /api/v1/job/{uuid}/files/{file_path}
```

- With `?download` → file content as an attachment
- Without `?download` → file content shown inline (HTML reports open in the browser)
- With the request header `Content-Type: application/json` → the File record as JSON

`file_path` is `<path>/<name>` from the fileset listing, relative to the job directory
(starting with `input/` or `output/`). It must match exactly; wildcards aren't supported.

#### Download a file by ID

```
GET /api/v1/file/{file_id}/content/{filename}?download
```

#### Download entire job as tarball

```
GET /api/v1/job/{job_id}.tar.gz            # whole job (also /job/{job_id}/download/)
GET /api/v1/job/{job_id}_input.tar.gz      # input directory only
GET /api/v1/job/{job_id}_output.tar.gz     # output directory only
GET /api/v1/job/{job_id}.tar.gz?path=output/results/featureCounts&path=output/nextflow.log
GET /api/v1/job/{job_id}.tar.gz?files=<file_id>,<file_id>
```

`path` (repeatable) selects files or directories relative to the job directory; `files`
selects File IDs. Both can be combined. Files on archive storage can take minutes to
start streaming (HTTP 504 means retry later).

---

### Degust Integration

```
POST /api/v1/action/send-to/degust/{file_id}/
```

Sends a counts matrix file to Degust (https://degust.erc.monash.edu/), using the job's
sample conditions from the SampleCart. Use a file tagged `degust` (eg
`output/results/featureCounts/counts.star_featureCounts.tsv`). Repeated calls return the
same Degust session.

Response:
```json
{
  "status": 200,
  "redirect": "https://degust.erc.monash.edu/degust/config.html?code=..."
}
```

---

### List Jobs

```
GET /api/v1/jobs/
Accept: application/json
```

Returns the authenticated user's jobs, newest first, paginated
(`{"count", "next", "previous", "results"}`; `?page=` and `?page_size=`).
Also supports `Accept: text/csv`.

---

### Access Tokens (for sharing)

```
GET /api/v1/job/{job_id}/accesstoken/
```

Returns the job's share token (`id`, `token`, `expiry_time`), or 204 if there isn't one.
Job owner only.

```
PUT /api/v1/job/{job_id}/accesstoken/
Content-Type: application/json

{"expiry_time": "2027-01-31T00:00:00Z"}   # or null for no expiry
```

Creates the share token, or updates its expiry. The share link is
`https://laxy.io/#/job/{job_id}/?access_token={token}`; API URLs for the job's files
accept the same `?access_token=` (read-only). Delete with
`DELETE /api/v1/accesstoken/{id}/`.

---

### ENA Lookup

```
GET /api/v1/ena/?accessions=SRR123456
```

Proxy for ENA REST API — returns metadata for ENA accessions as JSON.

```
GET /api/v1/ena/fastqs/?accessions=SRR123456
```

Returns FASTQ download URLs for ENA accessions — useful for getting input file
URLs from public datasets.

---

## Reference Genome IDs

Format: `Organism/Source/Assembly[.release-N]`

### Recommended genomes (with Ensembl annotation)

| Organism | ID | Notes |
|----------|----|-------|
| Human | `Homo_sapiens/Ensembl/GRCh38.release-109` | Latest Ensembl, recommended |
| Human (legacy) | `Homo_sapiens/Ensembl/GRCh37` | hg19 equivalent |
| Mouse | `Mus_musculus/Ensembl/GRCm39.release-109` | Latest Ensembl, recommended |
| Mouse (legacy) | `Mus_musculus/Ensembl/GRCm38.release-102` | mm10 equivalent |
| Mouse (iGenomes) | `Mus_musculus/Ensembl/GRCm38` | AWS iGenomes |
| Zebrafish | `Danio_rerio/Ensembl/GRCz11.97-noalt` | Recommended |
| Fruit fly | `Drosophila_melanogaster/Ensembl/BDGP6` | |
| Yeast | `Saccharomyces_cerevisiae/Ensembl/R64-1-1` | Recommended |
| C. elegans | `Caenorhabditis_elegans/Ensembl/WBcel235` | |
| Chicken | `Gallus_gallus/Ensembl/Galgal4` | |
| Arabidopsis | `Arabidopsis_thaliana/Ensembl/TAIR10` | |
| Rice | `Oryza_sativa_japonica/Ensembl/IRGSP-1.0` | |
| Pig | `Sus_scrofa/Ensembl/Sscrofa10.2` | |
| Maize | `Zea_mays/Ensembl/AGPv3` | |
| Soybean | `Glycine_max/Ensembl/Gm01` | |
| P. falciparum | `Plasmodium_falciparum/PlasmoDB/3D7-release-39` | |

### NCBI and UCSC alternatives

These are also available for human and mouse:
- `Homo_sapiens/NCBI/GRCh38`, `Homo_sapiens/UCSC/hg38`, `Homo_sapiens/UCSC/hg19`
- `Mus_musculus/NCBI/GRCm38`, `Mus_musculus/UCSC/mm10`

Prefer the Ensembl versions with explicit release numbers — they include bundled
reference FASTA and GTF annotation files with known checksums.

---

## Authentication Methods

The API supports multiple auth schemes:

1. **Named API key (recommended)**: `Authorization: Bearer laxy_…`
   - Create at https://laxy.io/#/api-keys (avatar menu → **API Keys**) or
     `POST /api/v1/user/api-keys/`; the secret is shown once

2. **JWT**: `Authorization: Bearer <jwt_token>`
   - Obtain via `POST /api/v1/auth/jwt/get/` with a username and password (local
     accounts only; Google-login users should use an API key), refresh via
     `POST /api/v1/auth/jwt/refresh/`

3. **DRF Token** (legacy): `Authorization: Token <drf_token>`
   - Existing tokens only, managed in the admin interface

4. **Session cookie**: For browser-based access

5. **Access tokens**: `?access_token=<token>` query parameter for sharing specific
   resources (read-only)
