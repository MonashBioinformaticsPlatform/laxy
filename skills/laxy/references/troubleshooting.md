# Troubleshooting Failed Laxy Jobs

When a job has `"status": "failed"`, use the logs to diagnose the issue.
Work through these steps in order — most problems are caught in the first file.

## Log file hierarchy

Start with `run_job.out` and work down as needed:

```
output/
├── run_job.out              ← Main wrapper script log (START HERE)
├── job_env.out              ← Environment the job ran with
├── nextflow.log             ← Nextflow console output
├── nextflow.err             ← Nextflow console errors
├── .nextflow.log            ← Nextflow engine log
├── post_nextflow.log / .err ← Post-processing after the pipeline
└── results/
    └── pipeline_info/
        ├── execution_trace_<timestamp>.txt    ← Per-process execution stats
        ├── execution_report_<timestamp>.html  ← Visual execution report
        └── execution_timeline_<timestamp>.html
```

File paths in the API must be exact. Names with timestamps (and per-sample files) have
to be looked up in the job's output fileset first:

```bash
OUTPUT_FILESET=$(curl -s "${LAXY_API_URL}/job/<job_id>/" -H "${AUTH_HEADER}" | jq -r '.output_fileset_id')
curl -s "${LAXY_API_URL}/fileset/${OUTPUT_FILESET}/" -H "${AUTH_HEADER}" |
  jq -r '.files[] | .path + "/" + .name' | grep pipeline_info
```

## Step 1: Check run_job.out

This is the output of the main wrapper script that orchestrates the entire job.
It captures:
- Environment setup
- Input file downloads
- Nextflow invocation
- Post-processing steps
- Final exit code

**What to look for:**
- `curl` or `wget` errors → input file download failures
- `No space left on device` → disk full
- `Permission denied` → compute resource access issues
- `command not found` → missing dependencies
- `ERROR` or `FATAL` near the end of the file
- The final exit code (non-zero = failure)

```bash
# Download and examine
curl -L -o run_job.out \
  "${LAXY_API_URL}/job/<job_id>/files/output/run_job.out?download" \
  -H "${AUTH_HEADER}"

# Check the end for errors
tail -50 run_job.out

# Search for common error patterns
grep -in "error\|fail\|fatal\|exception\|denied\|no space" run_job.out
```

## Step 2: Check .nextflow.log

This is the Nextflow engine's own log. If the pipeline started running but a
specific process failed, the details will be here.

**What to look for:**
- `Process ... terminated with an error exit status` — identifies the failing process
- `Error executing process` — followed by the work directory and command
- `Caused by:` — the root cause exception
- `NOTE: Process ... exceeded memory limit` — out-of-memory kill
- Timeout errors

```bash
curl -L -o nextflow.log \
  "${LAXY_API_URL}/job/<job_id>/files/output/.nextflow.log?download" \
  -H "${AUTH_HEADER}"

# Find errors
grep -i "error\|fail\|exception\|terminated" nextflow.log | tail -30

# Find the specific failing process work directory
grep "Error executing process" nextflow.log
```

## Step 3: Check the execution trace

The Nextflow trace file (`output/results/pipeline_info/execution_trace_<timestamp>.txt`)
is a TSV with one row per task. Key columns:
- `task_id` — task identifier
- `name` — process name (e.g., `STAR_ALIGN (sample1)`)
- `status` — `COMPLETED`, `CACHED`, `FAILED`, `ABORTED`
- `exit` — task exit code (137 usually means killed for memory)
- `duration` — time from submission to completion
- `realtime` — time the task actually ran
- `%cpu` — CPU usage
- `peak_rss` — peak memory usage
- `peak_vmem` — peak virtual memory

```bash
TRACE=$(curl -s "${LAXY_API_URL}/fileset/${OUTPUT_FILESET}/" -H "${AUTH_HEADER}" |
  jq -r '.files[] | select(.name | startswith("execution_trace_")) | .path + "/" + .name' | tail -1)
curl -L -o trace.txt "${LAXY_API_URL}/job/<job_id>/files/${TRACE}?download" -H "${AUTH_HEADER}"

# Tasks that didn't complete (columns are looked up by name)
awk -F'\t' 'NR==1{for(i=1;i<=NF;i++){if($i=="status")s=i}; print; next} $s!="COMPLETED" && $s!="CACHED"' trace.txt

# Tasks that exited with 137 (usually out of memory)
awk -F'\t' 'NR==1{for(i=1;i<=NF;i++){if($i=="exit")e=i}; print; next} $e=="137"' trace.txt
```

## Step 4: Check .err files

Additional stderr files in the output directory (`nextflow.err`, `post_nextflow.err`)
may contain error details from specific stages of the wrapper script.

