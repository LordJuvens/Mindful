"""The pretend nest, projects and what it changed about itself, through the endpoints.
Throwaway databases, made-up days, no model.
Run: python -m pytest tests/test_planning.py"""
import ast
import io
from contextlib import redirect_stdout
import json
import re
import sqlite3
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]
import fresh_start  # noqa: E402
import test_progression_flow as flow  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from mindful.api import app as api  # noqa: E402
from mindful.companion import planning  # noqa: E402
from mindful.core import progression as p  # noqa: E402

WRONG = flow.WRONG


def body(response):
    return json.loads(response.body)


class Base(flow.Base):
    def counted(self, kind):
        return self.state.progression().category_days[p.KINDS.index(kind)]

    def refused(self, call, *args):
        """(status code, the words)"""
        with self.assertRaises(HTTPException) as caught:
            call(*args)
        return caught.exception.status_code, caught.exception.detail


class PlanTest(unittest.TestCase):
    def pins(self):
        names = list(planning.FOLDERS)
        return [tuple(n for i, n in enumerate(names) if bits & 1 << i) for bits in range(15)]      # all but all four

    def test_every_plan_is_right(self):
        for pinned in self.pins():
            for place in planning.plan(None, pinned)["places"]:
                with self.subTest(pinned=pinned, place=place):
                    found = planning.plan(place, pinned)
                    lies = {t["id"]: (t["x"], t["y"]) for t in found["tiles"]}
                    self.assertEqual(len(set(lies.values())), 4)
                    self.assertTrue(all(0 <= x < 12 and 0 <= y < 6 for x, y in lies.values()))
                    x, y = found["house"]["x"], found["house"]["y"]
                    for name, spot in lies.items():
                        if name in pinned:
                            self.assertEqual(spot, planning.FOLDERS[name][1:])
                        inside = x <= spot[0] < x + 4 and y <= spot[1] < y + 3
                        self.assertEqual(inside, name not in pinned)

    def test_its_suggestion_is_the_nearest_and_always_the_same(self):
        for pinned in self.pins():
            place = planning.plan(None, pinned)["place"]
            walks = {n: a[0] for n in range(12) if (a := planning._arrange(n, pinned))}
            self.assertEqual((walks[place], place), min((far, n) for n, far in walks.items()))

    def test_what_can_not_be(self):
        for place, pinned in ((12, ()), (-1, ()), ("1", ()), (True, ()), (0, ("books", "nothing")), (0, ("desktop",)), (None, tuple(planning.FOLDERS))):
            with self.subTest(place=place, pinned=pinned), self.assertRaises(ValueError):
                planning.plan(place, pinned)
        blocked = planning.PLACES.index((0, 3))                     # Music lies there
        with self.assertRaises(planning.NotNow):
            planning.plan(blocked, ("music",))

    def test_the_same_grid_as_the_page_to_try_out(self):
        text = (ROOT / "frontend" / "visuals" / "mock_nest.js").read_text(encoding="utf-8")
        found = {name: (int(x), int(y)) for name, x, y in re.findall(r"(\w+): \{ x: (\d+), y: (\d+), pin: false \}", text)}
        self.assertEqual(found, {name: spot[1:] for name, spot in planning.FOLDERS.items()})
        self.assertIn("[3, 0].forEach((y) => [4, 5, 2, 6, 0, 8].forEach((x)", text)


