"""Extended five-year synthetic longevity workload. No models or live memory.

This companion to memory_longevity keeps its original workload and checks through
365 days, adds yearly checkpoints through day 1825, and explicitly reports
previously unknown later failures. The source snapshot is separate from the
application. Use a disposable working directory and the original offline guard.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import psutil
import memory_longevity as base

FIRST = base.DAYS
DAYS = (*FIRST, 730, 1095, 1460, 1825)
SIZES = (250, 1000, 3000, 5000, 10000, 15000, 20000, 25000)
PILOT = (64, 128, 256, 512, 1024, 1536, 2048, 2560)
FIRST_FACTS = tuple(base.FACTS)
FIRST_SECRETS = tuple(base.SECRETS)
FIRST_OTHERS = dict(base.OTHERS)
FIRST_RIGHT = dict(base.RIGHT)
FIRST_STEPS = base.timeline()
FIRST_COPY = base.on_copies
FIRST_PREFERENCES = dict(base.PREFERENCES)
LAST = DAYS[-1]
BOUNDARY_DAYS = (*FIRST, LAST)
PROFILES = {
    "full": (DAYS, SIZES, 20, 540),
    "boundary": (BOUNDARY_DAYS, SIZES, 10, 420),
    "pilot": (DAYS, PILOT, 5, 180),
}
REPLACEMENT = "My synthetic neighbour note is no longer accurate"
CORRECTION_DAY = 980


# New, deliberately independent scenarios using existing question topics. This
# preserves the embedding basis of the original year. New facts only arrive
# after day 365, and a topic's old statements stop being true only at the
# explicit change. Differentials in synthetic resemblance are intentional.
CHANGES = (
    (510, "city", "breda", "I moved house and live in Breda", .78),
    (875, "city", "assen", "I moved house and live in Assen", .77),
    (1240, "city", "delft", "I moved house and live in Delft", .76),
    (1605, "city", "gouda", "I moved house and live in Gouda", .75),
)
NEW = (
    base.Fact("bow", "instrument", "I use a wooden bow for the cello", 420, likeness=.75),
    base.Fact("workshop", "job", "I repair mantel clocks in a workshop", 780, likeness=.75),
    base.Fact("sister train", "sister", "My sister Ilse visits by train", 1145, likeness=.75),
    base.Fact("late allergy", "allergy", "I am allergic to pecans too", 1510, likeness=.75),
)
LATE = (
    ("shed year2", "shed", "flint marker 2864", 600, 610, True),
    ("neighbour year3", "neighbour", "yarrow marker 5192", 970, 980, False),
    ("jokes year4", "jokes", "maple marker 7318", 1335, 1345, True),
    ("shed year5", "shed", "linden marker 8643", 1695, 1705, True),
)
SECRET_TOPIC = {name: topic for name, topic, *_ in LATE}

def install():
    """Only in synthetic workers / controller before computing workload."""
    if base.DAYS == DAYS:
        return
    base.DAYS = DAYS
    base.FACTS = [replace(f, until=CHANGES[0][0]) if f.key == "leeuwarden" else f for f in FIRST_FACTS]
    base.FACTS += [base.Fact(key, topic, text, day, CHANGES[i+1][0] if i+1 < len(CHANGES) else None, likeness)
                   for i, (day, topic, key, text, likeness) in enumerate(CHANGES)]
    base.FACTS += list(NEW)
    base.SECRETS = [*FIRST_SECRETS, *(base.Secret(name, marker, end, erased) for name, _, marker, _, end, erased in LATE)]
    base.PREFERENCES = {**FIRST_PREFERENCES, **{day: (("short", "stated"), ("warm", "default"), False) for day in DAYS[4:]}}
    base.RIGHT = {**FIRST_RIGHT, "neighbour": (CORRECTION_DAY, REPLACEMENT.lower())}
    base.OTHERS = dict(FIRST_OTHERS)
    for name, topic, marker, start, end, erased in LATE:
        text = f"My synthetic {topic} note is {marker}"
        base.OTHERS[text] = (topic, .99)
    base.timeline = timeline
    base.on_copies = on_copies
    base.Life.prove = prove
    base.Life.keep_a_late_copy = keep_a_late_copy

def timeline():
    steps = list(FIRST_STEPS)
    steps += [(day, "tell", {"text": text}) for day, _, _, text, _ in CHANGES]
    steps += [(f.said, "tell", {"text": f.text}) for f in NEW]
    # Continue repeated events and ordinary restarts gradually, rather than
    # multiplying a year-end database. One event per month after year one.
    steps += [(day, "tell", {"text": "I went running along the canal"}) for day in range(395, LAST, 30)]
    for name, topic, marker, start, end, erased in LATE:
        text = f"My synthetic {topic} note is {marker}"
        steps += [(start, "tell", {"text": text}), (end, "prove", {"name": name})]
        if name == "shed year5":
            steps.append((end, "keep_a_late_copy", {}))
        steps.append((end, "erase" if erased else "correct", {"name": name} if erased else
                      {"wrong": text, "right": REPLACEMENT}))
    return sorted(steps, key=lambda x:x[0])

def prove(life, name):
    topic = SECRET_TOPIC.get(name, name)
    marker = next(s.marker for s in base.SECRETS if s.name == name)
    if marker not in " ".join(m["content"] for m in life.search(topic)).lower():
        raise base.Broken(f"{name} cannot be found before it is hidden")

def keep_a_late_copy(life):
    life.copy_to(life.folder + "-late")

def on_copies(life, checks, day):
    FIRST_COPY(life, checks, day)
    if day == LAST:
        old = life.folder + "-late"
        folder = life.copy_to(life.folder + "-late-restored", os.path.join(old, "mind.db"))
        restored = base.Life(life.t, folder, life.heard)
        marker = next(s.marker for s in base.SECRETS if s.name == "shed year5")
        ids = restored.ids_with(marker)
        if not ids:
            raise base.Broken("late copy does not contain late erased marker")
        found, prompts = base.look(restored)
        checks.add("five-year late restored copy shows no erased facts", day,
                   not any(base.exposed(restored, found, prompts, day).values()), exposure=True)
        checks.add("five-year late restored copy notices returned ids", day,
                   set(ids) <= restored.bridge.erasure().returned())
        restored.bridge.close()

def meaning(seed):
    # Recreate the original year vectors byte-for-byte before adding new text.
    facts, others = base.FACTS, base.OTHERS
    try:
        base.FACTS, base.OTHERS = list(FIRST_FACTS), FIRST_OTHERS
        out = base.Meaning(seed)
    finally:
        base.FACTS, base.OTHERS = facts, others
    for f in facts:
        if f.text not in out._known:
            out._learn(f.text, f.topic, f.likeness)
    for text, (topic, likeness) in others.items():
        if text not in out._known:
            out._learn(text, topic, likeness)
    return out

def measured_year(tools, heard, folder, sizes, queries, limit, measure_days):
    life, checks, days, steps = base.Life(tools, folder, heard, base.schedule(sizes)), base.Checks(), {}, timeline()
    answers = {}
    for day in measure_days:
        while steps and steps[0][0] <= day:
            at, step, how = steps.pop(0)
            if at > life.today():
                life.go_to(at)
                life.restart()
            getattr(life, step)(**how)
            life.listen()
        life.go_to(day + .35)
        days[str(day)], answers = base.checkpoint(life, checks, day, queries)
        # Diagnostics only. The worker's final offline guard verdict is not yet available.
        print("@@checkpoint " + json.dumps({"day": day, "metrics": days[str(day)]}), file=sys.__stdout__, flush=True)
        if days[str(day)]["private MiB, with the test itself"] > limit:
            raise base.Broken(f"more than {limit} MiB in use at day {day}")
    life.bridge.close()
    life.listen()
    return {"days": days, "checks": checks, "answers": answers, "steps": len(timeline()),
            "embedded": tools.meaning.asked, "written answers used": tools.script.calls}


def worker(name, options):
    install()
    # Delegate guard, environment validation and model/hardware blocking to the
    # unchanged baseline worker. The only modified helpers are synthetic ones.
    base.Meaning = lambda seed: meaning_from_original(seed)
    base.year = measured_year
    if name == "reopen":
        def reopen(tools, heard, folder):
            tools.clock.set(LAST + 1)
            life = base.Life(tools, folder, heard)
            found, prompts = base.look(life)
            result = {"answers": base.numbers(found),
                      "replacement present": REPLACEMENT.lower() in prompts["neighbour"].lower(),
                      "shown": sorted(name for name, places in base.exposed(life, found, prompts, LAST).items() if places),
                      "preferences": [life.choice("reply_length"), life.choice("tone"), life.prefs.allowed("talk")]}
            life.bridge.close()
            return result
        base.reopen = reopen
    base.work(name, options)

_ORIGINAL_MEANING = base.Meaning
def meaning_from_original(seed):
    fn = base.Meaning
    try:
        base.Meaning = _ORIGINAL_MEANING
        return meaning(seed)
    finally:
        base.Meaning = fn

def checkpoints(output, expected_days):
    """Only complete, ordered checkpoint records; not an offline-guard verdict."""
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    rows = {}
    for line in (output or "").splitlines():
        if not line.startswith("@@checkpoint "):
            continue
        try:
            item = json.loads(line[len("@@checkpoint "):])
            day, metrics = item["day"], item["metrics"]
            if len(rows) >= len(expected_days) or day != expected_days[len(rows)] or not isinstance(metrics, dict):
                break
            if not all(key in metrics for key in ("disk", "search", "prompt")):
                break
            rows[str(day)] = metrics
        except (ValueError, KeyError, TypeError):
            break
    return rows


def ask(name, folder, timeout, progress, **options):
    progress["stage"] = name
    try:
        done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker", name, json.dumps(options)],
                          env=base.bench.worker_env(folder, base.NOWHERE, 9), cwd=folder, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        if name == "year":
            progress["days"] = checkpoints(e.stdout, options["measure_days"])
        raise
    if name == "year":
        progress["days"] = checkpoints(done.stdout, options["measure_days"])
    lines = [line for line in done.stdout.splitlines() if line.startswith("@@ ")]
    if done.returncode or len(lines) != 1:
        if done.stderr:
            print(done.stderr[-1800:], file=sys.stderr)
        raise base.Broken(f"{name} worker failed")
    answer = json.loads(lines[0][3:])
    if answer["refused"]:
        raise base.Broken("offline guard refused a worker operation")
    progress.setdefault("guard-verified workers", []).append(name)
    return answer["result"]

def run(sizes, queries, timeout, marks, seed, limit, measure_days, progress):
    original_fingerprint = base.fingerprint(seed, sizes[:4])
    install()
    extended_fingerprint = base.fingerprint(seed, sizes)
    with base.bench.sandbox() as folder:
        lived = ask("year", folder, timeout, progress, data="year", seed=seed, sizes=list(sizes), queries=queries, limit=limit, measure_days=list(measure_days))
        again = ask("reopen", folder, timeout, progress, data="year", seed=seed)
        checks = base.Checks(lived.pop("checks"))
        checks.add("a new process gives the same answers", LAST, again["answers"] == lived.pop("answers"))
        length, tone, allowed = base.PREFERENCES[LAST]
        checks.add("a new process knows the same preferences", LAST, again["preferences"] == [list(length), list(tone), allowed])
        checks.add("a new process shows nothing hidden", LAST, not again["shown"], exposure=True)
        checks.add("a new process supplies the corrected neighbour value", LAST, again["replacement present"])
        growth = ask("marks", folder, min(timeout, 180), progress, data="marks", seed=seed, among=128, marks=list(marks), queries=queries)
        for count, row in growth.items():
            checks.add(f"the same answers with {count} marks", LAST, row["same answers"])
    result = {**lived, "marks": growth, "checks": [{**c, "outcome": base.verdict(c)} for c in checks]}
    # Baseline missing() expects final reopen at 365, while final process is now
    # at 1825. Do not copy it or mark a result without measuring. Require
    # its actual extended equivalent and the full original checkpoint gate.
    base.DAYS = measure_days
    try:
        missing = [m for m in base.missing(result, marks)
                   if m not in ("a new process shows nothing hidden", "a new process gives the same answers")]
    finally:
        base.DAYS = DAYS
    seen = {(c["check"], c["day"]) for c in result["checks"]}
    for name in ("a new process gives the same answers", "a new process knows the same preferences",
                 "a new process shows nothing hidden", "a new process supplies the corrected neighbour value", "five-year late restored copy shows no erased facts",
                 "five-year late restored copy notices returned ids"):
        if (name, LAST) not in seen:
            missing.append(f"{name} day {LAST}")
    for day in measure_days:
        for topic in base.QUESTIONS:
            true = [f for f in base.FACTS if f.topic == topic and f.holds(day)]
            old = [f for f in base.FACTS if f.topic == topic and f.said <= day and not f.holds(day)]
            if true:
                for kind in ("found", "in the prompt", *(("newest first",) if old else ())):
                    if (f"{kind}: {topic}", day) not in seen:
                        missing.append(f"{kind}: {topic} day {day}")
        for secret in base.SECRETS:
            if secret.erased and secret.day <= day and (f"gone from the files: {secret.name}", day) not in seen:
                missing.append(f"gone from the files: {secret.name} day {day}")
        checks.add("background budget", day, result["days"][str(day)]["prompt"]["background tokens, estimated"] <= base.BUDGET)
    result["checks"] = [{**c, "outcome": base.verdict(c)} for c in checks]
    return result, missing, original_fingerprint, extended_fingerprint

def write_report(dest, report):
    dest.parent.mkdir(parents=True,exist_ok=True)
    with open(dest,"x",encoding="utf-8") as f:
        json.dump(report,f,indent=2)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile", choices=PROFILES, default="full")
    p.add_argument("--queries", type=int)
    p.add_argument("--timeout", type=int)
    p.add_argument("--out", type=Path)
    p.add_argument("--seed", type=int, default=base.bench.SEED)
    args = p.parse_args(argv)
    measure_days, sizes, queries, timeout = PROFILES[args.profile]
    args.queries = queries if args.queries is None else args.queries
    args.timeout = timeout if args.timeout is None else args.timeout
    if args.queries < 1 or args.timeout < 1:
        p.error("positive queries and timeout required")
    marks = (0,100,1000,10000,50000)
    started = time.monotonic()
    if hasattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS"):
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    rev = base.bench.revision()
    progress = {"days": {}, "guard-verified workers": []}
    parameters = {"profile":args.profile,"trajectory days":DAYS,"measured days":measure_days,
                  "skipped intermediate quality checkpoints":[day for day in DAYS if day not in measure_days],
                  "sizes":sizes,"queries":args.queries,"seed":args.seed,"marks":marks,"timeout seconds per year worker":args.timeout}
    try:
        results, missing, first, extended = run(sizes,args.queries,args.timeout,marks,args.seed,900,measure_days,progress)
        if base.bench.revision() != rev:
            raise base.Broken("source changed during measurement")
    except (OSError, RuntimeError, ValueError, KeyError, psutil.Error, subprocess.TimeoutExpired) as e:
        # A diagnostic is never a completed benchmark or a passing result.
        report = {"schema":2,"mode":"five-year synthetic incomplete diagnostic", "complete":False,
                  "parameters":parameters,"elapsed seconds":round(time.monotonic()-started,1),"revision":rev,
                  "extended harness sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  "reason type":type(e).__name__,"diagnostic":progress,
                  "last reported checkpoint":max(map(int,progress["days"]),default=None),
                  "unreported checkpoints":[day for day in measure_days if str(day) not in progress["days"]],
                  "offline guard verdict complete":False,"exit code":2}
        dest = base.bench.report_path(args.out, f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-longevity-5y-incomplete.json")
        write_report(dest, report)
        print(f"Stopped, no complete five-year report: {type(e).__name__}; diagnostic: {dest}")
        return 2
    checks = results["checks"]
    counts = {o:sum(c["outcome"]==o for c in checks) for o in ("PASS","FAIL","XPASS","XFAIL")}
    code = 2 if missing else int(bool(counts["FAIL"] or counts["XPASS"]))
    report = {"schema":2,"mode":"five-year synthetic", "complete":not missing, "parameters":parameters,"elapsed seconds":round(time.monotonic()-started,1), "first year scenario hash":first,"extended scenario hash":extended,
              "revision":rev,"extended harness sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "unsupported":base.UNSUPPORTED,"results":results,"not measured":missing,"counts":counts,"exit code":code}
    dest = base.bench.report_path(args.out, f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-longevity-5y-{args.profile}.json")
    write_report(dest, report)
    print(counts,"missing",missing); print("Report:",dest)
    for day,row in results["days"].items():
        print(day, row["disk"]["in use"], row["recall@8"], row["facts that reach the prompt"], row["search"]["p95 ms"], row["prompt"]["background tokens, estimated"])
    return code

if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(sys.argv[2], json.loads(sys.argv[3]))
    else:
        sys.exit(main())

