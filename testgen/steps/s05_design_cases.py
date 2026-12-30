"""Step 5, Design Test Cases (model)."""
from ..util import NoAnswer, StepError, as_json, render
from .common import ask_structured, context_block, expected_faults, rejected_lines, seeded_faults

STEP, INPUTS, PROMPT = "05_cases", ["01_context", "03_targets", "04_faults"], "cases"
PROMPT_REVISE = "cases_revise"
WRITTEN = ("setup", "inputs", "expected")


def prompt_id(iteration):
    return PROMPT_REVISE if iteration else PROMPT


def _faults_of(target_id, faults):
    return [f["id"] for f in faults if f["target_id"] == target_id]


def check_first(data, targets, faults):
    items = data.get("cases")
    if not isinstance(items, list):
        return None, 'the answer has no "cases" list'
    target_ids = {t["id"] for t in targets}
    cases, rejected, covered = [], [], set()
    for c in items:
        if not isinstance(c, dict) or c.get("target_id") not in target_ids:
            rejected.append({"item": c, "reason": "unknown target_id"})
            continue
        if c["target_id"] in covered:
            rejected.append({"item": c, "reason": "target already has a scenario"})
            continue
        if not c.get("inputs") or not c.get("expected"):
            rejected.append({"item": c, "reason": "inputs or expected is empty"})
            continue
        own = _faults_of(c["target_id"], faults)
        given = [f for f in c.get("fault_ids") or [] if f in own]
        covered.add(c["target_id"])
        cases.append({"id": f"C{len(cases) + 1}", "target_id": c["target_id"], "fault_ids": given or own,
                      "faults_filled_in": not given, "setup": c.get("setup", ""), "inputs": c["inputs"],
                      "expected": c["expected"]})
    if not cases:
        return None, f"no usable scenario: target_id must be one of {sorted(target_ids)} and inputs, expected must be filled"
    return {"cases": cases, "added": [c["id"] for c in cases], "rejected": rejected, "revised": [],
            "targets_without_case": sorted(target_ids - covered)}, None


def missing_cases(result):
    """(number of targets without a scenario, why)."""
    without = result["targets_without_case"]
    if not without:
        return 0, []
    return len(without), ([f"target {t} has no usable scenario" for t in without]
                          + rejected_lines(result["rejected"], "target_id"))


def check_follow_up(data, cases, revise_for):
    items = data.get("cases")
    if not isinstance(items, list):
        return None, 'the answer has no "cases" list'
    by_id = {c["id"]: c for c in cases}
    added, followed, ignored, rejected = [], [], [], []
    for item in items:
        if not isinstance(item, dict):
            rejected.append({"item": item, "reason": "not an object"})
            continue
        earlier = item.get("for")
        if earlier not in revise_for:
            ignored.append(str(earlier))
            continue
        old = by_id[earlier]
        if earlier in followed:
            rejected.append({"item": item, "reason": "a new scenario for it was given already"})
        elif not item.get("inputs") or not item.get("expected"):
            rejected.append({"item": item, "reason": "inputs or expected is empty"})
        elif all(item.get(k, "") == old.get(k, "") for k in WRITTEN):
            rejected.append({"item": item, "reason": "the same as the scenario it follows up"})
        else:
            followed.append(earlier)
            aims = old["fault_ids"] + [f for f in revise_for[earlier]["faults"] if f not in old["fault_ids"]]
            added.append({"id": f"C{len(cases) + len(added) + 1}", "target_id": old["target_id"], "fault_ids": aims,
                          "setup": item.get("setup", ""), "inputs": item["inputs"], "expected": item["expected"],
                          "why": item.get("why", ""), "revised_from": earlier})
    if not added:
        return None, (f"no usable new scenario for {sorted(revise_for)}: give one for each, naming it in \"for\", with "
                      "inputs and expected results that differ from the earlier scenario")
    return {"cases": [dict(c) for c in cases] + added, "added": [c["id"] for c in added], "revised": followed,
            "not_revised": sorted(set(revise_for) - set(followed)), "ignored_changes": ignored,
            "rejected": rejected}, None


def run(ctx):
    context = ctx.ws.read("01_context")
    targets = ctx.ws.read("03_targets")["targets"]
    faults = expected_faults(ctx.ws)
    it = ctx.iteration

    if it == 0:
        prompt = render(PROMPT, targets=as_json(targets), faults=as_json(faults), context=context_block(context))
        result, problems = ask_structured(ctx, PROMPT, prompt, STEP, lambda d: check_first(d, targets, faults),
                                          iteration=it, short=missing_cases)
        result["format_problems"] = problems
        result["no_answer"] = None
        return result

    previous = ctx.ws.read(STEP, it - 1)["cases"]
    judgement = ctx.ws.read("09_judgement", it - 1)
    runs = ctx.ws.read("08_runs", it - 1)
    fault_code = {f["fault_id"]: f for f in seeded_faults(ctx.ws)}
    by_id = {f["id"]: f for f in faults}
    revise_for = judgement["revise_for"]
    if not revise_for:
        raise StepError("a later round was started without scenarios to follow up")

    undetected = [{"fault_id": fid, "wrong_behaviour": by_id[fid]["wrong_behaviour"],
                   "faulty_method": fault_code[fid]["method_source"]} for fid in judgement["undetected"]]
    original = runs.get("original") or {}
    notes = []
    for cid, why in sorted(revise_for.items()):
        test = f"test_{cid}"
        notes.append({"id": cid,
                      "result_on_original_method": (original.get("results") or {}).get(test, "not run"),
                      "message": (original.get("messages") or {}).get(test, ""),
                      "uncaught_faults": why["faults"]})
    prompt = render(PROMPT_REVISE, cases=as_json(previous), revise=as_json(notes),
                    undetected=as_json(undetected), context=context_block(context))
    try:
        result, problems = ask_structured(ctx, PROMPT_REVISE, prompt, STEP,
                                          lambda d: check_follow_up(d, previous, revise_for), iteration=it)
    except NoAnswer as e:
        return {"cases": [dict(c) for c in previous], "added": [], "revised": [], "not_revised": sorted(revise_for),
                "ignored_changes": [], "rejected": [], "format_problems": [], "no_answer": str(e)}
    result["format_problems"] = problems
    result["no_answer"] = None
    return result
