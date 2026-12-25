# Changelog

## 2026-12-25: Windows embedding worker compatibility and isolated proof

- Set a fixed neutral USERNAME for the optional worker, avoiding Windows getpass falling back to an unavailable pwd module when the inherited username is stripped. Audit permissions and credential isolation remain unchanged. The worker remains off by default.
- An offline CPU-only proof using two threads and the already cached all-MiniLM-L6-v2 model matched all eight synthetic MIND embedding vectors bit-for-bit (maximum absolute difference zero). First worker call took 10.919 s and median warm call 51.79 ms with 20 ms polling.
- Isolated private memory was 571.0 MB warm in the worker, 662.7 MB sampled job peak; after 60.06 s natural expiry the child was gone and parent remained at its 21.1 MB baseline. Legacy in-process eight embeddings took 9.135 s and parent private memory remained 528.4 MB after five seconds idle. This is not a measurement of actual application RAM or historical stored-vector provenance.
- No database or parity marker was created, no model was downloaded, no private paths or device manifests are included, and no live settings or running app were changed. Isolated public checkout regression: 1,191 Python tests passed, one platform-specific skip; all existing JavaScript contracts passed.

More: [embedding supervisor proof and limitations](Mindful/docs/embedding_supervisor.md).

## 2026-12-25: Persistent chapters, private planning, and optional embedding worker

- Add permanent companion chapters and six bounded evidence categories, preserving the existing lineage, species, stage and permission gates. Owner choices, confirmed corrections and completed interactions can earn long-term eligibility. No real desktop action is unlocked by chapter alone. The growth panel supports a fictional nest and private project planning, with owner review, text-safe rendering and no extra polling.
- Connect owner-chosen reply tone and length, show and review the current self-description, and bound retained text/history. Clear affected derived self-description, revision and diary content during erasure under the documented policy; preferences and backups retain documented limitations. Fresh start recognizes the new tables and preserves its confirmation and schema guards. The local erasure preview counts matching projects without exposing text or writing to them.
- Reduce avoidable inference and numeric mask overhead; add an independently invoked passive resource sampler. Existing visual behavior is tested with numeric mask parity and UI contracts, not actual desktop acceptance.
- Add an optional isolated embedding worker, supervisor, Windows process transport, checkpoint and synthetic parity tooling. Off by default. Stale or cancelled requests are terminal at integration boundaries. A real model identity, vector parity, historical provenance, live-process memory and multiprocess invalidation are not established. No real model, download or application restart was performed for this release. Device-specific checkpoint and parity manifests are not distributed.
- Isolated public checkout regression: 1,191 Python tests passed, one platform-specific skip; 139 focused planning, derived-data and erasure checks passed. All JavaScript contracts passed, including chapter UI, body cadence, 716-mask parity, 30 mock-nest tests, avatar, shape and keyboard focus checks. The optional embedding worker was tested only with fake subprocesses, not a real model. No private data, device manifests, raw reports or bundled MIND changes are included.

More: [progression](Mindful/docs/progression.md), [embedding supervisor](Mindful/docs/embedding_supervisor.md), [passive sampler](Mindful/docs/passive_app_sample.md).

## 2026-12-24: Reduce passive startup memory and strengthen resource gates

