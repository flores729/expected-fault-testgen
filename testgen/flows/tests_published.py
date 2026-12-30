"""Step 6 for the reimplementation of Zhao et al. (model + javac)."""
import re
from pathlib import Path

from .. import d4j, javasrc
from ..steps import s06_implement_tests as s06
from ..steps.common import rel, test_class_name
from ..util import NoAnswer, render

STEP, INPUTS, PROMPT = s06.STEP, ["01_context"], "tests_published"

FIXED_IMPORTS = [f"import {name};" for name in (
    "org.junit.Test", "org.junit.Assert", "org.junit.Before", "org.junit.After", "static org.junit.Assert.*",
    "org.junit.Ignore", "org.junit.BeforeClass", "org.junit.AfterClass", "org.junit.runner.RunWith",
    "org.junit.runners.JUnit4", "org.junit.Rule", "org.junit.rules.ExpectedException", "static org.mockito.Mockito.*",
    "org.mockito.Mockito", "static org.hamcrest.MatcherAssert.assertThat", "static org.hamcrest.Matchers.*",
    "java.text.SimpleDateFormat", "java.io.*", "java.lang.*", "java.util.*", "java.time.*", "java.math.*", "java.net.*",
    "java.security.*", "java.nio.file.Files", "java.nio.file.Path")]
_IMPORT = re.compile(r"^[ \t]*import\s+(?:static\s+)?[\w.]+(?:\.\*)?\s*;", re.M)
_TYPE = re.compile(r"\b(?:class|interface|enum)\s+\w+")
_ASIDE = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*.*?\*/', re.S)
_MODIFIERS = r"(?:(?:public|protected|private|static|final|abstract|synchronized|native|default|strictfp)\s+)*"


def _split(text):
    """Split a parameter list at its top-level commas."""
    items, depth, item = [], 0, ""
    for c in text:
        depth += (c in "<([") - (c in ">)]")
        if c == "," and not depth:
            items.append(item)
            item = ""
        else:
            item += c
    return [i.strip() for i in items + [item] if i.strip()]


def _full_name(item):
    """java.lang#String -> java.lang.String"""
    item = re.sub(r"\.\.#?$", "...", item)
    package, _, name = item.partition("#")
    name = re.sub(r"\bfinal\s+", "", name or package).strip().replace("#", ".")
    return f"{package}.{name}" if package and name[:1].isupper() else name


def prompt_fields(task, context):
    """Prompt fields, with the headings of the replication package of Zhao et al."""
    signature, focal, cls = task["signature"], context["focal"], context["class"]
    name = signature.split("#", 2)[2].split("(")[0]
    types = [_full_name(t) for t in _split(signature[signature.index("(") + 1:signature.rindex(")")])]
    head, inside = re.split(r"\b" + re.escape(name) + r"\s*\(", focal["declaration"], maxsplit=1)
    depth, end = 1, 0
    while depth:
        depth += (inside[end] == "(") - (inside[end] == ")")
        end += 1
    names = [re.findall(r"\w+", p)[-1] for p in _split(inside[:end - 1])]
    returns = re.sub(r"^" + _MODIFIERS + r"(?:<.*>\s+)?", "", re.sub(r"@\w+(?:\([^)]*\))?\s*", "", head).strip()).strip()

    def ctors_of(texts):
        named = set(re.findall(r"\w+", " ".join(texts)))
        return [c + ";" for t in context["types"] if t["name"] in named for c in t["constructors"]]

    constructors = [c + ";" for c in cls["constructors"]]
    others = [m + ";" for m in cls["methods"] if m != focal["declaration"]]
    sections = [("The parameter of the method:", names), ("The parameters come from:", types),
                ("The constructor of the class to which the parameters of the method belong:", ctors_of(types)),
                ("The return type of the method:", [returns] if returns else []),
                ("The constructor of the class to which the return type of the method belong:", ctors_of([returns])),
                ("The method belongs to the class:", [".".join(signature.split("#")[:2])]),
                ("Constructor:", constructors), ("Fields", cls["fields"]), ("Other methods", constructors + others)]
    details = "".join(f"\n// {heading}\n" + "\n".join(lines) + "\n" for heading, lines in sections if lines)
    return {"method": focal["source"].strip(), "signature": signature, "name": name, "details": details}


def code_block(task, context):
    """The code block of the prompt (also used by c0)."""
    text = render(PROMPT, **prompt_fields(task, context))
    return text[text.index("```"):text.rindex("```") + 3]


def declarations(text):
    """Split a class body (or a file without package and imports) into its declarations."""
    out, start, i, depth, value = [], 0, 0, 0, False
    while i < len(text):
        c = text[i]
        if c in "\"'":
            i += 1
            while i < len(text) and text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i) if "\n" in text[i:] else len(text)
        elif text.startswith("/*", i):
            i = text.find("*/", i) + 1 if "*/" in text[i:] else len(text)
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == "=" and not depth:
            value = True
        elif c == "{" and not depth:
            i = javasrc.matching_brace(text, i)
            if i < 0:
                break
        if depth == 0 and i < len(text) and (text[i] == ";" or text[i] == "}" and not value):
            out.append(text[start:i + 1].strip("\n"))
            start, value = i + 1, False
        i += 1
    return [p for p in out if p.strip(" \n;")]


def _type_body(piece):
    """Start and end of the body of a type declaration, or None."""
    plain, depth = _ASIDE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), piece), 0
    for i, c in enumerate(plain):
        depth += (c == "(") - (c == ")")
        if c in "{;" and not depth:
            return (i + 1, javasrc.matching_brace(piece, i)) if c == "{" and _TYPE.search(plain[:i]) else None
    return None


