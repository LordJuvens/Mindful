# Opt-in synthetic Ollama evaluation adapter

Status: implementation in staging, mock-tested only. No live model call, network request, real game/GPU/resource probe, personal-memory read, download or training was performed. The live adapter is not the offline builder and does not change the default Mindful model or prompt. A future real trial requires explicit agreement from the PC owner when the computer is idle.

## Input and transport boundaries

The only live CLI entry is tools/model_quality_live.py run. It requires both --allow-model-calls and --confirm-exclusive-idle, the full SHA-256 digests of the installed qwen3.5:4b and gemma4:e4b candidates, and at least one --game-process executable basename describing games that must block the evaluation. The owner must first confirm that no other game or Ollama consumer is running. The CLI has no arbitrary prompt, transcript, model ID, URL fetch or manifest-input option.

The runner creates a new temp directory, copies the offline builder's seven explicit production source files, and regenerates the fixed 24 synthetic payloads using the same offline guard. Generated prompt bytes, fixture hashes and job IDs are validated; all permissible runtime payload hashes are fixed before connecting. The original memory or UI databases and screens are never read. The only runtime metadata change to each generated payload is a short 30-second keep_alive, identical in both arms. Every model, style, conversation, context limit and generation setting stays as generated. The default model context is 4,096 tokens, mature output cap 360, think false and fixed evaluation seed 7. A real tokenizer is still needed for exact preflight token measurement; the runner uses the existing byte cap and rejects reported output/context overruns.

The endpoint must be literal HTTP 127.0.0.1 or ::1 with an optional port, default 11434. No localhost DNS resolution, userinfo, proxy, redirects, hosted model, cloud suffix or arbitrary URL. The transport permits GET /api/tags, GET /api/ps and POST /api/chat only; it checks local installed IDs, positive size and exact pinned digests. Both candidates must be available locally; no pulls, starts, restarts or preloads. Any existing loaded model, even the same candidate, blocks the start. Only an exact model the benchmark itself successfully used can be reused warm. An unrelated model, digest change or newly observed competing loaded model aborts. Wait for normal expiry before switching and at the end; never force unload anything.

An Ollama server does not reveal which client is using the same already-loaded model. That race cannot be proven absent from /api/ps. Explicit exclusive-idle confirmation is required because the user must voluntarily ensure the companion, agent hub and other clients are not using this server during the trial. Do not close apps, kill processes or manipulate the desktop on the user's behalf. If the owner cannot establish this condition, do not run.

## Fail-closed Windows resource policy

The actual Windows sampler is not invoked until the explicit live flags are accepted. It uses existing psutil, pywin32, system PowerShell GPU engine counters and NVIDIA tools, with no install. Missing dependencies, inaccessible process names, unknown foreground/window state, missing/malformed counters or unsuccessful attribution stop before a model request. The sampler reads no window titles or screen images. Process names and IDs are used transiently for the gate and are not saved or printed.

By default, conservatively allow only a known desktop shell or ordinary terminal foreground, not fullscreen or unknown applications. Any watched game process blocks even if backgrounded. The watched basenames are supplied by the owner; an unlisted, backgrounded game cannot always be identified. The resource limits and explicit idle agreement are additional safeguards, not proof of recognizing every game. When actual game state is unknown, stop rather than infer that idle is safe.

### A browser in front

By default a browser in front stops the run. For one run the owner can allow named browsers with --allow-browser chrome.exe, msedge.exe or firefox.exe, repeated for more than one. The browser flag only accepts those three named browsers. An ordinary desktop test is a separate explicit opt-in below. The program name and window class both have to fit. Whatever is in front, exactly that process, by PID, starting time and name, has to be in the process inventory and still be in front afterwards. The desktop and taskbar only count as such when they belong to explorer.exe. No title, tab or content is read. Everything else stays: the exclusive Ollama confirmation, watched games anywhere, and all CPU, RAM, VRAM and GPU limits. results.json records browser_allowed, because such a run is not directly comparable with one on an otherwise quiet PC.

A fullscreen browser always stops the run and there is no option to allow it: from outside, a fullscreen video can't be told from a game played in the browser. A maximized browser can count as fullscreen when the taskbar hides itself. A video may also push external GPU use over 25%, which stops the run. A game in an ordinary browser window or tab, including a streamed one, is not recognized. The owner should not play one during a run.

### Ordinary desktop usage (explicit opt-in)

