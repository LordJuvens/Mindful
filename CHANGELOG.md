# Changelog

## 2026-12-24: Preserve original memory evidence and scale exact recall

- Keep owner-stated facts, fed text and uncertain source material out of reflection summaries and archival, retaining original evidence in the tested scenarios. Reject stale reflection writes when the database or owner state has changed. Already archived memories are not reconstructed.
- Promote six garden-summary checks to required regression tests. The one-year synthetic scenario now records 190 PASS, zero unexpected or expected failures, 9 unsupported checks and all 37 exposure checks passing. Day 365 replay retains 5,294 active memories including two additional preserved source rows; recall and prompt inclusion reach 100% for the 22 tested facts, with no old/new conflicting facts together in the three tested cases.
- Increase the bounded resident float32 exact-recall cache from 16 to 48 MiB without changing ranking, transaction identity or current-row hash verification. The cache grows with actual vectors, not a fixed up-front allocation. Transient memory, repeated JSON reads and full-scale qualification remain open.
- Isolated public checkout regression: 743 Python tests passed, one platform-specific skip, including seven scale regressions and nine five-year wrapper/structural checks; all keyboard focus, shape, avatar and seven JavaScript syntax checks passed. The matched post-integration year p95 was 199.78 ms (198.28 ms immediately before the cache change) with 615 estimated background tokens. These are synthetic metrics, not real-model quality or whole-app resource claims.
- The first completed 25,000-observation boundary run passed 266 checks, including all 62 exposure checks, with 100% measured recall and prompt inclusion at day 1825 (26/26, 25,410 active memories). It measured only five checkpoints, not the full eight; year-five warm p95 was 769.63 ms, above the 500 ms target. The full five-year profile and desired latency remain unqualified. Bundled MIND files and public dependencies remain unchanged, and no real model trial was run.

More: [memory longevity](Mindful/docs/memory_longevity.md), [cache scaling candidate](Mindful/docs/recall_scaling_candidate.md), [five-year qualification](Mindful/docs/memory_longevity_5y.md).

## 2026-12-24: Long-lived memory and model evaluation checkpoint

### Memory and learning
- Persist reflection progress across restarts without saving source text. Preserve pending work after cancellation, failed checkpoint, correction, erasure or database replacement, with bounded retry backoff.
- Count repeated exact statements only once before selecting conversation recall, retaining newer representative evidence without merging paraphrases or incompatible source/type/visibility states.
- Use bounded, parameterized erasure visibility lookups for ordinary batches with fresh validation. The pre-search deduplication standing check still scans all erasure marks once, and long-term journal scaling remains open.
- Promote six previously expected failures to required checks: the short-session reflection case and five repeated-statement exercise cases. Six garden-summary cases remain expected failures.

### Evaluation tools
- Add an isolated offline model-quality builder with matched synthetic prompts, a blinded rubric and a separately gated loopback-only adapter. 42 offline/mock checks pass. No real model comparison, training, downloads or model replacement were performed; live trial requires an exclusive idle session and explicit permission.
- Add an offline five-year synthetic qualification harness, with complete/incomplete reporting and structural tests. Earlier pilot reached 2,968 active memories, 25/26 recall and prompt inclusion, 117/117 exposure checks and 200 restarts. Two 25,000-observation attempts timed out, so the full target is not qualified. The pilot predates the final replacement-value check and latest Y13 fix.

### Verification and limitations
- Isolated public checkout regression: 715 passed, one Windows-specific symlink test skipped, including all 42 offline/mock model checks and eight structural five-year checks. The public test fixtures use a valid empty reflection response and verify the no-import contract in a fresh interpreter. All keyboard focus, shape, avatar and seven JavaScript syntax checks passed.
- Final matched one-year simulation: 184 PASS, 6 expected failures, 9 unsupported checks and zero unexpected failures. All 37 exposure checks passed. Day 365 replay used 5,292 active synthetic memories with 95.45% recall and prompt inclusion, 100% first-day recall and no old/new conflicting facts together in the three tested cases.
- Warm day 365 p95 was 202.69 ms (199.62 ms at the previous Y12 checkpoint); 10,000-mark p95 was 35.00 ms (30.97 ms at Y12). Estimated background context remained at 615 tokens. These are synthetic measures, not live model or whole-app resource claims.
- Bundled MIND files and public dependencies are unchanged. Long-term semantic consolidation, large-vector performance and live model/desktop tests remain to be qualified.

More: [memory longevity](Mindful/docs/memory_longevity.md), [five-year qualification](Mindful/docs/memory_longevity_5y.md), [offline model builder](Mindful/docs/model_quality_bench.md), [live adapter limitations](Mindful/docs/model_quality_live.md).

## 2026-12-24: Memory reliability and desktop companion checkpoint

### Memory and learning
- Added bounded exact retrieval, query-aware corrections, and a crash-recoverable erasure journal. Erasure and corrections are rechecked before material reaches prompts, including restored data in the tested scenarios.
- Prefer recent explicit owner statements when a recognized update supersedes an older statement. Keep historical questions and unrelated evidence intact.
- Give relevant owner-stated facts priority over conflicting inferred beliefs when that evidence reaches the prompt. Reflection accepts only owner-stated episodic evidence for new belief and pattern extraction rather than treating the companion's prior replies as facts about the owner.
- Add synthetic longevity checks, correction and erasure regressions, and opt-in preference-learning groundwork. The preference learning layer is not enabled everywhere; source provenance and managed backup erasure still need work.
- Reduce reflection and model load during games and preserve bounded prompt context. Improve handling of interruptions and stale responses. The known-source check for the optimized recall path now accepts both LF and CRLF checkouts of the same bundled MIND source.

### Desktop companion
- Refreshed SVG avatars across eleven species, with name choices kept separate from species labels.
- More precise animated window shapes, transparent regions, safe handle recreation and deliberate text-panel keyboard focus.
- Check the installed local Ollama service on startup and start it when unavailable, without preloading a model. No automatic downloads.
- Added a user-confirmed fresh-start utility for intentional memory reset, distinct from autonomous desktop skills. It previews the exact recognized app-owned database and suggestions-log files, rejects external paths, links and unknown schemas, and requires the user to type ERASE. It does not clean older backups.

### Verification and limitations
- Isolated checkout regression: 602 Python tests passed, one platform-specific symlink test skipped; all keyboard focus, shape, avatar and existing visual contract checks passed, together with syntax checks for seven JavaScript files. The clone ran on Windows with mock/disposable data, no actual model inference, and the bundled MIND source.
- Frozen model-free year simulation: 178 checks passed, 12 known expected failures, 9 unsupported checks, zero unexpected failures, all 37 forbidden-exposure checks passed. Day 365 replay used 5,292 active synthetic memories; recall and fact inclusion in prompts were both 90.91%. The three tested changing facts no longer showed old and new together. These are synthetic scenarios, not a guarantee of real-world semantic recall or backup completeness.
- Retrieval timing and memory readings in the developer notes are synthetic test-worker results, not measured live app/renderer performance. A quiet retest and live desktop verification of focus and Ollama startup remain needed.
- The bundled MIND source is unchanged in this checkpoint. The local model roadmap is planning only; no training or model replacement is included.

More: [memory longevity](Mindful/docs/memory_longevity.md), [resource benchmark](Mindful/docs/benchmark.md), [architecture](Mindful/docs/architecture.md), and [model roadmap](Mindful/docs/mindful_model_roadmap.md).
