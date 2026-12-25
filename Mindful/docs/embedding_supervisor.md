# The separate embedding worker

MIND turns text into vectors inside Mindful's own process. That loads PyTorch there,
and it stays loaded until Mindful is closed. This is the other way: a process of its
own, started when it is needed and ended when it is not.

**State:** source and mock tests plus one isolated real CPU-only proof with the already cached model. **Off** by default. Historical stored vector provenance and actual application integration, latency and RAM remain unqualified.

| File | What it is |
|---|---|
| `mindful/memory/embedding_supervisor.py` | the rules: one request, deadline, generation, game guard, idle time, quarantine. No process |
| `mindful/memory/embedding_transport.py` | the Windows process: job, pipes, starting, ending |
| `mindful/memory/embedding_worker.py` | the program in that process, and the definition of the frames |
| `mindful/memory/embedding_service.py` | lets MIND's `embed()` use it. The switch |
| `tools/embedding_bench.py` | are the vectors the same, and what does it cost? |
| `mindful/memory/embedding_checkpoint.json` | exactly which model. Not there until it is made on this PC |
| `tools/embedding_checkpoint.py` | makes that file |
| `mindful/memory/embedding_parity.json` | that this worker gives MIND's vectors with that model. Not there until `embedding_bench.py` has compared them |

## Which model

The vectors that are stored come from one checkpoint. Those of another one look just
as good and mean something else. So the manifest names the revision, the size and
SHA-256 of every file, and the versions of six libraries. The hashes are made from the
model MIND uses already on this PC:

    .venv\Scripts\python.exe -B tools\embedding_checkpoint.py --write

This reads files and loads nothing. Without the manifest the worker can't be started.

* Before starting: the cache's current revision has to be the one in the manifest,
  because MIND asks for the model by name and gets the current one.
* In the worker, before anything heavy is imported: the same files, no more and no
  fewer, with the same content, and the same libraries.
* Its first message has the fingerprint of the whole manifest. Another one is refused.
* It asks the model the same as MIND's `embed()`, on the processor, and sends the
  numbers with all their digits. Whether they are equal to MIND's is **not proven**:
  the number of threads can change the last digits. That is the first thing to measure.

## Owned by Mindful

* A Windows job ends everything in it when its only handle is closed. So Windows ends
  the worker also when Mindful crashes.
* The worker is made suspended, put in the job and checked, and only then started. The
  job doesn't allow leaving, for the worker or for what it starts. That matters here:
  `.venv\Scripts\python.exe` itself starts the real Python as a second process.
* Ending returns only when Windows says that the process has ended and the job is
  empty, within 3 seconds. Otherwise the worker is quarantined, and no other one is
  started until it is really gone. The same holds for one that was only half made.
* The job has a limit of 4 processes and 4 GB. Those are against something running
  wild. They are no target.

## Between the two

Private pipes, no port and no file. A frame has a fixed header, and per kind a fewest
and most length, checked before anything is read. A vector is exactly 384 finite
numbers of length 1. Anything else, one byte too many included, ends the worker.
Mindful never waits for a pipe: what doesn't fit goes later. A failure is one number,
never a message, because that could quote the text.

The worker gets no keys, tokens or `PYTHON*` settings, isn't told where the databases
are, and refuses sockets, SQLite and other programs in Python code. That refusal is a
second lock. It doesn't stop a library written in C, and it is no sandbox.

## Connected to MIND

`MINDFUL_EMBED_WORKER=1` switches it on, if all of this is true:

* MIND is the version it was written for, and its model isn't loaded already
* there is a manifest, and the cache's current revision is the one in it
* `embedding_parity.json` says that the vectors were compared and close enough, with
  exactly this manifest, this version of `embedding_worker.py` and MIND's own `embed()`

Otherwise the console says which one isn't, and nothing in MIND is replaced. No file of MIND is changed:
like the other names in `mind_calls.py`, `embed` is replaced while Mindful runs, in the
three modules where Mindful comes past it (storing, searching, reflecting).

MIND asks for a vector *inside* its write transaction, and Mindful often stores while it
holds `Corrections.changing`. Loading a model there would block every correction and
erasure. So there is one rule, checked by the code itself:

> A worker is only started by who holds no lock and has no transaction open.

| When | What happens |
|---|---|
| storing | the vector is made first (`ready()`), then the lock, the check for corrections, and the transaction. Inside, only the vector of exactly that text, made by the same thread |
| searching | no lock is held, so it may start a worker |
| reflecting | after each answer of the model, without a lock, a worker is made ready. The write itself only uses one that runs. Has it ended? Then the write is taken back and the reflection is done again later, as after any other failure |
| a correction meanwhile | the check at the commit decides, as before. A vector that is ready changes nothing about that |
| erasing | every request from before it is void, for good: waiting, on its way, answered, or ready to be stored. The text isn't sent again, MIND's own function doesn't get it, and nothing of it is stored. The worker is ended, because it may still have the text in its memory. What is asked for afterwards is not affected |
| a game | a text is still handled, since loading the model in Mindful itself would cost a game more. But the worker doesn't stay afterwards |
| idle for a minute, or closing | it ends |

When the worker fails, MIND's own function makes the vector, in Mindful's process and
still before the transaction. First the revision, all files and the libraries are
compared with the manifest, and again after loading, because MIND asks for the model by
name and may just have fetched a newer one. If it is the same, that loaded model is
approved, stays loaded, and the worker isn't used any more until the next start. One
that was loaded in any other way, or that failed the second check, is refused until
Mindful is started again, also when the files are right later.

If it isn't the same, there is no vector: nothing new is stored, searching finds nothing, and the
console says so once. That is on purpose. Vectors of two models in one database can't be
told apart afterwards.