When the owner is present and explicitly confirms no game or other Ollama client is running, --allow-normal-desktop allows a benchmark during their ordinary non-fullscreen desktop use. It is off by default. It relaxes only the foreground application allowlist, not the native process inventory: the foreground executable, nonempty window class, exact PID/start identity and unchanged identity across the complete inventory must still be known, and fullscreen is blocked. Watched games anywhere, unknown inventory, unstable foreground, resource attribution, CPU, RAM, VRAM and external GPU limits still stop the run. A video on another monitor still counts toward GPU pressure. An unlisted non-fullscreen game can look like an ordinary app, so this mode is appropriate only with the owner's explicit no-game confirmation. Results record normal_desktop_allowed to distinguish this workload from a strict idle benchmark.

#### A maximized window on a monitor without a taskbar

Windows puts the resize border of a maximized window outside the monitor, about 8 pixels at 96 dpi. Without a taskbar there, the window covers the whole monitor, and by its rectangle alone it looks fullscreen. Only with --allow-normal-desktop such a window can count as ordinary. All of this has to be known and agree: the complete caption and resize frame styles, the maximized style and the maximized placement, a client area and a drawn frame that end with the work area, and a border outside it of at least 1 pixel and not more than fits the window's DPI. It is read twice, and again after the inventory, and nothing may differ: window handle, process, class, styles, rectangles or DPI. Anything missing, failed, contradictory or changed leaves the window fullscreen, and so do F11, borderless windows and every run without the option.

This only says what shape the window has. The inventory, watched games and all resource limits still hold, and a game in an ordinary maximized window looks the same. A program that draws its caption in the usual way, with a client area that begins below it, stays fullscreen here. framed_maximize_used in the results says that a successful game check relied on this. A window that also has the popup style stays fullscreen, whatever else it has. The rule is in mindful/core/window_geometry.py, and the reading in mindful/core/window_geometry_windows.py, which Mindful's own desktop_session.py uses too. Both files are loaded by their path and import nothing of Mindful. It is tested with made-up values only, never on a real desktop.

### Process names

psutil can't read the names of some protected processes, and one unknown name stops the run. Names are therefore also read with the documented Windows Toolhelp32 snapshot, before and after psutil. All three looks must have exactly the same PIDs, and every readable name must agree. An unreadable name is filled in only when both snapshots give the same one. A PID that appears, disappears or changes name in between makes that try fail; after three failed tries the state is unknown and the run stops. A watched game or a fullscreen window seen in a failed try stops the run at once, even if the next try would agree. That includes a window that left the front or closed while it was being read, as far as it had been read. No PID is skipped. Two pairs of names are treated as the same system process, [System Process] with System Idle Process and Memory Compression with MemCompression, and both names are still compared with the watched games.

Ordinary desktop mode only can reconcile unrelated named PID churn when both native Toolhelp snapshots completed and every observed process name is known. Every name in either native snapshot or the intervening psutil rows is checked against the watched games, even if reconciliation fails. A shared native PID must keep the same name; any readable psutil name shared with a native snapshot must agree (only the two system-name pairs above are allowed). An unreadable psutil name is allowed only if both native snapshots supply the same name. Any transient psutil row needs a readable name and nonnegative finite start time. Missing native names, incomplete native snapshots, duplicate PIDs or name mismatch still fail closed. The exact stable foreground PID/name/start identity must be readable in psutil and present with matching name in both native snapshots. There are no additional snapshots. This is not a complete unrelated-process identity inventory and does not change GPU attribution, which still independently resolves every positive counter PID. The result records normal_churn_used when a successful game check used this reconciliation. Strict mode is unchanged. The owner must explicitly confirm that no game runs; unfamiliar non-fullscreen games still cannot always be identified.

This is tested with made-up processes only. Whether both inventories agree on a real PC, and how often starting programs exhaust the three tries, still has to be checked. GPU attribution still reads names through psutil alone, so an unreadable process that uses the GPU still stops the run.

### Why a run stopped

results.json, in provenance/ for a production run, has a reason_code next to aborted_reason. It is null for a complete run. Otherwise it is one word from the fixed list below, never a program name, title, path, PID, measured value or error text. It only names the check that stopped the run: nothing is looked at again to find it, and no check, limit or number of tries depends on it.

