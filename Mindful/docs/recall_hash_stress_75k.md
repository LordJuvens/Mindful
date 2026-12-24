# 75,000-vector synthetic cache feasibility

The production numeric-cache ceiling remains **48 MiB**. A separate bounded source-only experiment compared fixed 120 MiB and 48 MiB caps with the optional BLAKE3-256 backend, one thread, and 75,000 active dense 384-dimensional synthetic vectors. It made one corpus, one pristine SQLite baseline copy, and reused that copy for the second arm instead of rebuilding. Same frozen source, same five deterministic shuffled anchors, same exact current-row MIND scoring oracle. Both arms completed in 303.13 seconds total, below the eight-minute bound. Guards required idle CPU below65%, available RAM at least4 GiB, free space on the actual temporary volume at least8 GiB, no watched game and known process names; below-normal priority and no model, GPU, network or live memory access.

| Metric | Fixed 120 MiB | Default 48 MiB |
|---|---:|---:|
| Warm median, ms (5 each) | 1062.76 | 7811.22 |
| Warm observed min / max, ms | 1042.98 / 1099.95 | 7781.36 / 8053.36 |
| Numeric-cold after oracle, ms | 13343.48 | 13952.67 |
| Retained numeric vectors | 75000 | 32768 |
| Unretained active vectors | 0 | 42232 |
| Numeric matrix bytes | 115200000 | 50331648 |
| Sampled private worker maximum, warm bytes | 237047808 | 166338560 |
| Sampled private worker maximum, all gates bytes | 241205248 | 197804032 |
| Working SQLite maximum, all gates bytes | 665567232 | 665567232 |

All ten warm requests had exactly the same ordered IDs, scores and association flags as the independent exhaustive 375,000-current-vector-score oracle, and both caps had exact cross-cap result parity. Deterministic separate-connection mutation forced two take attempts per arm; real synthetic erasure, restart and correction checks passed. Zero offline audit violations. Build took87.09s, baseline copy2.77s (665,530,368 bytes), exhaustive oracle68.60s.

The 120 MiB cap eliminated the resident-cache cliff, retaining all75k using109.86 MiB numeric storage and yielding about7.35x faster median than48 MiB. It still took approximately1.06s per warm request, not the 500ms target demonstrated separately at25k. These are five observed controls per arm, not a p95 qualification. Unretained counts describe the cache boundary, not measured per-request decode counters. The cold measurement is numeric-cold after the reference has read SQLite, not disk-cold startup.

The arms ran sequentially in one worker, so allocator/OS-cache history affects memory and cold comparisons. Sampled private bytes are not peak, full application/renderer/Ollama RAM or evidence of compliance with a 500-900 MB app budget. A replacement can temporarily hold old and new numeric matrices (up to240 MiB under the proposed cap) plus metadata, scratch and concurrent-read allocations. Increasing the cap is not yet a production decision. Measure real application resource headroom separately; do not skip authoritative current-row validation or weaken correction/erasure to improve latency. This fixed synthetic result does not guarantee real-world 75k quality or latency.

## Optional reproduction

The independently exercised source-only [stress tool](../tools/recall_hash_75k_stress.py) imports the existing qualification tool and synthetic recall harness. Use only a disposable sibling source snapshot, explicitly opted-in vetted BLAKE3 dependency, marker, single-thread variables and offline setup described in [the optional backend documentation](recall_hash_backend.md). Copy the stress tool alongside the qualification tool. In a genuinely quiet window, run `python -B tools/recall_hash_75k_stress.py` with the below-normal launch and an independent 480-second total timeout as described there. The tool has a fixed built-in watched-game list, which cannot cover every game; ensure the computer is idle yourself. It refuses to open databases outside its synthetic temporary directory and rejects network/subprocess attempts. It attempts 120 MiB first and runs48 MiB only if sufficient time, memory, disk and process guard allow. Raw aggregate output is synthetic test evidence, not application data; do not run the tool from a live source/data installation. No production cap or default backend is changed by this experiment.