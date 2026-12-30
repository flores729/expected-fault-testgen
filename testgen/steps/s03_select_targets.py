"""Step 3, Select Test Conditions (model)."""
from ..util import as_json, render
from .common import ask_structured, context_block, rejected_lines

STEP, INPUTS, PROMPT = "03_targets", ["01_context", "02_relations"], "targets"


def focus_of(target):
    return " ".join(str(target.get("focus") or "").lower().split())


def check_targets(data, known, k):
    items = data.get("targets")
    if not isinstance(items, list):
        return None, 'the answer has no "targets" list'
    rejected, first, further, parts = [], [], [], {}
    for n, t in enumerate(items):
        if not isinstance(t, dict) or t.get("relation_id") not in known:
            rejected.append({"item": t, "reason": "unknown relation_id"})
            continue
        taken = parts.setdefault(t["relation_id"], [])
        if not taken:
            first.append(n)
        elif focus_of(t) and focus_of(t) not in taken:
            further.append(n)
        else:
            rejected.append({"item": t, "reason": "relation already chosen"})
            continue
        taken.append(focus_of(t))
    kept = sorted((first + further)[:k])
    rejected += [{"item": items[n], "reason": f"more than {k} targets"} for n in first + further if n not in kept]
    targets = [{"id": f"T{i}", "relation_id": items[n]["relation_id"], "focus": items[n].get("focus", ""),
                "reason": items[n].get("reason", "")} for i, n in enumerate(kept, start=1)]
    if not targets:
        return None, f"no usable target: relation_id must be one of {sorted(known)}"
    chosen = {t["relation_id"] for t in targets}
    return {"targets": targets, "not_selected": sorted(known - chosen), "rejected": rejected,
            "short_by": max(0, min(k, len(known)) - len(targets))}, None


def missing_targets(result):
    """(number of targets still missing, why)."""
    have, short_by = len(result["targets"]), result["short_by"]
    if not short_by:
        return 0, []
    return short_by, ([f"{have + short_by} targets are asked for, on different relations of the list or on different "
                       f"parts of one relation (each with its own focus); {have} of your targets could be used"]
                      + rejected_lines(result["rejected"], "relation_id"))


def run(ctx):
    context = ctx.ws.read("01_context")
    relations = ctx.ws.read("02_relations")["relations"]
    known = {r["id"] for r in relations}
    k = ctx.cfg["k_tests"]
    prompt = render(PROMPT, k=k, relations=as_json(relations), context=context_block(context))
    result, problems = ask_structured(ctx, PROMPT, prompt, STEP, lambda d: check_targets(d, known, k),
                                      short=missing_targets)
    result["format_problems"] = problems
    return result