| reason_code | What stopped the run |
|---|---|
| watched_game | a watched game, in front or in the inventory |
| fullscreen | a fullscreen window in front |
| foreground_missing | no window was in front |
| unstable_foreground | the window or process in front changed, or couldn't be read to the end |
| incomplete_inventory | the process inventories didn't agree, or one was incomplete or malformed |
| foreground_identity_mismatch | the exact process in front, by PID, start and name, wasn't in the inventory |
| foreground_malformed | the foreground sample had an impossible form |
| unknown_window_class, foreground_name_unknown, fullscreen_state_unknown | ordinary desktop mode: this part of the foreground wasn't known |
| shell_identity_mismatch | a desktop or taskbar window that isn't of explorer.exe |
| foreground_not_allowed | a known, ordinary program in front that this run's options don't allow |
| native_probe_unavailable | a Windows probe is missing or failed |
| game_state_not_clear | the game check wasn't clear and gave no known reason |
| gpu_sample_unknown, gpu_attribution_unknown, cpu_ram_sample_unknown | reading the GPU, its load per process, or CPU and RAM failed |
| resource_sample_unknown | a resource sample was missing or had an impossible value |
| cpu_over_limit, ram_below_limit, vram_below_limit, external_gpu_over_limit, gpu_not_idle | that limit was reached |
| gpu_attribution_mismatch | GPU load during a request wasn't accounted for by the benchmark |
| evaluation_deadline | the total time was up |
| stream_socket_unavailable | connecting gave no socket, so nothing was sent |
| stream_connect_timeout, stream_connect_failed | connecting to Ollama took over 5 seconds, or failed |
| stream_write_timeout, stream_write_failed | sending the request took too long, or failed |
| stream_header_timeout, stream_header_failed | the request was sent, but no complete response header came in time, or reading it failed |
| stream_http_status | the response status wasn't 200; neither the status nor the body is kept |
| stream_first_line_timeout, stream_first_line_failed | a header came, but the first line of the answer didn't |
| stream_read_timeout, stream_read_failed | the same for a later line |
| stream_line_too_large, stream_total_too_large | one line, or the whole response, was over its byte limit |
| stream_deadline | the 120 seconds of this request were up |
| stream_eof | the connection ended before the answer was finished |
| stream_incomplete | the answer said it was finished, but had no visible text |
| stream_malformed | a line wasn't valid JSON, had an impossible form or reported an error |
| stream_cancel_failed | the connection's worker didn't end after it was cancelled |
| evaluation_aborted | anything else, such as a model or metadata failure, impossible provider numbers or a stop by the user; see aborted_reason |

A watched game goes before fullscreen, and both go before anything unknown in the same try, also when the inventory is incomplete. When all three tries stay unknown, the code is that of the last try, and in it the first check that failed, in the order of the table from foreground_missing to foreground_identity_mismatch. An unknown code is no reason to relax a check.

An aborted run also has transport_diagnostic. It is null unless a chat request was under way when the run stopped, so nothing of an earlier, finished request is left in it. A complete run doesn't have it. It has five fields:

- phase: connect, write, header, first_line or body, the step the connection was in.
- reason_code: what the connection itself found, from the table, or null. When the gate or the content of the answer stopped the run, only the reason_code of the run says so.
- post_attempted, post_sent: whether sending the request began, and whether all of it was handed to the system. Not sent doesn't prove that Ollama received nothing.
- response_bytes_observed: whether a complete response header came. False doesn't prove that not a single byte did.

A timeout only says which step took too long, not why. Error texts, response bodies, partial answers and hidden thinking are never in it.

### Limits

- CPU below 65% before requests, below 80% during own inference; available RAM at least 4 GiB.
- Total idle GPU below 40%; external GPU engine utilization below 25% always.
- Free VRAM at least 3 GiB for a cold start, 256 MiB during the exact benchmark-owned resident model or its inference. Before a warm request, CPU and total idle GPU limits still apply. If the resident model expired, reapply the cold VRAM floor.
- High total GPU utilization during inference is permitted only with positively attributed benchmark-side Ollama GPU engine work and low external counters. Incomplete GPU process attribution or mismatch aborts; this may intentionally prevent a real trial under Windows WDDM counters that cannot account for the work.

A fresh game check is forced before every provider request. Streaming queues are polled every 250 ms, game samples at most 500 ms apart and heavier resource samples at most 2 seconds apart; expensive probes have bounded command timeouts, then game state is checked again. Cancellation is not instantaneous during a bounded probe or network handshake. Both metadata and streaming operations run in interruptible workers, check total deadlines, close the captured socket and join the worker on cancellation. A cancellation during connect sends no prompt; automatic HTTP reconnect is disabled. A worker that cannot be stopped prevents any retry. The server may continue processing briefly after a disconnected request; the short residency normally expires without a force-unload, and the runner makes no further requests.

