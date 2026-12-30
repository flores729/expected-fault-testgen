"""Step 10, Assemble Test Suite (tool)."""
from .common import build_classes, classes_of_round, select_tests

STEP, INPUTS, PROMPT = "10_suite", ["06_tests", "09_judgement"], None

NO_CLASS = {"classes": [], "classes_dir": None, "compile_ok": False, "java_level": None, "methods": []}


def caught_by(judgement, methods):
    """Return (detected, not detected) expected faults for the given tests."""
    found = judgement.get("detected", {})
    caught = sorted(f for f, tests in found.items() if set(tests) & set(methods))
    return caught, list(judgement.get("undetected", [])) + sorted(f for f in found if f not in caught)


def run(ctx):
    rounds = ctx.ws.iterations("09_judgement")
    suite, judgement = dict(NO_CLASS), {}
    if rounds:
        # the last round also holds the valid tests of the earlier rounds
        tests, judgement = ctx.ws.read("06_tests", rounds[-1]), ctx.ws.read("09_judgement", rounds[-1])
        classes = select_tests(classes_of_round(tests), judgement["valid_tests"])
        if classes:
            suite = build_classes(ctx, STEP, classes, ctx.ws.subdir("10_suite"))[0]
            suite["methods"] = [m for c in suite["classes"] for m in c["methods"]] if suite["compile_ok"] else []
    detected_faults, undetected_faults = caught_by(judgement, suite["methods"])
    return {**suite, "detected_faults": detected_faults, "undetected_faults": undetected_faults}
