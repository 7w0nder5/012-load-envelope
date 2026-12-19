# Load Envelope · 012

**Which tested request rates still meet joint latency objectives when the workload mix changes?** Load Envelope analyzes a predeclared grid of inference runs. It retains failed requests in the denominator, checks whether the intended load was offered, and shows where a conclusion stops being supported by the data.

[中文说明](README.zh-CN.md) · [Method and protocol](docs/methodology.md) · [Literature](docs/literature.md) · [Synthetic controls](docs/results.md) · [Local measurements](docs/local-measurements.md) · [Public replay](docs/public-replay.md)

Version 0.2 adds dispatch-verified study records, a localhost llama.cpp lab, independent-run reliability bounds, and a held-out workload-mix check. A matching protocol string and a capture ID do not prove that two runs were comparable or independent.

## Run the two experiments

Python 3.10+, no external Python packages, GPU, networking, or credentials. From the repository root:

```text
python -m examples.demo --output demo-study.json
python -m load_envelope demo-study.json --format markdown
python -m examples.mix_shift
python -m unittest discover -s tests -v
```

The source checkout can run without installation. `python -m pip install .` in an isolated environment installs the analysis, assembly, holdout validation, reliability planning, paired analysis, and loopback lab commands. Only the package build needs setuptools. Examples, datasets and research notes remain in the repository rather than the wheel.

The first example writes only to a **new** path. Both experiments use synthetic data. In the grid example, `edge` at 2 RPS has a 90% pooled pass rate in the limiting repeat but only **84%** under the permitted 80% long-request mix. Its 4 RPS point passes in isolation, but does not erase the lower failure. `steady` passes through 2 RPS; its 4 RPS point lacks a repeat. The queue simulation deliberately demonstrates the opposite risk: if the mix itself changes waiting times, reweighting old outcomes can massively overstate the result of running the new mix.

## Bring an experiment