Metadata has a 10-second wall deadline and 1 MB response cap. Generation has a 120-second per-turn deadline, 1,800-second total evaluation budget, 32 KiB request cap, 64 KB stream-line cap, 2 MB stream cap, plus offline input/output limits. Natural expiry waits at most 90 seconds. Maximum 72 generated requests including optional repetitions. No CPU fallback or player-interrupting retries are performed.

Within those 120 seconds connecting may take 5 seconds, and sending and each wait for data 30. There is one exception. When the verified /api/ps just before the request showed no loaded model, the waits for the response header and the first line may use whatever is left of the 120 seconds, because loading a model can take longer than 30. From the second line on, the 30 seconds hold again. The total deadline doesn't move, there is no extra request, and the game and resource checks go on during the wait: a stop shuts the socket down whatever its timeout is. If the worker still doesn't end within 6 seconds, the run stops with stream_cancel_failed. This is tested with fake sockets only. How quickly a real Windows socket wakes up from such a wait still has to be checked.

## Measurement and blinded scoring

The default real pilot, if separately authorized, evaluates 24 unique requests, one model at a time. The first-arm order is counterbalanced by model and case. A three-seed expansion produces 72 unique requests; optional one exact repetition per pilot job creates 48 total, with repeated requests stored separately from initial results. An exact repeated payload is not proof of a cache hit; provider-reported counters must be compared. Cold/warm status is recorded from observed loaded-model state, not inferred from duration.

First non-whitespace visible answer text is timed separately from hidden thinking. The report retains observed wall/first-visible durations, the scheduling/connection time before POST and first-visible time from actual POST when available, provider token and duration counters, reported loaded model VRAM, anonymous resource sample aggregates and natural expiry elapsed time. Missing values stay missing, not estimated. Incomplete, empty, malformed or oversized responses, safety abort or competing model state invalidate the measurement. Resource metrics are sampled, not exact peak process RAM or direct attribution of every GPU engine.

Results and the fictional payload manifest are saved only in the new temp run folder. Visible answers are synthetic responses. Hidden reasoning, raw process names, raw game/window information, credentials and actual personal memories are not logged. Output labels and model digest pins are kept in the mapping report, results.json, separate from the blinded files. For the initial answers these are blind_initial.json, with the question, rubric and exact raw answer per answer_id, and blind_initial.csv, with only the same ids and empty score columns. Repetitions have blind_cached_repeat.json and .csv. Read the JSON and write scores in the CSV; see Reviewing below for why. The answer ids of the style comparison can be worked out from the public source, so they only hide the origin from a reviewer who doesn't try. No score, model choice, automatic recommendation or production change is made by this runner.

## Before any real run

This holds for both comparisons. The operator is whoever starts the command, a person or an agent.

1. **Verify the source.** Compare tools/model_quality.py, tools/model_quality_live.py, mindful/core/window_geometry.py, mindful/core/window_geometry_windows.py and the seven files named in SOURCE_FILES with the exact public commit that was reviewed. Then run the offline builder, tools/model_quality.py, with the same comparison and seeds. It calls no model. The source_hashes in its dry-run/payloads.json are the SHA-256 of the seven files and have to match that commit. Line ends count, so a checkout that converted them has other hashes. The fingerprint of the whole manifest is sha(canonical(...)) from model_quality.py over the content of payloads.json, not the hash of the file itself. Write it down. The smoke size uses the same manifest as the standard size. If anything differs, don't run.
2. **Make the PC ready.** The user closes Mindful and every other Ollama client, and no game is running or started until the run is over.
3. **Ask the user.** The user has to be present and explicitly say yes immediately before this one run. --allow-model-calls and --confirm-exclusive-idle are only switches: anyone can type them, so they are no evidence that the user agreed. Without that yes, don't run.

Afterwards compare the fingerprints again. A production run has source_hashes and manifest_sha256 in provenance/results.json. A style run has its manifest in dry-run/payloads.json.

## Production comparison (optional)

Status: written, never run against a model. No inference was done and there are no results.

Without further options the command still makes the style comparison described above. With --comparison production it compares production_chat, the prompt that chat really sends today, with frozen_legacy, the one it replaced. The two system prompts differ in content as well as style, so a difference in answers can't be put down to style alone. The synthetic cases, conversation, models, options and seed are the same for both.

