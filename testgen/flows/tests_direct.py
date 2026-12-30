"""Step 6 for c0, without the analysis (model + javac + JUnit)."""
import re

from .. import d4j, javasrc
from ..steps import s06_implement_tests as s06
from ..steps.common import ask_code, code_answer, join_cp, kept_source, kept_tests, rel, test_class_name
from ..util import NoAnswer, as_json, render
from .tests_published import code_block

STEP, INPUTS, PROMPT = s06.STEP, ["01_context"], "tests_direct"
PROMPT_MORE = "tests_direct_more"
PROMPT_REPAIR = s06.PROMPT_REPAIR
PROMPT_VALUES = "tests_direct_fix_values"


def prompt_id(iteration):
    return PROMPT_MORE if iteration else PROMPT


def next_number(ctx, it):
    """Next free n for test_C<n>."""
    names = [m["name"] for before in range(it) for m in ctx.ws.read(STEP, before)["methods"]]
    return 1 + max((int(n) for name in names for n in re.findall(r"^test_C(\d+)$", name)), default=0)


def run(ctx):
    context = ctx.ws.read("01_context")
    it, k = ctx.iteration, ctx.cfg["k_tests"]
    kept = kept_tests(ctx.ws.read(STEP, it - 1), ctx.ws.read("09_judgement", it - 1)) if it else []
    taken = {m for c in kept for m in c["methods"]}
    package = context["class"]["package"]
    name = test_class_name(ctx.task, it)
    test_class = f"{package}.{name}" if package else name
    given = code_block(ctx.task, context)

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
        number = next_number(ctx, it)
        prompt = render(PROMPT_MORE, package=package, test_class=name, k=k, first=number, second=number + 1,
                        kept=kept_source(ctx.ws, kept) or "(none)", method=given)
    else:
        prompt = render(PROMPT, package=package, test_class=name, k=k, method=given)
    first = prompt_id(it)
    no_answer = None
    try:
        code, result, refused = ask_code(
            ctx, first, prompt, STEP, verdict, iteration=it,
            again=lambda code, errors: (PROMPT_REPAIR, render(PROMPT_REPAIR, errors=errors, code=drop_taken(code),
                                                              context=given)))
    except NoAnswer as e:
        no_answer = str(e)
        code, result, refused = "", {"ok": False, "errors": no_answer}, []
    code = drop_taken(code)
    attempts = len(refused)

    value_repairs, fixed_tests, value_checks = 0, [], []
    while result["ok"] and value_repairs < ctx.cfg.get("max_value_repair", 0):
        methods = javasrc.list_test_methods(code)
        ran = d4j.run_junit(ctx.cfg, ctx.ws, STEP, join_cp(classes, classpath), test_class, methods,
                            iteration=it, tag="value-check")
        failing = [{"test": m, "result": r, "message": ran["messages"].get(m, ""), "failed_in": ran["kinds"].get(m, "")}
                   for m, r in ran["results"].items() if r != "pass"]
        if not failing:
            break
        value_repairs += 1
        prompt = render(PROMPT_VALUES, failures=as_json(failing), code=code, method=given)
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

    return {
        "test_class": test_class,
        "test_file": rel(ctx.ws, source_file),
        "classes_dir": rel(ctx.ws, classes),
        "methods": [{"name": m} for m in javasrc.list_test_methods(code)],
        "tests_asked": k,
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
