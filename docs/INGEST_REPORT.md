# CareCover - Ingestion Report
<!-- generated:start -->
## Configuration
- Ingestion concurrency: 1
- Ingestion rate limit: 12.0 requests per minute
- Chunk strategy: structure
- Chunk token limit: 400
## Latest 1 ingestion job(s)
### Job 1
- Requested: 7
- Actual item rows: 7
- Item-count mismatch: False
- Queued: 0
- Running: 0
- Done: 6
- Skipped: 0
- Failed: 1
- Unrecognized statuses: 0
- Pages: 1037
- Estimated elapsed time (latest item update minus job creation): 992.6 seconds (16.54 minutes)
## Combined results for the 1 latest job(s)
- Requested items: 7
- Actual item rows: 7
- Jobs with item-count mismatches: 0
- Queued: 0
- Running: 0
- Done: 6
- Skipped: 0
- Failed: 1
- Pages processed: 1037
- Sum of per-job elapsed-time estimates: 16.54 minutes
- Documents in database (excluding records): 6
- Distinct document IDs: 6
## Corpus chunk statistics
- Documents represented in chunks: 0
- Total chunks: 0
- Leaf chunks: 0
- Parent chunks: 0
- Estimated leaf-chunk tokens (includes overlap): 0
- Average leaf-chunk tokens: 0.0
- Minimum leaf-chunk tokens: N/A
- Median leaf-chunk tokens: N/A
- P90 leaf-chunk tokens: N/A
- Maximum leaf-chunk tokens: N/A
- Chunks over configured limit: 0
## Dead-letter items (50 most recently updated failures across all jobs)
- Input: `data\raw\tnhsp_cmchis_and_pm-jay_scheme_continuation_g.o._530.pdf`
  - Error: parse: no_text_layer
  - Attempts: 1
<!-- generated:end -->