class NestTest(Base):
    def keep(self, place, pinned=(), revision=0):
        return body(api.keep_nest(api.NestPlanRequest(place=place, pinned=list(pinned), revision=revision)))

    def reviews(self):
        return self.counted(p.Kind.MOCK_NEST_REVIEW)

    def test_only_another_plan_is_a_decision(self):
        first = body(api.get_nest())
        self.assertEqual((first["revision"], first["kept"]), (0, False))
        body(api.look_at_nest("books", 3))
        self.assertEqual((self.reviews(), self.sql("SELECT * FROM nest_plan")), (0, []))            # looking is nothing
        kept = self.keep(first["plan"]["place"])
        self.assertEqual((kept["kept"], kept["revision"], self.reviews()), (True, 1, 1))
        self.today += timedelta(days=1)
        self.keep(first["plan"]["place"], revision=1)
        self.assertEqual((body(api.get_nest())["revision"], self.reviews()), (1, 1))                # the same once more
        self.keep(first["plan"]["place"], ["books"], revision=1)
        self.assertEqual(self.reviews(), 2)
        self.keep(first["plan"]["place"], ["stars"], revision=2)
        self.assertEqual(self.reviews(), 2)                                                         # once a day
        self.assertEqual(len(self.sql("SELECT * FROM nest_plan")), 1)

    def test_an_old_window(self):
        self.keep(1)
        self.assertEqual(self.refused(self.keep, 2)[0], 409)
        self.assertEqual(body(api.get_nest())["plan"]["place"], 1)

    def test_what_is_refused_stores_and_counts_nothing(self):
        for place, pinned in ((99, ()), (0, ("desktop",)), (planning.PLACES.index((0, 3)), ("music",)), (0, tuple(planning.FOLDERS))):
            self.assertEqual(self.refused(self.keep, place, pinned)[0], 400)
        self.assertEqual((self.reviews(), self.sql("SELECT * FROM nest_plan")), (0, []))
        with patch.object(planning.Planning, "keep_nest", side_effect=sqlite3.OperationalError):
            self.assertEqual(self.refused(self.keep, 1)[0], 503)
        self.assertEqual(self.reviews(), 0)

    def test_a_damaged_plan_is_no_plan(self):
        self.keep(1)
        for change in ("place=77", "pinned='[1'", "pinned='7'", "pinned='[\"x\"]'"):
            self.sql(f"UPDATE nest_plan SET {change}")
            self.assertFalse(body(api.get_nest())["kept"])
        self.assertTrue(self.keep(2, revision=1)["kept"])


