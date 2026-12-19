# Load Envelope · 012

**Which tested request rates still meet joint latency objectives when the workload mix changes?** Load Envelope analyzes a predeclared grid of inference runs. It retains failed requests in the denominator, checks whether the intended load was offered, and shows where a conclusion stops being supported by the data.

[中文说明](README.zh-CN.md) · [Research method and experiment protocol](docs/methodology.md) · [Reproduced results](docs/results.md)

## Run the two experiments

Python 3.10+, no external Python packages, GPU, networking, or credentials. From the repository root:

```text
python -m examples.demo --output demo-study.json
python -m load_envelope demo-study.json --format markdown
python -m examples.mix_shift
python -m unittest discover -s tests -v
```

The first example writes only to a **new** path. Both experiments use synthetic data. In the grid example, `edge` at 2 RPS has a 90% pooled pass rate in the limiting repeat but only **84%** under the permitted 80% long-request mix. Its 4 RPS point passes in isolation, but does not erase the lower failure. `steady` passes through 2 RPS; its 4 RPS point lacks a repeat. The queue simulation deliberately demonstrates the opposite risk: if the mix itself changes waiting times, reweighting old outcomes can massively overstate the result of running the new mix.

## Bring an experiment

Use a load generator such as [vLLM Bench](https://docs.vllm.ai/en/stable/benchmarking/cli/), [GuideLLM](https://github.com/vllm-project/guidellm), or [AIPerf](https://github.com/ai-dynamo/aiperf) to run the experiment. Normalize *verified* per-attempt data to the contract below; their native exports are not accepted directly. An export without an explicit arrival window, offered strata, or failed attempts is insufficient. In particular, do not substitute throughput or time including drain for the arrival rate. Archive the raw exports, benchmark command and version, workload revision, tokenizer, model revision, hardware/replica inventory, warmup/cache rules and timing semantics with your protocol ID. The tool checks declared protocol consistency, not the authenticity or cross-tool comparability of an export.

Record each scheduled attempt in the arrival window, including launch failures, timeouts and rejected requests. Let in-flight attempts finish or time out during drain; do not add drain to `window_ms`. Assign strata before dispatch, never by observed output length. Use the same predeclared block IDs and grid for each system; change only the experimental factor under comparison.

### Study JSON v1

All names are exact, case-sensitive ASCII identifiers (letters/digits plus `.`, `_`, `-`, up to 80 characters, starting alphanumeric). Numeric fields are integers; durations are milliseconds, target rates are milli-requests/second (1000 = 1 RPS), and shares/percentages are basis points (10,000 = 100%). JSON member names are exact; duplicate members, IDs within runs, and planned run keys are rejected. Input is a UTF-8 JSON file, max 32 MiB.

| Object | Required fields |
| --- | --- |
| Study | `schema_version`: `1`; `design`; `runs` |
| Design | `model`, `workload`, `protocol`, `evidence` (`measured` or `synthetic`), `systems`, `rates_mrps`, `blocks` (at least two), `arrival_tolerance_bps`, `min_attempts_per_stratum`, `target_pass_bps`, `strata` |
| Stratum, keyed by name in `design.strata` | `min_share_bps`, `max_share_bps`, `max_ttft_ms`, `max_tpot_ms`, `max_e2e_ms`, `min_output_tokens` |
| Run, one per `(system, rate_mrps, block)` | `system`, `rate_mrps`, `block`, `protocol` (must match design), `window_ms`, `scheduled_attempts`, `requests` |
| Request | `id`, `stratum`, `status` (`ok` or `error`), `ttft_ms`, `e2e_ms`, `output_tokens` (all three metrics must be `null` when status is `error`) |

Each successful row records first token and end-to-end latency from dispatch as measured by the client; `e2e_ms >= ttft_ms`. TPOT is `(e2e_ms - ttft_ms) / (output_tokens - 1)` when the count exceeds one. For one token it is not applicable; all other constraints still apply. This is not inter-token latency. Converting high-resolution times to integer ms requires a consistent quantization rule recorded in the protocol; do not infer missing timings. Count one outcome per scheduled request, with retries consistently treated by the collection protocol.

An eligible block needs enough attempts in each planned stratum and an achieved offered rate within tolerance. A point passes only if **every** planned repeat passes under the specified mix bounds. Reported `observed_grid_rate_mrps` is the last successful row of the uninterrupted prefix of the planned grid, not a statistical certification, a tuned peak, interpolation, or a capacity forecast. A mix bound is a conditional reweighting of observed outcomes, not a new measurement. The report records the input file's SHA-256 for reproducibility.

### CI gate

```text
python -m load_envelope demo-study.json --gate-system steady --gate-rate-mrps 2000 --allow-synthetic-gate
```

For real CI omit `--allow-synthetic-gate`. Exit `0` means a pass (or successful report generation without a gate); `1` means a failing gate; `2` means invalid input, synthetic data not permitted, or incomplete evidence through the target. A valid failing or incomplete gate still emits its report. The target must appear on the tested design grid.

The CLI does not call an inference endpoint, deploy changes, or send data elsewhere. Source records need only IDs, timings and counts, not prompts, text, or credentials. No GPU or production service was benchmarked for this release. [MIT license](LICENSE).
