# Opt-in replay of public vLLM measurements

This is an interoperability check using **externally measured** artifacts, not a benchmark run by this repository. Source: [kuotunyu/vllm-single-gpu-slo-lab, pinned revision](https://github.com/kuotunyu/vllm-single-gpu-slo-lab/tree/67423e7f806ddb5631558ff4ee2a7d7f79c0668d). We inspected the canonical record schema, capture configuration and all nine gzip payloads. According to upstream metadata, these are Qwen3-8B-FP8, vLLM 0.28, WSL2 and RTX 4090 runs. The upstream [license scope](https://github.com/kuotunyu/vllm-single-gpu-slo-lab/blob/67423e7f806ddb5631558ff4ee2a7d7f79c0668d/LICENSE) does not relicense the measurements. We do not redistribute raw files or converted rows.

## Reproduce

Obtain `records.jsonl.gz` from each pinned path `evidence/raw/w2/fp8/open-loop/seed-{1,2,3}/ol-rate-{24.02,26.20,28.39}/records.jsonl.gz` in the source repository. Save them under `inputs/` as `seed-1-24.02.jsonl.gz`, etc. The nine exact SHA-256 values live in [the adapter](../examples/public_vllm.py). It has capped gzip reads, a fixed schema, and performs **no** network fetches; data access is separate and opt-in.

```text
python -m examples.public_vllm --input-dir inputs --output public-study.json
python -m load_envelope public-study.json --format markdown
python -m load_envelope public-study.json --gate-system source-fp8 --gate-rate-mrps 26200
```

The final command intentionally returns `2`. Despite its name, upstream `offered_at_s` is elapsed time from the first **actual client start**, not the planned event or server receipt time. The canonical records omit planned times: v2 evidence and independent-run reliability are therefore unavailable. The normalized v1 shape records a count per window, not dispatch-validated arrivals. An explicit legacy override is useful only to reproduce a descriptive decision, not to authorize production rollout.

## Window and results

We apply **60 ≤ client start < 300 seconds** to all rows rather than using a published aggregate. The upstream lower bound can include trailing requests beyond 300 seconds in four runs even though the rate denominator is fixed to 240 seconds. The table reports retained requests. `28.39` seed 1 includes one recorded error; the error stays in the denominator.

| Target RPS | Seed 1 | Seed 2 | Seed 3 | Lowest joint attainment | Descriptive point |
| ---: | ---: | ---: | ---: | ---: | --- |
| 24.02 | 5,765 | 5,686 | 5,741 | 100% | pass |
| 26.20 | 6,230 | 6,289 | 6,218 | 100% | pass |
| 28.39 | 6,782 | 6,825 | 6,772 | 91.02% | fail |

The adapter uses one fixed input-token stratum (108 tokens on successful rows; source output budget 132). Output token observations need not equal the budget. We use the source 1 s TTFT, 50 ms TPOT and at least two output tokens, plus this replay's 10 s E2E ceiling, a 95% joint target and 2% nominal-rate tolerance. TTFT and E2E are independently rounded up to integer milliseconds; this can shift their difference by less than one millisecond, which is **not** a conservative quantization of TPOT in all cases. We do not claim exact equality to the upstream SLO predicate. This verification supports parsing and evidence semantics, not deployment rank, a causal conclusion, or a workload-mix claim.