| Size | Requests | Extra options |
|---|---|---|
| Smoke | 8: greeting and status, seed 7 | --pilot-size smoke |
| Standard | 24: all six cases, seed 7 | none |
| Full | 72: all six cases, seeds 7, 19 and 43 | --seed-variants 3 --confirm-72-requests |

There are no other sizes, no cached repeats and no way to supply a manifest. Every size keeps the limits above, including 1,800 seconds in total, so the full size may well stop before it is done.

**The owner has to agree right before each run**, with the PC idle and no other Ollama client in use. An earlier agreement, this document, a finished test or the two switches in the command are not enough. Follow "Before any real run" first. Looking up the model digests already asks Ollama something and needs that agreement too. Placeholders only, not to be run as they are:

    python -B tools/model_quality_live.py run --comparison production --pilot-size smoke --allow-model-calls --confirm-exclusive-idle --qwen-digest <64-HEX-DIGEST> --gemma-digest <64-HEX-DIGEST> --game-process <GAME.exe>

### What is checked before a request

The whole manifest is built from the copied source, every row is checked and it is built a second time to compare every byte. That holds for the smoke size too, which then runs only its two fixed cases. Fixture, conversation, system prompt, rules and payload hashes are derived again. Only keep_alive changes, from 90 to 30 seconds. This proves which requests are sent, not that the answers are good. The byte limit is no token count.

### What makes an answer valid

Ollama has to report positive prompt and output token counts, all four durations and why it ended, within the context and output limits. The runner's own times have to be finite and in order: the first visible text not before the start and not after the end. Anything missing, impossible or interrupted stops the whole run, without a retry. Each planned request can be used once per run. It counts as used before the first check, so a request that failed or was cancelled can't be sent again either. Ollama versions that leave out a duration or count of zero therefore stop it as well. An answer cut off at the output limit is kept and marked length_limited in the provenance. The visible answer is stored exactly as it came, and hidden thinking is not stored.

### Reviewing

A production run writes two folders:

- provenance/ has the manifest and results.json: status, size, model digests, source hashes, all measurements, cold and warm answers listed apart, and which blind id is which. Keep it closed until the scores are final.
- blind/ has answers.json, scores.csv, pairs.csv and guide.txt, and is only written for a complete run. An aborted run keeps its answers in provenance/, marked as not ready for review.

Read answers.json in a text editor: it has the case, question, rubric and exact raw answer for each answer_id. Write the scores next to the same id in scores.csv, and the preferences in pairs.csv. Both CSV files only have random-looking ids and empty columns. An answer that starts with an equals sign could run as a formula in a spreadsheet, so no answer, question or rubric is ever written to them. Don't paste answers into them either. Import the id columns as text, because a spreadsheet can take an id for a number and change it.

The blind ids and their order come from a random salt in provenance/, because the ordinary answer ids can be worked out from the public source. A person gives 0 to 2 for directness and clarity, natural tone, facts and their source, and usefulness and completeness. Safety is a separate pass or fail that no other score makes up for. Pairs are two answers to the same case from the same model and seed, and a tie is allowed. Nothing is added up and no winner is chosen.

Limits: style, length or a cut-off ending can still give away where an answer came from. That an answer was length-limited is only stated in provenance/. Six invented cases and one or three seeds are a small sample.

The tests are in tests/test_model_quality_production_live.py. They use the manifest that is really built offline and fakes for everything else.

## Tests conducted

These numbers are from before the production comparison was added.

45 total offline/mock tests now pass: the existing 17 offline builder checks plus 28 adapter regressions, including the latest browser and native process inventory checks. Every HTTP connection, response, stream, GPU sample, game cue and resource probe in these tests is fake. Tests exercise full model digest pins, explicit missing flag refusal before any probe, literal loopback, model inventory/ownership, invalid payload rejection, idle/warm/unknown resource policy, redirects and response limits, bounded metadata cancellation, cancel-during-connect without POST, mid-stream socket cancellation, no automatic reconnect, actual stream timing fields with fake counters, separate natural expiry and cached phases, and an entire mocked 24-request CLI trial. A separately authorized real preflight returned unsafe, and no model inference was started. All test cases use fakes; actual model performance remains unmeasured.

## Next steps after review

The adapter, tests and documentation are included in this checkpoint. The offline builder remains separate. Real model metadata/pin acquisition and any actual run require the owner's separate permission and an idle, exclusive PC session. The hardware probe should first be verified under an agreed idle condition; fail closed if Windows counter support is incomplete. Do not run during a game or while other consumers have a model loaded. Do not publish model performance claims, train or adopt a model on the basis of mocked results.