Use a load generator such as [vLLM Bench](https://docs.vllm.ai/en/stable/benchmarking/cli/), [GuideLLM](https://github.com/vllm-project/guidellm), or [AIPerf](https://github.com/ai-dynamo/aiperf) to run the experiment. Normalize *verified* per-attempt data to the contract below; their native exports are not accepted directly. An export without an explicit arrival window, offered strata, or failed attempts is insufficient. In particular, do not substitute throughput or time including drain for the arrival rate. Archive the raw exports, benchmark command and version, workload revision, tokenizer, model revision, hardware/replica inventory, warmup/cache rules and timing semantics with your protocol ID. The tool checks declared protocol consistency, not the authenticity or cross-tool comparability of an export.

Record each scheduled attempt in the arrival window, including launch failures, timeouts and rejected requests. Let in-flight attempts finish or time out during drain; do not add drain to `window_ms`. Assign strata before dispatch, never by observed output length. Use the same predeclared block IDs and grid for each system; change only the experimental factor under comparison.

Save one validated object per run and a plan containing only `schema_version` and `design`. Assemble against explicitly supplied paths (no directory auto-discovery):

```text
python -m load_envelope.assemble --plan plan.json --output study.json run-a.json run-b.json
```

Assembly validates all supplied rows, reports missing cells during analysis, and publishes a new complete file atomically using hardlinks on the destination volume (NTFS, APFS, and ext4 support them). It never replaces an existing output file.

### Study JSON v1 and v2

All names are exact, case-sensitive ASCII identifiers (letters/digits plus `.`, `_`, `-`, up to 80 characters, starting alphanumeric). Numeric fields are integers; durations are milliseconds, target rates are milli-requests/second (1000 = 1 RPS), and shares/percentages are basis points (10,000 = 100%). JSON member names are exact; duplicate members, IDs within runs, and planned run keys are rejected. Input is a UTF-8 JSON file, max 32 MiB.

| Object | Required fields |
| --- | --- |
| Study | `schema_version`: `1` or `2`; `design`; `runs` |
| Design | `model`, `workload`, `protocol`, `evidence` (`measured` or `synthetic`), `systems`, `rates_mrps`, `blocks` (at least two), `arrival_tolerance_bps`, `min_attempts_per_stratum`, `target_pass_bps`, `strata` |
| Stratum, keyed by name in `design.strata` | `min_share_bps`, `max_share_bps`, `max_ttft_ms`, `max_tpot_ms`, `max_e2e_ms`, `min_output_tokens` |
| Run, one per `(system, rate_mrps, block)` | `system`, `rate_mrps`, `block`, `protocol` (must match design), `window_ms`, `scheduled_attempts`, `requests` |
| Request | `id`, `stratum`, `status` (`ok` or `error`), `ttft_ms`, `e2e_ms`, `output_tokens` (all three metrics must be `null` when status is `error`) |

Each successful row records first token and end-to-end latency from dispatch as measured by the client; `e2e_ms >= ttft_ms`. TPOT is `(e2e_ms - ttft_ms) / (output_tokens - 1)` when the count exceeds one. For one token it is not applicable; all other constraints still apply. This is not inter-token latency. Converting high-resolution times to integer ms requires a consistent quantization rule recorded in the protocol; do not infer missing timings. Count one outcome per scheduled request, with retries consistently treated by the collection protocol.

Use **v2** for new captures. In addition to v1 fields, it requires:

- `design.dispatch_lag_budget_ms`: declared maximum allowable delay from arrival plan to client dispatch.
- `run.capture_id`: caller-assigned identity, unique across the study.
- `request.arrival_offset_ms`: scheduled time within `[0, window_ms)`. `request.dispatch_offset_ms`: actual client-side send onset from the same clock (not server receipt); `null` if never dispatched. A row with `null` dispatch must be an error. A missing or late dispatch makes its run incomplete, even when the scheduled count matches the target.

`arrival_evidence` distinguishes `client_dispatch_offsets` from older `scheduled_rows_only`. In v1 the historical `actual_rate_mrps_floor` field counts rows per window and **does not verify dispatch**. In v2 the same field counts client dispatches inside the window, and the report includes dispatch-lag diagnostics and payload/schedule fingerprints. Neither version verifies the collector's clock or what the server actually received. Reporting preserves the declared decision policy and the source file hash.

An eligible block needs enough attempts in each planned stratum and an achieved offered rate within tolerance. A point passes only if **every** planned repeat passes under the specified mix bounds. Reported `observed_grid_rate_mrps` is the last successful row of the uninterrupted prefix of the planned grid, not a statistical certification, a tuned peak, interpolation, or a capacity forecast. A mix bound is a conditional reweighting of observed outcomes, not a new measurement. The report records the input file's SHA-256 for reproducibility.

### CI gate

```text
python -m load_envelope demo-study.json --gate-system steady --gate-rate-mrps 2000 --allow-synthetic-gate
```

For real CI omit `--allow-synthetic-gate`. A measured v1 report is descriptive by default; only `--allow-legacy-scheduled-only` explicitly permits an old-format gate, without upgrading its evidence. Exit `0` means a pass (or successful report generation without a gate); `1` means a failing gate; `2` means invalid input, unsupported evidence, incomplete evidence through the target, or inconclusive optional inference. A valid failing or incomplete gate still emits its report. The target must appear on the tested design grid.

### Optional reliability gate and mix holdout

For a predeclared design with independent, identically distributed repetitions within each cell, optionally add `--block-reliability-bps 9000 --family-alpha-bps 500 --assume-independent-repeats`. The outcome is a **whole run** meeting the conditional reweighted SLO, not a request's pass probability. Exact binomial intervals allocate tail error across both tails of every planned cell. Reported bounds round outward. The original observed-prefix gate still applies; reliability evidence can only tighten it. Exact cloned payloads, missing dispatch evidence and incomplete cells cannot support statistical acceptance. IDs and clone checks do not establish independence. To choose a repeat budget before collecting data:

```text
python -m load_envelope.plan_reliability --target-bps 9000 --cells 6 --true-pass-bps 9900 4 53 100
```

For independently captured mix arms on the same paired schedule, use:

```text
python -m load_envelope.mix_validate study.json --reference long20 --validation long80 --max-optimism-bps 200
```

`mix_validate` reports the direct discrepancy, per-stratum changes and composition distance. A false pass or optimism exceeding the optional **predeclared** limit returns `1`; missing, unsupported, or unmatched evidence returns `2`. A paired schedule does not prove equal hardware state or causal identification. This diagnostic does not retroactively revise the primary study threshold.

For a change in serving configuration measured on identical offered schedules and class labels:

```text
python -m load_envelope.paired data/local/slots-study.json --baseline slot-1 --treatment slot-2
```

This reports actual-mix SLO differences, not a causal effect or an SLO gate. An incomplete comparison exits `2`. Add `--assume-independent-signs` only if the prespecified test's fair, independent nonzero signs are justified under the null. The result does not verify that assumption.

The analyzer, assembler and validation CLIs work offline. The optional `llama_lab` collector contacts **only** a caller-started trusted loopback server with bounded requests; it does not accept remote URLs. Source records contain metrics and IDs, not prompts, generated text or credentials. See the [local experiments](docs/local-measurements.md) for the actual GPU runs and their limits. [MIT license](LICENSE).
