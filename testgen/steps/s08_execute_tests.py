"""Step 8, Execute Tests (tool)."""
from .. import d4j, javasrc
from ..util import StepError
from .common import build_classes, classes_of_round, join_cp, seeded_faults, select_tests, tests_of_round

STEP, INPUTS, PROMPT = "08_runs", ["06_tests", "07_faults_code"], None

FIELDS = ("results", "messages", "kinds")


def carry(before, kept, now):
    """The runs of a round, with those of earlier rounds carried over."""
    if not kept:
        return dict(now, carried=[])
    names = set(kept)

    def join(old, new):
        out = {k: {m: v for m, v in ((old or {}).get(k) or {}).items() if m in names} for k in FIELDS}
        for k in FIELDS:
            out[k].update((new or {}).get(k) or {})
        return dict(out, seconds=(new or {}).get("seconds", 0))

    def group(key):
        old = {x["fault_id"]: x for x in before.get(key) or []}
        new = {x["fault_id"]: x for x in now.get(key) or []}
        return [dict(join(old.get(f), new.get(f)), fault_id=f) for f in dict.fromkeys(list(old) + list(new))]

    ran = before["original"] or now["original"]
    built = [b for b in before.get("built") or [] if set(b["methods"]) <= names] + now["built"]
    return {"original": join(before["original"], now["original"]) if ran else None, "faulty": group("faulty"),
            "built": built, "skipped": now["skipped"], "carried": sorted(kept)}


def on_record(before, group, fault_id, names):
    """Stored results of the named tests on the original method or on one fault."""
    if before is None:
        return {}
    found = before["original"] if group == "original" else next(
        (x for x in before.get(group) or [] if x["fault_id"] == fault_id), None)
    return {m: r for m, r in ((found or {}).get("results") or {}).items() if m in names}


def to_run(classes, have):
    return [c for c in classes if not all(m in have for m in c["methods"])]


def tests_in(ws, c):
    """All test methods in the source of class c."""
    source, _ = javasrc.read_text(ws.dir / c["test_file"])
    tests = javasrc.list_test_methods(source)
    missing = [m for m in c["methods"] if m not in tests]
    if missing:
        raise StepError(f"the source of {c['test_class']} does not hold the tests {missing}")
    return tests


def first_line(run, m):
    """First non-empty line of the failure message of test m."""
    text = run["messages"].get(m) or ""
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def run(ctx):
    it = ctx.iteration
    tests = ctx.ws.read("06_tests", it)
    kept = [m for c in tests.get("kept", []) for m in c["methods"]]
    again = ctx.ws.exists(STEP, it)
    known = set(tests_of_round(tests) if again else kept)
    before = ctx.ws.read(STEP, it if again else it - 1) if known else None
    cp_fixed = ctx.fixed()["cp_test"]

    def run_on(classes, have, fault_classes=None, tag="original"):
        """Run the test classes on one version of the method."""
        out = None
        for c in to_run(classes, have):
            cp = join_cp(fault_classes, ctx.ws.dir / c["classes_dir"], cp_fixed)
            every = tests_in(ctx.ws, c)
            r = d4j.run_junit(ctx.cfg, ctx.ws, STEP, cp, c["test_class"], every, iteration=it, tag=tag)
            others = set(every) - set(c["methods"])
            out = out or {**{k: {} for k in FIELDS}, "seconds": 0}
            for k in FIELDS:
                out[k].update({m: v for m, v in (r.get(k) or {}).items() if m not in others})
            out["seconds"] = round(out["seconds"] + r["seconds"], 2)
        return out

    def build(c):
        """Compile c with only its counted tests and check that they still pass on the original method."""
        name = c["test_class"].split(".")[-1]
        made, errors = build_classes(ctx, STEP, [c], ctx.ws.subdir(STEP, name), iteration=it)
        if not made["compile_ok"]:
            raise StepError(f"{name} built for the faults does not compile:\n" + errors)
        b = dict(made["classes"][0], classes_dir=made["classes_dir"], java_level=made["java_level"])
        stayed = [m for m in b["methods"] if m not in c["methods"]]
        if stayed:
            raise StepError(f"{name} built for the faults holds tests that do not count: {stayed}")
        alone = run_on([dict(c, test_file=b["test_file"], classes_dir=b["classes_dir"])], {}, tag="built:original")
        failing = {m: [r, first_line(alone, m)] for m, r in alone["results"].items() if r != "pass"}
        if failing:
            raise StepError(f"tests that pass on the original method do not pass in {name} built for the faults: "
                            f"{failing}")
        return dict(b, original={"results": alone["results"], "seconds": alone["seconds"]})

    classes = classes_of_round(tests)
    recorded = on_record(before, "original", None, known)
    original = run_on(classes, recorded)
    results = {**recorded, **((original or {}).get("results") or {})}
    counted = select_tests(classes, [m for m, r in results.items() if r == "pass"])
    faults = [v for v in seeded_faults(ctx.ws) if v["usable"]]
    on_faults = {v["fault_id"]: on_record(before, "faulty", v["fault_id"], known) for v in faults}
    needed = [c for c in counted if any(to_run([c], have) for have in on_faults.values())]
    builds = {b["test_class"]: b for b in (before or {}).get("built") or [] if set(b["methods"]) <= known}
    new = [build(c) for c in needed if c["test_class"] not in builds]
    builds.update((b["test_class"], b) for b in new)
    needed = [dict(c, **{k: builds[c["test_class"]][k] for k in ("test_file", "classes_dir")}) for c in needed]
    faulty = []
    for v in faults:
        r = run_on(needed, on_faults[v["fault_id"]], ctx.ws.dir / v["classes_dir"], v["fault_id"])
        if r:
            faulty.append({"fault_id": v["fault_id"], "results": r["results"], "kinds": r["kinds"],
                           "seconds": r["seconds"]})

    has_tests = tests["compile_ok"] and tests["methods"]
    now = {"original": original, "faulty": faulty, "built": new,
           "skipped": None if has_tests else "the test class of the round did not compile or has no test"}
    return dict(carry(before, known, now), carried=sorted(kept))
