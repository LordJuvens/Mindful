"""
embedding_service.py: lets MIND get its vectors from the separate worker.

Off, unless MINDFUL_EMBED_WORKER=1, tools/embedding_checkpoint.py has written down which
model it is, and tools/embedding_bench.py that this worker gives MIND's vectors with it.
Off means: nothing in MIND is replaced, ready() does nothing, and warm() has MIND load
its own model before a lock is taken and not after.

MIND computes the vector of a new memory inside its write transaction. Starting a
worker there would keep both databases waiting for as long as a model takes to load.
So this is the rule, and it is checked here and not left to the caller:

    A worker is only STARTED by who holds no lock and has no transaction open.

What is to be stored gets its vector before that (ready()). Inside, only that vector
of exactly that text is used, or that of a worker that is running already. If there
is neither, storing fails and nothing is written.

There is never a made-up vector, and never one of another model. When the worker can't
do it, MIND's own function does, in this process, but only after a check that it has
the same files and libraries. It then stays loaded, so from there on the worker isn't
used any more. If it isn't the same, there is no vector, and nothing is stored.

Erasing something makes every request from before it void, for good: the text isn't sent
again, MIND's own function doesn't get it either, and a vector that is there already
isn't stored (Invalidated). What is asked for after it is not affected. Corrections are
decided where they always were: at the commit, under Corrections.changing.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone

from mindful.memory.embedding_supervisor import EmbeddingSupervisor, EmbeddingUnavailable, ReleaseAttempt

COLD = 60.0                 # seconds for the first answer of a new worker. None of these are measured yet
WARM = 15.0                 # and for the next ones
IDLE = 60.0                 # then it ends
LOOK_EVERY = 2.0            # only while there is a worker


# ── How texts are stored ─────────────────────────────────────────────────────
# Here, because the vector has to be of exactly what the bridge stores.

def exchange(user: str, companion: str, stamp: str) -> tuple:
    return f"{stamp} [user] {user}", f"{stamp} [companion] {companion}"


def note(content: str) -> str:
    return f"[self-noted] {content}"


def inner(thought: str) -> str:
    return f"[inner] {thought}"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


# ── One worker, for all threads ──────────────────────────────────────────────

class Invalidated(RuntimeError):
    """Something was erased after this was asked for, and the text may be about that. It
    is never sent again, never embedded in another way, and never stored. On purpose not
    an EmbeddingUnavailable: for that one there is another way."""

    def __init__(self):
        super().__init__("something was erased meanwhile")


class EmbeddingService:
    """The supervisor, one caller at a time, and somebody who looks at the clock."""

    def __init__(self, launch, *, game=lambda: False, cold=COLD, warm=WARM, idle=IDLE,
                 clock=time.monotonic, sleep=time.sleep, watch=True, diagnostics=False):
        """game: whether an idle worker has to end. If it has a prepare(), that does the slow
        part of finding out, and the watcher calls it while it holds no lock."""
        self.cold, self.warm = cold, warm
        self._game, self._sleep, self._may_watch = game, sleep, watch
        self._prepare = getattr(game, "prepare", None)
        self._lock = threading.Lock()
        self._closed = False
        self._generation = 0        # goes up when something is erased
        self._held = 0              # the one of the last text the worker got
        self._watching = False
        self._boss = EmbeddingSupervisor(launch, clock, lambda: not self._closed and self._held == self._generation,
                                         timeout=cold, idle_ttl=idle, diagnostics=diagnostics)

    @property
    def release_diagnostics(self) -> tuple[ReleaseAttempt, ...]:
        """Why the last workers were ended. Empty unless made with diagnostics=True.
        Needs no lock."""
        return self._boss.release_diagnostics

    @property
    def generation(self) -> int:
        return self._generation

    def check(self, generation: int) -> None:
        """Raises Invalidated when something was erased since."""
        if generation != self._generation:
            raise Invalidated

    def embed(self, text: str, may_start: bool = True, generation: int | None = None) -> list:
        """Raises EmbeddingUnavailable, or Invalidated. may_start=False: only by a worker
        that is running already, for who holds a lock. generation: from when the text
        was made, if that is longer ago."""
        if generation is None:
            generation = self._generation           # before waiting for the others
        if not self._lock.acquire(timeout=self.cold if may_start else self.warm):
            self.check(generation)
            raise EmbeddingUnavailable("the worker is busy")
        try:
            self.check(generation)
            try:
                vector = self._ask(text, generation, may_start)
            except EmbeddingUnavailable:
                self.check(generation)              # then that is why
                raise
            self.check(generation)
            return vector
        finally:
            if self._held != self._generation:      # that worker still knows the text
                self.look()
            self._start_watching()
            self._lock.release()

    def _ask(self, text: str, generation: int, may_start: bool) -> list:
        boss = self._boss
        if self._held != generation:
            boss.cancel("invalidation")
            self._held = generation
        boss.tick(generation)                       # ends one that was idle for too long
        boss.timeout = self.warm if boss.running else self.cold
        boss.submit(text, generation, may_start)    # decides itself: it can expire between two looks at the clock
        while (vector := boss.poll(self._generation)) is None:
            self._sleep(0.005)
        return list(vector)

    def invalidate(self) -> None:
        """Something is being erased: all that was asked for until now is void. Takes no
        time, so also inside a transaction. Hold Corrections.changing (Hook.storing)."""
        self._generation += 1

    def forget(self) -> None:
        """The same, and end the worker, which may still have the text in its memory.
        Doesn't wait for a request that is under way; that one notices."""
        self.invalidate()
        if self._lock.acquire(blocking=False):
            try:
                self.look()
            finally:
                self._lock.release()

    def close(self) -> None:
        self._closed = True                         # a request under way sees this and ends
        if self._lock.acquire(timeout=10):
            try:
                self.look()
            finally:
                self._lock.release()

    # ── Looking at the clock ─────────────────────────────────────────────────

    def look(self) -> bool:
        """End a worker that is no longer wanted, and try again with one that didn't
        want to end. True while there is one. Hold _lock."""
        boss = self._boss
        try:
            # In this order: the game is only asked about when nothing else decides.
            if boss.quarantined:
                boss.cancel("quarantine_retry")
            elif self._closed:
                boss.cancel("explicit_close")
            elif self._held != self._generation:
                boss.cancel("invalidation")
            elif boss.running and self._playing():
                boss.cancel("fullscreen_guard")
            else:
                boss.tick(self._generation)
        except EmbeddingUnavailable:
            pass
        return boss.running or boss.quarantined

    def _playing(self) -> bool:
        """A game doesn't refuse a text: without the worker MIND would load the model
        in this process, which costs a game more. But the worker doesn't stay."""
        try:
            return bool(self._game())
        except Exception:
            return False

    def _start_watching(self) -> None:
        if self._may_watch and not self._watching and (self._boss.running or self._boss.quarantined):
            self._watching = True
            threading.Thread(target=self._watch, name="embedding-worker-watch", daemon=True).start()

    def _watch(self) -> None:
        while True:
            time.sleep(LOOK_EVERY)
            if self._prepare is not None:
                with self._lock:                    # also waits for a request that is under way
                    if not self._game_decides():
                        if not self.look():
                            self._watching = False
                            return
                        continue
                    sampled = self._boss._worker, self._generation
                self._prepare()                     # without the lock: a text, maybe of who holds the database, goes first
            with self._lock:
                if self._prepare is not None and (sampled[0] is not self._boss._worker or sampled[1] != self._generation or not self._game_decides()):
                    self._game.discard_prepared()
                    if self._game_decides():
                        continue                    # a replacement must get its own fresh look
                if not self.look():
                    self._watching = False
                    return

    def _game_decides(self) -> bool:
        """Whether look() would come to asking about the game. Hold _lock."""
        return self._boss.running and not self._closed and self._held == self._generation


