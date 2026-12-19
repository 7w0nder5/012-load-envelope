# Locally collected, metrics-only evidence

These files record local experiments run for this repository. Rows contain only synthetic request IDs, offered class labels, status, client-clock offsets, and token/latency counts. No prompts, completions, credentials, personal data, model weights, or runtime binaries are included.

`mix-study.json` is the 24-run steady-process exploratory experiment. `fresh-study.json` is the 40-planned-repeat fresh-process experiment. `slots-study.json` is the eight-pair serving configuration comparison. Use the recorded plan, capture IDs and the hashes in [local measurements](../../docs/local-measurements.md) to reproduce the analysis. These records describe one machine and particular protocols, not normative reference latencies.
