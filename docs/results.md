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

The next real experiment should sweep both arrival rate and long-request share while keeping arrivals, model revision, decode limits, cache state, and instrumentation version controlled. Compare the projected and newly measured class-conditionals before trusting a capacity decision. The tool deliberately does not estimate confidence or fill unrun cells.