# ── In the place of MIND's own function ──────────────────────────────────────

class Hook:
    """MIND's embed() in the three modules where Mindful comes past it. MIND's files
    stay as they are, and uninstall() puts everything back."""

    def __init__(self, service: EmbeddingService, check_here):
        """check_here: raises unless MIND would load the same model in this process as
        the worker has (transport.check_here)."""
        self.service, self._check_here = service, check_here
        self.fallbacks = 0
        self._approved = None               # MIND's loaded model itself, once it is certain to be the same one
        self._refused = False               # one is loaded here that isn't certain. For good: files that are right later say nothing about it
        self._told = False
        self._loading = threading.Lock()
        self._own = threading.local()
        self._before = []

    def install(self) -> None:
        from mind.memory import reflect, store
        from mind.retrieval import embedder, retriever
        from mindful.memory import mind_calls
        self._embedder, self._real = embedder, embedder.embed
        places = ((store, self.inside), (retriever, self.get), (reflect, self.get))
        if any(module.embed is not self._real for module, _ in places):
            raise EmbeddingUnavailable("MIND is not as expected")
        for module, instead in places:
            self._before.append(module)
            module.embed = instead
        mind_calls.answered = self.be_ready

    def uninstall(self) -> None:
        from mindful.memory import mind_calls
        for module in self._before:
            module.embed = self._real
        self._before = []
        mind_calls.answered = mind_calls.nothing

    def _found(self) -> dict:
        return getattr(self._own, "found", {})

    def _loaded(self) -> bool:
        """MIND has the model in this process already. Then that is the cheapest."""
        return self._embedder._embedder_instance is not None

    @staticmethod
    def _locked() -> bool:
        """Whether this thread holds Corrections.changing. MIND's writes while it
        reflects do too (mind_calls._Writes)."""
        from mindful.memory import corrections
        return corrections.get().changing._is_owned()

    def _generation(self) -> int:
        """Of the ahead() this thread is in, or else of now."""
        known = getattr(self._own, "generation", None)
        return self.service.generation if known is None else known

    def inside(self, text: str) -> list:
        """For save_memory(), which has its transaction open."""
        generation = self._generation()
        self.service.check(generation)
        if (vector := self._found().get(text)) is not None:
            return list(vector)
        if self._loaded():
            return self._by_approved(text, generation)
        return self.service.embed(text, may_start=False, generation=generation)

    def get(self, text: str) -> list:
        generation = self._generation()
        self.service.check(generation)
        if text in self._found() or self._locked():
            return self.inside(text)
        if not self._loaded():
            try:
                return self.service.embed(text, generation=generation)
            except EmbeddingUnavailable as e:       # and not Invalidated: then there is no other way
                self.fallbacks += 1
                print(f"[embedding] The separate worker can't do it ({e}). MIND does, in this process, if it has the same model.")
        self._load_here()                           # takes long, and doesn't get the text
        return self._by_approved(text, generation)

    def _load_here(self) -> None:
        """MIND's own model, if it is the worker's. Vectors of two models may never be
        mixed. Hold no lock.

        Only a model that is loaded in here, between two checks, is ever approved. One
        that was there already, or whose second check failed, is refused until Mindful
        is started again."""
        with self._loading:
            if not self._loaded() and not self._refused:
                self._check()                       # when this fails nothing is loaded, so it may be tried again
                try:
                    self._embedder.get_embedder()
                    self._check()                   # MIND asks for it by name, and may just have fetched a newer one
                    self._approved = self._embedder._embedder_instance
                except SystemExit:                  # MIND ends the program when a library is missing
                    raise EmbeddingUnavailable("MIND's model can't be loaded") from None
                finally:
                    self._refused = self._loaded() and self._approved is None
            elif self._refused or not self._is_approved():      # nobody is loading it now, so this is final
                self._refused = True
                self._tell("it was not checked while loading")

    def _is_approved(self) -> bool:
        model = self._embedder._embedder_instance
        return model is not None and model is self._approved

    def _by_approved(self, text: str, generation: int) -> list:
        """MIND's own function. Loads nothing, so also for who holds a lock. Another
        thread may be loading it just now: then not yet, but maybe later."""
        if self._refused or not self._is_approved():
            raise EmbeddingUnavailable("the model in this process is not certain")
        self.service.check(generation)
        vector = self._real(text)
        self.service.check(generation)
        return vector

    def _check(self) -> None:
        try:
            self._check_here()
        except Exception as e:
            self._tell(type(e).__name__)
            raise EmbeddingUnavailable("MIND's model is another one") from None

    def _tell(self, why: str) -> None:
        if not self._told:
            self._told = True
            print(f"[embedding] MIND's model here isn't certain to be the worker's ({why}). "
                  "Nothing new is stored or searched with it. See docs/embedding_supervisor.md")

    def be_ready(self) -> None:
        """After an answer of the model in a reflection, and before MIND writes it
        down with the lock held. That write can't start a worker."""
        try:
            self.get("ready")
        except Exception:
            pass                    # then that write fails, is taken back, and the reflection is done again

    @contextmanager
    def ahead(self, *texts, generation: int | None = None):
        """Their vectors, for what this thread stores in here. All of it belongs to one
        moment: once something is erased after that, nothing in here is sent or stored
        any more, also not by an ahead() within this one. When that is so before the
        block begins, this raises Invalidated and the block isn't run at all."""
        before = self._found(), getattr(self._own, "generation", None)
        self._own.generation = self._generation() if generation is None else generation
        self._own.found = found = dict(before[0])
        try:
            for text in texts:
                if text not in found:
                    try:
                        found[text] = self.get(text)
                    except Invalidated:
                        raise
                    except Exception:
                        pass        # storing it tells
            self.service.check(self._own.generation)        # also when there was nothing left to ask for
            yield
        finally:
            self._own.found, self._own.generation = before

    @contextmanager
    def storing(self):
        """Around the transaction in which MIND stores. An erasure holds the same lock
        from before it makes requests void until it is done, so none comes in between
        this check and the commit."""
        from mindful.memory import corrections
        with corrections.get().changing:
            self.service.check(self._generation())
            yield


