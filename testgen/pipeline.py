"""Runs the eleven steps for one method and writes each result into the method folder."""
from .steps.common import fault_lists
from .steps import (s01_collect_context, s02_analyze_dependencies, s03_select_targets, s04_identify_faults,
                    s05_design_cases, s06_implement_tests, s07_seed_faults, s08_execute_tests,
                    s09_check_detection, s10_assemble_suite, s11_evaluate)

BEFORE_LOOP = [s01_collect_context, s02_analyze_dependencies, s03_select_targets, s04_identify_faults,
               s07_seed_faults]
LOOP = [s05_design_cases, s06_implement_tests, s08_execute_tests, s09_check_detection]
MORE_FAULTS = [s04_identify_faults, s07_seed_faults, s08_execute_tests, s09_check_detection]


def run_step(ctx, module, iteration=None):
    """Run one step and store its result with the common header."""
    ctx.iteration = iteration
    data = module.run(ctx)
    model = None
    if module.PROMPT:
        model = ctx.llm.describe(module.prompt_id(iteration) if hasattr(module, "prompt_id") else module.PROMPT)
    inputs = [f"{name}.json" for name in module.INPUTS]
    ctx.ws.write(module.STEP, data, inputs=inputs, model=model, iteration=iteration)
    return data


def run_method(ctx, log=print):
    for module in BEFORE_LOOP:
        log(f"  {module.STEP}")
        data = run_step(ctx, module)
        if module is s01_collect_context and data["focal"]["ambiguous"]:
            log("  ! the method could not be told apart from its overloads; the first candidate is used")
    rounds = 0
    for it in range(ctx.cfg["max_iter"]):
        for module in LOOP:
            log(f"  {module.STEP} r{it}")
            data = run_step(ctx, module, iteration=it)
            if module is s05_design_cases and not data["added"]:
                break
        if module is s05_design_cases:
            log(f'  -> stop: round {it} added nothing ({data.get("no_answer")})')
            break
        rounds = it + 1
        if data["next"] == "more_faults":
            for module in MORE_FAULTS:
                log(f"  {module.STEP} r{it} (more faults)")
                data = run_step(ctx, module, iteration=it)
            log(f'  -> faults added: {data["faults_added"]}')
        if data["next"] == "stop":
            log(f'  -> stop: {data["reason"]}')
            break
        log(f'  -> revise {data["revise_case_ids"]}')
    return finish(ctx, rounds, log)


def finish(ctx, rounds, log=print):
    for module in (s10_assemble_suite, s11_evaluate):
        log(f"  {module.STEP}")
        run_step(ctx, module)
    return summarize(ctx, rounds)


def _dollars(costs):
    known = [c for c in costs if c is not None]
    return round(sum(known), 6) if known else None


def summarize(ctx, rounds):
    ws = ctx.ws
    costs = ws.read_costs()
    llm = [c for c in costs if c["kind"] == "llm"]
    suite = ws.read("10_suite")
    lists = fault_lists(ws, "07_faults_code", "faults_code")
    faults_code = [f for _, items in lists for f in items]
    caught = set(suite["detected_faults"])
    summary = {
        "row": ctx.task["row"], "bug": ctx.task["bug"], "method": ctx.task["method"],
        "rounds": rounds,
        "faults": len(faults_code),
        "faults_usable": sum(f["usable"] for f in faults_code),
        "faults_detected": len(suite["detected_faults"]),
        "fault_lists": [[0 if it is None else it + 1, len(items), sum(f["usable"] for f in items),
                         sum(f["fault_id"] in caught for f in items)] for it, items in lists],
        "value_repairs": sum(ws.read("06_tests", i).get("value_repairs", 0) for i in range(rounds)),
        "suite_tests": len(suite["methods"]),
        "llm_calls": len(llm),
        "llm_calls_uncached": sum(not c["cache_hit"] for c in llm),
        "llm_calls_cut": sum(bool(c.get("cut")) for c in llm),
        "llm_calls_unanswered": sum(bool(c.get("unanswered")) for c in llm),
        "tokens_in": sum(c["tokens_in"] for c in llm),
        "tokens_out": sum(c["tokens_out"] for c in llm),
        "cost": _dollars([c.get("cost") for c in llm]),
        "cost_paid_now": _dollars([c.get("cost") for c in llm if not c["cache_hit"]]),
        "prompt_chars": sum(c.get("prompt_chars", 0) for c in llm),
        "compiles": sum(c["kind"] == "compile" for c in costs),
        "test_runs": sum(c["kind"] == "test" for c in costs),
        "seconds_llm": round(sum(c["seconds"] for c in llm), 1),
        "seconds_compile": round(sum(c["seconds"] for c in costs if c["kind"] == "compile"), 1),
        "seconds_test": round(sum(c["seconds"] for c in costs if c["kind"] == "test"), 1),
    }
    context = ws.read("01_context")
    summary["checkout_unchanged"] = s01_collect_context.source_sha(context) == context["source_sha256"]
    evaluation = ws.read("11_eval")
    summary.update({k: evaluation[k] for k in ("detected", "pass_on_fixed", "fail_on_buggy")})
    ws.write("summary", summary)
    return summary
