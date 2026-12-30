"""Step 5 without expected faults (model)."""
from ..steps import s03_select_targets as s03
from ..steps import s05_design_cases as s05
from ..steps.common import ask_structured, context_block
from ..util import NoAnswer, as_json, render

STEP, INPUTS, PROMPT = s05.STEP, ["01_context", "03_targets"], "cases_no_faults"
PROMPT_MORE = "cases_no_faults_more"

ABOUT_FAULTS = ("fault_ids", "faults_filled_in", "why")


def prompt_id(iteration):
    return PROMPT_MORE if iteration else PROMPT


def without_faults(result):
    if result is not None:
        result["cases"] = [{k: v for k, v in c.items() if k not in ABOUT_FAULTS} for c in result["cases"]]
    return result


def check(data, targets):
    result, problem = s05.check_first(data, targets, [])
    return without_faults(result), problem


def check_follow_up(data, cases, revise_for):
    result, problem = s05.check_follow_up(data, [dict(c, fault_ids=[]) for c in cases], revise_for)
    return without_faults(result), problem


def targets_so_far(ctx, upto):
    """Targets of step 3 plus those added in earlier rounds."""
    targets = list(ctx.ws.read("03_targets")["targets"])
    for earlier in range(1, upto):
        targets += ctx.ws.read(STEP, earlier).get("targets_added", [])
    return targets


def nothing_added(previous, not_revised, why):
    return {"cases": [dict(c) for c in previous], "added": [], "revised": [], "not_revised": not_revised,
            "ignored_changes": [], "rejected": [], "format_problems": [], "no_answer": why}


def next_relations(ctx, context, left, targets, previous):
    """Later round: new targets from the relations not covered yet."""
    it, k = ctx.iteration, ctx.cfg["k_tests"]
    known = {r["id"] for r in left}
    try:
        chosen, _ = ask_structured(
            ctx, s03.PROMPT, render(s03.PROMPT, k=k, relations=as_json(left), context=context_block(context)),
            STEP, lambda d: s03.check_targets(d, known, k), iteration=it, tag="targets", short=s03.missing_targets)
        new = [dict(t, id=f"T{len(targets) + n}") for n, t in enumerate(chosen["targets"], start=1)]
        result, problems = ask_structured(
            ctx, PROMPT, render(PROMPT, targets=as_json(new), context=context_block(context)), STEP,
            lambda d: check(d, new), iteration=it, short=s05.missing_cases)
    except NoAnswer as e:
        return nothing_added(previous, [], str(e))
    added = [dict(c, id=f"C{len(previous) + n}") for n, c in enumerate(result["cases"], start=1)]
    return {"cases": [dict(c) for c in previous] + added, "added": [c["id"] for c in added], "revised": [],
            "not_revised": [], "ignored_changes": [], "rejected": result["rejected"], "targets_added": new,
            "targets_without_case": result["targets_without_case"], "asked_again": result.get("asked_again", []),
            "format_problems": problems, "no_answer": None}


def run(ctx):
    context = ctx.ws.read("01_context")
    it = ctx.iteration
    targets = targets_so_far(ctx, it)
    if it == 0:
        prompt = render(PROMPT, targets=as_json(targets), context=context_block(context))
        result, problems = ask_structured(ctx, PROMPT, prompt, STEP, lambda d: check(d, targets),
                                          iteration=it, short=s05.missing_cases)
        result["format_problems"] = problems
        result["no_answer"] = None
        return result

    previous = ctx.ws.read(STEP, it - 1)["cases"]
    revise_for = ctx.ws.read("09_judgement", it - 1)["revise_for"]
    taken = {t["relation_id"] for t in targets}
    left = [r for r in ctx.ws.read("02_relations")["relations"] if r["id"] not in taken]
    if left:
        return next_relations(ctx, context, left, targets, previous)
    earliest = sorted(revise_for, key=lambda cid: int(cid[1:]))[:ctx.cfg["k_tests"]]
    revise_for = {cid: revise_for[cid] for cid in earliest}
    original = ctx.ws.read("08_runs", it - 1).get("original") or {}
    notes = [{"id": cid, "result_on_original_method": (original.get("results") or {}).get(f"test_{cid}", "not run"),
              "message": (original.get("messages") or {}).get(f"test_{cid}", "")} for cid in sorted(revise_for)]
    prompt = render(PROMPT_MORE, targets=as_json(targets), cases=as_json(previous), revise=as_json(notes),
                    context=context_block(context))
    try:
        result, problems = ask_structured(ctx, PROMPT_MORE, prompt, STEP,
                                          lambda d: check_follow_up(d, previous, revise_for), iteration=it)
    except NoAnswer as e:
        return nothing_added(previous, sorted(revise_for), str(e))
    result["format_problems"] = problems
    result["no_answer"] = None
    return result