# ── For the rest of Mindful ──────────────────────────────────────────────────

_active: Hook | None = None
_stamp = threading.local()


def start(*, idle_retention=None) -> bool:
    """At the start of the bridge. Loads nothing and starts no process.

    idle_retention: a session that the owner agreed to (desktop_session.grant). It takes
    the place of the usual look for a fullscreen window when an idle worker may stay, and
    changes nothing else. Mindful itself never gives one. It is only taken when the worker
    is switched on here: what runs already keeps what it has, and then this is False."""
    global _active
    if _active is not None and idle_retention is not None:
        return _active.service._game is idle_retention
    if os.environ.get("MINDFUL_EMBED_WORKER") != "1" or _active is not None:
        return _active is not None
    why = "what was given for an idle worker isn't a session that is going on"
    try:
        if idle_retention is not None:
            from mindful.core import desktop_policy
            if not desktop_policy.usable(idle_retention):
                raise EmbeddingUnavailable(why)
        why = "MIND isn't the version or the model it was written for"
        from mind.core.config import get_config
        from mind.retrieval import embedder, retriever
        from mindful.core import gpu
        from mindful.memory import embedding_transport as transport, recall
        from mindful.memory.embedding_worker import MODEL
        if get_config().embed_model != MODEL:
            raise EmbeddingUnavailable("MIND uses another model")
        recall._check_version(retriever)            # the same embed() that this was compared with
        why = "MIND's model is loaded in this process already"
        if embedder._embedder_instance is not None:
            raise EmbeddingUnavailable(why)
        why = "there is no usable manifest, see tools/embedding_checkpoint.py"
        manifest = transport.read_manifest()
        why = "the cached model isn't the one in the manifest"
        place = transport.snapshot(manifest)
        why = "its vectors were not compared with MIND's, or not with this model and this worker, see tools/embedding_bench.py"
        transport.check_parity(manifest)
        why = "MIND or Windows is not as expected"
        game = gpu._fullscreen_foreground if idle_retention is None else idle_retention
        hook = Hook(EmbeddingService(transport.Launcher(manifest, place), game=game), lambda: transport.check_here(manifest))
        hook.install()
    except Exception as e:
        print(f"[embedding] The separate worker stays off: {why} ({type(e).__name__}).")
        return False
    _active = hook
    print("[embedding] Vectors come from a separate worker. Experimental.")
    return True


