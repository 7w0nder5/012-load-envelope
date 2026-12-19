# Reproduction notes

These two checks are **synthetic**. They verify the analysis behavior and demonstrate a limit of the method. They do not rank serving engines, GPUs, models, or cloud providers.

## Experiment A — aggregation hides a failing segment

Reproduce with `python -m examples.demo --output demo-study.json` and `python -m load_envelope demo-study.json --format markdown`. The fixture holds arrival rate at its declared value, uses three planned repeats per point, and assigns 20 attempts to each of two strata. A target of 9,000 bp (90%) is inclusive. The table is the result from the CLI, not expected values borrowed from a benchmark report.

| System | RPS | Limiting pass after reweight | Point result | Inside passing prefix |
| --- | ---: | ---: | --- | --- |
| edge | 1 | 100% | pass | yes |
| edge | 2 | 84% | fail | no |
| edge | 4 | 100% | pass | no |
| steady | 1 | 100% | pass | yes |
| steady | 2 | 100% | pass | yes |
| steady | 4 | unavailable | incomplete | no |

The `edge` failure at 2 RPS comes from four recorded errors among 20 long requests in `repeat-b`. Removing errors from the denominator would report 100%; pooling requests reports 90%; reweighting to 80% long yields 84%. These are three different calculations over the same input, not three independent experiments. The 4 RPS result for `edge` is deliberately nonmonotone, to verify that the gate cannot hop over a failed point.

## Experiment B — changing the mix changes the queue

Reproduce with `python -m examples.mix_shift`. One simulated worker receives 100 requests, one every 200 ms. Short service is 60 ms and long service 360 ms. The original mix uses 20% long requests; a second simulation at the same 5 RPS uses 80%. Each repeat uses a fixed seed for arrival-class order. No timing was sampled from a real inference server.

| Repeat | Reweighted pass at 80% long using original outcomes | New queue simulation at 80% long |
| --- | ---: | ---: |
| a | 86.25% | 2% |
| b | 99.50% | 2% |
| c | 70.00% | 2% |

Why the gap: mean service demand increases from 120 ms to 300 ms per 200 ms between arrivals. Waiting time changes the class-conditionals. Reweighting the original measurements pretends they are unchanged. This is why the report uses `conditional_reweighting_not_retested` even if the input came from real measurements.

The [real mix sweep](local-measurements.md#study-a--actual-second-mix-holdout) compares the projected and newly measured class-conditionals rather than taking the simulation as evidence of magnitude. Neither this simulation nor that descriptive comparison assigns confidence bounds or fills unrun cells.

## Experiment C — shared state breaks run-level coverage

`python -m examples.dependence_stress` is an exact binomial enumeration, not Monte Carlo. There are 40 runs with marginal run-pass probability 0.9. In the first model all repeats are independent Bernoulli(0.9). In the second, a host state is shared by the whole experiment: conditional run-pass probability is 0.8 or 1.0, each with probability 0.5. Both models have the same per-run marginal, but the nominal 95% interval misses it **3.02%** versus **70.35%** of the time (rounded down). Adding correlated requests or fresh process IDs does not fix the model mismatch.

The implementation was also cross-checked against SciPy 1.18.1 `beta.ppf` over 21,024 `(n,k,alpha)` grid cells, including all `n=2..200`, representative interior and boundary counts, and 12 tail probabilities. Across 42,048 quantized endpoints there were no integer disagreements or inward-rounding violations within the `2e-7` bps reference tolerance. Reproduce using `python -m examples.verify_statistics` in an environment with SciPy 1.18.1. SciPy is a test reference only; the tool uses exact rational binomial tails with no runtime dependency.

## Experiment D — legacy replay analyzer cost

On the local Windows host, [the cold-process harness](../examples/compare_analyzer.py) alternated baseline/current order for 24 paired executions on the same [pinned vLLM replay](public-replay.md) converted to v1 study SHA-256 `9aba26e58d63674f2cfc85d322f00bc90172681a044ccf7f8d8abf89e22beee4`. Baseline was release commit `b1c8006662d6410f47adabdc31fe4611761bb24f`. All 24 pairs agreed on the descriptive point decisions. Median end-to-end process time was **580.798 ms** at baseline and **538.976 ms** with the revised analyzer; the paired median ratio was **0.935**. This includes Python startup, reading, normalization, decision computation and report serialization. It does not measure v2 tracking or the optional exact interval calculation. No universal speedup follows from a single host and one input.

The [48 timing observations](../data/local/analyzer-timings.json) have SHA-256 `7f479468534d43f0d89bbdacb44a1f695319481437165596ecb1cdad44d2c24f`. To rerun the harness after converting the input, use an unchanged checkout of the baseline commit:

```text
python -m examples.compare_analyzer --base <baseline-checkout> --new . --study public-study.json --rounds 24 --output timings.json
```

## Experiment E — uncached exact confidence limits

The 0.3.0 implementation sums the shorter binomial tail with an integer recurrence and compares its numerator to the scaled error budget by cross-multiplication. This removes repeated exponentiation and fraction reduction inside the binary search. Integer endpoints and outward rounding are unchanged.

On Windows x64, CPython 3.14.2, the [comparison harness](../examples/benchmark_bounds.py) ran six alternating pairs of isolated interpreters against v0.2.0 (`7a963f1947f639740689d5a25b87eca0e36f98ca`) and the revised module. Each timed section computes **532 uncached lower bounds** across 19 sample sizes and four tail probabilities; startup, imports and data preparation are outside the timer. Every answer matched. The median went from **1,364.861 ms to 117.745 ms** (11.59× for this kernel). This is not a throughput improvement for model inference or a speedup for an entire analysis.

| Version | Six timed sections (ms, in run order) |
| --- | --- |
| 0.2.0 | 1355.292, 1402.395, 1368.509, 1369.434, 1361.213, 1350.853 |
| 0.3.0 | 116.976, 117.286, 118.664, 116.487, 118.204, 118.261 |

Use two trusted source checkouts. Each one supplies the code executed for its measurement:

```text
python -m examples.benchmark_bounds --base <v0.2.0-checkout> --new . --rounds 6
```
