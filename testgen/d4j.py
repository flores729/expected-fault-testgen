"""Defects4J and Java tools."""
import hashlib
import json
import os
import re
import struct
import subprocess
import time
from pathlib import Path

from .util import StepError

_exports = {}
MARKER = ".tgref_compiled"


def _env(cfg):
    env = dict(os.environ)
    d4j_bin = str(Path(cfg["d4j_home"]).expanduser() / "framework" / "bin")
    env["PATH"] = d4j_bin + os.pathsep + env.get("PATH", "")
    perl = str(Path(cfg["perl5lib"]).expanduser())
    env["PERL5LIB"] = perl + (os.pathsep + env["PERL5LIB"] if env.get("PERL5LIB") else "")
    env["TZ"] = "America/Los_Angeles"
    return env


def run_cmd(cfg, cmd, cwd=None, timeout=1800):
    start = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=_env(cfg), capture_output=True, timeout=timeout)
        out = p.stdout.decode("utf-8", errors="replace")
        err = p.stderr.decode("utf-8", errors="replace")
        return p.returncode, out, err, round(time.perf_counter() - start, 2)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", errors="replace")
        return -1, out, "timeout", round(time.perf_counter() - start, 2)


def checkout(cfg, bug, version="f", allow_buggy=False):
    """Check out and compile one version of a bug."""
    if version != "f" and not allow_buggy:
        raise StepError("the buggy version is reserved for the evaluation step")
    project, number = bug.rsplit("_", 1)
    path = Path(cfg["work_dir"]).expanduser() / f"{bug}{version}"
    if not (path / ".defects4j.config").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        rc, out, err, _ = run_cmd(cfg, ["defects4j", "checkout", "-p", project, "-v", f"{number}{version}", "-w", str(path)])
        if rc != 0:
            raise StepError(f"checkout failed for {bug}{version}: {err[-400:]}")
    if built(path) is None:
        rc, out, err, _ = run_cmd(cfg, ["defects4j", "compile", "-w", str(path)])
        if rc != 0:
            raise StepError(f"compile failed for {bug}{version}: {err[-400:]}")
        facts = {"test_class_levels": class_levels(path / export(cfg, path, "dir.bin.tests"))}
        (path / MARKER).write_text(json.dumps(facts), encoding="utf-8")
    return path