def stop() -> None:
    global _active
    hook, _active = _active, None
    if hook is not None:
        hook.uninstall()
        hook.service.close()


def invalidate() -> None:
    """Something is about to be erased. For inside the transaction that says so."""
    if _active is not None:
        _active.service.invalidate()


def forget() -> None:
    """It is erased: end the worker too."""
    if _active is not None:
        _active.service.forget()


_warming = threading.Lock()


def warm(bridge) -> None:
    """Without the worker, MIND loads its model at the first vector it needs: inside its
    write transaction, often while Corrections.changing is held. So it is loaded here,
    just before. Loads nothing that wouldn't be loaded a moment later, and nothing for
    who does hold the lock. bridge: only when that really stores in MIND."""
    if not _cold(bridge) or Hook._locked():
        return
    from mind.retrieval import embedder
    with _warming:
        if embedder._embedder_instance is None:
            try:
                embedder.get_embedder()
            except (Exception, SystemExit) as e:    # MIND ends the program when a library is missing
                print(f"[embedding] MIND's model can't be loaded: {type(e).__name__}")


def _cold(bridge) -> bool:
    """Whether MIND would load its model at the next vector."""
    if _active is not None or not getattr(type(bridge), "stores_in_mind", False):
        return False
    from mind.memory import store
    from mind.retrieval import embedder
    return store.embed is embedder.embed and embedder._embedder_instance is None


