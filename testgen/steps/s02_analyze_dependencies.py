"""Step 2, Analyze Dependencies (model)."""
from ..util import render
from .common import ask_structured, context_block

STEP, INPUTS, PROMPT = "02_relations", ["01_context"], "relations"


def check_relations(data, first, last):
    items = data.get("relations")
    if not isinstance(items, list):
        return None, 'the answer has no "relations" list'
    relations, rejected = [], []
    for r in items:
        if not isinstance(r, dict) or not r.get("precondition"):
            rejected.append({"item": r, "reason": "no precondition"})
            continue
        lines = [n for n in r.get("evidence_lines") or [] if isinstance(n, int) and not isinstance(n, bool)]
        inside = [n for n in lines if first <= n <= last]
        if not inside:
            rejected.append({"item": r, "reason": f"no evidence line between {first} and {last}"})
            continue
        relations.append({
            "id": f"R{len(relations) + 1}",
            "model_id": r.get("id"),
            "precondition": r["precondition"],
            "postcondition": r.get("postcondition"),
            "exception": r.get("exception"),
            "evidence_lines": inside,
            "evidence_out_of_range": [n for n in lines if n not in inside],
        })
    if not relations:
        return None, (f"no usable relation: each relation needs a precondition and evidence_lines "
                      f"between {first} and {last}")
    return {"relations": relations, "rejected": rejected}, None


def run(ctx):
    context = ctx.ws.read("01_context")
    first, last = context["focal"]["start_line"], context["focal"]["end_line"]
    prompt = render(PROMPT, context=context_block(context))
    result, problems = ask_structured(ctx, PROMPT, prompt, STEP, lambda d: check_relations(d, first, last))
    result["format_problems"] = problems
    return result
