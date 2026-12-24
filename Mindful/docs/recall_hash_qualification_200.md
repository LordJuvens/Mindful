# 200-query synthetic BLAKE3 warm qualification

Source-only candidate snapshot, fixed 48 MiB and explicit verified BLAKE3-256 backend, max_threads=1. Same candidate source fingerprints as previous matched 25k sample; no changes to source, live dependency or validation path. Two separate fresh processes, 25k then 5k, completed in 243.67 seconds under 8-minute total guard. One BLAS thread, below-normal, explicit known-game/native process check, CPU and RAM thresholds, per-query/per-build/per-reference guards and external wall guard. Zero offline audit violations and both exit 0. No actual model, GPU, network, real memory or full five-year trajectory. No extra fallback arm.

## Warm timings

Exactly 200 usable uninstrumented requests at each size; deterministic shuffled sequence covering all 16 synthetic anchor queries, repeated 12 or 13 times each. No phase wrappers in timed warm retrieval; capturing exact IDs/scores/association flags only. Guard, private memory sampling and reference computation outside timing. p50 is median, p95 nearest-rank 190th of 200 observed values. All timings in ms.

| Active vectors | Usable warm requests | p50 | p95 | Maximum | Minimum | p95 target | Result |
|---|---:|---:|---:|---:|---:|---:|---|
| 25,000 | 200 | 364.14 | 412.55 | 473.44 | 334.14 | 500 | PASS |
| 5,000 | 200 | 86.99 | 111.94 | 129.70 | 84.28 | 250 | PASS |

Both warm p95 targets passed. 25k cold numeric cache after reference 4,616.11 ms; 5k 1,043.06 ms. The reference itself reads the database first, so these are not disk-cold launch timings and cold latency is not qualified. Sampled private worker maximum 143,818,752 bytes (~137.16 MiB) at 25k, 90,599,424 bytes (~86.40 MiB) at 5k. They include fixture/reference/worker activity and are not true RSS peaks or full application/WebView/Ollama measurements. 25k corpus build 28.84 s and exhaustive reference 29.79 s; 5k build 5.71 s and reference 5.92 s, all outside warm timings.

## Exactness and safety

Before timing, an independent exhaustive reference SQL transaction reads every active vector JSON from the synthetic database. For each of 16 anchors it scores every vector using the original MIND float64 cosine/clamping and weight function, retains only the best eight in score and ID order with an exact bounded heap (no approximate filter), and obtains one-hop associations using the original MIND association function. Unique synthetic fixture texts, all active owner-stated episodic data, no correction/erasure before baseline measurement. 25k computed 400,000 exact vector-query scores; 5k 80,000. The 25k oracle matched all ten recorded full arrays from the earlier matched BLAKE2b/BLAKE3 sample. Every one of all 400 timed requests matched its corresponding exhaustive current-row oracle exactly: ordered IDs, exact scores, association flags, and required anchor. No precision tolerance or dropped samples. After each profile, deterministic separate-connection mutation of a previously losing vector with same ID/timestamp plus archive of original winner triggered two `_take` calls and returned only valid new candidate; actual erasure journal/restart hid that candidate on original query; actual correction hid the matched corrected item. All gates passed in each profile, zero audit violations.

The fixture reflects dense 384D synthetic vector JSON and repeated queries among 16 distinct anchor directions. It does not test arbitrary user semantics or a historical distribution of five-year real memories, full desktop application resource behavior, cold disk, model inference/voice/LLM text quality. The 200 samples are a much better controlled warm latency estimate than the earlier 10-sample result, but not a production five-year reliability claim. The subsequent full five-year synthetic trajectory is documented in [the full trajectory report](recall_blake3_full_5y.md). This warm benchmark remains an independent latency qualification, not a production guarantee. Portable reproduction and guard requirements are described in [the optional backend documentation](recall_hash_backend.md). Raw aggregate reports are qualification evidence, not application files.

## Artifacts

- `tools/recall_hash_qualification.py` SHA-256 `a24c7a694418fec1436918c446f349b706085207135834fb5b920d64fd70a017`
- `hash-qualification-25000.json` SHA-256 `729b07e2e2d593ed79d05fe637c3f549fb319f429b76403dbb2a7701b54e2111`
- `hash-qualification-5000.json` SHA-256 `0198e7f2b5463a324911ce6483a764f70455f32a99f662426e54154e0ebde317`
- Separate progress stderr hashes 25k `c480b0802d4510284188a3a4e0657e00760b97b057e86a8efdb974e58d2813e3` / 5k `bb6da8c3d42298e656a68c14ac5b55cc6cc1ae7b0b3958d536e102e15e84d793` (only synthetic case counts, no actual data).

Full reports contain the 200 observed per-query warm timings, shuffled anchor sequence, exact match counts, scope and source SHA-256. No private memory content.