def read_answer(answer):
    """Return (imports, members, other classes) from the code blocks of an answer."""
    imports, members, classes = [], [], []
    for code in re.findall(r"```(?:java)?[ \t]*\n(.*?)```", answer, re.S) or [answer]:
        code = code.replace("\r", "")
        imports += [re.sub(r"\s+", " ", i.strip()) for i in _IMPORT.findall(code)]
        for piece in declarations(_IMPORT.sub("", re.sub(r"^[ \t]*package\s+[\w.]+\s*;", "", code, flags=re.M))):
            body = _type_body(piece)
            if not body:
                members.append(piece)
            elif "@Test" in piece:
                members += declarations(piece[body[0]:body[1]])
            else:
                classes.append(re.sub(r"\bpublic\s+(?=(?:\w+\s+)*(?:class|interface|enum)\b)", "", piece, count=1))
    return list(dict.fromkeys(imports)), members, classes


def project_imports(src_root, package, words):
    """Imports for the project classes named in the code (classes of the same package excluded)."""
    found = {}
    for f in sorted(Path(src_root).rglob("*.java")):
        if f.stem in words:
            found.setdefault(f.stem, []).append(".".join(f.relative_to(src_root).parent.parts))
    return [f"import {p}.{name};" for name, packages in sorted(found.items()) if package not in packages for p in packages if p]


def imported_names(imports):
    return {i.rstrip("; ").split(".")[-1] for i in imports} - {"*"}


def new_imports(imports, before):
    """Drop the imports whose class name is already imported."""
    out = []
    for i in imports:
        if i not in before + out and not imported_names([i]) & imported_names(before + out):
            out.append(i)
    return out


def compile_by_deleting(package_line, parts, header, compile_code, is_test):
    """Compile the class, deleting the parts with compile errors."""
    deleted = []
    while True:
        code, spans, line = package_line, [], 1 + package_line.count("\n")
        for n, (kind, text) in enumerate(parts):
            if kind != "import" and (n == 0 or parts[n - 1][0] == "import"):
                code += header
                line += header.count("\n")
            closed = "}\n" if kind == "class" and parts[n - 1][0] != "class" else ""
            code += closed + text + "\n"
            line += closed.count("\n")
            spans.append((line, line + text.count("\n")))
            line += text.count("\n") + 1
        code += "" if any(kind == "class" for kind, _ in parts) else "}\n"
        if not any(is_test(text) for kind, text in parts if kind == "member"):
            return None, {"ok": False, "errors": "no test is left"}, deleted
        result = compile_code(code)
        if result["ok"]:
            return code, result, deleted
        wrong = {n for n, (first, last) in enumerate(spans) if any(first <= at <= last for at in result["lines"])}
        if not wrong:
            return None, result, deleted
        deleted += [parts[n] for n in sorted(wrong)]
        parts = [p for n, p in enumerate(parts) if n not in wrong]


def run(ctx):
    context, it = ctx.ws.read("01_context"), ctx.iteration
    package, name = context["class"]["package"], test_class_name(ctx.task, it)
    base = ctx.ws.subdir("06_tests", f"r{it}")
    source_file = base / "src" / package.replace(".", "/") / f"{name}.java"
    source_file.parent.mkdir(parents=True, exist_ok=True)
    classes = base / "classes"

    def compile_code(code):
        source_file.write_text(code, encoding="utf-8")
        result = d4j.javac(ctx.cfg, ctx.ws, STEP, [source_file], ctx.fixed()["cp_test"], classes, ctx.fixed()["tests_level"],
                           iteration=it)
        at = re.findall(r"^" + re.escape(source_file.name) + r":(\d+): error", result["errors"], re.M)
        return {**result, "lines": {int(n) for n in at}}

    is_test = lambda text: bool(javasrc.list_test_methods(text))
    no_answer, code, result, written, deleted = None, None, {"ok": False, "errors": ""}, [], []
    try:
        answer = ctx.llm.ask(ctx.ws, PROMPT, render(PROMPT, **prompt_fields(ctx.task, context)), STEP, iteration=it)
    except NoAnswer as e:
        no_answer = result["errors"] = str(e)
    else:
        answer_imports, members, others = read_answer(answer)
        written = [t for m in members for t in javasrc.list_test_methods(m)]
        words = set(re.findall(r"\b[A-Z]\w*", "\n".join(members + others)))
        imports = answer_imports
        for more in ([f'import {ctx.task["class"].replace("$", ".")};'], context["imports"], FIXED_IMPORTS,
                     project_imports(context["src_root"], package, words)):
            imports = imports + new_imports(more, imports)
        code, result, deleted = compile_by_deleting(
            f"package {package};\n" if package else "",
            [("import", i) for i in imports] + [("member", m) for m in members] + [("class", c) for c in others],
            f"public class {name} {{\n", compile_code, is_test)
    return {
        "test_class": f"{package}.{name}" if package else name,
        "test_file": rel(ctx.ws, source_file),
        "classes_dir": rel(ctx.ws, classes),
        "methods": [{"name": m} for m in javasrc.list_test_methods(code or "")],
        "tests_asked": None,
        "tests_written": written,
        "deleted": [{"kind": kind, "text": text} for kind, text in deleted],
        "kept": [], "names_taken": [], "compile_ok": result["ok"], "no_answer": no_answer,
        "repair_attempts": 0, "value_repairs": 0, "tests_given_value_repair": [], "value_checks": [],
        "errors": result["errors"],
    }