class ProjectTest(Base):
    def add(self, title="Tidy the shed", steps=("Sort the tools", "Sweep")):
        return body(api.add_project(api.ProjectRequest(title=title, steps=list(steps))))["projects"][0]

    def one(self, number):
        return next(x for x in body(api.get_projects())["projects"] if x["id"] == number)

    def tick(self, project, step, state="done"):
        api.tick_project_step(project["id"], api.ProjectStepRequest(revision=self.one(project["id"])["revision"], step=step, state=state))

    def look_back(self, project, went="well", helped="early", revision=None):
        revision = self.one(project["id"])["revision"] if revision is None else revision
        return body(api.look_back_on_project(project["id"], api.LookBackRequest(revision=revision, went=went, helped=helped)))

    def reviews(self):
        return self.counted(p.Kind.PROJECT_REVIEW)

    def test_from_plan_to_looking_back(self):
        project = self.add()
        self.assertEqual(project["waits_for"], "steps")
        self.assertEqual(self.refused(self.look_back, project)[0], 400)
        self.tick(project, 0)
        self.tick(project, 1, "dropped")
        self.assertEqual(self.one(project["id"])["waits_for"], "tomorrow")
        self.assertEqual(self.refused(self.look_back, project)[0], 400)
        self.assertEqual(self.reviews(), 0)                         # making and ticking count for nothing
        self.today += timedelta(days=1)
        self.look_back(project)
        done = self.one(project["id"])
        self.assertEqual((done["waits_for"], done["went"], done["helped"], self.reviews()),
                         ("reviewed", "It went well", "Starting early", 1))
        self.today += timedelta(days=1)
        self.assertEqual(self.refused(self.look_back, project)[0], 409)         # once
        self.assertEqual(self.refused(self.tick, project, 0)[0], 409)
        self.assertEqual(self.reviews(), 1)

    def test_an_old_window(self):
        project = self.add()
        self.tick(project, 0)
        old = api.ProjectStepRequest(revision=1, step=0, state="open")
        self.assertEqual(self.refused(api.tick_project_step, project["id"], old)[0], 409)
        self.assertEqual(self.one(project["id"])["steps"][0]["state"], "done")

    def test_what_is_refused(self):
        long = "x" * 81
        for title, steps in (("", ["a", "b"]), (" \n\u200b ", ["a", "b"]), (long, ["a", "b"]), ("t", ["a"]), ("t", ["a", " "]),
                             ("t", ["a", long]), ("t", ["a"] * 7)):
            with self.subTest(title=title[:5], steps=len(steps)):
                self.assertEqual(self.refused(self.add, title, steps)[0], 400)
        project = self.add()
        for step, state in ((2, "done"), (-1, "done"), (0, "gone")):
            self.assertEqual(self.refused(self.tick, project, step, state)[0], 400)
        self.assertEqual(self.refused(self.look_back, project, "great")[0], 400)
        self.assertEqual(self.refused(api.remove_project, 999)[0], 404)
        self.assertEqual(self.refused(api.remove_project, 2 ** 70)[0], 400)

    def test_a_damaged_project_can_only_be_removed(self):
        broken, whole = self.add("Broken"), self.add("Whole")
        self.today += timedelta(days=1)
        for steps in ("[1", "7", "[1]", '[{"text": 1, "state": "done"}]', '[{"text": "a", "state": "gone"}]', "[]"):
            with self.subTest(steps=steps):
                self.sql("UPDATE projects SET steps=? WHERE id=?", steps, broken["id"])
                self.assertEqual((self.one(broken["id"])["steps"], self.one(broken["id"])["waits_for"]), ([], "steps"))
                self.assertEqual(self.refused(self.tick, broken, 0)[0], 400)
                self.assertEqual(self.refused(self.look_back, broken)[0], 400)
        api.remove_project(broken["id"])
        self.assertEqual([x["id"] for x in body(api.get_projects())["projects"]], [whole["id"]])
        self.assertEqual(self.reviews(), 0)

    def test_there_is_an_end_to_it(self):
        for n in range(planning.MAX_PROJECTS):
            self.add(f"Project {n}")
        self.assertEqual(body(api.get_projects())["room"], 0)
        status, words = self.refused(self.add)
        self.assertEqual(status, 400)
        self.assertIn("remove one", words)
        api.remove_project(1)
        self.add()

    def test_what_helped_most(self):
        self.assertEqual(body(api.get_projects())["back"], "")
        made = [self.add(f"Project {n}") for n in range(4)]
        for project in made:
            self.tick(project, 0)
            self.tick(project, 1)
        self.today += timedelta(days=1)
        self.look_back(made[0], helped="early")
        self.assertEqual(body(api.get_projects())["back"], "")      # once is no pattern
        self.look_back(made[1], helped="breaks")
        self.look_back(made[2], helped="early")
        self.assertIn("Starting early: that is what you said helped in 2 of the 3", body(api.get_projects())["back"])
        self.look_back(made[3], helped="breaks")
        self.assertEqual(body(api.get_projects())["back"], "")      # as often as another one

    def test_the_words_go_nowhere_else(self):
        """Not in what the companion remembers or is asked, and really gone afterwards."""
        self.add("Zebra crossing", ["Paint stripes", "Dry"])
        self.assertEqual(self.status(), {})
        users = {f.name for f in (ROOT / "mindful").rglob("*.py") if re.search(r"import planning|companion\.planning", f.read_text(encoding="utf-8"))}
        self.assertEqual(users, {"app.py", "derived.py"})
        tree = ast.parse((ROOT / "mindful/memory/derived.py").read_text(encoding="utf-8"))
        preview = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "preview")
        # The sole non-API exception is a count-only call inside local erasure preview.
        imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                   and n.module == "mindful.companion" and any(a.name == "planning" for a in n.names)]
        uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "planning"]
        calls = [n for n in ast.walk(preview) if isinstance(n, ast.Call) and
                 isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == "planning"]
        self.assertEqual(len(imports), 1)
        self.assertIn(imports[0], list(ast.walk(preview)))
        self.assertEqual(len(uses), 1)
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0].func.value, uses[0])
        self.assertEqual(calls[0].func.attr, "mentions")
        self.assertEqual([ast.unparse(a) for a in calls[0].args], ["c", "about"])
        self.assertFalse(calls[0].keywords)
        api.remove_project(1)
        for file in Path(self.own_db).parent.glob("own.db*"):
            self.assertNotIn(b"Zebra", file.read_bytes())

    def test_erasing_a_memory_tells_about_projects_and_leaves_them(self):
        self.remember(WRONG)
        made = body(api.add_correction(api.CorrectionRequest(wrong=WRONG)))
        self.assertEqual(body(api.correction_matches(made["id"]))["projects"], 0)
        self.assertEqual(self.sql("SELECT 1 FROM sqlite_master WHERE name='projects'"), [])         # and makes no tables
        self.add("A house for my cat", ["Ask what Max is called", "Build"])
        self.add("Something else")
        before = self.sql("SELECT * FROM projects ORDER BY id")
        from mindful.memory import derived, corrections
        with patch.object(corrections, "get", side_effect=AssertionError("no global correction DB")), redirect_stdout(io.StringIO()) as output:
            preview = derived.preview(str(self.own_db), {}, made["id"])
        self.assertEqual(preview["projects"], 1)
        self.assertIs(type(preview["projects"]), int)
        for forbidden in ("A house for my cat", "Ask what Max is called", "Something else"):
            self.assertNotIn(forbidden, json.dumps(preview))
            self.assertNotIn(forbidden, output.getvalue())
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(self.sql("SELECT * FROM projects ORDER BY id"), before)
        self.assertEqual(body(api.correction_matches(made["id"]))["projects"], 1)
        with patch.object(planning, "mentions", side_effect=sqlite3.OperationalError):
            self.assertIsNone(body(api.correction_matches(made["id"]))["projects"])
        self.erase_max()
        self.assertEqual(len(body(api.get_projects())["projects"]), 2)
        self.assertEqual(self.sql("SELECT * FROM projects ORDER BY id"), before)

    def test_looking_back_that_began_before_an_erasure(self):
        project = self.add()
        self.tick(project, 0)
        self.tick(project, 1)
        self.today += timedelta(days=1)
        self.remember(WRONG)
        real = planning.Planning.look_back

        def erased_meanwhile(*args):
            self.erase_max()
            return real(*args)

        with patch.object(planning.Planning, "look_back", erased_meanwhile):
            self.look_back(project)
        self.assertEqual((self.one(project["id"])["waits_for"], self.reviews()), ("reviewed", 0))


