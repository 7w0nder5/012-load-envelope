# Changelog

## 0.2.0

- Schema v2 records scheduled and client dispatch timestamps, unique capture IDs, and eligibility diagnostics.
- The measured CI gate now requires dispatch evidence by default. Existing schema v1 reports still analyze normally. Use `--allow-legacy-scheduled-only` only when intentionally accepting the weaker measured gate.
- Added optional whole-run reliability inference with simultaneous exact intervals, plus an exact planning CLI. Both are conditional on declared assumptions; missing repeats remain missing.
- Added independently captured mix diagnostics, matched workload comparisons, immutable assembly, and a bounded local llama.cpp collector.
- Added reproducible local measurements and a pinned external replay adapter. Third-party traces, model weights, and runtime binaries are not distributed.
- Added a Python wheel with six entry points and cross-platform CI; no runtime package dependencies.
