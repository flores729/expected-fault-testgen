"""Small helpers shared by the steps."""
import json
import re
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"


class StepError(Exception):
    """A step could not produce a usable result."""


class EndpointClosed(StepError):
    """The endpoint rejects the calls: HTTP 401, 402 or 403, or still rate limited after rate_limit_wait."""


class NoAnswer(StepError):
    """No usable answer from the model."""


class CutAnswer(NoAnswer):
    """The answer ended at max_tokens."""

    def __init__(self, message, answer=""):
        super().__init__(message)
        self.answer = answer


def render(prompt_id, **values):
    """Fill {{name}} placeholders of prompts/<prompt_id>.txt."""
    text = (PROMPT_DIR / f"{prompt_id}.txt").read_text(encoding="utf-8")
    missing = sorted(set(re.findall(r"\{\{(\w+)\}\}", text)) - set(values))
    if missing:
        raise StepError(f"prompt {prompt_id}: unfilled placeholders {missing}")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(values[m.group(1)]), text)


def escape_surrogates(value):
    """Escape lone surrogates so that the text can be written as UTF-8."""
    if isinstance(value, str):
        return re.sub("[\ud800-\udfff]", lambda m: "\\u%04x" % ord(m.group()), value)
    if isinstance(value, list):
        return [escape_surrogates(v) for v in value]
    if isinstance(value, dict):
        return {escape_surrogates(k): escape_surrogates(v) for k, v in value.items()}
    return value


def extract_json(answer):
    """Return the JSON object found in a model answer (fenced block or first {...})."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", answer, re.S)
    candidates = [m.group(1)] if m else []
    a, b = answer.find("{"), answer.rfind("}")
    if 0 <= a < b:
        candidates.append(answer[a:b + 1])
    unread = None
    for text in candidates:
        try:
            return escape_surrogates(json.loads(text))
        except json.JSONDecodeError as e:
            unread = unread or (text, e)
    if unread is None:
        raise StepError("no JSON object in the model answer")
    text, e = unread
    before, at = " ".join(text[:e.pos].split())[-60:], " ".join(text[e.pos:].split())[:60]
    raise StepError(f"the JSON object of the answer is not valid JSON ({e.msg}, line {e.lineno} of the object): "
                    f"after `{before}` comes `{at}`")


def extract_code(answer):
    """Return the Java code of a model answer (largest fenced block, or the whole answer)."""
    blocks = re.findall(r"```(?:java)?\s*\n(.*?)```", answer, re.S)
    code = max(blocks, key=len) if blocks else answer
    return code.strip() + "\n"


def numbered(source, first_line):
    """Prefix each line with its line number in the source file."""
    lines = source.splitlines()
    width = len(str(first_line + len(lines)))
    return "\n".join(f"{first_line + i:>{width}}  {line}" for i, line in enumerate(lines))


def as_json(value):
    return json.dumps(value, ensure_ascii=False, indent=2)
