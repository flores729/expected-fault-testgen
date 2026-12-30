"""Runs the pipeline for benchmark rows in one process (testgen.batch starts one such process per worker)."""
import argparse
import csv
import json
import shutil
import traceback
from pathlib import Path

import yaml

from . import flows
from .llm import LLM
from .pipeline import run_method
from .steps.common import Ctx
from .util import EndpointClosed, StepError
from .workspace import Workspace

ROOT = Path(__file__).resolve().parent.parent
LOCAL_KEYS = ("work_dir", "d4j_home", "perl5lib", "disk_watch", "min_free_gb", "workers")
MODEL_KEYS = ("model", "base_url", "temperature", "max_tokens")


def load_config(model=None):
    """The settings: config/default.yaml, then config/local.yaml and config/model/<model>.yaml."""
    folder = ROOT / "config"
    with open(folder / "default.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["model_profile"] = model or cfg["model_profile"]
    for file, keys in ((folder / "local.yaml", LOCAL_KEYS),
                       (folder / "model" / f'{cfg["model_profile"]}.yaml', MODEL_KEYS)):
        if not file.exists():
            raise SystemExit(f"no settings file: {file}")
        with open(file, encoding="utf-8") as f:
            cfg.update(yaml.safe_load(f))
        missing = [k for k in keys if k not in cfg]
        if missing:
            raise SystemExit(f"{file} lacks {missing}")
    for key in ("runs_dir", "cache_dir", "benchmark"):
        cfg[key] = str((ROOT / cfg[key]).resolve()) if not Path(cfg[key]).expanduser().is_absolute() else cfg[key]
    return cfg


def parse_rows(text):
    """"1-3,176" -> [1, 2, 3, 176]."""
    rows = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            rows.extend(range(int(a), int(b) + 1))
        else:
            rows.append(int(part))
    return rows


def load_tasks(cfg, wanted):
    with open(cfg["benchmark"], encoding="utf-8") as f:
        by_row = {int(r["row"]): r for r in csv.DictReader(f, delimiter="\t")}
    tasks = []
    for n in wanted:
        if n not in by_row:
            raise SystemExit(f"row {n} is not in the benchmark list")
        r = by_row[n]
        tasks.append({
            "row": n, "bug": r["bug"], "project": r["project"], "class": r["class"], "method": r["method"],
            "kind": r["kind"], "signature": r["signature"],
            "fixed_dir": str(Path(cfg["work_dir"]).expanduser() / (r["bug"] + "f")),
            "k_tests": cfg["k_tests"], "max_iter": cfg["max_iter"], "max_value_repair": cfg.get("max_value_repair", 0),
        })
    return tasks


def run(args):
    cfg = load_config(args.model)
    llm = LLM(cfg)
    tasks = load_tasks(cfg, parse_rows(args.rows))
    if args.flow:
        tasks = [dict(t, flow=args.flow) for t in tasks]
    # checkouts that were there before the run are not deleted
    kept = {t["fixed_dir"] for t in tasks if Path(t["fixed_dir"]).exists()}
    results, closed = [], False
    for index, task in enumerate(tasks):
        if closed:
            print(f"stopped before row {task['row']}: the endpoint takes no calls now (continue with --resume)")
            break
        free = shutil.disk_usage(cfg["disk_watch"]).free / 1e9
        if free < cfg["min_free_gb"]:
            print(f"stopped before row {task['row']}: only {free:.2f} GB free (min_free_gb {cfg['min_free_gb']})")
            break
        ws = Workspace(cfg["runs_dir"], args.run_id, task)
        if args.resume and (ws.dir / "summary.json").exists():
            continue
        shutil.rmtree(ws.dir)
        ws = Workspace(cfg["runs_dir"], args.run_id, task)
        print(f'[{task["row"]}] {task["bug"]} {task["class"].split(".")[-1]}.{task["method"]}')
        ws.write("00_task", task)
        ctx = Ctx(ws=ws, cfg=cfg, llm=llm, task=task, root=ROOT,
                  siblings=[t for t in tasks if t["bug"] == task["bug"]])
        try:
            summary = flows.run_method(ctx, args.flow) if args.flow else run_method(ctx)
            results.append(summary)
            print("  " + json.dumps(summary, ensure_ascii=False))
        except StepError as e:
            ws.write("error", {"error": str(e), "step_iteration": ctx.iteration})
            print(f"  FAILED: {e}")
            closed = isinstance(e, EndpointClosed)
        except Exception as e:
            ws.write("error", {"error": repr(e), "trace": traceback.format_exc()})
            print(f"  CRASHED: {e!r}")
        last_of_bug = index + 1 == len(tasks) or tasks[index + 1]["fixed_dir"] != task["fixed_dir"]
        if args.drop_checkout and last_of_bug and task["fixed_dir"] not in kept:
            shutil.rmtree(task["fixed_dir"], ignore_errors=True)
            shutil.rmtree(task["fixed_dir"][:-1] + "b", ignore_errors=True)
    if len(tasks) > 1:
        print(f"methods {len(tasks)}, finished {len(results)}, detected {sum(r['detected'] for r in results)}")


def main():
    p = argparse.ArgumentParser(prog="testgen.cli", description=__doc__)
    p.add_argument("--rows", required=True, help='rows of the benchmark list, e.g. "1-5,176"')
    p.add_argument("--run-id", required=True)
    p.add_argument("--model", help="config/model/<name>.yaml (default: model_profile of config/default.yaml)")
    p.add_argument("--flow", choices=sorted(flows.FLOWS),
                   help="comparison configuration (see README.md); without it the proposed method (C2) runs")
    p.add_argument("--drop-checkout", action="store_true",
                   help="delete a checkout made by this run once its methods are done (for runs over many bugs)")
    p.add_argument("--resume", action="store_true", help="skip the methods an earlier run with this id finished")
    run(p.parse_args())


if __name__ == "__main__":
    main()
