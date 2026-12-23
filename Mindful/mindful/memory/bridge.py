"""
bridge.py — MIND integration layer.

Wraps the MIND library and provides a clean, Mindful-specific interface.
Handles:
  - Import path injection (MIND lives at ../MIND relative to Mindful/)
  - Session management in MIND's sessions table
  - Memory storage, retrieval, and reflection
  - Counting memories since last reflect (for auto-reflect trigger)

MIND is imported as a library. Nothing in MIND/ is modified.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Optional

from mindful.core.config import MIND_PATH, DB_PATH


def _inject_mind_path() -> None:
    """Add MIND's root directory to sys.path if not already present.

    MIND v2 is fully local (Ollama-based) — no cloud API keys required.
    We still honour a MIND/.env if one exists, for users who override
    MIND_MODEL / MIND_OLLAMA_URL / etc.
    """
    mind_root = os.path.abspath(MIND_PATH)
    if mind_root not in sys.path:
        sys.path.insert(0, mind_root)

    mind_env = os.path.join(mind_root, ".env")
    if os.path.exists(mind_env):
        from dotenv import load_dotenv
        load_dotenv(mind_env, override=False)


# Inject before any MIND imports
_inject_mind_path()


class MINDBridge:
    """
    Clean interface to MIND for Mindful's use.

    Provides store, retrieve, reflect, and count operations.
    All database calls go through MIND's own modules — Mindful
    never writes to MIND's database directly.
    """

    def __init__(self, mind_db_path: Optional[str] = None):
        """
        Initialise the bridge.

        Args:
            mind_db_path: Override for MIND's database path.
                          Defaults to MIND's own configured path.
        """
        # Resolve MIND path and load its .env (optional — MIND v2 is
        # fully local and needs no cloud credentials).
        self._mind_path = os.path.abspath(MIND_PATH)
        try:
            from dotenv import load_dotenv
            mind_env = os.path.join(self._mind_path, ".env")
            if os.path.exists(mind_env):
                load_dotenv(mind_env, override=True)
                print(f"[bridge] Loaded .env from MIND directory")
        except Exception as e:
            print(f"[bridge] .env load error: {e}")

        # Ensure MIND is importable
        _inject_mind_path()

        # Import MIND modules lazily (after path injection)
        from mind.core.schema import initialise_db
        from mind.core.config import get_config

        try:
            config = get_config()
            self._db_path = mind_db_path or config.db_path
        except Exception as e:
            # Fallback if MIND config fails for any reason
            self._db_path = mind_db_path or os.path.join(
                os.path.abspath(MIND_PATH), "data", "mind.db"
            )
            print(f"[bridge] Config fallback: {e}")

        initialise_db(self._db_path)

        self._session_id: Optional[int] = None
        self._memories_since_reflect: int = 0
        self._open_session()

    # ── Session management ────────────────────────────────────────────────────

    def _open_session(self) -> None:
        """Create a new session entry in MIND's sessions table."""
        from mind.core.schema import get_connection
        now = datetime.now(timezone.utc).isoformat()
        conn = get_connection(self._db_path)
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO sessions (started_at, memory_count) VALUES (?, 0)",
                    (now,),
                )
                self._session_id = cur.lastrowid
        finally:
            conn.close()

    def _close_session(self, memory_count: int) -> None:
        """Close the current MIND session."""
        if self._session_id is None:
            return
        from mind.core.schema import get_connection
        now = datetime.now(timezone.utc).isoformat()
        conn = get_connection(self._db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE sessions SET ended_at=?, memory_count=? WHERE id=?",
                    (now, memory_count, self._session_id),
                )
        finally:
            conn.close()

    def close(self, memory_count: int = 0) -> None:
        """Close bridge — call on app shutdown."""
        try:
            self._close_session(memory_count)
        except Exception as e:
            print(f"[bridge] Close error: {e}")

    # ── Storage ───────────────────────────────────────────────────────────────

    def _save(self, content: str, mem_type: str, source: str, confidence: float = 1.0) -> Optional[int]:
        """Internal helper to save a memory via MIND's store module."""
        from mind.memory.store import save_memory
        candidate = {
            "type": mem_type,
            "source": source,
            "content": content,
            "confidence": confidence,
        }
        try:
            mem_id = save_memory(self._db_path, candidate, self._session_id or 0)
            self._memories_since_reflect += 1
            return mem_id
        except Exception as e:
            print(f"[bridge] Save error: {e}")
            return None

    def store_conversation(self, user_msg: str, companion_msg: str) -> None:
        """
        Store a conversation exchange as two EPISODIC memories.

        Args:
            user_msg: What the user said.
            companion_msg: What the companion said.
        """
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        self._save(
            f"{timestamp} [user] {user_msg}",
            mem_type="EPISODIC",
            source="USER_STATED",
            confidence=1.0,
        )
        self._save(
            f"{timestamp} [companion] {companion_msg}",
            mem_type="EPISODIC",
            source="SYSTEM_INFERRED",
            confidence=0.9,
        )

    def store_observation(self, description: str) -> None:
        """
        Store a screen observation as a SEMANTIC/VISUAL_OBSERVATION memory.

        Type rationale — SEMANTIC, not EPISODIC:
          MIND's belief extraction (Stage 4) and pattern extraction (Stage 6)
          both query WHERE type='EPISODIC'. Storing observations as SEMANTIC
          keeps them completely out of that pipeline — recurring wallpaper
          descriptions will not drive belief or pattern generation.

          SEMANTIC observations DO participate in Stage 1 consolidation: if
          3+ similar observations cluster together they are synthesised into a
          SCHEMA summary (e.g. "User typically works in VS Code"). That is the
          correct outcome for environmental repetition.

          Observations remain fully retrievable for conversational context
          via retrieve_for_context() and retrieve_recent(), which are not
          type-filtered.

        Source VISUAL_OBSERVATION distinguishes these from conversation memories
        (SYSTEM_INFERRED) so they can be accurately counted and filtered
        without conflating them with companion response memories.

        Args:
            description: Screen description, already timestamped.
        """
        self._save(
            description,
            mem_type="SEMANTIC",
            source="VISUAL_OBSERVATION",
            confidence=0.8,
        )

    # ── Retrieval ─────────────────────────────────────────────────────────────

    def retrieve_for_context(self, query: str, k: int = 8) -> list:
        """
        Semantic retrieval of memories relevant to a query.

        Args:
            query: Search text.
            k: Maximum results to return.

        Returns:
            list[dict]: Memory rows with _score field.
        """
        from mind.retrieval.retriever import retrieve
        try:
            # Mindful never shows conflict notes, and checking for them would put
            # up to ten model calls per memory in front of every reply.
            return retrieve(
                self._db_path, query, top_k=k, query_type="GENERAL",
                check_conflicts=False,
            )
        except Exception as e:
            print(f"[bridge] Retrieve error: {e}")
            return []

    def retrieve_recent(self, n: int = 10) -> list:
        """
        Get the n most recent ACTIVE memories regardless of relevance.

        Args:
            n: Number of memories to retrieve.

        Returns:
            list[dict]: Memory rows, most recent first.
        """
        from mind.memory.store import get_active_memories
        try:
            return get_active_memories(self._db_path, limit=n)
        except Exception as e:
            print(f"[bridge] Recent retrieve error: {e}")
            return []

    def count_since_reflect(self) -> int:
        """Return number of memories stored since last reflection."""
        return self._memories_since_reflect

    def reset_reflect_counter(self) -> None:
        """Reset the since-reflect counter after a reflection run."""
        self._memories_since_reflect = 0

    # ── Reflection ────────────────────────────────────────────────────────────

    def quick_reflect(self) -> str:
        """
        Run MIND's quick reflection pipeline (Stages 1-3).

        Returns:
            str: Summary of what happened during reflection.
        """
        from mind.memory.reflect import run_reflection
        try:
            run_reflection(
                self._db_path,
                triggered_by="mindful_quick",
                session_id=self._session_id or 0,
                deep=False,
                auto_confirm=True,
            )
            self.reset_reflect_counter()
            return "Memory consolidation complete."
        except Exception as e:
            print(f"[bridge] Reflect error: {e}")
            return f"Reflection encountered an issue: {e}"

    def deep_reflect(self) -> str:
        """
        Run MIND's full deep reflection pipeline (all 6 stages including
        belief extraction, contradiction detection, and pattern mining).

        Returns:
            str: Summary of what happened during reflection.
        """
        from mind.memory.reflect import run_reflection
        try:
            run_reflection(
                self._db_path,
                triggered_by="mindful_deep_sleep",
                session_id=self._session_id or 0,
                deep=True,
                auto_confirm=True,
            )
            self.reset_reflect_counter()
            return "Deep reflection complete."
        except Exception as e:
            print(f"[bridge] Deep reflect error: {e}")
            return f"Deep reflection encountered an issue: {e}"

    # ── Full memory access ────────────────────────────────────────────────────

    def get_all_memories(self) -> list:
        """
        Return all ACTIVE memories for species scoring during hatch.

        Returns:
            list[dict]: All active memory rows.
        """
        from mind.memory.store import get_active_memories
        try:
            # Get a large batch for scoring
            return get_active_memories(self._db_path, limit=2000)
        except Exception as e:
            print(f"[bridge] get_all_memories error: {e}")
            return []

    def count_memories(self) -> int:
        """Return total count of ACTIVE memories."""
        from mind.core.schema import get_connection
        try:
            conn = get_connection(self._db_path)
            try:
                row = conn.execute(
                    "SELECT COUNT(*) as n FROM memories WHERE status='ACTIVE'"
                ).fetchone()
                return int(row["n"]) if row else 0
            finally:
                conn.close()
        except Exception:
            return 0

    # ── Belief / Contradiction / Pattern getters ──────────────────────────────

    def get_beliefs(self) -> list:
        """
        Return all BELIEF-type memories sorted by confidence descending.

        Returns:
            list[dict]: BELIEF memory rows.
        """
        from mind.memory.store import get_beliefs
        try:
            return get_beliefs(self._db_path)
        except Exception as e:
            print(f"[bridge] get_beliefs error: {e}")
            return []

    def get_contradictions(self) -> list:
        """
        Return all unresolved CONTRADICTION memories.

        Returns:
            list[dict]: CONTRADICTION memory rows.
        """
        from mind.memory.store import get_contradictions
        try:
            return get_contradictions(self._db_path)
        except Exception as e:
            print(f"[bridge] get_contradictions error: {e}")
            return []

    def get_patterns(self) -> list:
        """
        Return all PATTERN memories sorted by confidence descending.

        Returns:
            list[dict]: PATTERN memory rows.
        """
        from mind.memory.store import get_patterns
        try:
            return get_patterns(self._db_path)
        except Exception as e:
            print(f"[bridge] get_patterns error: {e}")
            return []

    # ── Inner monologue ───────────────────────────────────────────────────────

    def store_self_memory(self, content: str, mem_type: str = "SEMANTIC") -> Optional[int]:
        """
        Echo writes a memory herself — something she judged worth retaining.

        Unlike observation storage (which is mechanical), this is intentional:
        Echo deciding something matters and choosing the appropriate memory type.
        The '[self-noted]' tag distinguishes these from externally-sourced memories
        during retrieval, letting retrieval logic weight them appropriately.

        Args:
            content: What Echo wants to remember.
            mem_type: One of EPISODIC, SEMANTIC, PROCEDURAL, IDENTITY, SCHEMA,
                      BELIEF, PATTERN. Defaults to SEMANTIC.

        Returns:
            Memory ID, or None on failure.
        """
        _valid = {"EPISODIC", "SEMANTIC", "PROCEDURAL", "IDENTITY", "SCHEMA", "BELIEF", "PATTERN"}
        mem_type = mem_type.upper().strip()
        if mem_type not in _valid:
            print(f"[bridge] Unknown memory type '{mem_type}', defaulting to SEMANTIC")
            mem_type = "SEMANTIC"

        mem_id = self._save(
            f"[self-noted] {content}",
            mem_type=mem_type,
            source="SELF_NOTED",
            confidence=0.85,
        )
        if mem_id:
            print(f"[bridge] Echo wrote {mem_type} memory: {content[:60]}...")
        return mem_id

    def store_inner_thought(self, thought: str) -> None:
        """
        Store an inner monologue thought in MIND.

        Uses EPISODIC memory type with INNER_MONOLOGUE source.
        Lower weight than conversation memories (confidence=0.6).
        The '[inner]' prefix distinguishes these from user-facing content
        during retrieval and context injection.

        Args:
            thought: The inner monologue text to store.
        """
        content = f"[inner] {thought}"
        self._save(
            content,
            mem_type="EPISODIC",
            source="INNER_MONOLOGUE",
            confidence=0.6,
        )

    def get_memory_type_distribution(self) -> dict:
        """
        Return a breakdown of ACTIVE memory counts by (type, source).

        Useful for diagnosing what is accumulating in MIND and confirming
        that visual observations are stored as SEMANTIC/VISUAL_OBSERVATION
        rather than EPISODIC/SYSTEM_INFERRED.

        Returns:
            dict keyed by (type, source) tuple, values are counts.
            Example:
              {('EPISODIC', 'USER_STATED'): 91,
               ('SEMANTIC', 'VISUAL_OBSERVATION'): 14, ...}
        """
        from mind.core.schema import get_connection
        try:
            conn = get_connection(self._db_path)
            try:
                rows = conn.execute(
                    "SELECT type, source, COUNT(*) as n "
                    "FROM memories WHERE status='ACTIVE' "
                    "GROUP BY type, source ORDER BY n DESC"
                ).fetchall()
                return {(r["type"], r["source"]): r["n"] for r in rows}
            finally:
                conn.close()
        except Exception as e:
            print(f"[bridge] get_memory_type_distribution error: {e}")
            return {}

    def log_memory_type_distribution(self) -> None:
        """
        Print a formatted memory type/source distribution to stdout.

        Call on startup or after a reflection run to verify the composition
        of the memory store.
        """
        dist = self.get_memory_type_distribution()
        if not dist:
            print("[bridge] Memory distribution: (empty or error)")
            return
        print("[bridge] Memory type distribution (ACTIVE):")
        for (mem_type, source), count in sorted(dist.items(), key=lambda x: -x[1]):
            print(f"  {mem_type:15s} / {source:22s}: {count}")
        total = sum(dist.values())
        print(f"  {'TOTAL':15s}   {'':22s}  {total}")

    def get_inner_monologue(self, limit: int = 5) -> list:
        """
        Retrieve recent inner monologue thoughts from MIND.

        Returns memories with source='INNER_MONOLOGUE', most recent first.
        Content is returned with the '[inner] ' prefix stripped.

        Args:
            limit: Maximum number of thoughts to return (default 5).

        Returns:
            list[dict]: Inner monologue memory rows.
        """
        from mind.memory.store import get_inner_monologue_memories
        try:
            memories = get_inner_monologue_memories(self._db_path, limit=limit)
            # Strip the '[inner] ' prefix from content for cleaner retrieval
            for m in memories:
                if m.get("content", "").startswith("[inner] "):
                    m["content"] = m["content"][8:]
            return memories
        except Exception as e:
            print(f"[bridge] get_inner_monologue error: {e}")
            return []
