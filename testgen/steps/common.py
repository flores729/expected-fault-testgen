"""Helpers shared by the steps."""
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import d4j, javasrc
from ..util import CutAnswer, NoAnswer, StepError, extract_code, extract_json, numbered

MAX_METHOD_SIGNATURES = 60
MAX_CONTEXT_CHARS = 70000
MAX_INITIALIZER_CHARS = 3000
MAX_FIELD_CHARS = 300
DROP_ORDER = ("package", "construction examples", "type", "class members", "similar methods",
              "inherited declaration", "constants", "fields of other classes", "object state", "called methods of other classes",
              "called methods of the same class", "callers")


def _clip_field(declaration):
    if len(declaration) <= MAX_FIELD_CHARS:
        return declaration
    return (declaration[:MAX_FIELD_CHARS].rstrip()
            + f" ... (initializer shortened; {len(declaration)} characters in the source)")


def _static_initializer(constant):
    block = constant.get("static_initializer")
    if not block:
        return ""
    if len(block) > MAX_INITIALIZER_CHARS:
        block = (block[:MAX_INITIALIZER_CHARS].rstrip()
                 + f"\n... (static block shortened; {len(block)} characters in the source)")
    return "\n  filled in a static block of the class:\n```java\n" + block + "\n```"


@dataclass
class Ctx:
    ws: object
    cfg: dict
    llm: object
    task: dict
    root: Path
    iteration: int = None
    siblings: list = None
    _fixed: dict = field(default=None, repr=False)

    def fixed(self):
        """Folder, source root and class path of the fixed version (checked out on first use)."""
        if self._fixed is None:
            path = d4j.checkout(self.cfg, self.task["bug"], "f")
            self._fixed = d4j.info(self.cfg, path)
        return self._fixed


def test_class_name(task, iteration=0):
    short_class = [p for p in task["class"].split(".")[-1].split("$") if p][-1]
    method = re.sub(r"\W", "", task["method"]) or "init"
    return f"{short_class}_{method}_GenTest" + (f"_r{iteration}" if iteration else "")


def classes_of_round(tests):
    """[{test_class, test_file, classes_dir, methods}] of a round, kept classes first."""
    own = [{"test_class": tests["test_class"], "test_file": tests["test_file"], "classes_dir": tests["classes_dir"],
            "methods": [m["name"] for m in tests["methods"]]}] if tests["compile_ok"] and tests["methods"] else []
    return [dict(c) for c in tests.get("kept", [])] + own


def tests_of_round(tests):
    return [m for c in tests.get("kept", []) for m in c["methods"]] + [m["name"] for m in tests["methods"]]


def select_tests(classes, names):
    """Keep only the named tests; a class left without a test is dropped."""
    wanted = set(names)
    picked = [dict(c, methods=[m for m in c["methods"] if m in wanted]) for c in classes]
    return [c for c in picked if c["methods"]]


def kept_tests(tests, judgement):
    return select_tests(classes_of_round(tests), judgement["valid_tests"])


def kept_source(ws, kept):
    blocks = []
    for c in kept:
        source, _ = javasrc.read_text(ws.dir / c["test_file"])
        source = javasrc.remove_methods(source, [m for m in javasrc.list_test_methods(source) if m not in c["methods"]])
        blocks.append("```java\n" + source.rstrip() + "\n```")
    return "\n\n".join(blocks)


def build_classes(ctx, step, classes, folder, iteration=None):
    sources, written = [], []
    for c in classes:
        source, _ = javasrc.read_text(ctx.ws.dir / c["test_file"])
        source = javasrc.remove_methods(source, [m for m in javasrc.list_test_methods(source) if m not in c["methods"]])
        package_path = c["test_class"].rsplit(".", 1)[0].replace(".", "/") if "." in c["test_class"] else ""
        target = folder / "src" / package_path / (c["test_class"].split(".")[-1] + ".java")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
        sources.append(target)
        written.append({"test_class": c["test_class"], "test_file": rel(ctx.ws, target),
                        "methods": javasrc.list_test_methods(source)})
    level = ctx.fixed()["tests_level"]
    result = d4j.javac(ctx.cfg, ctx.ws, step, sources, ctx.fixed()["cp_test"], folder / "classes", level,
                       iteration=iteration)
    return ({"classes": written, "classes_dir": rel(ctx.ws, folder / "classes"), "compile_ok": result["ok"],
             "java_level": level}, result["errors"])


def fault_lists(ws, step, key):
    """Fault lists of step 4 or step 7 as (round, items); round is None for the list made before the rounds."""
    return [(None, ws.read(step)[key])] + [(it, ws.read(step, it)[key]) for it in ws.iterations(step)]


