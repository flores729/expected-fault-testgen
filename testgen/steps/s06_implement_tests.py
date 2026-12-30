"""Step 6, Implement Tests (model + javac + JUnit)."""
from .. import d4j, javasrc
from ..util import NoAnswer, as_json, render
from .common import ask_code, code_answer, context_block, join_cp, kept_source, kept_tests, rel, test_class_name

STEP, INPUTS, PROMPT = "06_tests", ["01_context", "05_cases"], "tests"
PROMPT_REVISE = "tests_more"
PROMPT_REPAIR = "tests_repair"
PROMPT_VALUES = "tests_fix_values"


def prompt_id(iteration):
    return PROMPT_REVISE if iteration else PROMPT


def run(ctx):
    context = ctx.ws.read("01_context")
    it = ctx.iteration
    record = ctx.ws.read("05_cases", it)
    cases = [c for c in record["cases"] if c["id"] in record["added"]]
    kept = kept_tests(ctx.ws.read(STEP, it - 1), ctx.ws.read("09_judgement", it - 1)) if it else []
    taken = {m for c in kept for m in c["methods"]}
    package = context["class"]["package"]
    name = test_class_name(ctx.task, it)
    test_class = f"{package}.{name}" if package else name
    block = context_block(context)

    base = ctx.ws.subdir("06_tests", f"r{it}")
    source_file = base / "src" / package.replace(".", "/") / f"{name}.java"
    source_file.parent.mkdir(parents=True, exist_ok=True)
    classes = base / "classes"
    classpath, level = ctx.fixed()["cp_test"], ctx.fixed()["tests_level"]
    names_taken = set()

    def drop_taken(code):
        """Remove the tests whose name a kept test already has."""
        clash = [m for m in javasrc.list_test_methods(code) if m in taken]
        names_taken.update(clash)
        return javasrc.remove_methods(code, clash) if clash else code

    def compile_code(code):
        source_file.write_text(code, encoding="utf-8")
        return d4j.javac(ctx.cfg, ctx.ws, STEP, [source_file], classpath, classes, level, iteration=it)

    def verdict(code):
        result = compile_code(drop_taken(code))
        return result, (None if result["ok"] else ("compile", result["errors"]))

    if it:
        prompt = render(PROMPT_REVISE, package=package, test_class=name, cases=as_json(cases),
                        kept=kept_source(ctx.ws, kept) or "(none)", context=block)
    else:
        prompt = render(PROMPT, package=package, test_class=name, cases=as_json(cases), context=block)
    first = prompt_id(it)
    no_answer = None
    try:
        code, result, refused = ask_code(
            ctx, first, prompt, STEP, verdict, iteration=it,
            again=lambda code, errors: (PROMPT_REPAIR, render(PROMPT_REPAIR, errors=errors, code=drop_taken(code),
                                                              context=block)))
    except NoAnswer as e:
        no_answer = str(e)
        code, result, refused = "", {"ok": False, "errors": no_answer}, []
    code = drop_taken(code)
    attempts = len(refused)

    value_repairs, fixed_tests, value_checks = 0, [], []
    while result["ok"] and value_repairs < ctx.cfg.get("max_value_repair", 0):
        methods = javasrc.list_test_methods(code)
        run = d4j.run_junit(ctx.cfg, ctx.ws, STEP, join_cp(classes, classpath), test_class, methods,
                            iteration=it, tag="value-check")
        failing = [{"test": m, "result": r, "message": run["messages"].get(m, ""), "failed_in": run["kinds"].get(m, "")}
                   for m, r in run["results"].items() if r != "pass"]
        if not failing:
            break
        value_repairs += 1
        prompt = render(PROMPT_VALUES, failures=as_json(failing), cases=as_json(cases), code=code, context=block)
        try:
            candidate, unanswered = drop_taken(
                code_answer(ctx, PROMPT_VALUES, prompt, STEP, iteration=it, tag=f"v{value_repairs}")), None
        except NoAnswer as e:
            candidate, unanswered = None, str(e)
        dropped = sorted(set(methods) - set(javasrc.list_test_methods(candidate))) if candidate is not None else []
        kept_correction = candidate is not None and not dropped and compile_code(candidate)["ok"]
        value_checks.append({"failing": sorted(f["test"] for f in failing), "correction_kept": kept_correction,
                             "tests_dropped": dropped, "no_answer": unanswered})
        if kept_correction:
            code = candidate
            fixed_tests = sorted(set(fixed_tests) | {f["test"] for f in failing})
        else:
            if candidate is not None:
                result = compile_code(code)
            break

    found = javasrc.list_test_methods(code)
    wanted = {f'test_{c["id"]}': c["id"] for c in cases}
    return {
        "test_class": test_class,
        "test_file": rel(ctx.ws, source_file),
        "classes_dir": rel(ctx.ws, classes),
        "methods": [{"name": m, "case_id": wanted.get(m)} for m in found],
        "missing_cases": [cid for m, cid in wanted.items() if m not in found],
        "extra_tests": [m for m in found if m not in wanted],
        "kept": kept,
        "names_taken": sorted(names_taken),
        "compile_ok": result["ok"],
        "no_answer": no_answer,
        "repair_attempts": attempts,
        "value_repairs": value_repairs,
        "tests_given_value_repair": fixed_tests,
        "value_checks": value_checks,
        "errors": result["errors"],
    }
