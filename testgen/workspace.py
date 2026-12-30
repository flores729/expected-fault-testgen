"""The folder of one method in a run, and its records."""
import json
import os
import re
from datetime import datetime
from pathlib import Path


def method_key(task):
    """Folder name: <row>_<class>.<method>"""
    short_class = re.sub(r"\W+", "_", task["class"].split(".")[-1]).strip("_")
    return f'{task["row"]}_{short_class}.{task["method"]}'


class Workspace:
    def __init__(self, runs_dir, run_id, task):
        self.method_id = f'{task["bug"]}::{task["signature"]}'
        self.dir = Path(runs_dir) / run_id / task["bug"] / method_key(task)
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, step, iteration=None):
        name = step if iteration is None else f"{step}.r{iteration}"
        return self.dir / f"{name}.json"

    def subdir(self, *parts):
        d = self.dir.joinpath(*parts)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def exists(self, step, iteration=None):
        return self.path(step, iteration).exists()

    def iterations(self, step):
        """Rounds that have a stored result of this step, sorted."""
        found = (re.fullmatch(re.escape(step) + r"\.r(\d+)\.json", p.name) for p in self.dir.glob(f"{step}.r*.json"))
        return sorted(int(m.group(1)) for m in found if m)

    def write(self, step, data, inputs=(), model=None, iteration=None):
        record = {
            "step": step,
            "method_id": self.method_id,
            "iteration": iteration,
            "inputs": list(inputs),
            "model": model,
            "created": datetime.now().isoformat(timespec="seconds"),
            "data": data,
        }
        text = json.dumps(record, ensure_ascii=False, indent=2)
        path = self.path(step, iteration)
        part = path.with_name(path.name + ".part")
        part.write_bytes(text.encode("utf-8"))
        os.replace(part, path)
        return data

    def read(self, step, iteration=None):
        with open(self.path(step, iteration), encoding="utf-8") as f:
            return json.load(f)["data"]

    def log_cost(self, entry):
        with open(self.dir / "cost.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_costs(self):
        p = self.dir / "cost.jsonl"
        if not p.exists():
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
