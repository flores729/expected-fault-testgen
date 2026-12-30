"""Step 7, Seed Faults (model + javac)."""
from pathlib import Path

from .. import d4j, javasrc
from ..util import NoAnswer, StepError, render
from .common import ask_code, change, context_block, expected_faults, rel, seeded_faults

STEP, INPUTS, PROMPT = "07_faults_code", ["01_context", "04_faults"], "fault_code"
PROMPT_REPAIR = "fault_code_repair"


def header(method_source):
    """Declaration of a method (text before its body), without comments and white space."""
    return javasrc.normalize(method_source.split("{", 1)[0])


def changed_lines(original, changed):
    """Number of lines of the method that the rewrite touched."""
    lines = change(original, changed)
    return max(sum(d.startswith("- ") for d in lines), sum(d.startswith("+ ") for d in lines))


def compile_variant(ctx, base, context, method_source, iteration=None):
    """Put method_source in place of the focal method."""
    focal = context["focal"]
    text, encoding = javasrc.read_text(Path(context["src_root"]) / focal["file"])
    changed = javasrc.replace_lines(text, focal["start_line"], focal["end_line"], method_source)
    source_file = javasrc.write_overlay(base / "src", focal["file"], changed, encoding)
    result = d4j.javac(ctx.cfg, ctx.ws, STEP, [source_file], ctx.fixed()["cp_test"], base / "classes",
                       d4j.build_level(ctx.fixed(), focal["file"]), encoding=encoding, iteration=iteration)
    result["hashes"] = d4j.class_hashes(base / "classes") if result["ok"] else {}
    return result


def original_hashes(ctx, context):
    base = ctx.ws.subdir("07_faults_code", "_original")
    result = compile_variant(ctx, base, context, context["focal"]["source"])
    if not result["ok"]:
        raise StepError("the original source file does not compile on its own: " + result["errors"][:300])
    return result["hashes"]


def judge_variant(code, original, result, reference, seen):
    """Check a rewritten method against the original and the earlier faults."""
    same_text = javasrc.normalize(code) == javasrc.normalize(original)
    signature_changed = header(code) != header(original)
    equivalent = result["ok"] and result["hashes"] == reference
    classes = tuple(sorted(result["hashes"].items())) if result["ok"] else None
    duplicate_of = seen.get(classes) if classes and not equivalent else None
    return {
        "compile_ok": result["ok"],
        "same_as_original": same_text,
        "signature_changed": signature_changed,
        "equivalent_bytecode": equivalent,
        "duplicate_of": duplicate_of,
        "usable": result["ok"] and not same_text and not signature_changed and not equivalent and duplicate_of is None,
        "errors": result["errors"],
        "classes": classes,
    }


def refusal(state, written):
    """(kind, reason for the model) of a rewritten method that cannot be used; None when it can."""
    if not state["compile_ok"]:
        return "compile", "It does not compile. Compiler output:\n" + state["errors"]
    if state["signature_changed"]:
        return "check", "Its declaration differs from the original. The change must stay inside the method body."
    if state["same_as_original"] or state["equivalent_bytecode"]:
        return "check", ("It compiles to the same classes as the original method, so it behaves like the original: "
                         "the wrong behaviour is not in it.")
    if state["duplicate_of"]:
        others = "\n".join(f"[{fid}] {behaviour}\n" + "\n".join(lines) for fid, (behaviour, lines) in written.items())
        return "check", ("It is the same change as the method already written for another wrong behaviour "
                         f"([{state['duplicate_of']}] below): both compile to the same classes. "
                         "If the wrong behaviour above can only be shown by that same change, answer with the same "
                         "method again. Otherwise write the change that shows it; it must behave differently from "
                         "every change already written, not only look different.\n"
                         "Changes already written (lines taken out -, lines put in +):\n" + others)
    return None


def run(ctx):
    context = ctx.ws.read("01_context")
    it = ctx.iteration
    faults = ctx.ws.read("04_faults", it)["faults"]
    focal = context["focal"]
    block = context_block(context, level="method")
    before = [f for f in seeded_faults(ctx.ws) if f["usable"]] if it is not None else []
    reference = ctx.ws.read(STEP)["original_hashes"] if it is not None else original_hashes(ctx, context)
    behaviour = {f["id"]: f["wrong_behaviour"] for f in expected_faults(ctx.ws)}
    seen = {tuple(sorted(d4j.class_hashes(ctx.ws.dir / f["classes_dir"]).items())): f["fault_id"] for f in before}
    written = {f["fault_id"]: (behaviour[f["fault_id"]], change(focal["source"], f["method_source"])) for f in before}
    out = []
    for fault in faults:
        fid = fault["id"]
        base = ctx.ws.subdir("07_faults_code", fid)

        def verdict(code, base=base):
            state = judge_variant(code, focal["source"], compile_variant(ctx, base, context, code, iteration=it),
                                  reference, seen)
            return state, refusal(state, written)

        def again(code, reason, fault=fault):
            return PROMPT_REPAIR, render(PROMPT_REPAIR, wrong_behaviour=fault["wrong_behaviour"], reason=reason,
                                         code=code, method=focal["source"], context=block)

        no_answer = None
        try:
            prompt = render(PROMPT, wrong_behaviour=fault["wrong_behaviour"], method=focal["source"], context=block)
            code, state, refused = ask_code(ctx, PROMPT, prompt, STEP, verdict, again, iteration=it, tag=fid)
        except NoAnswer as e:
            no_answer = str(e)
            code, refused = "", []
            state = {"compile_ok": False, "same_as_original": False, "signature_changed": False,
                     "equivalent_bytecode": False, "duplicate_of": None, "usable": False, "errors": no_answer}

        if state["usable"]:
            seen[state["classes"]] = fid
            written[fid] = (fault["wrong_behaviour"], change(focal["source"], code))
        out.append({
            "fault_id": fid,
            "method_source": code,
            "classes_dir": rel(ctx.ws, base / "classes"),
            "compile_ok": state["compile_ok"],
            "same_as_original": state["same_as_original"],
            "signature_changed": state["signature_changed"],
            "equivalent_bytecode": state["equivalent_bytecode"],
            "duplicate_of": state["duplicate_of"],
            "changed_lines": changed_lines(focal["source"], code) if code else 0,
            "usable": state["usable"],
            "no_answer": no_answer,
            "repair_attempts": len(refused),
            "refused": [{"kind": kind, "reason": reason[:300]} for kind, reason in refused],
            "errors": state["errors"],
        })
    return {"faults_code": out, "original_hashes": reference}
