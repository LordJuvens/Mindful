# Constrained full-application embedding benchmark

A disposable Windows application comparison exercised the real Mindful startup and real WebView2 frontend, with the embedding worker disabled (OFF, legacy in-process embeddings) and enabled (ON, isolated embeddings). This is a controlled engineering qualification, not a production resource guarantee. The feature remains off by default.

## Method

- Use a fresh source-only snapshot, separate throwaway Mindful and MIND databases, separate WebView2 profiles, local temporary directories and separate loopback ports for each arm. Do not copy or open live companion state. Use the same previously validated cached all-MiniLM-L6-v2 model and parity inputs in both arms. No model download.
- Use offline CPU embeddings, two threads, one OpenBLAS thread, and below-normal process priority. Prevent external Ollama calls and startup model warmup; disable sensors, normal background perception and native shape/click-through integration in this benchmark harness. The real application entry point and real WebView2 renderer still run. The harness requests a hidden, non-focusing, non-topmost window; the DOM nevertheless reported visibility as visible. Full real desktop behavior and focus were not qualified. No mouse or keyboard takeover was used.
- Wait for actual WebView2 descendant and frontend document readiness, then sample a 12-second baseline. Exercise the same eight synthetic embedding requests via MIND's retriever (first cold, remaining seven sequential warm requests). Capture vectors and times. Observe a 15-second warm interval, then a 66-second expiry-wait interval, then a 12-second post interval. Run OFF and ON separately; terminate only verified owned process identities (PID plus creation time), with cleanup confirmed in both arms.
- Sum private bytes for the owned application process tree, including renderer and worker descendants, divided by 1,000,000 to report decimal MB. Nominal sleep between samples was 200 ms; observed spacing includes sampling overhead. Report phase medians and sampled maxima, not true instantaneous peaks.
- The controller checks known-game process and Steam executable presence, foreground process availability, available RAM (at least 4 GiB) and sustained CPU pressure (three successive checks at or above 85%, approximately five-second guard cadence). Observed guard minima were 17.35 GiB free in OFF and 17.05 GiB in ON; observed CPU maxima were 50.2% and 42.4% respectively. No watched game was found. This is a bounded guard, not proof that all games or user activity are detected. A transient Python foreground was observed but not verified as an owned benchmark window. No foreground titles or contents were recorded.

## Observed comparison

| Metric | OFF | ON |
|---|---:|---:|
| Baseline median private MB | 250.8 | 246.1 |
| Baseline last seven seconds median private MB | 254.4 | 248.2 |
| Overall sampled maximum private MB | 756.1 | 844.6 |
| Warm interval median private MB | 747.6 | 247.1* |
| Post-expiry interval median private MB | 748.9 | 247.3 |
| First embedding request | 10.424 s | 9.903 s |
| Median of seven subsequent requests | 16.3 ms | 22.1 ms |
| Eight output vectors (384 dimensions) | Exact match | Exact match |
| In-process model loaded after requests | Yes | No |
| Worker fallback count | Not applicable | 0 |

*The ON worker exited unusually early. Its process-tree private memory was still about 837 MB at 1.33 seconds after the last-request phase began, but had dropped to about 243 MB by 1.66 seconds. The 15-second warm interval median therefore mixes worker-resident and worker-absent samples and is not a sustained warm-memory estimate. The cause was not recorded. An independent two-second service watcher and its fullscreen foreground heuristic are a plausible explanation; this is not established by the trace. The ordinary service's 60-second idle lifetime was not verified here. A prior isolated worker-only proof observed actual 60.06-second expiry; do not combine that timing with this full-application result.

The OFF parent still retained its loaded model after the observation interval. ON had no in-process model, no fallback and no remaining worker at the post observation; the eight synthetic vectors were exactly equal in every component between arms. The sampled ON peak was below 900 decimal MB in this constrained scenario, but the worker's early exit means this run does not qualify a sustained warm workload, actual 60-second idle expiry, normal live-app peak/headroom, gaming interference, interactive visual behavior, historical-vector provenance, real-model conversation quality or a production RAM budget. Peak samples can miss short-lived allocations; simultaneous normal sensors and inference were excluded. The renderer really loaded but its visibility/focus behavior was not qualified.

Before enabling the feature by default, repeat with a confirmed nonfullscreen foreground and exact owned foreground identity checks, capture only boolean guard/release reasons (not private window or process details), and require a verified resident worker through a controlled warm interval followed by natural 60-second expiry. Measure normal desktop activity and combined resource usage separately under owner-approved safe conditions. This note contains only aggregate synthetic measurements; the temporary harness, raw artifacts, local paths and device manifests are not distributed. Reproduction requires a reviewed disposable harness implementing the protocol above, not the normal live application command.
