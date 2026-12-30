"""Step 9, Check Fault Detection (tool)."""
from .common import expected_faults, seeded_faults, tests_of_round

STEP, INPUTS, PROMPT = "09_judgement", ["04_faults", "05_cases", "06_tests", "07_faults_code", "08_runs"], None


def judge(cases, faults, tests, faults_code, runs, iteration, max_iter, ask_more=False):
    usable = [f["fault_id"] for f in faults_code if f["usable"]]
    unusable = [f["fault_id"] for f in faults_code if not f["usable"]]
    detected, how = {}, {}
    results = (runs["original"] or {}).get("results") or {}
    names = [m["name"] for m in tests["methods"]]
    valid = [m for m in names if results.get(m) == "pass"]
    invalid = [m for m in names if results.get(m) != "pass"]
    for run in runs["faulty"]:
        caught = [m for m in valid if run["results"].get(m) != "pass"]
        if caught:
            detected[run["fault_id"]] = caught
            kinds = {run.get("kinds", {}).get(m, "exception") for m in caught}
            how[run["fault_id"]] = "assertion" if "assertion" in kinds else "exception"
    undetected = [f for f in usable if f not in detected]

    followed = {c.get("revised_from") for c in cases}
    open_cases = [c for c in cases if c["id"] not in followed]
    target_of = {f["id"]: f["target_id"] for f in faults}
    claimed = {f for c in cases for f in c["fault_ids"]}
    revise_for = {}
    for c in open_cases:
        own = [f for f in undetected if f in c["fault_ids"]]
        orphan = [f for f in undetected if f not in claimed and target_of.get(f) == c["target_id"]]
        if own or orphan:
            revise_for[c["id"]] = {"faults": own + orphan}

    last_round = iteration + 1 >= max_iter
    if not undetected and ask_more and not last_round:
        nxt, reason = "more_faults", "every usable fault is caught and a round remains"
    elif not undetected:
        nxt, reason = "stop", "every usable fault is caught"
    elif last_round:
        nxt, reason = "stop", "round limit reached"
    elif not revise_for:
        nxt, reason = "stop", "no scenario is linked to the uncaught faults"
    else:
        nxt, reason = "revise", "uncaught faults remain"
    sent_back = revise_for if nxt == "revise" else {}
    return {
        "valid_tests": valid, "invalid_tests": invalid,
        "detected": detected, "undetected": undetected, "unusable_faults": unusable,
        "detected_by": how,
        "revise_case_ids": sorted(sent_back), "revise_for": {k: sent_back[k] for k in sorted(sent_back)},
        "next": nxt, "reason": reason,
    }


def run(ctx):
    it = ctx.iteration
    cases = ctx.ws.read("05_cases", it)["cases"]
    tests = {"methods": [{"name": n} for n in tests_of_round(ctx.ws.read("06_tests", it))]}
    asked = ctx.ws.exists("04_faults", it)
    result = judge(cases, expected_faults(ctx.ws), tests, seeded_faults(ctx.ws), ctx.ws.read("08_runs", it),
                   it, ctx.cfg["max_iter"], ask_more=not asked)
    result["faults_added"] = [f["id"] for f in ctx.ws.read("04_faults", it)["faults"]] if asked else None
    before = ctx.ws.read(STEP, it - 1)["detected"] if it > 0 else {}
    result["lost_since_previous"] = sorted(f for f in before if f not in result["detected"])
    return result