def built(path):
    """Content of the marker file, None if the checkout is not compiled yet."""
    try:
        facts = json.loads((Path(path) / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return facts if isinstance(facts, dict) and "test_class_levels" in facts else None


def export(cfg, path, prop):
    if prop.startswith("tests.trigger"):
        raise StepError("the triggering tests must not be read")
    key = (str(path), prop)
    if key not in _exports:
        rc, out, err, _ = run_cmd(cfg, ["defects4j", "export", "-p", prop, "-w", str(path)])
        if rc != 0:
            raise StepError(f"export {prop} failed: {err[-300:]}")
        _exports[key] = out.strip()
    return _exports[key]


def info(cfg, path):
    """Source root and class path of a checkout (absolute)."""
    path = Path(path)
    return {
        "dir": str(path),
        "src_classes": str(path / export(cfg, path, "dir.src.classes")),
        "bin_classes": str(path / export(cfg, path, "dir.bin.classes")),
        "cp_test": test_classpath(cfg, export(cfg, path, "cp.test")),
        "tests_level": tests_level(path),
    }


def test_classpath(cfg, exported):
    """Class path for compiling and running the generated tests (JUnit 4 of Defects4J first)."""
    junit4 = Path(os.path.expanduser(str(cfg["d4j_home"]))) / "framework" / "projects" / "lib" / "junit-4.12-hamcrest-1.3.jar"
    if not junit4.is_file():
        raise StepError(f"the JUnit 4 jar of Defects4J is missing: {junit4}")
    return os.pathsep.join([str(junit4)] + [e for e in exported.split(os.pathsep) if e and e != str(junit4)])


def _class_level(class_file):
    """Java version of a class file (major - 44), None if it is not a class file."""
    try:
        with open(class_file, "rb") as f:
            magic, _minor, major = struct.unpack(">IHH", f.read(8))
    except (OSError, struct.error):
        return None
    return major - 44 if magic == 0xCAFEBABE else None


def class_levels(folder):
    count = {}
    for class_file in Path(folder).rglob("*.class"):
        level = _class_level(class_file)
        if level is not None:
            count[level] = count.get(level, 0) + 1
    return count


def tests_level(path):
    levels = (built(path) or {}).get("test_class_levels")
    if not levels:
        raise StepError(f"the build left no test class in {path}")
    # the level most test classes were compiled at
    return int(max(levels, key=levels.get))


def build_level(checkout, source_file):
    class_file = Path(checkout["bin_classes"]) / Path(source_file).with_suffix(".class")
    level = _class_level(class_file)
    if level is None:
        raise StepError(f"the build left no class file for {source_file}: {class_file}")
    return level


def javac(cfg, ws, step, sources, classpath, out_dir, level, encoding="UTF-8", iteration=None):
    """Compile sources into out_dir at a Java level (language and class files)."""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cmd = ["javac", "-nowarn", "-proc:none", "-encoding", encoding, "-cp", classpath, "-d", str(out_dir),
           "-source", str(level), "-target", str(level), "-Xlint:-options"]
    rc, out, err, seconds = run_cmd(cfg, cmd + [str(s) for s in sources], timeout=300)
    ws.log_cost({"step": step, "iteration": iteration, "kind": "compile", "seconds": seconds, "ok": rc == 0})
    errors = "" if rc == 0 else _shorten(_by_file_name(err or out, sources))
    return {"ok": rc == 0, "errors": errors, "seconds": seconds}


def _by_file_name(text, sources):
    """Replace the full source paths in the javac output by the file names."""
    for source in sorted((str(s) for s in sources), key=len, reverse=True):
        text = text.replace(source, Path(source).name)
    return text


def class_hashes(classes_dir):
    base = Path(classes_dir)
    return {str(p.relative_to(base)).replace(os.sep, "/"): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(base.rglob("*.class"))}


def _shorten(text, limit=3000):
    text = "\n".join(line for line in text.splitlines() if not line.startswith("Note:"))
    return text if len(text) <= limit else text[:limit] + "\n... (truncated)"


_ASSERTION = ("java.lang.AssertionError", "org.junit.ComparisonFailure", "junit.framework.AssertionFailedError",
              "junit.framework.ComparisonFailure", "org.junit.internal.ArrayComparisonFailure")
_LISTED = re.compile(r"^There (?:was|were) (\d+) failures?:$")


def _failures(out):
    """Failures listed in the JUnit summary as (header, first line), in order."""
    lines = out.splitlines()
    start = next((i + 1 for i in range(len(lines) - 1)
                  if lines[i].startswith("Time: ") and _LISTED.match(lines[i + 1])), None)
    if start is None:
        return []
    found, at = [], start
    for k in range(1, int(_LISTED.match(lines[start]).group(1)) + 1):
        at = next((j for j in range(at + 1, len(lines)) if lines[j].startswith(f"{k}) ")), None)
        if at is None:
            break
        found.append((lines[at][len(f"{k}) "):].strip(), lines[at + 1].strip() if at + 1 < len(lines) else ""))
    return found


def run_junit(cfg, ws, step, classpath, test_class, methods, iteration=None, tag=None):
    cmd = ["java", "-Djava.awt.headless=true", "-cp", classpath, "org.junit.runner.JUnitCore", test_class]
    rc, out, err, seconds = run_cmd(cfg, cmd, timeout=cfg["test_timeout"])
    ws.log_cost({"step": step, "iteration": iteration, "kind": "test", "tag": tag, "seconds": seconds})
    if rc == -1:
        return {"results": {m: "timeout" for m in methods}, "messages": {}, "kinds": {}, "seconds": seconds}
    finished = re.search(r"^OK \(\d+ tests?\)|^Tests run: \d+", out, re.M)
    if not finished:
        message = _shorten(f"the run ended (exit code {rc}) before JUnit's summary\n" + out + err, 800)
        return {"results": {m: "error" for m in methods}, "messages": {m: message for m in methods},
                "kinds": {}, "seconds": seconds}
    results, messages, kinds = {m: "pass" for m in methods}, {}, {}
    by_header = {f"{m}({test_class})": m for m in methods}
    class_failure = None
    for header, line in _failures(out):
        m = by_header.get(header)
        if m is None:
            class_failure = class_failure or f"the class as a whole failed ({header}): {line}"[:300]
        elif m not in messages:
            results[m], messages[m] = "fail", line[:300]
            kinds[m] = "assertion" if line.startswith(_ASSERTION) else "exception"
    for m in methods:
        if class_failure and m not in messages:
            results[m], messages[m] = "error", class_failure
    return {"results": results, "messages": messages, "kinds": kinds, "seconds": seconds}
