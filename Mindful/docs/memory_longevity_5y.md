# Five-year synthetic memory qualification

The first release goal is five years of useful, bounded memory, rather than a promise of indefinite operation. This model-free scenario keeps the original first-year synthetic workload and adds changing facts, owner corrections, erasure, repeated observations and restarts through day 1825. It does not access live memories, connections, local models or embedding services. The same offline guard and disposable database isolation are used as in the one-year benchmark.

## Profiles

Run from the Mindful project root using the existing Python environment. On Windows, set `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1` before measuring. The worker runs below normal priority. Do not start a full benchmark during gaming or sustained high load.

- `python -B tests/test_memory_longevity_5y.py`: structural checks only.
- `python -B tools/memory_longevity_5y.py --profile pilot`: 2,560 filler observations, eight checkpoints, five timed queries each.
- `python -B tools/memory_longevity_5y.py --profile full`: 25,000 filler observations, eight checkpoints, 20 timed queries each.
- `python -B tools/memory_longevity_5y.py --profile boundary`: same 25,000-observation trajectory, but measures only days 0, 30, 90, 365 and 1825, 10 timed queries each. Intermediate quality sweeps are deliberately skipped and must not be presented as measured.

The full worker defaults to a 540-second cap, boundary to 420 seconds and pilot to 180 seconds. Override with `--timeout` or `--queries` only when explicitly recording the changed profile. Incomplete runs exit 2 and emit an incomplete diagnostic with fully reported checkpoints (not a passing result, and not a final offline guard verdict). Do not combine data from different profiles to claim a complete run. The updated harness also checks whether the actual late replacement value reaches the prompt and survives a fresh process, not merely whether the former value is absent.

## Initial measured result (earlier staged source, before Y13 fix)

| Metric | Year 1 | Year 5 |
|---|---:|---:|
| Active memories | 804 | 2,968 |
| Retrieval and prompt recall | 21/22 (95.45%) | 25/26 (96.15%) |
| First-day durable recall | 100% | 100% |
| MIND storage | 7.39 MiB | 26.43 MiB |
| Estimated background tokens | 568 | 618 |
| Warm retrieval p95 (5 queries) | 60.48 ms | 132.03 ms |
| Cold retrieval | 244.44 ms | 800.10 ms |

The pilot (119.1 seconds) passed 117/117 exposure checks and verified 200 restarts. The same garden fact was missing at both endpoints. The increased recall ratio is not recovery of that fact. Results were measured before the updated replacement-value and incomplete-report checks were added. Two full-scale attempts exceeded their respective worker time limits; there is no verified 25,000-observation endpoint.

## First completed 25,000-observation boundary profile

After preserving owner-stated summary evidence and increasing the bounded exact-vector cache to 48 MiB, the 25,000-observation boundary profile completed in 280.3 seconds (420-second worker cap). The profile measures days 0, 30, 90, 365 and 1825, skipping intermediate year 2 to 4 quality sweeps. It uses ten timed queries per checkpoint, so the recorded p95 is the maximum of those ten. It is not the full eight-checkpoint profile.

| Metric | Year 1 | Year 5 |
|---|---:|---:|
| Active memories | 5,294 | 25,410 |
| Retrieval and prompt recall | 22/22 (100%) | 26/26 (100%) |
| First-day durable recall | 100% | 100% |
| MIND storage | 46.328 MiB | 220.750 MiB |
| Estimated background tokens | 615 | 624 |
| Relevant context characters | 985 | 988 |
| Warm retrieval p95 (10 queries) | 207.13 ms | 769.63 ms |
| Cold retrieval | 1006.94 ms | 4841.49 ms |
| Private synthetic-worker memory | 77.4 MiB | 89.1 MiB |

All 266 checks passed, including 62/62 exposure checks, with zero outdated or mixed old/new results in the tested scenarios. The run covered 194 restarts. The 50,000 erase-mark case returned the same answers and measured 58.4 ms warm p95. Worker memory is not full-app or model RSS. Previous boundary timed out, so there is no matched full-scale speed ratio. Year-five warm p95 exceeds the 500 ms target, and cold retrieval also remains slow; full 25,000-observation eight-checkpoint qualification with the default backend is outstanding. The separate opt-in native BLAKE3 candidate completed an eight-checkpoint synthetic run; see [native trajectory evidence](recall_blake3_full_5y.md).

The wrapper CLI now supplies the selected measurement days and progress object to the worker and records only verified guard completion; a mock CLI regression covers successful and timed-out runs. No live model or user data was used.

Next: optimize vector retrieval without weakening correction, erasure or restart gates, then rerun the identical profiles on the latest source. The 48 MiB vector cache reduces the repeated decoding problem but still verifies current JSON reads every search; persistent packed storage requires separate safety qualification. Synthetic vectors and scripted responses cannot prove real-model language quality, semantic drift, actual five-year reliability, full application RAM, inference latency or GPU usage. No five-year production guarantee is claimed.
