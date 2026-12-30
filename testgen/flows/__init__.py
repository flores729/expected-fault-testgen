"""The comparison configurations: published (Zhao et al.), c0 (no analysis) and c1 (c0 with steps 1 to 3)."""
from ..pipeline import finish, run_step
from ..steps import (s01_collect_context, s02_analyze_dependencies, s03_select_targets, s06_implement_tests,
                     s08_execute_tests)
from . import cases_no_faults, no_fault_code, tests_direct, tests_published, valid_tests

FLOWS = {
    "published": ([s01_collect_context, no_fault_code],
                  [tests_published, s08_execute_tests, valid_tests]),
    "c0": ([s01_collect_context, no_fault_code],
           [tests_direct, s08_execute_tests, valid_tests]),
    "c1": ([s01_collect_context, s02_analyze_dependencies, s03_select_targets, no_fault_code],
           [cases_no_faults, s06_implement_tests, s08_execute_tests, valid_tests]),
}


def run_method(ctx, name, log=print):
    """Run configuration `name` for one method and write each result into the method folder."""
    before, in_round = FLOWS[name]
    for module in before:
        log(f"  {module.STEP}")
        run_step(ctx, module)
    rounds = 0
    for it in range(valid_tests.rounds(ctx)):
        for module in in_round:
            log(f"  {module.STEP} r{it}")
            data = run_step(ctx, module, iteration=it)
            if module is cases_no_faults and not data["added"]:
                break
        if module is cases_no_faults:
            log(f'  -> stop: round {it} added nothing ({data["no_answer"]})')
            break
        rounds = it + 1
    return finish(ctx, rounds, log)
