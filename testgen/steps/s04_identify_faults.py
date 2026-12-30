"""Step 4, Identify Expected Faults (model)."""
from ..util import NoAnswer, as_json, render
from .common import (ask_structured, change, context_block, expected_faults, kept_source, kept_tests, rejected_lines,
                     seeded_faults)

STEP, INPUTS, PROMPT = "04_faults", ["01_context", "02_relations", "03_targets"], "faults"
PROMPT_MORE = "faults_more"


def prompt_id(iteration):
    return PROMPT if iteration is None else PROMPT_MORE


def check_faults(data, target_ids, per_target, known=0, may_be_empty=False):
    items = data.get("faults")
    if not isinstance(items, list):
        return None, 'the answer has no "faults" list'
    count = {t: 0 for t in target_ids}
    faults, rejected = [], []
    for f in items:
        if not isinstance(f, dict) or f.get("target_id") not in count:
            rejected.append({"item": f, "reason": "unknown target_id"})
        elif not f.get("wrong_behaviour"):
            rejected.append({"item": f, "reason": "no wrong_behaviour"})
        elif count[f["target_id"]] >= per_target:
            rejected.append({"item": f, "reason": f"more than {per_target} faults for this target"})
        else:
            count[f["target_id"]] += 1
            faults.append({"id": f"F{known + len(faults) + 1}", "target_id": f["target_id"],
                           "wrong_behaviour": f["wrong_behaviour"]})
    if not faults and (items or not may_be_empty):
        return None, f"no usable fault: target_id must be one of {sorted(target_ids)}"
    return {"faults": faults, "rejected": rejected,
            "targets_without_fault": [t for t, n in count.items() if n == 0]}, None


def missing_faults(result):
    """(number of targets without a fault, why)."""
    without = result["targets_without_fault"]
    if not without:
        return 0, []
    return len(without), ([f"target {t} has no usable fault" for t in without]
                          + rejected_lines(result["rejected"], "target_id"))


def faults_so_far(ws, source):
    """Text of the usable faults found so far, for the faults_more prompt."""
    code = {f["fault_id"]: f["method_source"] for f in seeded_faults(ws) if f["usable"]}
    return "\n\n".join(f'[{f["id"]}] target {f["target_id"]}: {f["wrong_behaviour"]}\n' + "\n".join(change(source, code[f["id"]]))
                       for f in expected_faults(ws) if f["id"] in code)


def run(ctx):
    context = ctx.ws.read("01_context")
    relations = ctx.ws.read("02_relations")["relations"]
    targets = ctx.ws.read("03_targets")["targets"]
    per_target = ctx.cfg["faults_per_target"]
    target_ids = [t["id"] for t in targets]
    it = ctx.iteration
    if it is None:
        prompt = render(PROMPT, per_target=per_target, targets=as_json(targets),
                        relations=as_json(relations), context=context_block(context))
        result, problems = ask_structured(ctx, PROMPT, prompt, STEP, lambda d: check_faults(d, target_ids, per_target),
                                          short=missing_faults)
        result["format_problems"] = problems
        return result

    known = len(expected_faults(ctx.ws))
    tests = kept_source(ctx.ws, kept_tests(ctx.ws.read("06_tests", it), ctx.ws.read("09_judgement", it)))
    prompt = render(PROMPT_MORE, per_target=per_target, targets=as_json(targets), relations=as_json(relations),
                    faults=faults_so_far(ctx.ws, context["focal"]["source"]) or "(none)", tests=tests or "(none)",
                    context=context_block(context))
    try:
        result, problems = ask_structured(
            ctx, PROMPT_MORE, prompt, STEP, iteration=it,
            check=lambda d: check_faults(d, target_ids, per_target, known=known, may_be_empty=True))
    except NoAnswer as e:
        return {"faults": [], "rejected": [], "targets_without_fault": target_ids, "format_problems": [],
                "no_answer": str(e)}
    result.update(format_problems=problems, no_answer=None)
    return result
