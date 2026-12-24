# Changelog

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