### A session for one maximized window

A window that is maximized on a monitor without a taskbar covers it completely, so the
usual look for a game takes it for one, and no idle worker stays. For a controlled run the
owner can vouch for exactly one such window. **Mindful itself never does this:** there is
no setting, no saved profile and no way in over the network. Somebody has to call
`desktop_session.grant()` and hand the result to `embedding_service.start(idle_retention=...)`.
Without that everything is as described above.

* It is about that window: its handle, class, shape and monitor, its process with starting
  time, and the file that process runs (path, volume and file index, size, time of change).
  The name of a program is never enough. All of it is read anew at every look, before and
  after a list of everything that runs.
* The owner says yes to it, for at most an hour. Then everything is read once more, and
  nothing may differ.
* A watched game anywhere, an incomplete list, a processor or memory that is too busy or
  can't be read, another window in front, any other shape, or taking the word back ends
  the worker at the next look. It also ends the session, **for good**: that the same window
  comes back changes nothing. From then on every idle worker is ended at the next look,
  until the worker is switched off and on again.
* The limits can be made stricter, never wider. The controlled run uses 40% and 6 GiB.
* It only decides whether an idle worker stays. It starts none, refuses no text, and the
  idle time of a minute, erasing, closing and quarantine go on as before.
* Reading takes a moment, so the watcher does it without holding the service's lock. Only
  while there is a worker, every 2 seconds as before.
* It is all in memory. No name, path, PID or title is printed or saved.

Tested with made-up values only. How long one look takes on a real PC, and whether it ever
finds the maximized window it was made for, isn't known yet.

### While it is off

Then MIND loads its model at the first vector it needs, and by itself it would do so
inside its write transaction, often while Mindful holds `Corrections.changing`. So
`warm()` loads it just before: before a conversation, a note, an inner thought or
anything else is stored, and in a reflection after the first answer of the model. It
loads nothing that wouldn't be loaded a moment later. If loading fails, or if
somebody who holds the lock didn't call it, nothing is stored and a reflection counts as
failed. MIND never gets to try it inside the transaction.

Ending the worker doesn't wipe memory that Windows wrote to its page file, and Mindful's
own process has the text too. It only shortens how long a second copy exists.

## Before it can be on by default

1. `tools\embedding_checkpoint.py --write`. It also says whether another revision in the
   cache is the same model. If it says *another model*, find out first which of the two
   made the stored vectors.
2. `tools\embedding_bench.py --run --owner-agreed`, when the owner agrees and nobody is
   gaming. `may be switched on` has to be true: only then is `embedding_parity.json`
   written, and without that it stays off. It is false when the vectors differ too much,
   and also when the cache has another revision that is another model.
3. A day with it on, and `tools\resource_bench.py` with and without. It only makes sense
   when Mindful is really smaller most of the time, and the first answer after a pause
   isn't noticeably slower. The times 60, 15 and 60 seconds are guesses until then.

## Limits

* The supervisor isn't safe for several threads by itself. The service is: one text at
  a time, and the next one waits.
* A new caller that stores while holding the lock, without `ready()`, stores nothing when
  no worker runs. The four that exist are tested: a conversation, what it judged worth
  keeping, how it sees itself, and an inner thought.
* An erasure voids the requests of its own process. If Mindful runs twice, the other one
  only notices what the journal says (`erasure.py`), and its worker isn't ended.
* Nothing is known about the vectors stored so far: MIND doesn't write down which model
  made them. The comparison is about the model that is in the cache now.
* While the worker is off, MIND loads whatever revision is current, as it always did. If
  Hugging Face publishes another one and MIND fetches it, nobody notices.
* Between checking the files and loading them, another program of the same user could
  replace them.
* Text over 16,384 characters is refused by the worker, so MIND's own function does it.
* It can't tell a wrong vector of length 1 from a right one. Only the manifest does.

## Tests

    .venv\Scripts\python.exe -B -m pytest tests\test_embedding_supervisor.py tests\test_embedding_transport.py tests\test_embedding_service.py -p no:cacheprovider

No model. The class `RealProcess` does start four short processes, with made-up
vectors, to see whether the job really holds and really ends them.

## Isolated real cached-model proof

The initial Windows load exposed that stripping USERNAME caused a getpass fallback to import the unavailable pwd module. The worker now gets only the fixed neutral value `mindful-embedding`, even when the owner environment has another value. No audit permission or credential inheritance changed. The import diagnostic and 48 targeted tests plus 80 subtests passed.

The isolated offline CPU-only comparison used two threads and the same exact cached all-MiniLM-L6-v2 model revision bytes (excluding README). Eight synthetic sentences produced eight bitwise-equal vectors in the worker and MIND's own embedding function. Maximum absolute difference was zero; maximum 1 minus similarity was 2.071e-8, consistent with floating-point norm arithmetic rather than a vector mismatch.

| Isolated measurement | Result |
|---|---:|
| First worker request | 10.919 s |
| Median warm worker request (20 ms poll) | 51.79 ms |
| Worker job sampled peak private memory | 662.7 MB |
| Warm worker private memory | 571.0 MB |
| Parent private memory before and after 60.06 s expiry | 21.1 MB |
| Child private memory after expiry | 0 MB, cleanup confirmed |
| Legacy in-process eight embeddings | 9.135 s |
| Legacy parent private memory after 5 s idle | 528.4 MB, 507.2 MB above baseline |

No database was created and historical stored vectors were not inspected. No parity marker was written, no checkpoint/device manifest is included, and the optional worker was not enabled in the real application. These are isolated synthetic input observations, not actual app RAM, peak guarantees, real-world query parity or UI qualification. The worker remains off by default. The release includes the neutral environment fix, not a change to the user's settings.
