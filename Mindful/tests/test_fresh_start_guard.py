"""Fresh-start CLI safeguards, exercised ONLY against synthetic temporary files."""
from __future__ import annotations

import hashlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fresh_start as fresh


class ResetGuardTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "Mindful"
        self.mind_root = self.root.parent / "MIND"
        self.own = self.root / "data" / "mindful.db"
        self.mind = self.mind_root / "data" / "mind.db"
        self.log = self.mind_root / "docs" / "suggestions.log"
        for path in (self.own, self.mind, self.log):
            path.parent.mkdir(parents=True)
        for setting in (patch.object(fresh, "ROOT", self.root),
                        patch.object(fresh, "locate", return_value=(self.own, self.mind, self.log, 1)),
                        patch.object(fresh, "running", return_value=False)):
            setting.start()
            self.addCleanup(setting.stop)
        self.make_db(self.own, "own")
        self.make_db(self.mind, "mind")
        self.log.write_text("\n" + "\u2500" * 64 +
                            '\n[2026-01-01 10:00:00] FOCUS  (session 1, source: example)\n'
                            'Proposed: "Synthetic only"\nRationale: A fixture.\nStatus: PENDING\n' +
                            "\u2500" * 64 + "\n", encoding="utf-8")

    def make_db(self, path, kind):
        with closing(sqlite3.connect(path)) as c, c:
            for name, columns in fresh._REQUIRED[kind].items():
                c.execute(f'CREATE TABLE "{name}" ({", ".join(sorted(columns))})')
                c.execute(f'INSERT INTO "{name}" DEFAULT VALUES')

    def content_hashes(self):
        return [hashlib.sha256(path.read_bytes()).hexdigest() for path in (self.own, self.mind, self.log)]

    def invoke(self, answers):
        with patch("builtins.input", side_effect=answers), redirect_stdout(io.StringIO()) as out:
            result = fresh.main()
        return result, out.getvalue()

    def test_exact_defaults_and_alternative_standard_location(self):
        preflight = fresh._preflight(self.own, self.mind, self.log)
        self.assertTrue(all(info[0] is not None for info in preflight))
        alternative = self.root / "data" / "mind.db"
        self.make_db(alternative, "mind")
        self.assertTrue(fresh._preflight(self.own, alternative, self.log)[1][0])
        self.assertEqual(self.invoke([""])[0], 0)

    def test_custom_path_and_parent_traversal_refused(self):
        before = self.content_hashes()
        other = self.root / "data" / "unrelated.db"
        self.make_db(other, "own")
        for path in (other, self.root / "data" / ".." / "data" / "mindful.db"):
            with self.subTest(path=path.name), patch.object(fresh, "locate", return_value=(path, self.mind, self.log, 1)):
                self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)

    def test_wrong_schema_and_unknown_table_refused_without_writes(self):
        with closing(sqlite3.connect(self.own)) as c, c:
            c.execute("CREATE TABLE unrelated (secret)")
        before = self.content_hashes()
        self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)
        with closing(sqlite3.connect(self.own)) as c, c:
            c.execute("DROP TABLE unrelated")
            c.execute("DROP TABLE hatch_profile")
        before = self.content_hashes()
        self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)

    def test_unknown_columns_and_trigger_refused(self):
        with closing(sqlite3.connect(self.own)) as c, c:
            c.execute("DROP TABLE hatch_profile")
            c.execute("CREATE TABLE hatch_profile (species)")
        self.assertEqual(self.invoke([])[0], 1)
        with closing(sqlite3.connect(self.own)) as c, c:
            c.execute("DROP TABLE hatch_profile")
            c.execute("CREATE TABLE hatch_profile (species, score, last_updated)")
            c.execute("CREATE TRIGGER unknown_trigger AFTER DELETE ON hatch_profile BEGIN SELECT 1; END")
        self.assertEqual(self.invoke([])[0], 1)

    def test_hardlink_refused(self):
        alias = self.root.parent / "unrelated.db"
        try:
            os.link(self.own, alias)
        except OSError as exc:
            self.skipTest(f"Hard links unavailable: {exc}")
        before = self.content_hashes()
        self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)

    def test_reparse_point_and_sidecar_links_refused(self):
        original = Path.lstat
        sidecar = self.own.with_name(self.own.name + "-wal")
        sidecar.write_bytes(b"synthetic fixture")
        for suspicious in (self.own.parent, self.own, sidecar):
            def check(path, *args, **kwargs):
                found = original(path, *args, **kwargs)
                if path == suspicious:
                    class Reparse:
                        st_mode = found.st_mode
                        st_file_attributes = 0x400
                    return Reparse()
                return found
            with self.subTest(path=suspicious.name), patch.object(Path, "lstat", check):
                with self.assertRaisesRegex(ValueError, "Linked or redirected"):
                    fresh._check_path(self.own, "own")

    def test_unknown_custom_or_malformed_log_refused(self):
        self.log.write_text("unrelated log", encoding="utf-8")
        before = self.content_hashes()
        self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)
        other = self.mind_root / "docs" / "unrelated.log"
        other.write_text("not a suggestion log", encoding="utf-8")
        with patch.object(fresh, "locate", return_value=(self.own, self.mind, other, 1)):
            self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)

    def test_orphan_sidecar_refused(self):
        # Remove only a specifically named fixture file.
        self.own.unlink()
        self.own.with_name(self.own.name + "-wal").write_bytes(b"fixture")
        self.assertEqual(self.invoke([])[0], 1)

    def test_wrong_confirmation_and_running_app_never_write(self):
        before = self.content_hashes()
        self.assertEqual(self.invoke(["1", "erase"])[0], 0)
        self.assertEqual(self.content_hashes(), before)
        with patch.object(fresh, "running", return_value=True):
            self.assertEqual(self.invoke([])[0], 1)
        self.assertEqual(self.content_hashes(), before)

    def test_changed_after_preview_refused(self):
        before = self.content_hashes()
        answers = iter(("1", "ERASE"))
        def ask(_):
            value = next(answers)
            if value == "ERASE":
                self.log.write_text("", encoding="utf-8")
            return value
        with patch("builtins.input", side_effect=ask), redirect_stdout(io.StringIO()):
            self.assertEqual(fresh.main(), 1)
        self.assertEqual(self.content_hashes()[:2], before[:2])

    def test_confirmed_reset_only_acts_on_disposable_allowed_targets(self):
        self.assertEqual(self.invoke(["1", "ERASE"])[0], 0)
        self.assertFalse(self.log.exists())
        with closing(sqlite3.connect(self.own)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM companion_state").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM hatch_profile").fetchone()[0], 0)
        with closing(sqlite3.connect(self.mind)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM procedural").fetchone()[0], 1)
