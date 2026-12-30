"""Step 1, Collect Context (tool)."""
import hashlib
import json
import re
from pathlib import Path

from .. import d4j
from ..util import StepError

STEP, INPUTS, PROMPT = "01_context", ["00_task"], None


def parse_params(signature):
    """Parameter types of a benchmark signature as simple names without generics."""
    inside = signature[signature.index("(") + 1:signature.rindex(")")]
    parts, depth, current = [], 0, ""
    for ch in inside:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    parts.append(current)
    names = []
    for p in parts:
        p = re.sub(r"@\w+\s*", "", p).strip()
        while "<" in p:
            shorter = re.sub(r"<[^<>]*>", "", p)
            if shorter == p:
                break
            p = shorter
        p = p.strip().replace("..#", "...")
        if not p:
            continue
        suffix = ""
        if p.endswith("..."):
            p, suffix = p[:-3], "..."
        while p.endswith("[]"):
            p, suffix = p[:-2], "[]" + suffix
        base = re.split(r"[#.]", p.strip())[-1]
        base = re.sub(r"^final\s+", "", base.strip())
        names.append(base + suffix)
    return names


def _job(task, cfg):
    return {"key": str(task["row"]), "--class": task["class"], "--method": task["method"],
            "--params": ",".join(parse_params(task["signature"])), "--kind": task.get("kind", "method"),
            "--max-callers": str(cfg["max_callers"])}


def extract_shared(ctx, fixed, parser_dir):
    """Context of the method; methods of the same checkout share one parser run."""
    build = hashlib.sha256((parser_dir / "target" / "classes" / "tgparser" / "ContextExtractor.class").read_bytes())
    cache = Path(fixed["dir"]) / ".tgref_context" / build.hexdigest()[:16]
    mine = cache / f'{ctx.task["row"]}.json'
    if not mine.exists():
        group = [t for t in (ctx.siblings or [ctx.task]) if not (cache / f'{t["row"]}.json').exists()]
        if ctx.task not in group:
            group.append(ctx.task)
        cache.mkdir(parents=True, exist_ok=True)
        jobs = cache / "jobs.json"
        jobs.write_text(json.dumps([_job(t, ctx.cfg) for t in group]), encoding="utf-8")
        cmd = ["java", "-cp", f"{parser_dir}/target/classes:{parser_dir}/target/dependency/*",
               "tgparser.ContextExtractor", "--src", fixed["src_classes"], "--cp", fixed["cp_test"],
               "--batch", str(jobs)]
        rc, out, err, seconds = d4j.run_cmd(ctx.cfg, cmd, timeout=300 + 120 * len(group))
        ctx.ws.log_cost({"step": STEP, "iteration": None, "kind": "tool", "seconds": seconds,
                         "methods_in_batch": len(group)})
        if rc != 0:
            raise StepError("context extraction failed: " + err.strip()[-300:])
        for line in out.splitlines():
            if line.strip():
                result = json.loads(line)
                (cache / f'{result["key"]}.json').write_text(json.dumps(result), encoding="utf-8")
    else:
        ctx.ws.log_cost({"step": STEP, "iteration": None, "kind": "tool", "seconds": 0, "methods_in_batch": 0})
    if not mine.exists():
        raise StepError("context extraction gave no result for this method")
    result = json.loads(mine.read_text(encoding="utf-8"))
    if "error" in result:
        raise StepError("context extraction failed: " + result["error"][:300])
    return result["context"]


def _inside(path, folder):
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def check_boundary(ctx, data, fixed):
    """Check that every file named in the context is a production source of the fixed version."""
    checkout = Path(fixed["dir"])
    src_root = Path(fixed["src_classes"])
    test_root = checkout / d4j.export(ctx.cfg, checkout, "dir.src.tests")
    problems = []
    if not checkout.name.endswith("f") or checkout.name != ctx.task["bug"] + "f":
        problems.append(f"the checkout {checkout.name} is not the fixed version of {ctx.task['bug']}")
    if _inside(src_root, test_root) or _inside(test_root, src_root):
        problems.append(f"production sources {src_root} and test sources {test_root} overlap")
    named = {data["focal"]["file"]}
    for key in ("callers", "construction_examples", "call_sites"):
        named.update(item["file"] for item in data.get(key, []))
    files = {}
    for rel in sorted(named):
        path = src_root / rel
        if not path.is_file() or not _inside(path, src_root) or _inside(path, test_root):
            problems.append(f"{rel} is not a production source of the fixed version")
            continue
        files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    if problems:
        raise StepError("context boundary: " + "; ".join(problems[:5]))
    return {"checkout": checkout.name, "src_root": str(src_root), "test_root": str(test_root), "files": files}


def run(ctx):
    fixed = ctx.fixed()
    data = extract_shared(ctx, fixed, ctx.root / "parser")
    data["src_root"] = fixed["src_classes"]
    data["boundary"] = check_boundary(ctx, data, fixed)
    data["source_sha256"] = source_sha(data)
    return data


def source_sha(context):
    return hashlib.sha256((Path(context["src_root"]) / context["focal"]["file"]).read_bytes()).hexdigest()
