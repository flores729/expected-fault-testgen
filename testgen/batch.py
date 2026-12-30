"""Run a sample in parallel workers and record the run."""
import argparse
import csv
import datetime
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from .cli import ROOT, load_config


def read_sample(path):
    """Row numbers of a list file, separated by commas."""
    return [int(x) for x in Path(path).read_text(encoding="utf-8").replace("\n", ",").split(",") if x.strip()]


def git(*args):
    try:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def parser_version():
    cls = ROOT / "parser" / "target" / "classes" / "tgparser" / "ContextExtractor.class"
    return hashlib.sha256(cls.read_bytes()).hexdigest()[:16] if cls.exists() else None


def split_by_bug(rows, cfg, workers):
    with open(cfg["benchmark"], encoding="utf-8") as f:
        bug_of = {int(r["row"]): r["bug"] for r in csv.DictReader(f, delimiter="\t")}
    groups = {}
    for n in rows:
        groups.setdefault(bug_of[n], []).append(n)
    parts = [[] for _ in range(workers)]
    for bug, ns in sorted(groups.items(), key=lambda x: -len(x[1])):
        min(parts, key=len).extend(ns)
    return [sorted(p) for p in parts if p]


def outcome(run_dir, methods):
    done = failed = begun = 0
    for d in run_dir.glob("*/*"):
        if not (d / "00_task.json").exists():
            continue
        begun += 1
        if (d / "error.json").exists():
            failed += 1
        elif (d / "summary.json").exists():
            done += 1
    return done, failed, max(methods, begun) - done - failed


def main():
    p = argparse.ArgumentParser(prog="testgen.batch", description=__doc__)
    p.add_argument("--run-id", required=True)
    p.add_argument("--sample", required=True, help="file with the rows of the benchmark list to run")
    p.add_argument("--resume", action="store_true", help="go on with a run that stopped")
    p.add_argument("cli_args", nargs=argparse.REMAINDER, help='arguments for testgen.cli, after "--"')
    args = p.parse_args()
    cli_args = [a for a in args.cli_args if a != "--"]
    cfg = load_config()
    if parser_version() is None:
        raise SystemExit("build the Java parser first: mvn -q -B -f parser/pom.xml package")
    run_dir = Path(cfg["runs_dir"]) / args.run_id
    info_path = run_dir / "_run.json"
    if info_path.exists() and not args.resume:
        raise SystemExit(f"{args.run_id} was used already; pick a new id or pass --resume")
    rows = read_sample(args.sample)
    parts = split_by_bug(rows, cfg, cfg["workers"])
    (run_dir / "_logs").mkdir(parents=True, exist_ok=True)
    now = lambda: datetime.datetime.now().isoformat(timespec="seconds")
    info = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {
        "run_id": args.run_id, "sample": Path(args.sample).stem, "rows": rows, "cli_args": cli_args, "attempts": []}
    attempt = {"started": now(), "commit": git("rev-parse", "--short", "HEAD"),
               "uncommitted_changes": bool(git("status", "--porcelain", "--", ".")), "parser": parser_version()}
    info["attempts"].append(attempt)
    info_path.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")

    procs = []
    for i, part in enumerate(parts):
        cmd = ["nice", "-n", "10", sys.executable, "-u", "-m", "testgen.cli", "--rows", ",".join(map(str, part)),
               "--run-id", args.run_id, *cli_args] + (["--resume"] if args.resume else [])
        log = open(run_dir / "_logs" / f"worker_{i + 1}.log", "a", encoding="utf-8")
        procs.append((subprocess.Popen(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT), log))
        print(f"worker {i + 1}: {len(part)} methods")
    for proc, log in procs:
        proc.wait()
        log.close()

    attempt["finished"] = now()
    done, failed, stopped = outcome(run_dir, len(rows))
    attempt["result"] = (f"done {done}, failed {failed}"
                         + (f", stopped before the end {stopped} (continue with --resume)" if stopped else ""))
    info_path.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    print(attempt["result"])


if __name__ == "__main__":
    main()