def need(bridge) -> None:
    """warm(), and raise when it is still not loaded, because loading failed or the lock
    is held. Otherwise MIND would try inside its transaction. Then nothing is stored."""
    warm(bridge)
    if _cold(bridge):
        raise EmbeddingUnavailable("MIND's model isn't loaded")


def storing():
    """Around MIND's save_memory(), inside ready()."""
    return nullcontext() if _active is None else _active.storing()


def ready(*texts, revision: int | None = None):
    """Around storing these. Outside any lock: `with ready(text, revision=r),
    book.unchanged_since(r)`. When that revision is over already, the texts aren't even
    embedded. Raises Invalidated then, and when something is erased meanwhile. Whoever
    calls this catches that, and goes on without storing."""
    return nullcontext() if _active is None else _active.ahead(*texts, generation=_generation_at(revision))


def _generation_at(revision: int | None) -> int:
    generation = _active._generation()          # first: what is erased after this is noticed by it
    if revision is not None:
        from mindful.memory import corrections
        if corrections.get().settled_revision() != revision:
            return -1                           # there is no such one, so all is refused
    return generation


@contextmanager
def ready_exchange(user: str, companion: str, revision: int | None = None):
    """The same for a conversation, with the time it will be stored under."""
    if _active is None:
        yield
        return
    stamp = _now()
    with ready(*exchange(user, companion, stamp), revision=revision):
        _stamp.now = (user, companion, stamp)
        try:
            yield
        finally:
            _stamp.now = None


def stamp_for(user: str, companion: str) -> str:
    known = getattr(_stamp, "now", None)
    return known[2] if known and known[:2] == (user, companion) else _now()
