"""Step 9 in a configuration without expected faults (tool)."""
from ..steps import s09_check_detection as s09
from ..steps.common import tests_of_round

STEP, INPUTS, PROMPT = s09.STEP, ["06_tests", "08_runs"], None


def rounds(ctx):
    """Number of rounds: one for the reimplementation of Zhao et al., max_iter for c0 and c1."""
    return 1 if ctx.task["flow"] == "published" else ctx.cfg["max_iter"]


def run(ctx):
    it = ctx.iteration
    tests = {"methods": [{"name": n} for n in tests_of_round(ctx.ws.read("06_tests", it))]}
    result = s09.judge([], [], tests, [], ctx.ws.read("08_runs", it), it, it + 1)
    if it:
        result["lost_since_previous"] = []
    if it + 1 < rounds(ctx):
        cases = ctx.ws.read("05_cases", it)["cases"] if ctx.ws.exists("05_cases", it) else []
        followed = {c.get("revised_from") for c in cases}
        back = sorted(c["id"] for c in cases if c["id"] not in followed)
        result.update(next="revise", reason="a round remains", revise_case_ids=back,
                      revise_for={c: {"faults": []} for c in back})
    return result
