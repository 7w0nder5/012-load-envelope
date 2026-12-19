# Locally collected, metrics-only evidence

These files record local experiments run for this repository. Rows contain only synthetic request IDs, offered class labels, status, client-clock offsets, and token/latency counts. No prompts, completions, credentials, personal data, model weights, or runtime binaries are included.

`mix-study.json` is the 24-run steady-process exploratory experiment. `fresh-study.json` is the 40-planned-repeat fresh-process experiment. `slots-study.json` is the eight-pair serving configuration comparison. Use the recorded plan, capture IDs and the hashes in [local measurements](../../docs/local-measurements.md) to reproduce the analysis. These records describe one machine and particular protocols, not normative reference latencies.

`analyzer-timings.json` contains local process wall times and decision agreement for the [offline replay comparison](../../docs/results.md#experiment-d--legacy-replay-analyzer-cost), not external request records.

`fresh-bound-study.json` and `fresh-bound-environment.json` are the separate [fresh-process replication and environment sidecar](../../docs/local-measurements.md#study-d--fresh-process-replication-with-environment-sidecar); they do not replace the earlier `fresh-study.json`.