def expected_faults(ws):
    return [f for _, items in fault_lists(ws, "04_faults", "faults") for f in items]


def seeded_faults(ws):
    return [f for _, items in fault_lists(ws, "07_faults_code", "faults_code") for f in items]


def change(original, changed):
    """Lines removed (-) and added (+) by a rewrite of a method."""
    old, new = (text.rstrip("\n").split("\n") for text in (original, changed))
    blocks = difflib.SequenceMatcher(None, [x.strip() for x in old], [x.strip() for x in new], autojunk=False)
    return [line for tag, i1, i2, j1, j2 in blocks.get_opcodes() if tag != "equal"
            for line in ["- " + x for x in old[i1:i2]] + ["+ " + x for x in new[j1:j2]]]


def _java(sources):
    return "```java\n" + "\n\n".join(sources) + "\n```"


def _with_sources(items, title_with, title_without):
    """Sources where the parser kept them, declarations only for the rest."""
    parts = []

    def owner(i):
        if i.get("signature"):
            return f'// {i["signature"]}\n'
        return f'// in {i["declared_in"]}\n' if i.get("declared_in") else ""

    shown = [owner(i) + i["source"] for i in items if i.get("source")]
    if shown:
        parts.append(title_with + "\n" + _java(shown))
    rest = [i["declaration"] + (f'   (in {i["declared_in"]})' if i.get("declared_in") else "")
            for i in items if not i.get("source")]
    if rest:
        parts.append(title_without + "\n" + "\n".join("- " + d for d in rest))
    return "\n\n".join(parts)


