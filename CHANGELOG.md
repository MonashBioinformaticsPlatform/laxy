# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Admin-only `GET /api/v1/compute-resource/` lists compute resources (`is_staff`, paginated). Same permission as the existing get/create/update endpoints. The list omits `extra` (SSH private keys); the single-resource endpoint still returns it. `laxy_list_compute_resources` uses the same shape.
- Named user API keys (create / list / revoke at `/api/v1/user/api-keys/`, **API Keys** page in the avatar menu) with optional expiry; secrets are shown once and stored hashed. Keys authenticate as the user on REST and MCP (`Authorization: Bearer laxy_…`).
- MCP 2.0 (stateless `2026-07-28`) endpoint at `/api/v1/mcp/` via `django-stateless-mcp`, with bearer auth (named API key, JWT or DRF token), tools for jobs/files/pipelines/genomes/ENA/remote-browse/sharing/tarballs/Degust, and optional write tools gated by `LAXY_MCP_ENABLE_WRITE_TOOLS`. File list is metadata-only; `laxy_get_download_urls` mints short-lived job-scoped `mcpdl.*` download tokens.
- Remote URL browse (`/api/v1/remote-browse/`): Zenodo record URLs such as `https://zenodo.org/records/{id}` are resolved via the Zenodo REST API to list depositor files with public `.../files/{name}?download=1` locations; site-specific handlers live in `laxy_backend.scraping.plugins` with optional extra plugins via `REMOTE_BROWSE_SITE_PLUGINS`. ownCloud/Nextcloud public folder shares (`/s/{token}`, optional `index.php/` prefix) are auto-detected via HTML markers or a PROPFIND probe on public WebDAV and listed before generic HTML scraping.
- Integration test suite in `tests/integration/` for JWT auth, file operations, Celery tasks, and external integrations
- `justfile` for common development commands (`just dev-up`, `just test`, etc.)
- PostgreSQL upgrade documentation in `POSTGRES_UPGRADE_PLAN.md`
- OpenAPI documentation via drf-spectacular at `/api/v1/schema/`, `/api/v1/schema/swagger-ui/`, `/api/v1/schema/redoc/`
- `--skip-alignment` option in nf-core-rnaseq v3.18.0 pipeline UI
- Added input and output tarball download endpoints: `/job/<id>_input.tar.gz` and `/job/<id>_output.tar.gz`
- Job tarball download (`/api/v1/job/<id>.tar.gz`) can archive a selection of the job's input and output files with `?files=<file_id>,<file_id>` and/or `?path=<file or directory>` (repeatable, relative to the job directory, eg `?path=output/results&path=input/reads`).
- Agent skill for using Laxy (`skills/laxy/`): job submission, monitoring, downloads, Degust, IGV and troubleshooting failed runs via the REST API or laxycli.
- Job page Input and Output file lists: folders can be selected with checkboxes as well as files, and a toolbar above the list downloads the selected files and folders as one `.tar.gz` (a single selected file downloads as itself).
- `detect_annotation_style.py` for nf-core-rnaseq / nf-core-rnaseq-brbseq job templates and `tests/test_detect_annotation_style.py` smoke tests; infers `--featurecounts_feature_type`, `--gtf_group_features`, `--gtf_extra_attributes`, `--featurecounts_group_type`, and conditional `--skip_*` flags from the user GTF/GFF3
- Auto-skip `--skip_rseqc`, `--skip_qualimap`, `--skip_bigwig`, `--skip_dupradar` for CDS-only/prokaryotic annotations (no introns / no exon rows)
- AGAT normalisation for custom references in nf-core-rnaseq and nf-core-rnaseq-brbseq `run_job.sh`: runs `agat_convert_sp_gxf2gxf.pl` in `quay.io/biocontainers/agat:1.6.1` (Apptainer) before annotation detection, writing a cleaned `annotation.agat.gff.gz` (proper `ID=`/`Parent=` hierarchy, preserves original `gene=` attribute) so nf-core/rnaseq `PREPARE_GENOME:GFFREAD` can convert it without producing an empty GTF on inputs that lack a feature hierarchy (e.g. SnapGene-exported GFF3).
- Pre-flight check that the genome FASTA and annotation share at least one sequence id; fails the job early with a clear, user-facing message instead of letting nf-core/rnaseq's `GTF_FILTER` later remove every annotation row and abort with the cryptic "All GTF lines removed by filters" error.
- `filter_annotation_features.py` for nf-core-rnaseq / nf-core-rnaseq-brbseq: for prokaryotic annotations (`ANN_PROKARYOTIC=yes`) trims the input to rows whose feature type matches the detected `ANN_FEATURE_TYPE` (dropping junk like SnapGene-exported `variation` rows with `end<start`) and expands each kept GFF3 row into a synthesised `transcript`/`exon`/`<feature_type>` hierarchy in GTF format with full `gene_id`/`transcript_id`/`gene_name`/`gene_biotype` attributes. Unique ids are derived from `ANN_GROUP_FEATURES` (with `_2`/`_3`/… suffixes for collisions) or auto-generated when the chosen attribute is absent. The pipeline then receives `--gtf` directly, skipping nf-core/rnaseq's lossy `gffread` synthesis step so RSEM (`MAKE_TRANSCRIPTS_FASTA`), STAR, `featureCounts`, `CUSTOM_TX2GENE`, and `gtf2bed` all see the eukaryotic-shaped annotation they expect. Skipped on eukaryotic data to preserve the multi-exon/transcript hierarchy RSEM/STAR rely on.
- Synthetic annotation corpus under `tests/data/annotation_corpus/`: a deterministic, bacterial-scale (two-chromosome, ~150 kb) FASTA + GTF/GFF3 + generated FASTQ fixture set for real end-to-end testing of annotation detection, filtering, and the FASTA/annotation seqid pre-flight. Twenty cases span Ensembl/GENCODE/RefSeq eukaryotes, NCBI/Bakta/Prokka/SnapGene prokaryotes, and failure modes (seqid mismatch, 8-column rows, empty files, CRLF/BOM, AGAT-converted inputs). Adding a new example is a three-step operation (drop the annotation file, add one line to the `META` table in `make_manifests.py`, regenerate manifests); reads auto-generate from each annotation's feature coordinates so no manual read authoring is required. Run with `just test-annotation-corpus` (fast tiers, no Django/containers) or `just test-annotation-corpus-e2e` (full nf-core/rnaseq).