- Probe optional microphone packages without importing their native or ML dependency graphs until needed; retain explicit capability, import status, failure and retry semantics. The ten microphone checks are mock-only, without activating the recorder or transcription.
- Reduce unnecessary sprite draw and body polling cadence when the display is idle or hidden, preserve active interaction and serialized updates. Body cadence, shape and existing avatar/UI checks pass. No real visual acceptance or active-use performance guarantee is implied by those tests.
- Passive process-tree comparison after a separately authorized graceful restart measured private memory median 1,408.1 MB before and 353.8 MB after, sampled maxima 1,595.0 and 362.1 MB; CPU medians 15.054% and 8.011% of the whole CPU. A second post-restart window at age 142 seconds (13 samples over 24 seconds) measured private median 365.2 MB and sampled maximum 406.9 MB, CPU median 12.257% and sampled maximum 19.699%. RAM reduction persisted in the measured window; CPU remains variable. Ordinary video use continued, but the activity windows are not guaranteed matched. No inference or microphone was activated, and samples do not establish peak, active-use or post-inference memory.
- Add a standalone, mock-tested game-gate decision prototype and extend gaming protections and model adapter preflight. Unknown or unsafe state refuses inference; a separately authorized real preflight returned unsafe, so no model generation began. 28 game-gate, 56 gaming and 45 builder/adapter mock tests passed. The full independent live game gate is not integrated into all application modes, and actual app/resource qualification remains incomplete.
- Add a 75,000-vector source-only feasibility experiment. Five warm controls per cap gave median 7.81 s at the default 48 MiB and 1.063 s at the experimental 120 MiB, with exact oracle parity and correction/erasure gates. Sampled synthetic warm worker memory increased about 67.4 MiB. This is not a p95 qualification or full app memory; the default cap remains 48 MiB and optional backend remains disabled by default.
- Isolated public checkout regression: 890 Python tests passed, one platform-specific symlink skip with the default fallback. All body cadence, keyboard focus, four shape tests, eleven avatar checks, thirty mock-nest tests and eight frontend syntax checks passed. No raw benchmark reports, dependency installation, live data or bundled MIND changes are included.

More: [lazy microphone probe](Mindful/docs/mic_lazy_probe.md), [game gate prototype](Mindful/docs/game_gate.md), [model preflight](Mindful/docs/model_quality_live.md), [75k feasibility](Mindful/docs/recall_hash_stress_75k.md).

## 2026-12-24: Optional exact-recall acceleration and safe desktop prototypes

- Add an optional pinned BLAKE3 fingerprint backend, with version and self-test checks, single-thread hashing and unchanged exact current-row validation. Default remains standard-library BLAKE2b-128. No live dependency installation or backend activation is required. The Windows-oriented source-only synthetic profilers and documented guarded reproduction workflow are included; the machine-specific native full-trajectory controller and raw reports are not included.
- The opt-in source-only native five-year synthetic trajectory passed 443 checks, all 117 exposure checks and all eight measured checkpoints, with 9 unsupported categories. At 25,410 active memories, the 26 tested facts and original first-day facts were all recovered; estimated annual background tokens stayed between 615 and 628. Annual measured warm maxima (ten queries per checkpoint) were 109.66, 189.47, 266.85, 360.12 and 412.57 ms. A separate 200-query dense fixture achieved warm p95 of 111.94 ms at 5,000 rows and 412.55 ms at 25,000, with exact score and result parity. This tests synthetic workloads, not actual production lifetime, model quality, whole-app RAM or cold launch. The default-backend full trajectory remains unqualified.
- Add a standalone mock desktop nest page with fictional draggable tiles, pin, arrangement and undo behavior. Thirty Node mock checks and a static headless render passed; no actual desktop arrangement or interactive visual acceptance is claimed. Add a separate fake icon-layout planner and 48 Python checks for permissions, pins, revision safety, rollback and undo. No real desktop backend, file moves, deletion or integration into the live companion exists in this prototype.
- Tighten the resource audit with grouped process identity and private memory accounting, short-window and hard stop validation, missing-metric rejection, and fail-closed real-game gating. Sixty-three resource-audit tests pass with one platform-specific skip. Actual application mode remains unavailable until an independent real-game gate is implemented and verified; no actual app/renderer RAM was measured.
- Isolated public checkout regression: 823 Python tests passed, one platform-specific symlink skip, with the default fallback. An additional 74 focused native BLAKE3 tests passed using the verified disposable wheel target. All 30 mock-nest JavaScript checks, keyboard focus, four shape tests, eleven avatar checks and eight frontend syntax checks passed. Both profiler tools passed syntax verification. All tests use mock or disposable data. Bundled MIND files and public requirements remain unchanged. No real model, live application or desktop control was used.

More: [optional backend](Mindful/docs/recall_hash_backend.md), [native five-year synthetic results](Mindful/docs/recall_blake3_full_5y.md), [200-query qualification](Mindful/docs/recall_hash_qualification_200.md), [mock icon planner](Mindful/docs/icon_layout.md), [resource audit](Mindful/docs/benchmark.md).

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