def context_sections(context):
    """Context of a method as (section name, text) pairs."""
    focal, cls = context["focal"], context["class"]
    sections = []

    head = [f'## Method under test: {cls["package"]}.{cls["name"]} :: {focal["declaration"]}',
            f'File {focal["file"]}, lines {focal["start_line"]}-{focal["end_line"]}.']
    if focal.get("javadoc"):
        head.append("```java\n" + focal["javadoc"] + "\n```")
    head.append("```java\n" + numbered(focal["source"], focal["start_line"]) + "\n```")
    sections.append(("method", "\n\n".join(head)))

    reached = list(context.get("callee_sources") or []) + list(context.get("callees_declared") or [])
    if reached:
        sections.append(("called methods of the same class", _with_sources(
            reached, "## Methods of the same class reached from the method under test (up to two calls deep)",
            "Also reached (declaration only):")))
    if context.get("constants"):
        sections.append(("constants", "## Constants used\n" + "\n".join(
            f'- {_clip_field(c["declaration"])}   (in {c["from"]})' + _static_initializer(c)
            for c in context["constants"])))
    if context.get("external_callees"):
        sections.append(("called methods of other classes", _with_sources(
            context["external_callees"],
            "## Methods and constructors of other project classes that the method under test calls",
            "Also called (declaration only):")))

    if context.get("other_fields"):
        sections.append(("fields of other classes", "## Fields of other project classes the method under test uses\n"
                         + "\n".join(f'- {_clip_field(f["declaration"])}   (in {f["declared_in"]})'
                                     for f in context["other_fields"])))

    if context.get("fields_used"):
        text = ("## Object state the method under test depends on\n"
                "Fields read or written by the method (or by the methods above): " + ", ".join(context["fields_used"]) + ".")
        if context.get("inherited_fields"):
            text += "\nOf these, declared in the classes this class extends:\n" + "\n".join(
                f'- {_clip_field(f["declaration"])}   (in {f["declared_in"]})' for f in context["inherited_fields"])
        writers = context.get("state_writers") or []
        if writers:
            text += "\n\n" + _with_sources(
                writers,
                "Constructors and public methods that set or change these fields, directly or through another "
                "method (a test uses them to prepare the state):",
                "Other constructors and methods that change these fields:")
        sections.append(("object state", text))

    contracts = (context.get("hierarchy") or {}).get("overridden_declarations") or []
    if contracts:
        lines = ["## Declarations in super types that the method under test implements or overrides"]
        for c in contracts:
            lines.append(f'In {c["declared_in"]}:\n```java\n' + (c["javadoc"] + "\n" if c["javadoc"] else "")
                         + c["declaration"] + ";\n```")
        sections.append(("inherited declaration", "\n\n".join(lines)))

    related = []
    if context.get("overloads"):
        related.append(_with_sources(context["overloads"], "## Other methods of the same name",
                                     "More methods of the same name:"))
    if context.get("siblings"):
        related.append(_with_sources(context["siblings"],
                                     "## Methods of the class with the same parameters and a similar name",
                                     "More similar methods:"))
    if related:
        sections.append(("similar methods", "\n\n".join(related)))

    members = [f'## Class {cls["name"]} ({cls["kind"]}, package {cls["package"]})']
    supers = (context.get("hierarchy") or {}).get("super_types") or []
    if supers:
        members.append("Extends or implements: " + ", ".join(supers))
    if cls["constructors"]:
        members.append("Constructors:\n" + "\n".join("- " + c for c in cls["constructors"]))
    else:
        members.append("Constructors: none declared (default constructor).")
    if cls["fields"]:
        members.append("Fields:\n" + "\n".join("- " + _clip_field(f) for f in cls["fields"]))
    methods = cls["methods"][:MAX_METHOD_SIGNATURES]
    more = len(cls["methods"]) - len(methods)
    members.append("Methods (signatures):\n" + "\n".join("- " + m for m in methods)
                   + (f"\n- ... and {more} more" if more > 0 else ""))
    sections.append(("class members", "\n\n".join(members)))

    for t in context.get("types") or []:
        lines = [f'## Type {t["package"]}.{t["name"]} ({t["kind"]}), used as a parameter or result']
        if t["constructors"]:
            lines.append("Constructors:\n" + "\n".join("- " + c for c in t["constructors"]))
        if t["methods"]:
            extra = t.get("methods_not_shown", 0)
            lines.append("Public methods:\n" + "\n".join("- " + m for m in t["methods"])
                         + (f"\n- ... and {extra} more" if extra else ""))
        sections.append((f'type {t["name"]}', "\n".join(lines)))

    if context.get("type_headers"):
        sections.append(("type headers", "## Other project types the method under test names\n" + "\n".join(
            f'- {_clip_field(t["declaration"])}   ({t["name"]})' for t in context["type_headers"])))

    if context.get("construction_examples"):
        lines = ["## How production code creates objects of the class"]
        for e in context["construction_examples"]:
            lines.append(f'- {e["file"]}:{e["line"]}\n```java\n{e["snippet"]}\n```')
        sections.append(("construction examples", "\n".join(lines)))

    callers = context["callers"]
    if callers:
        lines = [f'## Code that calls the method under test '
                 f'({context["callers_total"]} call sites in the production code, {len(callers)} shown)']
        for c in callers:
            where = f'{c["file"]}:{c["line"]}' + (f' in {c["enclosing"]}' if c["enclosing"] else "")
            notes = [f'the result is: {c["usage"]}'] if c.get("usage") else []
            if c.get("in_try"):
                notes.append("exceptions caught around the call: " + ", ".join(c["in_try"]))
            if not c.get("resolved", False):
                notes.append("matched by name only; it may call another method of the same name")
            lines.append(f"- {where} ({'; '.join(notes)})\n```java\n{c['snippet']}\n```")
        sections.append(("callers", "\n\n".join(lines)))
    else:
        sections.append(("callers", "## Code that calls the method under test\n"
                                    "No call site was found in the production code of the project."))

    if context.get("package_classes"):
        sections.append(("package", f'## Other classes of package {cls["package"]}\n'
                                    + ", ".join(n for n in context["package_classes"] if n != cls["name"])))
    return sections


METHOD_LEVEL = ("method", "called methods of the same class", "constants", "called methods of other classes")


def context_block(context, level="full"):
    """Context text of a prompt; sections are left out in DROP_ORDER until it fits MAX_CONTEXT_CHARS."""
    sections = context_sections(context)
    if level == "method":
        sections = [s for s in sections if s[0] in METHOD_LEVEL]
    kept = list(sections)
    for kind in DROP_ORDER:
        if sum(len(text) for _, text in kept) <= MAX_CONTEXT_CHARS:
            break
        kept = [s for s in kept if not (s[0] == kind or s[0].startswith(kind + " "))]
    text = "\n\n".join(t for _, t in kept)
    left_out = [name for name, _ in sections if (name, _) not in kept]
    if left_out:
        text += "\n\n(Left out to keep the prompt short: " + ", ".join(left_out) + ".)"
    return text


AGAIN_NOTE = """

## Your answers to this question so far
{answers}

Answer again, {how}, in the form given above."""


def cut_problem(error):
    return f"{error} before it ended. Keep any reasoning short and answer with what the form asks for only."


def truncated(answer, limit):
    answer = answer.strip()
    if len(answer) <= limit:
        return answer or "(no text came)"
    half = limit // 2
    return (f"{answer[:half]}\n... ({len(answer) - 2 * half} characters of the answer are left out here) ...\n"
            f"{answer[len(answer) - half:]}")


