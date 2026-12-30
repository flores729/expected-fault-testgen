"""Step 11, Evaluate Fault Detection (tool)."""
from .. import d4j
from .common import join_cp

STEP, INPUTS, PROMPT = "11_eval", ["10_suite"], None

NOTHING = {"compiled": False, "compiled_on_buggy": False, "tests": 0, "pass_on_fixed": 0, "fail_on_buggy": 0,
           "detected": False, "detecting_tests": [], "results_fixed": {}, "results_buggy": {}}


def verdict(methods, on_fixed, on_buggy):
    """A test detects the bug if it passes on the fixed version and does not pass on the buggy one."""
    ran = [m for m in methods if m in on_buggy]
    detecting = [m for m in ran if on_fixed.get(m) == "pass" and on_buggy[m] != "pass"]
    return dict(NOTHING, compiled=True, tests=len(methods), results_fixed=on_fixed, results_buggy=on_buggy,
                pass_on_fixed=sum(on_fixed.get(m) == "pass" for m in methods),
                compiled_on_buggy=len(ran) == len(methods), fail_on_buggy=sum(on_buggy[m] != "pass" for m in ran),
                detecting_tests=detecting, detected=bool(detecting))


def run(ctx):
    suite = ctx.ws.read("10_suite")
    if not suite["compile_ok"] or not suite["methods"]:
        return dict(NOTHING)
    cp_fixed = join_cp(ctx.ws.dir / suite["classes_dir"], ctx.fixed()["cp_test"])
    on_fixed, on_buggy, errors = {}, {}, []
    for c in suite["classes"]:
        on_fixed.update(d4j.run_junit(ctx.cfg, ctx.ws, STEP, cp_fixed, c["test_class"], c["methods"],
                                      tag="suite:fixed")["results"])
    buggy = d4j.info(ctx.cfg, d4j.checkout(ctx.cfg, ctx.task["bug"], "b", allow_buggy=True))
    classes_buggy = ctx.ws.subdir("11_eval", "suite") / "classes_buggy"
    for c in suite["classes"]:
        compiled = d4j.javac(ctx.cfg, ctx.ws, STEP, [ctx.ws.dir / c["test_file"]], buggy["cp_test"], classes_buggy,
                             buggy["tests_level"])
        if not compiled["ok"]:
            errors.append(compiled["errors"])
            continue
        on_buggy.update(d4j.run_junit(ctx.cfg, ctx.ws, STEP, join_cp(classes_buggy, buggy["cp_test"]),
                                      c["test_class"], c["methods"], tag="suite:buggy")["results"])
    out = verdict(suite["methods"], on_fixed, on_buggy)
    return dict(out, buggy_compile_errors="\n".join(errors)) if errors else out
