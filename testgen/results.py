"""The detection rate, the tests and the tokens of runs, from run folders or result files."""
import argparse
import csv
import json
from math import comb
from pathlib import Path

from .cli import load_config, load_tasks

COLUMNS = ["row", "project", "bug", "method", "finished", "detected", "tests", "detecting_tests", "tokens_in", "tokens_out"]
SIZES = (3, 5, 10)


def _data(path):
    return json.loads(path.read_text(encoding="utf-8"))["data"] if path.exists() else None


def methods_of_run(run_dir):
    """One row per method, with the columns of a result file."""
    folders = {}
    for d in run_dir.glob("*/*"):
        task = _data(d / "00_task.json")
        if task is not None:
            folders[task["row"]] = d
    info = run_dir / "_run.json"
    rows = json.loads(info.read_text(encoding="utf-8"))["rows"] if info.exists() else list(folders)
    lines = []
    for task in load_tasks(load_config(), sorted(rows)):
        line = {**{k: task[k] for k in COLUMNS[:4]}, "finished": 0}
        folder = folders.get(task["row"])
        summary = _data(folder / "summary.json") if folder else None
        if summary is not None:
            evaluation = _data(folder / "11_eval.json")
            line.update(finished=1, detected=int(evaluation["detected"]), tests=evaluation["pass_on_fixed"],
                        detecting_tests=len(evaluation["detecting_tests"]),
                        tokens_in=summary["tokens_in"], tokens_out=summary["tokens_out"])
        lines.append(line)
    return lines


def methods_of_file(path):
    with open(path, encoding="utf-8", newline="") as f:
        return [{k: int(v) if k not in COLUMNS[1:4] and v else v for k, v in line.items()} for line in csv.DictReader(f)]


def detection_probability(n, d, k):
    """Probability that k tests drawn at random from n include one of the d detecting tests (all n if n <= k)."""
    if d == 0:
        return 0.0
    return 1.0 if n <= k else 1 - comb(n - d, k) / comb(n, k)


def totals(name, lines):
    """Totals over the methods of a run."""
    done = [m for m in lines if m["finished"]]
    rate = lambda count: 100 * count / len(lines)
    mean = lambda total: total / len(done) if done else 0.0
    return {"run": name, "methods": len(lines), "not_finished": len(lines) - len(done),
            "detected": sum(m["detected"] for m in done), "rate": rate(sum(m["detected"] for m in done)),
            "tests": mean(sum(m["tests"] for m in done)),
            "tokens": mean(sum(m["tokens_in"] + m["tokens_out"] for m in done)),
            "rate_with": {k: rate(sum(detection_probability(m["tests"], m["detecting_tests"], k) for m in done))
                          for k in SIZES}}


def table(runs):
    head = ["run", "methods", "not finished", "detected", "detection rate (%)", "tests per method", "tokens per method"]
    head += [f"with {k} tests: rate (rate / {k})" for k in SIZES]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for a in runs:
        cells = [a["run"], a["methods"], a["not_finished"], a["detected"], f"{a['rate']:.1f}", f"{a['tests']:.1f}",
                 f"{a['tokens']:,.0f}"] + [f"{a['rate_with'][k]:.1f} ({a['rate_with'][k] / k:.1f})" for k in SIZES]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(prog="testgen.results", description=__doc__)
    p.add_argument("runs", nargs="+", help="run folders (runs/<run-id>) or result files (results/<name>.csv)")
    p.add_argument("--csv", help="write the methods of the one run folder given to this result file")
    args = p.parse_args(argv)
    paths = [Path(r) for r in args.runs]
    if args.csv and (len(paths) != 1 or not paths[0].is_dir()):
        p.error("--csv goes with one run folder")
    read = [(path.name, methods_of_run(path)) if path.is_dir() else (path.stem, methods_of_file(path)) for path in paths]
    if args.csv:
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
            w.writeheader()
            w.writerows(read[0][1])
    print(table([totals(name, lines) for name, lines in read]))


if __name__ == "__main__":
    main()