class ResetTest(Base):
    def test_a_fresh_start_knows_and_empties_them(self):
        planning.get().add("My project", ["One", "Two"], self.today)
        planning.get().keep_nest(1, (), 0)
        for table, columns in (("nest_plan", planning.NEST_COLUMNS), ("projects", planning.PROJECT_COLUMNS)):
            self.assertEqual(fresh_start._EXACT["own"][table], columns)
            self.assertEqual(tuple(r[1] for r in self.sql(f"PRAGMA table_info({table})")), columns)
            self.assertIn(table, fresh_start._OWN_TABLES)
        fresh_start.wipe(Path(self.own_db), fresh_start.PERMISSIONS | fresh_start.COMPANION)
        self.assertEqual((self.sql("SELECT * FROM nest_plan"), self.sql("SELECT * FROM projects")), ([], []))


class AutonomyTest(Base):
    def test_only_what_the_panel_shows(self):
        engine = MagicMock()
        engine.tuning_log.return_value = [{"param": "x", "before": 1.0, "after": 2.0, "rationale": "r", "created_at": "then"}]
        engine.list_proposals.return_value = [
            {"title": t, "filename": "a.md", "target_path": "C:/private", "status": "draft", "created_at": "then"} for t in ("Be quieter", "Mention the cat Max more")]
        self.swap(api, "_autonomy", engine)
        self.book.add(WRONG)
        shown = body(api.get_autonomy())
        self.assertEqual(shown, {"available": True, "tuning_log": [{"param": "x", "before": 1.0, "after": 2.0, "rationale": "r"}],
                                 "proposals": [{"title": "Be quieter", "filename": "a.md"}]})

    def test_without_it(self):
        self.swap(api, "_autonomy", None)
        self.assertFalse(body(api.get_autonomy())["available"])
        engine = MagicMock()
        engine.tuning_log.side_effect = sqlite3.OperationalError("private")
        self.swap(api, "_autonomy", engine)
        status, words = self.refused(api.get_autonomy)
        self.assertEqual(status, 503)
        self.assertNotIn("private", words)

    def test_every_address_the_panel_asks_exists(self):
        """/api/autonomy was asked for a long time without being there."""
        source = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        asked = set(re.findall(r"fetch\('(/api/[a-z/]+)[?']", source))
        self.assertLessEqual({"/api/autonomy", "/api/nest", "/api/nest/look", "/api/projects"}, asked)
        self.assertLessEqual(asked, {getattr(route, "path", "") for route in api.app.routes})


if __name__ == "__main__":
    unittest.main()