```bash
# List any .err files
curl -s "${LAXY_API_URL}/job/<job_id>/" \
  -H "${AUTH_HEADER}" | jq -r '.output_fileset_id' | \
  xargs -I{} curl -s "${LAXY_API_URL}/fileset/{}/" \
    -H "${AUTH_HEADER}" | jq '.files[] | select(.name | endswith(".err")) | .path + "/" + .name'
```

## Step 5: Examine the execution report

The Nextflow execution report is an HTML file with visual summaries of:
- Timeline of process execution
- Resource usage (CPU, memory, disk)
- Process completion status

Find its exact name in the fileset (as above), then download it and open it in a
browser, or open `https://laxy.io/#/job/<job_id>` and view it from the file list:
```bash
curl -L -o execution_report.html \
  "${LAXY_API_URL}/job/<job_id>/files/output/results/pipeline_info/execution_report_<timestamp>.html?download" \
  -H "${AUTH_HEADER}"
```

## Common failure patterns

### Download failures

**Symptoms**: Error early in `run_job.out`, curl/wget returning HTTP 403/404/timeout.

**Causes**:
- Input FASTQ URLs are incorrect, expired, or require authentication
- The hosting server was temporarily unavailable
- URLs contain spaces or special characters that weren't properly encoded

**Resolution**: Verify input URLs are accessible. Try downloading one manually with
`curl -I <url>` to check the response code.

### Out of memory (OOM)

**Symptoms**: Process status `KILLED` in trace.txt, `exceeded memory limit` in
.nextflow.log, exit code 137.

**Causes**:
- Very large genomes or deeply sequenced samples
- STAR aligner is particularly memory-hungry for large genomes

**Resolution**: The pipeline may need more memory allocated. This is configured
on the compute resource side. Contact the Laxy administrators if this is a
recurring issue.

### Disk space

**Symptoms**: `No space left on device` in run_job.out or .nextflow.log.

**Causes**: The compute node's scratch space was exhausted by intermediate files.

**Resolution**: Contact Laxy administrators. For very large datasets, a compute
resource with more disk space may be needed.

### Reference genome not found

**Symptoms**: Errors in run_job.out about missing genome files, or Nextflow failing
at the genome preparation stage.

**Causes**:
- Incorrect genome ID specified
- iGenomes reference not available at the expected S3 path

**Resolution**: Verify the genome ID is in the supported list. For custom genomes
with explicit FASTA/GTF files (e.g., `Ensembl/GRCh38.release-109`), the files
are fetched from Ensembl FTP — check if those URLs are still valid.

### Pipeline version incompatibility

**Symptoms**: Nextflow errors about missing processes or configuration issues.

**Causes**: The specified `pipeline_version` may not be compatible with the
compute environment or Nextflow version.

**Resolution**: Use the latest available version (currently `3.18.0` for nf-core/rnaseq;
see `GET /api/v1/pipelines/`).

### Custom genome annotation problems

**Symptoms**: The job fails early with a message (in `run_job.out` and the job's event
log) saying the genome FASTA and annotation use different sequence ids and share no
overlap, or nf-core/rnaseq reports that all GTF lines were removed by filters.

**Causes**: The annotation's sequence names (column 1) don't match the FASTA headers
(eg `chr1` vs `1`), or the annotation lacks the features the pipeline needs.

**Resolution**: Use a FASTA and GTF/GFF3 from the same source and release.

### Downloads of results stall or return 504

**Symptoms**: A file or tarball download hangs for minutes or fails with HTTP 504,
usually for older jobs.

**Causes**: The job's files have been moved to archive (tape-backed) storage and are
being recalled.

**Resolution**: Wait a few minutes and retry; once recalled, downloads are fast.

### Network/SSH failures

**Symptoms**: Connection timeouts, SSH key errors, host unreachable.

**Causes**: The compute resource may be offline or the SSH credentials expired.

**Resolution**: This is an infrastructure issue. Contact Laxy administrators.

## Getting help

If the logs don't reveal the issue:

1. Check the job in the web UI: `https://laxy.io/#/job/<job_id>`
2. Look at the event log for the job:
   ```bash
   curl -s "${LAXY_API_URL}/eventlogs/?object_id=<job_id>" \
     -H "${AUTH_HEADER}" | jq '.results[] | {timestamp, event, message}'
   ```
3. Try re-running the job (transient failures may resolve). Cloning copies the job's
   PipelineRun and SampleCart; then start a new job from the copied PipelineRun:
   ```bash
   PIPELINERUN_ID=$(curl -s -X POST "${LAXY_API_URL}/job/<job_id>/clone/" \
     -H "${AUTH_HEADER}" | jq -r '.pipelinerun_id')
   curl -s -X POST "${LAXY_API_URL}/job/?pipeline_run_id=${PIPELINERUN_ID}" \
     -H "${AUTH_HEADER}" -H "Content-Type: application/json" -d '{}'
   ```