def again_text(ctx, prompt, history, how):
    limit = ctx.cfg.get("max_answer_shown", 12000)
    answers = "\n\n".join(f"### Answer {n}\n{truncated(answer, limit)}\n\n{wrong}"
                          for n, (answer, wrong) in enumerate(history, 1))
    return prompt + AGAIN_NOTE.format(answers=answers, how=how)


def code_answer(ctx, prompt_id, prompt, step, iteration=None, tag=None):
    text, cuts, history = prompt, [], []
    for attempt in range(ctx.cfg.get("max_format_retry", 2) + 1):
        try:
            return extract_code(ctx.llm.ask(ctx.ws, prompt_id, text, step, iteration=iteration,
                                            tag=_tagged(tag, f"f{attempt}" if attempt else "")))
        except CutAnswer as e:
            cuts.append(str(e))
            history.append((e.answer, f"It could not be used: {cut_problem(e)}"))
            text = again_text(ctx, prompt, history, "with the code only")
    raise NoAnswer(f"{prompt_id}: no usable answer after {len(cuts)} tries; {cuts[-1]}")


def rejected_lines(rejected, key):
    return [f"not used: {key} {(r['item'].get(key) if isinstance(r['item'], dict) else r['item'])!r}: {r['reason']}"
            for r in rejected]


def _tagged(tag, suffix):
    return f"{tag}.{suffix}" if tag and suffix else (tag or suffix or None)


def _checked(check, answer):
    try:
        return check(extract_json(answer))
    except StepError as e:
        return None, str(e)
    except (AttributeError, TypeError, KeyError) as e:
        return None, f"the JSON does not have the required form ({type(e).__name__})"


def ask_structured(ctx, prompt_id, prompt, step, check, iteration=None, tag=None, short=None):
    """Ask the model for a JSON answer and check it with check(data) -> (result, problem)."""
    problems, history = [], []
    text = prompt
    for attempt in range(ctx.cfg.get("max_format_retry", 2) + 1):
        try:
            answer = ctx.llm.ask(ctx.ws, prompt_id, text, step, iteration=iteration,
                                 tag=_tagged(tag, f"f{attempt}" if attempt else ""))
        except CutAnswer as e:
            answer, result, problem = e.answer, None, cut_problem(e)
        else:
            result, problem = _checked(check, answer)
        if problem is None:
            break
        problems.append(problem)
        history.append((answer, f"It could not be used: {problem}"))
        text = again_text(ctx, prompt, history, "with JSON only")
    else:
        raise NoAnswer(f"{prompt_id}: no usable answer after {len(problems)} tries; last problem: {problems[-1]}")
    if short is None:
        return result, problems

    asked_again = []
    for n in range(1, ctx.cfg.get("max_reask", 0) + 1):
        missing, why = short(result)
        if not missing:
            break
        history.append((answer, "It is incomplete:\n" + "\n".join(f"- {line}" for line in why)))
        text = again_text(ctx, prompt, history, "in full, with JSON only")
        try:
            new = ctx.llm.ask(ctx.ws, prompt_id, text, step, iteration=iteration, tag=_tagged(tag, f"s{n}"))
        except NoAnswer as e:
            again, problem = None, (cut_problem(e) if isinstance(e, CutAnswer) else str(e))
        else:
            again, problem = _checked(check, new)
        missing_again = None if problem else short(again)[0]
        better = problem is None and missing_again < missing
        asked_again.append({"missing": missing, "why": why, "missing_in_new_answer": missing_again,
                            "problem_of_new_answer": problem, "new_answer_kept": better})
        if not better:
            break
        result, answer = again, new
    result["asked_again"] = asked_again
    return result, problems


def ask_code(ctx, prompt_id, prompt, step, verdict, again, iteration=None, tag=None):
    """Ask the model for code; code that verdict() rejects goes back to the model with the reason."""
    limits = {True: ctx.cfg["max_repair"], False: ctx.cfg.get("max_reask", 0)}
    code = code_answer(ctx, prompt_id, prompt, step, iteration=iteration, tag=tag)
    state, refusal = verdict(code)
    refused = []
    while refusal is not None:
        by_compiler = refusal[0] == "compile"
        if sum((kind == "compile") == by_compiler for kind, _ in refused) >= limits[by_compiler]:
            break
        refused.append(refusal)
        again_id, text = again(code, refusal[1])
        try:
            code_again = code_answer(ctx, again_id, text, step, iteration=iteration, tag=_tagged(tag, f"a{len(refused)}"))
        except NoAnswer:
            break
        code = code_again
        state, refusal = verdict(code)
    return code, state, refused


def join_cp(*parts):
    return ":".join(str(p) for p in parts if p)


def rel(ws, path):
    return str(Path(path).relative_to(ws.dir)).replace("\\", "/")