### Removed
- `ACME_SSL_DOMAINS`, and the CI builds of the `laxy-static-nginx` and `ssl-certs` images. `docker/laxy-static-nginx/` and `docker/ssl-certs/` remain for one release, for rollback.
- User profile no longer displays the 14-day JWT. Use a named API key from the API Keys page for scripts, curl, and agents.
- Removed `coreapi` and `coreschema` dependencies (replaced with native DRF OpenAPI parameter support via `get_schema_operation_parameters`)
- `robox` package (Degust upload now uses `requests` multipart POST; no longer used elsewhere)
- AGAT preprocessing is not applied inside `featurecounts_postnfcore.nf` (`PREPARE_ANNOTATION` decompresses/unlinks only); custom-reference AGAT rewriting lives in pipeline `run_job.sh` ahead of nf-core/rnaseq instead.

### Fixed
- Job input and output FileSets created through the API are owned by the job owner from the start (previously their owner was only set once output files were indexed). A data migration fills in the owner of existing job FileSets.
- Remote commands over SSH (Fabric) now run in a non-login `bash --noprofile --norc` shell, so warnings printed by profile scripts on compute hosts (eg Lmod `MODULEPATH` warnings) no longer end up in parsed output such as tarball size estimates and remote file listings. Job scripts are still started with a login shell.
- `estimate_job_tarball_size` now skips expired jobs instead of running a full `tar` over the archived job directory, so a bulk admin "Estimate tarball size" action over old jobs no longer fills the low-priority queue and delays indexing of newly completed jobs.
- `input_fileset_id` on job creation is used instead of crashing with HTTP 500.
- `celery-beat` starts again under Celery 5 (`-s` now follows the `beat` subcommand), so the scheduled `expire_old_jobs` and `clean_orphan_obj_perms` tasks run. The schedule file is stored on the `celerybeat-schedule` volume so it persists across container restarts.
- Job input downloads via Apptainer no longer die with `Could not find a suitable TLS CA certificate bundle` when the compute node trust store is a RHEL path (`/etc/pki/tls/certs/ca-bundle.crt`) that the Debian downloader image does not have. The host bundle is copied onto the bind-mounted job directory and the container TLS env vars point at that copy.
- API keys page uses the full content width and stays centred. Create and Revoke are no longer clipped when the row or table is narrow.
- MCP `laxy_submit_job` stores read URLs as `{name, location}` file objects and fills `params.fetch_files` from those reads and any custom genome URLs, so job creation no longer crashes on a bare URL string. Job creation also accepts a sample cart that still has bare URL strings.
- eMudhra / emSign CA compromise: images now build on Python 3.12.16 and Node.js 24.22.1, with `certifi>=2026.10.19`, `pip>=26.2.2`, and an upgraded OS CA bundle. Conda job setup upgrades base `conda` / `certifi` / `pip` when they are older than the patched releases.
- MCP `laxy_clone_job`: return `pipelinerun_id` / `samplecart_id` successfully (clone does not create a Job). Added `laxy_start_job` plus get/update tools for pipeline runs and sample carts so agents can clone → edit → start.
- MCP `laxy_cancel_job`: cancel a job via the same `PATCH status=cancelled` path as the web UI.
- MCP: paginated `laxy_list_jobs` / `laxy_list_job_files` with richer filters; job share (`laxy_share_job` / get / revoke), tarball download URLs, ENA + remote-browse helpers, and `laxy_send_to_degust`.
- MCP `laxy_list_job_files` is metadata only; `laxy_get_download_urls` mints one job-scoped `mcpdl.*` token (default 1h, max 3h). `laxy_clone_job` treats HTTP 2xx as success and can apply overrides then start. `laxy_list_jobs` uses `page`/`page_size` (default 10) and a status enum. `laxy_list_compute_resources` is staff-only and omitted from `tools/list` unless the MCP token is a Django staff user. Share links created via MCP always expire (default 7 days). File-content proxy read timeout is 1 hour.
- MCP download tokens use `mcpdl.` prefix (max TTL 3h). `laxy_revoke_download_tokens` invalidates them; `laxy_revoke_job_share` only removes the UI share link.
- MCP diagnose/read tools: `laxy_diagnose_job`, `tail_lines`/`grep` on `laxy_read_job_file`, event-log `offset` and `event` filter. `laxy_submit_job`, `laxy_start_job`, and `laxy_clone_job` accept `dry_run`. `laxy_samples_from_ena` builds submit samples. `laxy_send_to_degust` accepts `job_id`. Job responses include `job_url`. `laxy_list_jobs` status is a schema enum. `laxy_get_job_share` is read-only; `laxy_share_job` only writes.
- `ssl-certs-cron` Docker image: moved off a pinned Debian bullseye Python base (apt security-mirror 404s) to `python:3.12-slim-bookworm`
- Added missing `beautifulsoup4` dependency required by `laxy_backend.scraping` and `laxy_backend.filesender`
- **Send to Degust** - Fixed upload failure (`TypeError: 'Form' object does not support item assignment`, issue #295) by replacing Robox form scraping with direct multipart `requests` upload to the Degust API; upload and session settings are now sent in a single multipart POST (separate settings POST requires CSRF and caused 502 on first request while caching a partial session URL)
- **laxydl** input downloads no longer fail instantly on a transient CDN error. The aria2c downloader used `max-file-not-found=1`, so a single spurious 404-class response (e.g. a jsDelivr edge node still populating its cache under concurrent load) aborted the whole download in ~1s, ignoring the configured `max-tries`/`retry-wait`; raised to `5` so such responses are retried. The non-aria2c (`requests`) path now also retries on 429/500/503/504 (previously only 502).
- nf-core-rnaseq / nf-core-rnaseq-brbseq jobs: `laxy_nextflow.config` sets `params.igenomes_base` without a trailing slash so iGenomes S3 paths are not built as `igenomes//species/...` (invalid object keys / missing reference). Added `aws.client.anonymous` and `eu-west-1` for the public `ngi-igenomes` bucket; `run_job.sh` exports `AWS_EC2_METADATA_DISABLED=true` so the AWS SDK does not attempt EC2 instance metadata from inside Docker (noisy `NoRouteToHost` to `169.254.169.254`).
- Added explicit `setuptools>=75,<82` dependency for Python 3.12+ compatibility (`fs`/PyFilesystem2 requires `pkg_resources`, which was removed in setuptools 82)
- AGAT `apptainer exec`: set `TMPDIR`/`TMP`/`TEMP` via `--env` and `--pwd` to a subdirectory of the bind-mounted staging dir so Parallel::ForkManager and AGAT's `agat_log_<input>/` directory don't try to write under unmounted (read-only) job paths.
- Nextcloud/ownCloud shared folder file downloads now use the new-style `/public.php/dav/files/{token}/` WebDAV endpoint (Nextcloud 29+), with automatic fallback to the legacy `/public.php/webdav/` endpoint for older instances
- CI/unit test Docker Compose stack now uses a healthchecked, isolated `db-test` Postgres and cleans up containers/volumes on failure to prevent stale test DB state
- Custom reference annotations for nf-core-rnaseq: bacterial/non-standard GTF/GFF3 handling now uses the inferred annotation flags (above); annotation filenames are normalised for nf-core schema compliance (`.gff3`/`.gff3.gz` exposed as `.gff`/`.gff.gz` via symlinks; plain `.gff`/`.gtf` re-gzipped), and `--gtf` vs `--gff` is chosen from the file's content rather than its extension. Post-run featureCounts and Salmon `.biotypes.tsv` merging tolerate missing `gene_biotype` and varying gene-info column counts (`merge_biotypes.py` / `merge_featurecounts.py`)
- Annotation gzip detection now uses file magic bytes, so files misnamed `.gz` (or gzipped without the `.gz` suffix) are handled correctly
- `merge_featurecounts.py`: `cleanup_featurecounts()` now casts `Chr`/`Start`/`End`/`Strand` to strings before splitting, so the merge step works for single-block (prokaryotic) annotations where pandas would otherwise infer numeric dtypes and fail with `Can only use .str accessor with string values!`
- `get_job_template_files()` (`laxy_backend.tasks.job`) now skips `__pycache__/` directories, `*.pyc`/`*.pyo` and `.DS_Store` so local-dev artifacts (created by running tests or `py_compile` on pipeline scripts under `templates/`) can no longer leak into the job skeleton and crash `start_job` with `'utf-8' codec can't decode byte 0xa7` from `render_to_string` trying to read Python bytecode as a template.
- nf-core-rnaseq / nf-core-rnaseq-brbseq `post_nextflow_pipeline` (`run_job.sh`): internal iGenomes runs (`--genome` only, no `ANNOTATION_FILE`) no longer expand an unset `ANNOTATION_FILE` under `set -u`. The post-nf-core featureCounts step now resolves `*.filtered.gtf` from `output/results/genome/` (when `save_reference` published it) or from `output/work/`, otherwise skips with a clear `JOB_INFO` message.
- `filter_annotation_features.py`: a flat, CDS-only **prokaryotic GTF** (no existing `exon`/`transcript` rows) is now expanded into the same synthesised `transcript`/`exon`/`<feature_type>` hierarchy as GFF3 input, gated by a new `--prokaryotic` flag wired from `ANN_PROKARYOTIC` in `agat_normalize_annotation.sh`. Previously GTF input was always passed through unchanged on the assumption it was already self-contained, which left flat prokaryotic GTF CDS-only (no exon rows), breaking STAR/Salmon at the e2e pipeline stage. Eukaryotic GTF passthrough behaviour is unchanged.
- `JobSerializerRequest.create()`: `compute_resource` in the job creation POST body is now correctly resolved. The field's `source="compute_resource.id"` made DRF build a nested `{"id": ...}` dict in `validated_data` instead of a flat id, so `ComputeResource.objects.get(id=<dict>)` always raised `DoesNotExist` and silently fell back to auto-selecting a compute resource.
- `JobCreate.post()`: creating a job with `status=hold` no longer 500s. The early-return response for held jobs now uses `JobSerializerResponse` (same as the normal success response) instead of `JobSerializerRequest.data`, which raised `'FileSet' object is not iterable` because its `depth=1` Meta option and its explicit `input_files=FileSerializer(many=True)` field both tried to handle the `input_files` FK.
- nf-core-rnaseq / nf-core-rnaseq-brbseq `run_job.sh`: jobs submitted without explicitly setting `min_trimmed_reads`/`min_mapped_reads` (not exposed in the web UI) no longer crash instantly with `null: unbound variable`. `jq -e` prints `"null"` to stdout before exiting 1 on a missing/null key, so `$(jq -e ... || echo <default>)` captured both lines and corrupted the `local -i` assignment; switched to jq's `// "<default>"` operator, which resolves the default inside jq itself.
- **laxydl**: incomplete downloads are no longer treated as finished. `--skip-existing` resumes when the cache file is shorter than `Content-Length` or an `.aria2` control file remains; aria2 errors are retried with backoff instead of publishing the partial; the native downloader resumes a short file, retries dropped connections, and uses connect/read timeouts so a stall does not hang the job.
- **laxydl**: a resumed download can get a `416 Range Not Satisfiable` from a CDN whose byte-range cache is stale relative to its full-object cache (eg jsDelivr serving a mutable git branch ref shortly after a push) even though a fresh full download of the same URL succeeds. The local file is now discarded and the download retried from scratch instead of aborting the job.
- `JobSerializerResponse.update()`: `PATCH /job/{id}/` with a `compute_resource` field now works instead of returning an unhandled 500. Same root cause as the `JobSerializerRequest.create()` fix above (`source="compute_resource.id"` makes DRF build a nested `{"id": ...}` dict in `validated_data`), but on the update path `_update_attrs()` passed that dict straight to `setattr()`, and Django refuses to assign a dict to a `ForeignKey` (`ValueError: Cannot assign "{'id': ...}"`). The dict is now unwrapped and resolved to a `ComputeResource` instance (or `None` to clear it) before `_update_attrs()` runs; an unknown id now raises a 400 validation error rather than a 500.

### Changed
- Caddy (`laxy-static-caddy` image) replaces the `nginx` and `ssl-certs-cron` services. It serves the frontend, proxies the API, and obtains and renews its own Let's Encrypt certificates, so the certbot container and the host cron job are no longer needed. Site addresses come from `LAXY_FRONTEND_URL` and `LAXY_FRONTEND_API_URL`; certificates persist in the `caddy_data` volume. The proxy re-resolves `django` replicas every 10 s instead of once at start-up. See `docs/docker.md`.
- Prod `django` start runs `makemigrations --check` instead of `makemigrations`, and exits before `migrate` if a migration file is missing. A unit test runs the same check.
- dev, local-dev and unit-test containers that mount the checkout run as the host user (`LAXY_UID` / `LAXY_GID`, set by `compose.sh` and `just`). Dev celery-beat keeps its schedule in `/tmp`.
- nf-core-rnaseq and nf-core-rnaseq-brbseq job scripts pull `ghcr.io/monashbioinformaticsplatform/laxy/laxy-downloader:latest` instead of a pinned commit tag.
- Rearrange laxy Dockerfile to improve build speed via caching 
- Conda trust-store upgrade on a compute node logs `Updating conda environment.` instead of the conda, certifi and pip versions.
- Job conda setup uses the OS CA bundle for the shared base install instead of solving an upgrade of the `conda` package. Pipeline envs still get a pip/certifi upgrade after activation, and TLS env vars are pointed back at the OS bundle because `conda activate` resets them to that env's own `ca-certificates` file.
- Job `send_event` curl when `DEBUG=yes`: use `-v` instead of `-vvv` so logs stay at HTTP header level without per-byte transfer trace noise from recent curl.
- AGAT normalisation for custom references leaves the original uploaded annotation file in `input/reference`; only `ANNOTATION_FILE` is switched to `annotation.agat.gff.gz` for the pipeline.
- **laxy_downloader**: packaging moved from `setup.py` to `pyproject.toml` (PEP 621, setuptools); `requires-python` is `>=3.10`; optional `[dev]` extra includes pytest
- **laxy_downloader**: renamed internal module `laxy_downloader.downloader` to `laxy_downloader.core` to avoid a generic `downloader` package name ([issue #60](https://github.com/MonashBioinformaticsPlatform/laxy/issues/60))
- Job page **Input** and **Output** tabs: download section titled **Downloads** with separate links for the full job archive, input-only archive, and output-only archive (using existing `_input.tar.gz` / `_output.tar.gz` endpoints); tarball cloud-download asks for confirmation with an approximate total size when known, and shows a yellow warning icon when that estimate exceeds 100 MB
- **Django 5.2.11** - Pinned to 5.2.11 release
- **Python 3.6 to 3.12** - Major Python version upgrade
- **Django 2.2 to 5.x** - Major Django version upgrade with all compatibility fixes
- **PostgreSQL 10 to 15** - Database upgrade (requires data migration, see `POSTGRES_UPGRADE_PLAN.md`)
- **Celery 5.5** - Task queue upgrade with updated configuration
- **Django REST Framework 3.16** - API framework upgrade
- **Authentication & Authorization Dependencies**:
    - `django-oauth-toolkit` updated to 3.x
    - `drf-social-oauth2` updated and verified
    - JWT authentication migrated from `rest_framework_jwt` to `djangorestframework-simplejwt`
- **WebDAV client** - Replaced `webdavclient3` with `webdav4` for Python 3.12 compatibility
- **Web scraping** - Replaced `robobrowser` with `robox` for Python 3.12 compatibility
- **OpenAPI schema** - Replaced `drf_openapi` with `drf-spectacular`
- **Code Modernization**:
    - Django storage API updated from `get_storage_class()` to `import_string()`
    - Django `force_text` replaced with `force_str` throughout codebase
    - Django `unique_together` replaced with `UniqueConstraint` in `FileLocation` model
    - `django-guardian` configuration updated to use `GUARDIAN_MONKEY_PATCH_USER = False`
    - AppConfig classes updated with explicit labels for Django 5.x strict validation
    - Signal handlers optimized to check `update_fields` to prevent unnecessary database writes
    - f-strings used instead of `%s` formatting in many files
- GitHub Actions workflows updated to use `actions/checkout@v4` and GHCR (`ghcr.io`)
- Development dependencies modernised (pytest 8.x, ruff, black 24.x)
- New Django app `laxy_genomes` for reference genome configuration (`laxy_genomes/data/genomes.py`); public list endpoint is `GET /api/v1/genomes/`

### Fixed
- **API Compatibility**:
    - Refactored Views to use `get_request_serializer()` and `get_response_serializer()` methods instead of direct attribute access (DRF 3.x compatibility)
    - Fixed `permission_denied()` method signature compatibility in `JSONView`
    - Resolved `JobCreate` serialization issues by implementing distinct `JobSerializerResponse`
- **Authentication & CSRF**:
    - Applied `csrf_exempt` decorators to Login and Logout API views to support Django 5.x CSRF protection
    - configured `CSRF_TRUSTED_ORIGINS` to include port numbers (e.g., `localhost:8002`)
    - Fixed OAuth2 social login flows and token conversion endpoints
- **File Operations**:
    - File creation API auto-populates `name` and `path` from `location` URL
    - `JobFileView.put()` uses partial update for existing files
    - `FileCreate.post()` returns response with `id` field

### Removed
- `drf_openapi` package (replaced by drf-spectacular)
- `rest_framework_jwt` package (replaced by djangorestframework-simplejwt)
- `robobrowser` package (replaced by robox)
- `webdavclient3` package (replaced by webdav4)
- `django-allauth` package (was unused)
- `shell-notebook` (generally unused)

### Security
- The proxy sets HSTS, `X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin` on both sites, and `X-Frame-Options: DENY` on the frontend. Caddy's TLS defaults (TLS 1.2+) replace hand-set ciphers. API request bodies are limited to 100 MB (was 1 TB). Port 80 only redirects the configured host names.
- Tokens are shortened in logs: `access_token` values to their first 6 characters (Caddy and WAF logs, Django and gunicorn request lines) and JWTs to their last 6, including the per-job callback JWTs that Celery logged in full in task results and a Django debug line.
- The [caddy-waf](https://github.com/fabriziosalmi/caddy-waf) web application firewall inspects requests on prod and dev, with all rules in log-only mode while normal traffic is profiled. Site-specific rules can be added from the gitignored `caddy/waf.d/`, and site-specific access rules (eg an IP allowlist) from the gitignored `caddy/site.d/`, which is included at the start of both site routes. It is built with a small patch (`docker/laxy-static-caddy/caddy-waf-redact-uri.patch`) so its per-request log line doesn't record tokens.
- The Laxy image and prod app services (`django`, `queue-*`, `celery-beat`, `flower`) run as the unprivileged `laxy` user instead of root, with `no-new-privileges` and all Linux capabilities dropped in every environment. CI checks this with `scripts/check-container-users.sh`. Prod's `celerybeat-schedule` volume must be owned by uid 999.
- Password hashers updated to prioritise Argon2
- JWT token handling modernised with djangorestframework-simplejwt
- CORS and CSRF configurations tightened to require proper URL schemes
- Google logins are restricted to `LAXY_ALLOWED_EMAIL_DOMAINS` / `LAXY_ALLOWED_EMAILS` (renamed from `LAXY_SOCIAL_AUTH_GOOGLE_OAUTH2_WHITELISTED_DOMAINS` / `_EMAILS`, which are no longer read). A custom `auth_allowed` pipeline step replaces social-core's: it refuses logins with no email or an unverified Google email, and refuses all Google logins when both lists are empty unless `LAXY_DEBUG=yes`.
- Job params are validated when a Job is saved, and invalid params are returned as HTTP 400:
  - `genome` must be null or a known reference genome.
  - `pipeline_aligner` and `pipeline_version` are restricted to safe characters, and `pipeline_version` can't be `.` or `..`.
  - nf-core `min_mapped_reads` / `min_trimmed_reads` must be non-negative integers.
- `fetch_files[].sanitized_filename` is always derived server-side from `name`.
- Job scripts and laxydl use only sanitised names for genome files and nf-core sample IDs. The nf-core scripts no longer evaluate the min-reads options as bash arithmetic.
- `sanitize_filename` no longer returns `.`, `..`, an empty name or a leading `-`.
- User-derived values are no longer passed through Fabric's `shell_env`.
- File locations are restricted:
  - `file://` locations can no longer be created through the API, and are only readable below the new `FILE_LOCATION_ROOT` setting (unset by default, which disables them).
  - `laxy+sftp://` locations must be below a job directory owned by the user (or the job owner, for bulk registration) and may not contain `..`. Reads and deletes on the compute host refuse such paths too.
  - Server-side fetches of user URLs (file content proxying, filename lookups, remote browse) refuse hosts that resolve to private, loopback, link-local or other non-public addresses, including after redirects.
- laxydl unpacks tar and zip archives with Python's `tarfile` (`data` filter) and `zipfile` instead of `tar` and `unzip`. Links that resolve outside the destination, device files, absolute or `..` paths and zip symlink entries are refused, and an archive must fit in the free disk space (and have at most 100,000 members). Archive member names from a URL `#fragment` may not start with `-`, be absolute or contain `..`. Files extracted from a `#fragment` are name-sanitised like other unpacked archives.
- laxydl no longer copies an existing partial file from the job directory into the shared download cache, and checks and cleans up cache entries while holding the same lock used for downloading.
- `add_to_manifest.py` skips symlinks that resolve outside the job directory or the download cache, and both it and `laxy2nfcore_samplesheet.py` write CSV with the `csv` module so filenames containing commas, quotes or newlines can't add columns or rows. `laxy2nfcore_samplesheet.py` no longer follows directory symlinks when scanning unpacked archives, and fails if a read file resolves outside the reads directory or the download cache.
- Docker Compose publishes Flower, RabbitMQ management, Postgres, Splash and the dev `fake-cluster` SSH port on `127.0.0.1` only (prod and dev), so they stay host-local if the firewall is missing. Use an SSH tunnel for remote access. In `local-dev` every published port (including the Django API, debugger and frontend) is bound to `127.0.0.1`.
- FileSet tarball downloads archive the input or output directory of the FileSet's job, and `FileSet.path` is read-only in the API. Tarball commands sent to compute hosts are shell-quoted.
- `GET /api/v1/accesstokens/` lists only the caller's own share tokens (superusers still see all). `PUT /api/v1/job/<id>/accesstoken/` only accepts `expiry_time`, so an existing token can't be pointed at a different object.
- Share tokens (including MCP `mcpdl.*` download tokens) are read-only for Files and FileSets. Token holders can still open a job's Degust session, but not force a new one.
- FileSets, SampleCarts and PipelineRuns are only accessible to their owner (and superusers, plus read-only share tokens for FileSets). `GET /api/v1/job/<id>/accesstoken/` is limited to the job owner.
- Job creation, job cloning, File creation and PipelineRun creation only accept IDs of FileSets, Files, SampleCarts and PipelineRuns owned by the caller.
- File content viewed inline (eg HTML reports) is served with `Content-Security-Policy: sandbox`, so it runs in an isolated origin without access to Laxy cookies or storage. Scripts still run, so interactive reports such as MultiQC work (except settings MultiQC saves in browser storage). PDFs are exempt because Chrome won't display them sandboxed.
- `GET /api/v1/user/profile/` no longer returns a JWT or DRF authtoken. Use a named API key instead.
- Cached Degust session URLs are only followed when they point at the `DEGUST_URL` host.
- Only superusers can choose a specific compute resource for a job (on job creation, via MCP or laxycli `--compute_resource_id`) or change a job's compute resource. Other users can only name the resource that would be selected automatically (the highest-priority online resource allowed for their email domain).
- `GET /api/v1/file/<id>/` checks access before reading file content. The job, pipeline and event log list endpoints require authentication (or, for event logs, a valid share token for the job). The admin `register-job-files` task trigger is `POST` only.

## [Previous Versions]

See git history for changes prior to the major dependency upgrade.