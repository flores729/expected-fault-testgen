"""Text operations on Java sources."""
import re
from pathlib import Path


def read_text(path):
    """Return (text, encoding)."""
    data = Path(path).read_bytes()
    try:
        return data.decode("utf-8"), "UTF-8"
    except UnicodeDecodeError:
        return data.decode("iso-8859-1"), "ISO-8859-1"


def replace_lines(text, start_line, end_line, new_source):
    """Replace lines start_line..end_line (1-based, inclusive) with new_source."""
    lines = text.split("\n")
    new_lines = new_source.rstrip("\n").split("\n")
    return "\n".join(lines[:start_line - 1] + new_lines + lines[end_line:])


def write_overlay(overlay_src, relative_path, text, encoding):
    """Write a changed copy of a source file under overlay_src, keeping its package path."""
    target = Path(overlay_src) / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("iso-8859-1" if encoding == "ISO-8859-1" else "utf-8"))
    return target


def normalize(code):
    """Strip comments and whitespace (to compare two versions of a method)."""
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    return re.sub(r"\s+", "", code)


_STRING = r'"(?:[^"\\\n]|\\.)*"'
_ARGUMENTS = r"\((?:[^()\"]|" + _STRING + r"|\((?:[^()\"]|" + _STRING + r")*\))*\)"
_ANNOTATION = r"@\w+(?:\.\w+)*(?:[ \t]*" + _ARGUMENTS + r")?"
_BETWEEN = r"(?:\s+|//[^\n]*|/\*(?:[^*]|\*(?!/))*\*/)*"
_HEADER = re.compile(r"((?:" + _ANNOTATION + _BETWEEN + r")+)public\s+void\s+(\w+)\s*\(")
_IS_TEST = re.compile(r"@Test\b")


def _test_methods(source):
    return [(m.group(2), m.start(), m.end()) for m in _HEADER.finditer(source) if _IS_TEST.search(m.group(1))]


def list_test_methods(source):
    return [name for name, _, _ in _test_methods(source)]


def matching_brace(text, open_pos):
    """Index of the brace that closes the one at open_pos, skipping strings, chars and comments."""
    depth, i, n = 0, open_pos, len(text)
    while i < n:
        c = text[i]
        if c == '"' or c == "'":
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                return -1
        elif text.startswith("/*", i):
            i = text.find("*/", i) + 1
            if i <= 0:
                return -1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def remove_methods(source, names):
    """Remove the given @Test methods (first annotation to closing brace) from a test class."""
    for name in names:
        found = next(((start, header_end) for n, start, header_end in _test_methods(source) if n == name), None)
        if not found:
            continue
        start, header_end = found
        while start > 0 and source[start - 1] in " \t":
            start -= 1
        open_pos = source.find("{", header_end)
        close = matching_brace(source, open_pos)
        if open_pos < 0 or close < 0:
            continue
        end = close + 1
        while end < len(source) and source[end] in " \t":
            end += 1
        if end < len(source) and source[end] == "\n":
            end += 1
        source = source[:start] + source[end:]
    return source
