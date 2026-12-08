#!/usr/bin/env python3
"""Check a web package against the shared web-factoring standard.

Delivered by npomfret/agent-standards: its sync.py copies templates/web-factoring-check.py
to scripts/web-factoring-check.py in every repo that commits web-factoring.json at its
root. Edit the template there, never a copy. Everything project-specific is in
web-factoring.json.

The checker reads only <root>/web-factoring.json, finds the violations named in RULES,
and gates them against a committed baseline of counts per (file, rule) that may only
shrink. It uses Python's standard library alone, so it runs the same on every Mac and
CI agent with no install. TypeScript, TSX, JavaScript and CSS are read by purpose-built
tokenizers that understand comments, strings, template literals, regular expressions
(roughly) and JSX element, attribute and text context. They are not full parsers.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

CONFIG_FILE = "web-factoring.json"
DEFAULT_BASELINE = "web-factoring-baseline.json"
REPORT_FILE = "web-factoring-report.json"
BASELINE_VERSION = 1

RULES = {
    "design-literal": "raw colour, length, time or font-weight literal in a CSS declaration or inline style object outside the token layer",
    "token-fallback": "var(--x, fallback): the fallback hides a missing token",
    "undefined-token": "a var(--x) token or a class name that is used but defined nowhere",
    "raw-element": "raw <button>, <a>, <input>, <select>, <textarea> or <dialog> outside the primitives folder",
    "primitive-name": "a component named for a shared primitive (Card, Button, Modal, ...) declared outside the primitives folder",
    "icon-import": "an import of the icon library outside the icon module",
    "second-icon-library": "an import of a second icon library",
    "svg-markup": "inline <svg> markup outside the icon module",
    "emoji": "an emoji (Extended_Pictographic character) in source text outside the icon module",
    "direct-fetch": "fetch, XMLHttpRequest or a vendor SDK import outside the API client",
    "console": "console.* outside the logger",
    "storage": "localStorage or sessionStorage outside the storage module",
    "component-logic": "sorting, filtering, reducing, Intl, date arithmetic or a module-level literal constant in a component file",
    "copied-block": "a block of markup or CSS declarations that appears in two or more places",
    "unused-export": "an exported name that no file imports",
    "literal-text": "literal user-visible text outside the message catalogue (only when messages is set)",
    "concatenated-text": "user-visible text built by concatenation or a template literal (only when messages is set)",
    "dom-emulation": "a DOM emulation (jsdom, happy-dom) in a dependency, test configuration or test file",
    "test-locator": "a test locator by test id, id, class, tag or CSS/XPath selector",
    "allow-comment": "a web-factoring-allow comment with no reason or an unknown rule id",
}

# A copied block is a run of at least this many normalized tokens found in two or more
# places. Sixty is roughly five lines of JSX markup or a dozen CSS declarations: shorter
# runs match idiomatic boilerplate (hook preambles, prop spreads, a reset rule), while
# longer ones miss the small components and rule bodies that are copied most often.
MIN_COPY_TOKENS = 60

# Files above this size are generated or vendored; tokenizing them costs more than the
# signal they could give. Each skip is logged.
MAX_SOURCE_BYTES = 1_000_000

STYLING = ("css-modules", "tailwind", "plain-css")
PATH_LIST_KEYS = ("roots", "tests", "tokens", "apiClient", "logger", "storage", "messages", "exclude", "entries")
PATH_OR_LIST_KEYS = ("primitives", "icons")
CONFIG_KEYS = frozenset(PATH_LIST_KEYS + PATH_OR_LIST_KEYS + ("styling", "iconLibrary", "vendorSdks", "baseline", "trustedFrom"))
# Owners whose paths must exist: a typo there would silently exempt nothing or everything.
EXISTING_KEYS = ("roots", "tokens", "primitives", "icons", "apiClient", "logger", "storage", "messages")
DEFAULT_ICON_LIBRARY = "lucide-react"

KNOWN_ICON_LIBRARIES = (
    "lucide-react", "react-icons", "@heroicons/", "@fortawesome/", "@mui/icons-material",
    "@tabler/icons-react", "@phosphor-icons/", "phosphor-react", "@radix-ui/react-icons",
    "react-feather", "ionicons",
)
RAW_ELEMENTS = frozenset(("button", "a", "input", "select", "textarea", "dialog"))
PRIMITIVE_NAMES = frozenset((
    "Section", "Card", "Panel", "Button", "Tooltip", "Tabs", "Modal", "Dialog", "Popover", "Menu",
    "Select", "Input", "Checkbox", "Switch", "Badge", "Chip", "Table", "Toast", "Alert", "Spinner", "Icon",
))
VISIBLE_ATTRS = frozenset(("aria-label", "title", "placeholder", "alt"))
# Playwright page/frame methods whose first argument is a selector string.
PAGE_SELECTOR_METHODS = frozenset((
    "click", "dblclick", "fill", "check", "uncheck", "hover", "press", "type", "focus", "tap", "selectOption",
    "setInputFiles", "dispatchEvent", "isVisible", "isHidden", "isEnabled", "isDisabled", "isChecked",
    "isEditable", "textContent", "innerText", "innerHTML", "inputValue", "getAttribute", "dragAndDrop",
))
# Selector strings that name what a user perceives (text, role, label), or a Cypress alias.
RE_PERCEIVED_SELECTOR = re.compile(r"\s*(?:(?:text|role|internal:(?:role|text|label))=|@)")
LOGIC_METHODS = frozenset(("sort", "toSorted", "filter", "reduce"))
ARITHMETIC = frozenset(("+", "-", "*", "/", "%", "+=", "-=", "*=", "/=", "%="))
COMPARISONS = frozenset(("===", "!==", "==", "!=", "case", "in", "instanceof"))
# React appends px to a bare number on every style property except these.
UNITLESS_STYLE = frozenset((
    "animationIterationCount", "aspectRatio", "borderImageOutset", "borderImageSlice", "borderImageWidth",
    "boxFlex", "boxFlexGroup", "boxOrdinalGroup", "columnCount", "columns", "flex", "flexGrow", "flexPositive",
    "flexShrink", "flexNegative", "flexOrder", "gridArea", "gridRow", "gridRowEnd", "gridRowSpan", "gridRowStart",
    "gridColumn", "gridColumnEnd", "gridColumnSpan", "gridColumnStart", "fontWeight", "lineClamp", "lineHeight",
    "opacity", "order", "orphans", "scale", "tabSize", "widows", "zIndex", "zoom", "fillOpacity", "floodOpacity",
    "stopOpacity", "strokeDasharray", "strokeDashoffset", "strokeMiterlimit", "strokeOpacity", "strokeWidth",
))

JS_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
JSX_EXTENSIONS = (".tsx", ".jsx", ".js", ".mjs", ".cjs")  # .ts may hold <T>casts, so it never has JSX
SKIP_DIRS = frozenset(("node_modules", "tmp", "dist", "build", "coverage"))
TEST_CONFIG = re.compile(r"^(?:vitest|vite|jest)(?:\.[\w-]+)*\.(?:config|workspace)\.[cm]?[jt]sx?$|^jest\.config\.json$")

# Extended_Pictographic, transcribed from Unicode's emoji-data.txt, less the legal marks
# (c), (R) and TM, which are text-presentation characters in running text.
RE_EMOJI = re.compile(
    "[\u203c\u2049\u2139\u2194-\u2199↩-↪⌚-⌛⌨⎈⏏"
    "⏩-⏳⏸-⏺Ⓜ▪-▫▶◀◻-◾☀-★☇-☒"
    "☔-⚅⚐-✅✈-✒✔✖✝✡✨✳-✴❄❇"
    "❌❎❓-❕❗❣-❧➕-➗➡➰➿⤴-⤵"
    "⬅-⬇⬛-⬜⭐⭕〰〽㊗㊙"
    "\U0001f000-\U0001f0ff\U0001f10d-\U0001f10f\U0001f12f\U0001f16c-\U0001f171\U0001f17e-\U0001f17f"
    "\U0001f18e\U0001f191-\U0001f19a\U0001f1ad-\U0001f1e5\U0001f201-\U0001f20f\U0001f21a\U0001f22f"
    "\U0001f232-\U0001f23a\U0001f23c-\U0001f23f\U0001f249-\U0001f3fa\U0001f400-\U0001f53d"
    "\U0001f546-\U0001f64f\U0001f680-\U0001f6ff\U0001f774-\U0001f77f\U0001f7d5-\U0001f7ff"
    "\U0001f80c-\U0001f80f\U0001f848-\U0001f84f\U0001f85a-\U0001f85f\U0001f888-\U0001f88f"
    "\U0001f8ae-\U0001f8ff\U0001f90c-\U0001f93a\U0001f93c-\U0001f945\U0001f947-\U0001faff"
    "\U0001fc00-\U0001fffd]"
)
RE_ALLOW = re.compile(r"web-factoring-allow:[ \t]*([\w-]*)[ \t]*(.*)")
RE_LETTER = re.compile(r"[^\W\d_]")
RE_WORD = re.compile(r"[^\W\d_]{2,}")
RE_ENTITY = re.compile(r"&(?:[A-Za-z]+|#\d+|#x[0-9A-Fa-f]+);")


class ConfigError(Exception):
    """Invalid web-factoring.json or baseline: the run stops with exit 2."""


# --------------------------------------------------------------------------- paths


def is_glob(pattern):
    return "*" in pattern or "?" in pattern


def glob_regex(pattern):
    """`**` spans folders, `*` and `?` stay within one path segment."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


class PathSet:
    """Repo-relative files and folders (a folder covers everything below it) and globs."""

    def __init__(self, entries):
        self.prefixes = tuple(e for e in entries if not is_glob(e))
        self.patterns = tuple(glob_regex(e) for e in entries if is_glob(e))

    def __contains__(self, rel):
        for prefix in self.prefixes:
            if prefix == "" or rel == prefix or rel.startswith(prefix + "/"):
                return True
        return any(p.match(rel) for p in self.patterns)


# --------------------------------------------------------------------------- config


def _path_list(data, key, root, check_paths):
    value = data.get(key, [])
    if key in PATH_OR_LIST_KEYS and isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{CONFIG_FILE}: {key} must be a list of repo-relative paths or globs")
    out = []
    for entry in value:
        if entry.startswith("/") or "\\" in entry or ".." in entry.split("/"):
            raise ConfigError(f"{CONFIG_FILE}: {key}: {entry!r} is not a repo-relative path")
        entry = posixpath.normpath(entry)
        entry = "" if entry == "." else entry
        if check_paths and key in EXISTING_KEYS and not is_glob(entry):
            target = root / entry
            if not target.exists():
                raise ConfigError(f"{CONFIG_FILE}: {key}: {entry or '.'} does not exist")
            if key == "roots" and not target.is_dir():
                raise ConfigError(f"{CONFIG_FILE}: roots: {entry} is not a folder")
        out.append(entry)
    return out


def load_config(root):
    """Read and validate <root>/web-factoring.json; raise ConfigError with the reason."""
    path = root / CONFIG_FILE
    if not path.is_file():
        raise ConfigError(f"no {CONFIG_FILE} at {root}")
    return parse_config(path.read_text(encoding="utf-8"), root, check_paths=True)


def parse_config(text, root, check_paths):
    """Validate web-factoring.json text. check_paths=False reads a trusted copy from Git,
    whose owner paths need not exist in today's working tree."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise ConfigError(f"{CONFIG_FILE} is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ConfigError(f"{CONFIG_FILE} must hold a JSON object")
    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        raise ConfigError(f"{CONFIG_FILE}: unknown key(s) {', '.join(unknown)}; known keys are {', '.join(sorted(CONFIG_KEYS))}")
    if "roots" not in data or not data["roots"]:
        raise ConfigError(f"{CONFIG_FILE}: roots is required and must name at least one source folder")
    if data.get("styling") not in STYLING:
        raise ConfigError(f"{CONFIG_FILE}: styling must be one of {', '.join(STYLING)}, not {data.get('styling')!r}")
    config = {key: _path_list(data, key, root, check_paths) for key in PATH_LIST_KEYS + PATH_OR_LIST_KEYS}
    config["styling"] = data["styling"]
    library = data.get("iconLibrary", DEFAULT_ICON_LIBRARY)
    if not isinstance(library, str) or not library.strip():
        raise ConfigError(f"{CONFIG_FILE}: iconLibrary must be a package name")
    config["iconLibrary"] = library
    vendors = data.get("vendorSdks", [])
    if not isinstance(vendors, list) or not all(isinstance(v, str) and v.strip() for v in vendors):
        raise ConfigError(f"{CONFIG_FILE}: vendorSdks must be a list of package-name prefixes")
    config["vendorSdks"] = vendors
    baseline = data.get("baseline", DEFAULT_BASELINE)
    if not isinstance(baseline, str) or not baseline.strip() or is_glob(baseline) \
            or baseline.startswith("/") or ".." in baseline.split("/"):
        raise ConfigError(f"{CONFIG_FILE}: baseline must be a repo-relative file path, not {baseline!r}")
    config["baseline"] = posixpath.normpath(baseline)
    anchor = data.get("trustedFrom")
    if not isinstance(anchor, str) or not re.fullmatch(r"[0-9a-f]{40}", anchor):
        raise ConfigError(f"{CONFIG_FILE}: trustedFrom is required: the full commit SHA the gate's history is "
                          f"checked from (the commit before adoption, or the last owner-agreed relaxation)")
    config["trustedFrom"] = anchor
    return config


# --------------------------------------------------------------------------- JS/TS/JSX tokenizer


class Tok:
    """One token. `top` marks module level; `box` indexes the JSX expression container
    ({...} as a child or attribute value) the token sits in, or -1. A tpl_start's text
    is its static chunks with \\x00 where a substitution was, and `end` indexes its tpl_end."""

    __slots__ = ("kind", "text", "line", "top", "box", "end")

    def __init__(self, kind, text, line, top, box):
        self.kind, self.text, self.line, self.top, self.box, self.end = kind, text, line, top, box, -1

    def __repr__(self):
        return f"Tok({self.kind}, {self.text!r}, {self.line})"


class Box:
    __slots__ = ("kind", "attr", "tag")

    def __init__(self, kind, attr, tag):
        self.kind, self.attr, self.tag = kind, attr, tag


class Frame:
    __slots__ = ("mode", "box", "line", "tag", "tpl", "depth", "prev", "attr", "parts")

    def __init__(self, mode, box, line, tag=None, tpl=None):
        self.mode, self.box, self.line, self.tag, self.tpl = mode, box, line, tag, tpl
        self.depth, self.prev, self.attr, self.parts = 0, None, None, []


EXPR_END = Tok("end", "", 0, False, -1)  # stands for the JSX element that just closed
CLOSERS = frozenset((")", "]", "}", "++", "--"))
KEYWORDS_BEFORE_EXPR = frozenset("return typeof instanceof in of new delete void throw case do else yield await extends".split())
PUNCTUATORS = sorted((
    ">>>=", "...", "===", "!==", "**=", "<<=", ">>=", ">>>", "&&=", "||=", "??=", "=>", "==", "!=", "<=", ">=",
    "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "**", "<<", ">>",
), key=len, reverse=True)
RE_PUNCT = re.compile("|".join(re.escape(p) for p in PUNCTUATORS))
RE_WS = re.compile(r"\s+")
RE_IDENT = re.compile(r"#?[A-Za-z_$ª-￿][\w$ª-￿]*")
RE_NUM = re.compile(r"0[xXbBoO][\da-fA-F_]+n?|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d+)?n?")
RE_STR = {q: re.compile(q + r"(?:[^" + q + r"\\\n]|\\.)*" + q + "?", re.S) for q in "'\""}
RE_TPL_CHUNK = re.compile(r"(?:[^`\\$]|\\.|\$(?!\{))*", re.S)
RE_REGEX = re.compile(r"/(?![*/])(?:[^/\\\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[A-Za-z]*")
RE_JSX_START = re.compile(r"<\s*(?:[A-Za-z_$]|>)")
# Type parameters in TSX: <T,>, <T extends X>, <T = string>, <const T>, and <T>(...) => / <T>(...): R.
RE_GENERIC = re.compile(r"<\s*(?:const\s+[A-Za-z_$]|[A-Za-z_$][\w$]*\s*(?:,|extends\b|=(?!>)))")
RE_GENERIC_CALL = re.compile(r"<\s*[A-Za-z_$][\w$]*\s*>\s*\(")
RE_ARROW_OR_RETURN = re.compile(r"\s*(?:=>|:)")
RE_JSX_OPEN = re.compile(r"<(\s*)([A-Za-z_$][\w$-]*(?:[.:][A-Za-z_$][\w$-]*)*)?")
RE_JSX_CLOSE = re.compile(r"<\s*/\s*([A-Za-z_$][\w$.:-]*)?\s*>")
RE_JSX_ATTR = re.compile(r"[A-Za-z_$][\w$-]*(?::[\w$-]+)?")
RE_JSX_TEXT = re.compile(r"[^{<]+")


class Lexer:
    def __init__(self, src, jsx):
        self.src, self.jsx = src, jsx
        self.toks, self.comments, self.boxes = [], [], []
        self.stack = [Frame("js", -1, 1)]
        self.line, self.bracket = 1, 0

    def emit(self, kind, text, line=None, box=None):
        frame = self.stack[-1]
        tok = Tok(kind, text, self.line if line is None else line,
                  len(self.stack) == 1 and self.bracket == 0, frame.box if box is None else box)
        self.toks.append(tok)
        return tok

    def run(self):
        src, n, i = self.src, len(self.src), 0
        if src.startswith("#!"):
            i = src.find("\n") if "\n" in src else n
        handlers = {"js": self.js, "tpl": self.tpl, "tag": self.tag, "children": self.children}
        while i < n:
            i = handlers[self.stack[-1].mode](i)
        unbalanced = None
        if len(self.stack) > 1:
            frame = self.stack[-1]
            unbalanced = {"mode": frame.mode, "opened": frame.line, "tag": frame.tag}
        return self.toks, self.comments, self.boxes, unbalanced

    def comment(self, i, block):
        src = self.src
        if block:
            j = src.find("*/", i + 2)
            j = len(src) if j < 0 else j + 2
        else:
            j = src.find("\n", i)
            j = len(src) if j < 0 else j
        text = src[i:j]
        end = self.line + text.count("\n")
        self.comments.append((self.line, end, text))
        self.line = end
        return j

    def space(self, i):
        m = RE_WS.match(self.src, i)
        self.line += m.group().count("\n")
        return m.end()

    def js(self, i):
        src, frame = self.src, self.stack[-1]
        c = src[i]
        if c.isspace():
            return self.space(i)
        if c == "/" and src.startswith("//", i):
            return self.comment(i, False)
        if c == "/" and src.startswith("/*", i):
            return self.comment(i, True)
        prev = frame.prev
        starts = (prev is None or (prev.kind == "p" and prev.text not in CLOSERS)
                  or (prev.kind == "id" and prev.text in KEYWORDS_BEFORE_EXPR))
        if c in "'\"":
            raw = RE_STR[c].match(src, i).group()
            frame.prev = self.emit("str", raw[1:-1] if len(raw) > 1 and raw.endswith(c) else raw[1:])
            self.line += raw.count("\n")
            return i + len(raw)
        if c == "`":
            tok = self.emit("tpl_start", "")
            self.stack.append(Frame("tpl", frame.box, self.line, tpl=tok))
            return i + 1
        if c.isdigit() or (c == "." and src[i + 1:i + 2].isdigit()):
            m = RE_NUM.match(src, i)
            frame.prev = self.emit("num", m.group())
            return m.end()
        m = RE_IDENT.match(src, i)
        if m:
            frame.prev = self.emit("id", m.group())
            return m.end()
        if c == "<" and self.jsx and starts and RE_JSX_START.match(src, i) and not self.type_parameters(i):
            return self.open_element(i)
        if c == "/" and starts:
            m = RE_REGEX.match(src, i)
            if m:
                frame.prev = self.emit("regex", m.group())
                return m.end()
        base = len(self.stack) == 1
        if c == "{":
            frame.prev = self.emit("p", "{")
            frame.depth += 1
            self.bracket += base
            return i + 1
        if c == "}":
            if frame.depth == 0 and not base:
                self.stack.pop()
                if self.stack[-1].mode in ("tag", "children"):
                    self.emit("jsx_expr_end", "}", box=frame.box)
                return i + 1
            frame.depth = max(0, frame.depth - 1)
            self.bracket = max(0, self.bracket - base)
            frame.prev = self.emit("p", "}")
            return i + 1
        if c in "([":
            frame.prev = self.emit("p", c)
            self.bracket += base
            return i + 1
        if c in ")]":
            self.bracket = max(0, self.bracket - base)
            frame.prev = self.emit("p", c)
            return i + 1
        m = RE_PUNCT.match(src, i)
        text = m.group() if m else c
        if text == "?." and src[i + 2:i + 3].isdigit():
            text = "?"
        frame.prev = self.emit("p", text)
        return i + len(text)

    def tpl(self, i):
        src, frame = self.src, self.stack[-1]
        m = RE_TPL_CHUNK.match(src, i)
        chunk = m.group()
        if chunk:
            self.emit("tpl_chunk", chunk)
            frame.parts.append(chunk)
            self.line += chunk.count("\n")
            i = m.end()
        if i >= len(src):
            return i
        if src[i] == "`":
            end = self.emit("tpl_end", "`")
            frame.tpl.text = "".join("\x00" if part is None else part for part in frame.parts)
            frame.tpl.end = len(self.toks) - 1
            self.stack.pop()
            self.stack[-1].prev = end
            return i + 1
        if src.startswith("${", i):
            frame.parts.append(None)
            self.stack.append(Frame("js", frame.box, self.line))
            return i + 2
        frame.parts.append(src[i])
        return i + 1

    def open_element(self, i):
        src, frame = self.src, self.stack[-1]
        m = RE_JSX_OPEN.match(src, i)
        self.line += m.group(1).count("\n")
        name = m.group(2) or ""
        self.emit("jsx_open", name)
        if name:
            self.stack.append(Frame("tag", frame.box, self.line, tag=name))
            return self.type_arguments(m.end())
        j = m.end()
        self.stack.append(Frame("children", frame.box, self.line, tag=""))
        return j + 1 if src[j:j + 1] == ">" else j

    def type_parameters(self, i):
        """Whether the `<` at i opens the type parameters of a generic function, not JSX.
        <b>(note)</b> is JSX; <T>(x: T) => x and <T>(x: T): T are not."""
        src = self.src
        if RE_GENERIC.match(src, i):
            return True
        m = RE_GENERIC_CALL.match(src, i)
        if not m or not self.type_position():
            return False
        depth = 0
        for k in range(m.end() - 1, min(len(src), m.end() + 2000)):
            if src[k] == "(":
                depth += 1
            elif src[k] == ")":
                depth -= 1
                if depth == 0:
                    return bool(RE_ARROW_OR_RETURN.match(src, k + 1))
        return False

    def type_position(self):
        """Whether the next token sits where TSX allows a bare <T>(...) function type: after `:`,
        `|`, `&`, `=>` or the `=` of a `type X =` alias. In expression position TSX needs <T,>."""
        prev = self.stack[-1].prev
        if prev is None or prev.kind != "p":
            return False
        if prev.text in (":", "|", "&", "=>"):
            return True
        toks = self.toks
        return prev.text == "=" and len(toks) >= 3 and toks[-2].kind == "id" and toks[-3].text == "type"

    def type_arguments(self, i):
        """Skip the TypeScript type arguments of a generic component, <Table<Row> ...>."""
        src = self.src
        j = i
        while j < len(src) and src[j].isspace():
            j += 1
        if src[j:j + 1] != "<":
            return i
        depth = 0
        for k in range(j, len(src)):
            if src[k] == "<":
                depth += 1
            elif src[k] == ">" and src[k - 1] != "=":
                depth -= 1
                if depth == 0:
                    self.line += src.count("\n", i, k + 1)
                    return k + 1
        return i

    def element_closed(self):
        parent = self.stack[-1]
        if parent.mode == "js":
            parent.prev = EXPR_END

    def container(self, kind, attr, tag):
        box = len(self.boxes)
        self.boxes.append(Box(kind, attr, tag))
        self.emit("jsx_expr_start", "{", box=box)
        self.stack.append(Frame("js", box, self.line))

    def tag(self, i):
        src, frame = self.src, self.stack[-1]
        c = src[i]
        if c.isspace():
            return self.space(i)
        if c == "/":
            if src.startswith("/>", i):
                self.emit("jsx_tag_end", "/>")
                self.stack.pop()
                self.element_closed()
                return i + 2
            if src.startswith("//", i):
                return self.comment(i, False)
            if src.startswith("/*", i):
                return self.comment(i, True)
            return i + 1
        if c == ">":
            self.emit("jsx_tag_end", ">")
            frame.mode = "children"
            return i + 1
        if c == "{":
            self.container("attr" if frame.attr else "spread", frame.attr, frame.tag)
            frame.attr = None
            return i + 1
        if c in "'\"":
            j = src.find(c, i + 1)
            j = len(src) if j < 0 else j
            value = src[i + 1:j]
            self.emit("jsx_attr_str", value)
            self.line += value.count("\n")
            frame.attr = None
            return j + 1
        if c == "<":
            frame.attr = None
            return self.open_element(i)
        m = RE_JSX_ATTR.match(src, i)
        if m:
            self.emit("jsx_attr", m.group())
            frame.attr = m.group()
            return m.end()
        return i + 1

    def children(self, i):
        src, frame = self.src, self.stack[-1]
        c = src[i]
        if c == "{":
            self.container("child", None, frame.tag)
            return i + 1
        if c == "<":
            m = RE_JSX_CLOSE.match(src, i)
            if m:
                self.emit("jsx_close", m.group(1) or "")
                self.line += m.group().count("\n")
                self.stack.pop()
                self.element_closed()
                return m.end()
            if RE_JSX_START.match(src, i):
                return self.open_element(i)
            return i + 1
        text = RE_JSX_TEXT.match(src, i).group()
        if text.strip():
            lead = len(text) - len(text.lstrip())
            self.emit("jsx_text", text.strip(), line=self.line + text[:lead].count("\n"))
        self.line += text.count("\n")
        return i + len(text)


def tokenize_js(src, jsx):
    """(tokens without comments, comments as (start line, end line, text), JSX containers, unbalanced or None)."""
    return Lexer(src, jsx).run()


def matching(toks, k):
    """Index of the bracket closing the one at toks[k]."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    opener, closer, depth = toks[k].text, pairs[toks[k].text], 0
    for j in range(k, len(toks)):
        if toks[j].kind != "p":
            continue
        if toks[j].text == opener:
            depth += 1
        elif toks[j].text == closer:
            depth -= 1
            if depth == 0:
                return j
    return len(toks) - 1


def brace_names(toks, k):
    """Parse `{ a, b as c, type d, default as e }` at toks[k]: ([(name, alias)], index after `}`)."""
    items, current, j = [], [], k + 1
    while j < len(toks) and toks[j].text != "}":
        if toks[j].text == ",":
            items.append(current)
            current = []
        else:
            current.append(toks[j])
        j += 1
    items.append(current)
    names = []
    for item in items:
        words = [t.text for t in item if t.kind in ("id", "str")]
        if len(words) > 1 and words[0] == "type" and words[1] != "as":
            words = words[1:]
        if words:
            names.append((words[0], words[2] if len(words) >= 3 and words[1] == "as" else words[0]))
    return names, j + 1


EVERYTHING = "*"  # an import that may use every export of its target


def module_graph(toks):
    """Imports [(specifier, set of export names or EVERYTHING, line)], exports {name: line}, globs [patterns]."""
    imports, exports, globs = [], {}, []
    n = len(toks)

    def at(j):
        return toks[j] if j < n else EXPR_END

    for k, tok in enumerate(toks):
        if tok.kind != "id":
            continue
        nxt = at(k + 1)
        if tok.text == "import":
            if nxt.text == "(":
                if at(k + 2).kind == "str":
                    imports.append((at(k + 2).text, EVERYTHING, tok.line))
                continue
            if nxt.text == "." and at(k + 2).text == "meta" and at(k + 4).text == "glob" and at(k + 5).text == "(":
                j = k + 6
                while j < n and toks[j].text != ")":
                    if toks[j].kind == "str":
                        globs.append((toks[j].text, tok.line))
                    j += 1
                continue
            if not tok.top or nxt.text == ".":
                continue
            if nxt.kind == "str":
                imports.append((nxt.text, set(), tok.line))
                continue
            j, names = k + 1, set()
            if at(j).text == "type" and at(j + 1).text not in (",", "from", "="):
                j += 1
            if at(j).kind == "id" and at(j).text != "from" or (at(j).text == "from" and at(j + 1).text == "from"):
                names.add("default")
                j += 1
                if at(j).text == ",":
                    j += 1
            if at(j).text == "*":
                names = EVERYTHING
                j += 3
            elif at(j).text == "{":
                parsed, j = brace_names(toks, j)
                names |= {name for name, _ in parsed}
            if at(j).text == "from" and at(j + 1).kind == "str":
                imports.append((at(j + 1).text, names, tok.line))
        elif tok.text == "require" and nxt.text == "(" and at(k + 2).kind == "str":
            imports.append((at(k + 2).text, EVERYTHING, tok.line))
        elif tok.text == "export" and tok.top:
            j = k + 1
            if at(j).text == "type" and at(j + 1).text in ("{", "*"):
                j += 1
            head = at(j)
            if head.text == "default":
                exports["default"] = tok.line
            elif head.text == "{":
                parsed, after = brace_names(toks, j)
                if at(after).text == "from" and at(after + 1).kind == "str":
                    imports.append((at(after + 1).text, {name for name, _ in parsed}, tok.line))
                for _, alias in parsed:
                    exports[alias] = tok.line
            elif head.text == "*":
                after = j + 1
                if at(after).text == "as":
                    exports[at(after + 1).text] = tok.line
                    after += 2
                if at(after).text == "from" and at(after + 1).kind == "str":
                    imports.append((at(after + 1).text, EVERYTHING, tok.line))
            else:
                while at(j).text in ("declare", "async", "abstract", "default"):
                    j += 1
                word = at(j).text
                if word == "const" and at(j + 1).text == "enum":
                    j += 1
                    word = "enum"
                if word in ("const", "let", "var", "class", "type", "interface", "enum", "namespace", "module"):
                    name = at(j + 1)
                elif word == "function":
                    name = at(j + 2) if at(j + 1).text == "*" else at(j + 1)
                else:
                    continue
                if name.kind == "id":
                    exports[name.text] = tok.line
    return imports, exports, globs


class JsDoc:
    def __init__(self, rel, text):
        self.rel, self.text = rel, text
        self.jsx = rel.endswith(JSX_EXTENSIONS)
        self.toks, self.comments, self.boxes, self.unbalanced = tokenize_js(text, self.jsx)
        self.lines = text.split("\n")
        self.has_jsx = any(t.kind == "jsx_open" for t in self.toks)
        self.imports, self.exports, self.globs = module_graph(self.toks)


# --------------------------------------------------------------------------- CSS


RE_CSS = re.compile(
    r"""(?P<c>/\*.*?(?:\*/|\Z))|(?P<s>"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?)|(?P<u>url\(\s*[^)"']*\))|(?P<p>[{};])|(?P<o>[^{};/"'uU]+|.)""",
    re.S | re.I,
)
RE_CSS_CLASS = re.compile(r"\.(-?[A-Za-z_ -￿][\w -￿-]*)")
RE_CSS_TOKEN = re.compile(r"[\w#.%-]+|\S")
RE_CSS_PROP = re.compile(r"--[\w-]+|-?[A-Za-z][\w-]*")
RE_VAR = re.compile(r"var\(\s*(--[\w-]+)\s*([,)])")
RE_VAR_OPEN = re.compile(r"var\(", re.I)
RE_COLOR_FN = re.compile(r"(?<![\w-])(?:rgba?|hsla?|hwb|oklch|oklab|lab|lch|color)\(", re.I)
RE_HEX = re.compile(r"(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])")
LENGTH_UNITS = ("px|rem|em|ex|ch|ic|lh|rlh|vh|vw|vmin|vmax|vb|vi|svh|svw|lvh|lvw|dvh|dvw|"
                "cqw|cqh|cqi|cqb|cqmin|cqmax|pt|pc|cm|mm|q|in")
RE_DIMENSION = re.compile(r"(?<![\w.#])(\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(?:" + LENGTH_UNITS + r"|ms|s)(?![\w-])", re.I)
RE_WEIGHT = re.compile(r"\d+(?:\.\d+)?|bold|bolder|lighter", re.I)
RE_STRING_LITERAL = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'""")
RE_URL = re.compile(r"url\([^)]*\)", re.I)


class Decl:
    __slots__ = ("prop", "value", "line", "descriptor")

    def __init__(self, prop, value, line, descriptor):
        self.prop, self.value, self.line, self.descriptor = prop, value, line, descriptor


class CssDoc:
    """Declarations, class names, custom-property definitions, comments, strings and the
    normalized declaration stream of one stylesheet."""

    def __init__(self, rel, text):
        self.rel, self.text = rel, text
        self.lines = text.split("\n")
        self.decls, self.comments, self.strings, self.body = [], [], [], []
        self.classes, self.defines = set(), set()
        stack, buf, buf_line, line = [], [], None, 1
        for m in RE_CSS.finditer(text):
            kind, piece = m.lastgroup, m.group()
            if kind == "c":
                end = line + piece.count("\n")
                self.comments.append((line, end, piece))
                line = end
                continue
            if kind != "p":
                if kind == "s":
                    self.strings.append((piece, line))
                if buf_line is None and piece.strip():
                    buf_line = line + piece[:len(piece) - len(piece.lstrip())].count("\n")
                buf.append(piece)
                line += piece.count("\n")
                continue
            statement, at_line = "".join(buf).strip(), buf_line or line
            buf, buf_line = [], None
            if piece == "{":
                if statement.startswith("@"):
                    name = re.match(r"@([\w-]*)", statement).group(1).lower()
                    stack.append(name)
                    if name == "property":
                        self.defines.update(re.findall(r"--[\w-]+", statement))
                elif any(s.endswith("keyframes") for s in stack):
                    stack.append("frame")
                else:
                    stack.append("rule")
                    self.classes.update(RE_CSS_CLASS.findall(re.sub(r"\[[^\]]*\]", "", RE_STRING_LITERAL.sub("", statement))))
                self.body.append(("{", at_line))
            else:
                if statement and stack and not statement.startswith("@") and ":" in statement:
                    self.declaration(statement, at_line, "font-face" in stack)
                if piece == "}" and stack:
                    stack.pop()
                    self.body.append(("}", line))

    def declaration(self, statement, line, descriptor):
        prop, value = statement.split(":", 1)
        prop = prop.strip()
        if not RE_CSS_PROP.fullmatch(prop):
            return
        value = re.sub(r"!\s*important\s*$", "", value.strip(), flags=re.I).strip()
        self.decls.append(Decl(prop, value, line, descriptor))
        if prop.startswith("--"):
            self.defines.add(prop)
        for tok in RE_CSS_TOKEN.findall(f"{prop}:{value};"):
            self.body.append((tok, line))


def close_paren(text, open_index):
    depth = 0
    for j in range(open_index, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return len(text) - 1


NAMED_COLOURS = (
    "aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown "
    "burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan "
    "darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred "
    "darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink "
    "deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold "
    "goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki lavender lavenderblush "
    "lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey "
    "lightpink lightsalmon lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime "
    "limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen "
    "mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin "
    "navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen paleturquoise "
    "palevioletred papayawhip peachpuff peru pink plum powderblue purple rebeccapurple red rosybrown royalblue "
    "saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray slategrey snow "
    "springgreen steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen"
).split()
RE_NAMED_COLOUR = re.compile(r"(?<![\w-])(?:" + "|".join(NAMED_COLOURS) + r")(?![\w-])", re.I)
RE_COLOUR_PROP = re.compile(r"color|background|border|outline|fill|stroke|shadow|caret|accent|column-rule|"
                            r"text-decoration|text-emphasis|flood|lighting|stop|scrollbar", re.I)
CSS_WIDE_KEYWORDS = frozenset(("inherit", "initial", "unset", "revert", "revert-layer"))
GENERIC_FAMILIES = frozenset((
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif",
    "ui-monospace", "ui-rounded", "math", "emoji", "fangsong",
))


def css_literals(prop, value):
    """The raw design literals in one CSS value: colours (hex, colour functions not built on
    a token, named colours), non-zero lengths and times, a literal font weight and a literal
    font family. Zero, percentages, unitless numbers (line-height) and anything inside
    var(...) are allowed."""
    v = RE_URL.sub(" ", RE_STRING_LITERAL.sub(" ", value))
    spans, found = [], []
    for m in RE_VAR_OPEN.finditer(v):
        spans.append((m.start(), close_paren(v, m.end() - 1) + 1))
    for m in RE_COLOR_FN.finditer(v):
        if any(a <= m.start() < b for a, b in spans):
            continue
        end = close_paren(v, m.end() - 1) + 1
        if "var(" not in v[m.end():end].lower():
            found.append(v[m.start():end])
        spans.append((m.start(), end))
    chars = list(v)
    for a, b in spans:
        chars[a:b] = " " * (b - a)
    rest = "".join(chars)
    found += RE_HEX.findall(rest)
    found += [m.group() for m in RE_DIMENSION.finditer(rest) if float(m.group(1)) != 0]
    prop = prop.lower()
    if RE_COLOUR_PROP.search(prop) or not prop:
        found += RE_NAMED_COLOUR.findall(rest)
    elif prop.startswith("--") and RE_NAMED_COLOUR.fullmatch(rest.strip()):
        found.append(rest.strip())
    if prop == "font-weight" and RE_WEIGHT.fullmatch(rest.strip()):
        found.append(rest.strip())
    if prop == "font-family":
        tokens = [(m.start(), close_paren(value, m.end() - 1) + 1) for m in RE_VAR_OPEN.finditer(value)]
        family = "".join(ch for i, ch in enumerate(value) if not any(a <= i < b for a, b in tokens)).strip(" ,")
        generic_after_token = tokens and all(f.strip().lower() in GENERIC_FAMILIES for f in family.split(","))
        if family and family.lower() not in CSS_WIDE_KEYWORDS and not generic_after_token:
            found.append(family)
    return found


RE_TAILWIND_ARBITRARY = re.compile(r"\[([^\]\s]+)\]")


def tailwind_literals(text):
    """Tailwind classes in a class string whose arbitrary value ([13px], [#f00], [color:red]) is a raw literal."""
    found = []
    for name in text.split():
        for m in RE_TAILWIND_ARBITRARY.finditer(name):
            inner = m.group(1).replace("_", " ")
            # [color:red] names its property; bg-[red] and p-[13px] are checked as bare values
            prop, _, value = inner.partition(":") if re.match(r"-?-?[a-z][\w-]*:", inner) else ("", "", inner)
            if css_literals(prop, value):
                found.append(name)
                break
    return found


# --------------------------------------------------------------------------- findings


class Finding:
    __slots__ = ("file", "line", "rule", "snippet", "detail", "allowed")

    def __init__(self, file, line, rule, snippet, detail=None):
        self.file, self.line, self.rule, self.snippet, self.detail, self.allowed = file, line, rule, snippet, detail, None

    def record(self):
        out = {"file": self.file, "line": self.line, "rule": self.rule, "snippet": self.snippet}
        if self.detail:
            out["detail"] = self.detail
        if self.allowed:
            out["allowed"] = self.allowed
        return out


def snippet(lines, line):
    return lines[line - 1].strip()[:200] if 0 < line <= len(lines) else ""


def allows_in(comments):
    """[(end line, rule, reason)] for every web-factoring-allow comment."""
    out = []
    for _, end, text in comments:
        for m in RE_ALLOW.finditer(text):
            reason = re.sub(r"\*/.*$", "", m.group(2)).strip(" \t*/}")
            out.append((end, m.group(1), reason))
    return out


def kebab(name):
    return re.sub(r"[A-Z]", lambda m: "-" + m.group().lower(), name)


def camel(name):
    return re.sub(r"[-_]+([A-Za-z0-9])", lambda m: m.group(1).upper(), name)


def number_value(text):
    try:
        return float(text.replace("_", "").rstrip("n"))
    except ValueError:
        return 1.0


class Scanner:
    """Parse the configured files once, then apply every rule."""

    def __init__(self, root, config, audit):
        self.root, self.config, self.audit = root, config, audit
        self.sets = {key: PathSet(config[key]) for key in PATH_LIST_KEYS + PATH_OR_LIST_KEYS}
        self.findings = []
        self.js, self.css = {}, {}
        self.packages, self.aliases, self.unbalanced = [], [], []
        self.package_files, self.test_configs, self.ts_configs = [], [], []
        self.defined_tokens, self.defined_classes = set(), set()

    # ---- discovery

    def walk(self):
        exclude = self.sets["exclude"]
        for dirpath, dirnames, filenames in os.walk(self.root):
            rel_dir = os.path.relpath(dirpath, self.root).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir + "/"
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                                 and (rel_dir + d) not in exclude)
            for name in sorted(filenames):
                rel = rel_dir + name
                if rel not in exclude:
                    yield rel

    def read(self, rel):
        path = self.root / rel
        if path.stat().st_size > MAX_SOURCE_BYTES:
            self.audit.event("warn", "scan.skipped", file=rel, reason=f"larger than {MAX_SOURCE_BYTES} bytes")
            return None
        return path.read_text(encoding="utf-8", errors="replace")

    def load(self):
        roots, tokens = self.sets["roots"], self.sets["tokens"]
        for rel in self.walk():
            name = posixpath.basename(rel)
            if rel.endswith(JS_EXTENSIONS) and not re.search(r"\.d\.[cm]?ts$", rel):
                text = self.read(rel)
                if text is not None:
                    doc = JsDoc(rel, text)
                    self.js[rel] = doc
                    if doc.unbalanced:
                        checked = rel in roots or rel in self.sets["tests"] or TEST_CONFIG.match(name)
                        if checked:
                            self.unbalanced.append(rel)
                        self.audit.event("error" if checked else "warn", "tokenize.unbalanced", file=rel, **doc.unbalanced,
                                         hint="the file was misread from that point; fix the tokenizer or add the file to exclude")
            elif rel.endswith(".css") and (rel in roots or rel in tokens):
                text = self.read(rel)
                if text is not None:
                    self.css[rel] = CssDoc(rel, text)
            if name == "package.json":
                self.package_files.append(rel)
            if TEST_CONFIG.match(name):
                self.test_configs.append(rel)
            if re.fullmatch(r"(?:tsconfig|jsconfig)(?:\.[\w-]+)*\.json", name):
                self.ts_configs.append(rel)
        for rel in self.package_files:
            try:
                data = json.loads((self.root / rel).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and isinstance(data.get("name"), str):
                self.packages.append((data["name"], posixpath.dirname(rel), data))
        for entry in self.config["tokens"]:
            if is_glob(entry) or entry in self.css:
                continue
            target = self.root / entry
            sheets = [target] if target.is_file() else sorted(target.rglob("*.css")) if target.is_dir() else []
            for sheet in sheets:
                rel = sheet.relative_to(self.root).as_posix()
                if rel not in self.css and rel.endswith(".css"):
                    self.defined_tokens |= CssDoc(rel, sheet.read_text(encoding="utf-8", errors="replace")).defines
        for rel in self.ts_configs:
            alias = self.compiler_aliases(rel)
            if alias is not None:
                self.aliases.append(alias)
        self.aliases.sort(key=lambda a: -len(a[0]))
        for doc in self.css.values():
            self.defined_tokens |= doc.defines
            self.defined_classes |= doc.classes
        for rel, doc in self.js.items():
            if rel in roots or rel in tokens:
                for tok in doc.toks:
                    if tok.kind in ("str", "jsx_attr_str") and re.fullmatch(r"--[\w-]+", tok.text):
                        self.defined_tokens.add(tok.text)

    def owned(self, key, rel):
        return rel in self.sets[key]

    def is_test(self, rel):
        return rel in self.sets["tests"]

    def sources(self):
        return [doc for rel, doc in self.js.items() if rel in self.sets["roots"] and not self.is_test(rel)]

    def add(self, doc, rule, line, detail=None):
        self.findings.append(Finding(doc.rel, line, rule, snippet(doc.lines, line), detail))

    # ---- module resolution

    def read_jsonc(self, rel):
        """A tsconfig-style JSON file with comments and trailing commas, or None."""
        try:
            text = (self.root / rel).read_text(encoding="utf-8")
        except OSError:
            return None
        text = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',
                      lambda m: m.group() if m.group().startswith('"') else "", text, flags=re.S)
        try:
            data = json.loads(re.sub(r",(\s*[}\]])", r"\1", text))
        except ValueError:
            self.audit.event("warn", "tsconfig.unreadable", file=rel)
            return None
        return data if isinstance(data, dict) else None

    def compiler_aliases(self, rel, depth=0):
        """(folder the config covers, paths base, {pattern: [targets]}, baseUrl folder or None),
        following a relative `extends`; None when the config sets neither paths nor baseUrl."""
        data = self.read_jsonc(rel)
        if data is None or depth > 5:
            return None
        folder = posixpath.dirname(rel)
        inherited = None
        parents = data.get("extends")
        for parent in parents if isinstance(parents, list) else [parents]:
            if isinstance(parent, str) and parent.startswith("."):
                target = posixpath.normpath(posixpath.join(folder, parent))
                target = target if target.endswith(".json") else target + ".json"
                inherited = self.compiler_aliases(target, depth + 1) or inherited
        options = data.get("compilerOptions") if isinstance(data.get("compilerOptions"), dict) else {}
        base_url = options.get("baseUrl")
        base_dir = posixpath.normpath(posixpath.join(folder, base_url)) if isinstance(base_url, str) else None
        paths = options.get("paths") if isinstance(options.get("paths"), dict) else None
        if paths is not None:
            paths_base = base_dir or folder
        elif inherited is not None:
            paths, paths_base = inherited[2], inherited[1]
        else:
            paths, paths_base = {}, folder
        base_dir = base_dir or (inherited[3] if inherited else None)
        if not paths and base_dir is None:
            return None
        return folder, paths_base, paths, base_dir

    def alias_targets(self, importer, spec):
        out = []
        for folder, paths_base, paths, base_dir in self.aliases:
            if folder and importer != folder and not importer.startswith(folder + "/"):
                continue
            for pattern, targets in paths.items():
                if not isinstance(targets, list):
                    continue
                if "*" in pattern:
                    head, _, tail = pattern.partition("*")
                    if not (spec.startswith(head) and spec.endswith(tail) and len(spec) >= len(head) + len(tail)):
                        continue
                    star = spec[len(head):len(spec) - len(tail)]
                elif spec != pattern:
                    continue
                else:
                    star = ""
                out += [posixpath.normpath(posixpath.join(paths_base, t.replace("*", star)))
                        for t in targets if isinstance(t, str)]
            if base_dir is not None:
                out.append(posixpath.normpath(posixpath.join(base_dir, spec)))
        return out

    def package_target(self, spec):
        best = None
        for name, folder, data in self.packages:
            if (spec == name or spec.startswith(name + "/")) and (best is None or len(name) > len(best[0])):
                best = (name, folder, data)
        if best is None:
            return []
        name, folder, data = best
        sub = "." + spec[len(name):]
        targets = []

        def leaves(value):
            if isinstance(value, str):
                targets.append(value)
            elif isinstance(value, dict):
                for item in value.values():
                    leaves(item)
            elif isinstance(value, list):
                for item in value:
                    leaves(item)

        exports = data.get("exports")
        if isinstance(exports, dict) and any(k.startswith(".") for k in exports):
            for key, value in exports.items():
                if key == sub:
                    leaves(value)
                elif "*" in key and re.fullmatch(re.escape(key).replace(r"\*", "(.*)"), sub):
                    star = re.fullmatch(re.escape(key).replace(r"\*", "(.*)"), sub).group(1)
                    before = len(targets)
                    leaves(value)
                    targets[before:] = [t.replace("*", star) for t in targets[before:]]
        elif exports is not None and sub == ".":
            leaves(exports)
        elif sub == ".":
            targets += [data[k] for k in ("module", "main") if isinstance(data.get(k), str)] + ["index"]
        else:
            targets.append(sub)
        return [posixpath.normpath(posixpath.join(folder, t)) for t in targets]

    def resolve(self, importer, spec):
        spec = spec.split("?")[0]
        if spec.startswith("."):
            bases = [posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))]
        else:
            bases = self.alias_targets(importer, spec) + self.package_target(spec)
        for base in bases:
            stem, ext = posixpath.splitext(base)
            candidates = [base]
            if ext in (".js", ".jsx", ".mjs", ".cjs"):
                candidates += [stem + e for e in (".ts", ".tsx", ".mts", ".cts")]
            candidates += [base + e for e in JS_EXTENSIONS] + [base + "/index" + e for e in JS_EXTENSIONS]
            for candidate in candidates:
                if candidate in self.js:
                    return candidate
        return None

    # ---- rules

    def run(self):
        self.load()
        for doc in self.sources():
            self.check_source(doc)
        for rel, doc in self.css.items():
            if not self.is_test(rel):
                self.check_css(doc)
        for rel, doc in self.js.items():
            if self.is_test(rel):
                self.check_test(doc)
        self.check_dom_configs()
        self.check_unused_exports()
        self.check_copies()
        self.apply_allows()
        self.findings.sort(key=lambda f: (f.file, f.line, f.rule))
        return self.findings

    def check_imports(self, doc):
        library = self.config["iconLibrary"]
        for spec, _, line in doc.imports:
            if spec == library or spec.startswith(library.rstrip("/") + "/"):
                if not self.owned("icons", doc.rel):
                    self.add(doc, "icon-import", line, spec)
            elif any(spec == lib or spec.startswith(lib if lib.endswith("/") else lib + "/") for lib in KNOWN_ICON_LIBRARIES):
                self.add(doc, "second-icon-library", line, spec)
            if any(spec.startswith(prefix) for prefix in self.config["vendorSdks"]) and not self.owned("apiClient", doc.rel):
                self.add(doc, "direct-fetch", line, spec)
            if "jsdom" in spec or "happy-dom" in spec:
                self.add(doc, "dom-emulation", line, spec)

    def check_source(self, doc):
        rel, toks = doc.rel, doc.toks
        n = len(toks)
        own = {key: self.owned(key, rel) for key in ("tokens", "primitives", "icons", "apiClient", "logger", "storage", "messages")}
        component = doc.jsx and doc.has_jsx
        covered = set()  # token indexes inside a date expression already reported

        def at(j):
            return toks[j] if 0 <= j < n else EXPR_END

        def logic(line, detail, k=None, cover=()):
            if k is None or k not in covered:
                covered.update(cover)
                self.add(doc, "component-logic", line, detail)

        def global_ref(k):
            prev = at(k - 1)
            if prev.text in (".", "?."):
                return at(k - 2).text in ("window", "globalThis", "self")
            return prev.text not in ("function", "async") and at(k + 1).text != ":"

        self.check_imports(doc)
        self.check_strings(doc, own)
        if self.config["styling"] == "css-modules":
            self.check_module_classes(doc)
        for k, tok in enumerate(toks):
            kind, text, line = tok.kind, tok.text, tok.line
            if kind == "id":
                nxt = at(k + 1)
                if text == "console" and nxt.text in (".", "?.") and global_ref(k) and not own["logger"]:
                    self.add(doc, "console", line)
                elif text in ("localStorage", "sessionStorage") and global_ref(k) and not own["storage"]:
                    self.add(doc, "storage", line, text)
                elif text == "fetch" and nxt.text == "(" and global_ref(k) and not own["apiClient"] \
                        and not (at(k - 1).text in ("{", ",", ";", "}", "async") and at(matching(toks, k + 1) + 1).text == "{"):
                    self.add(doc, "direct-fetch", line, "fetch(")
                elif text == "XMLHttpRequest" and not own["apiClient"]:
                    self.add(doc, "direct-fetch", line, text)
                elif text in ("function", "class") and component and not own["primitives"]:
                    name = at(k + 2) if nxt.text == "*" else nxt
                    if name.kind == "id" and name.text in PRIMITIVE_NAMES and not (name.text == "Icon" and own["icons"]):
                        self.add(doc, "primitive-name", line, name.text)
                elif text in ("const", "let", "var") and nxt.text in PRIMITIVE_NAMES and at(k + 2).text in ("=", ":") \
                        and component and not own["primitives"] and not (nxt.text == "Icon" and own["icons"]):
                    self.add(doc, "primitive-name", line, nxt.text)
                if component:
                    self.component_logic(toks, k, at, logic)
            elif kind == "p" and component and text in (".", "?.") and at(k + 1).text in LOGIC_METHODS \
                    and at(k + 1).kind == "id" and at(k + 2).text == "(":
                logic(line, f".{at(k + 1).text}(")
            elif kind == "jsx_open":
                if text in RAW_ELEMENTS and not own["primitives"]:
                    self.add(doc, "raw-element", line, f"<{text}>")
                if text == "svg" and not own["icons"]:
                    self.add(doc, "svg-markup", line)
            elif kind == "jsx_attr_str" and self.config["styling"] == "plain-css" and at(k - 1).text in ("className", "class"):
                for name in text.split():
                    if name not in self.defined_classes:
                        self.add(doc, "undefined-token", line, f"class {name}")
            elif kind == "jsx_expr_start" and not own["tokens"]:
                box = doc.boxes[tok.box]
                if box.kind == "attr" and box.attr == "style":
                    self.check_style(doc, k)
            if self.config["styling"] == "tailwind" and not own["tokens"] and kind in ("jsx_attr_str", "str", "tpl_chunk") \
                    and (at(k - 1).text in ("className", "class") if kind == "jsx_attr_str"
                         else tok.box >= 0 and doc.boxes[tok.box].attr in ("className", "class")):
                for name in tailwind_literals(text):
                    self.add(doc, "design-literal", line, name)
        # The standard puts text in a catalogue only where localization applies, which is
        # where the project names one.
        if component and self.config["messages"] and not own["messages"]:
            self.check_text(doc)

    def component_logic(self, toks, k, at, logic):
        tok = toks[k]
        text, line, nxt = tok.text, tok.line, at(k + 1)
        if text == "Intl" and nxt.text == ".":
            logic(line, "Intl")
        elif text == "getTime" and at(k - 1).text in (".", "?.") and nxt.text == "(":
            logic(line, "date arithmetic", k)
        elif text == "Date" and nxt.text == "." and at(k + 2).text == "now" and at(k + 3).text == "(" and at(k + 4).text == ")":
            if at(k - 1).text in ARITHMETIC or at(k + 5).text in ARITHMETIC:
                logic(line, "date arithmetic", k)
        elif text == "Date" and at(k - 1).text == "new" and nxt.text == "(":
            close, depth, arithmetic = matching(toks, k + 1), 0, False
            end = close
            while at(end + 1).text in (".", "?.") and at(end + 2).kind == "id" and at(end + 3).text == "(":
                end = matching(toks, end + 3)
            for j in range(k + 2, close):
                if toks[j].kind == "p" and toks[j].text in "([{":
                    depth += 1
                elif toks[j].kind == "p" and toks[j].text in ")]}":
                    depth -= 1
                elif depth == 0 and toks[j].kind == "p" and toks[j].text in ARITHMETIC:
                    arithmetic = True
            if arithmetic or at(end + 1).text in ARITHMETIC or at(k - 2).text in ARITHMETIC:
                logic(line, "date arithmetic", k, range(k, end + 1))
        elif text == "const" and tok.top and nxt.kind == "id" and nxt.text != "enum":
            j = k + 2
            if at(j).text == ":":
                depth = 0
                while j < len(toks):
                    t = toks[j]
                    if t.kind == "p" and t.text in ("(", "[", "{", "<"):
                        depth += 1
                    elif t.kind == "p" and t.text in (")", "]", "}", ">", ">>", ">>>"):
                        depth -= len(t.text) if t.text.startswith(">") else 1
                    elif t.text == "=" and depth <= 0:
                        break
                    j += 1
            if at(j).text != "=":
                return
            value = at(j + 1)
            literal = (value.kind in ("str", "num", "regex")
                       or (value.kind == "tpl_start" and "\x00" not in value.text)
                       or (value.kind == "p" and value.text in ("[", "{"))
                       or (value.text == "-" and at(j + 2).kind == "num")
                       or (value.kind == "id" and value.text in ("true", "false", "null")))
            if literal:
                logic(line, f"module-level constant {nxt.text}")

    def check_strings(self, doc, own):
        """Emoji, token fallbacks and undefined tokens in string and template text."""
        for tok in doc.toks:
            if tok.kind not in ("str", "tpl_chunk", "jsx_text", "jsx_attr_str"):
                continue
            if not own["icons"] and RE_EMOJI.search(tok.text):
                self.add(doc, "emoji", tok.line, RE_EMOJI.search(tok.text).group())
            if tok.kind == "jsx_text":
                continue
            for m in RE_VAR.finditer(tok.text):
                if m.group(2) == ",":
                    self.add(doc, "token-fallback", tok.line, m.group(1))
                if m.group(1) not in self.defined_tokens:
                    self.add(doc, "undefined-token", tok.line, m.group(1))

    def check_module_classes(self, doc):
        toks, n = doc.toks, len(doc.toks)
        modules = {}
        for k, tok in enumerate(toks):
            if tok.text != "import" or not tok.top or tok.kind != "id":
                continue
            parts = [t.text for t in toks[k + 1:k + 6]]
            if len(parts) >= 3 and toks[k + 1].kind == "id" and parts[1] == "from" and toks[k + 3].kind == "str":
                local, spec = parts[0], toks[k + 3].text
            elif len(parts) >= 5 and parts[0] == "*" and parts[1] == "as" and parts[3] == "from" and toks[k + 5].kind == "str":
                local, spec = parts[2], toks[k + 5].text
            else:
                continue
            if not re.search(r"\.module\.css$", spec) or not spec.startswith("."):
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(doc.rel), spec))
            sheet = self.css.get(target)
            if sheet is not None:
                modules[local] = (target, sheet.classes | {camel(c) for c in sheet.classes})
            elif not (self.root / target).is_file():
                self.add(doc, "undefined-token", tok.line, f"module {spec} does not exist")
            # a sheet that exists but was not read is excluded or outside the roots: not checked
        if not modules:
            return
        for k, tok in enumerate(toks):
            if tok.kind != "id" or tok.text not in modules or (k and toks[k - 1].text in (".", "?.")):
                continue
            if k + 2 < n and toks[k + 1].text in (".", "?.") and toks[k + 2].kind == "id":
                name = toks[k + 2].text
            elif k + 3 < n and toks[k + 1].text == "[" and toks[k + 2].kind == "str" and toks[k + 3].text == "]":
                name = toks[k + 2].text
            else:
                continue
            target, classes = modules[tok.text]
            if name not in classes:
                self.add(doc, "undefined-token", tok.line, f"class {name} not in {target}")

    def check_style(self, doc, k):
        """Literal values in an inline style={{...}} object."""
        toks = doc.toks
        j = k + 1
        if j >= len(toks) or toks[j].text != "{":
            return
        close = matching(toks, j)
        entries, current, depth = [], [], 0
        for t in toks[j + 1:close]:
            if t.kind == "p" and t.text in ("(", "[", "{"):
                depth += 1
            elif t.kind == "p" and t.text in (")", "]", "}"):
                depth -= 1
            if depth == 0 and t.text == ",":
                entries.append(current)
                current = []
            else:
                current.append(t)
        entries.append(current)
        for entry in entries:
            colon = next((i for i, t in enumerate(entry) if t.text == ":"), None)
            if colon is None or entry[0].text == "...":
                continue
            key_tok = entry[1] if entry[0].text == "[" and len(entry) > 1 else entry[0]
            key = key_tok.text
            prop = key if key.startswith("--") else kebab(key)
            value = entry[colon + 1:]
            found = []
            for i, t in enumerate(value):
                if t.kind in ("str", "tpl_chunk"):
                    found += css_literals(prop, t.text)
                elif t.kind == "num" and number_value(t.text) != 0 and not key.startswith("--") \
                        and (key == "fontWeight" or key not in UNITLESS_STYLE):
                    before = value[i - 1].text if i else None
                    after = value[i + 1].text if i + 1 < len(value) else None
                    if before in (None, "?", ":", "-") and after in (None, ":"):
                        found.append(("-" if before == "-" else "") + t.text)
            if found:
                self.add(doc, "design-literal", value[0].line if value else key_tok.line, f"{key}: {', '.join(found)}")

    def check_text(self, doc):
        toks, n = doc.toks, len(doc.toks)

        def at(j):
            return toks[j] if 0 <= j < n else EXPR_END

        def visible(box_index):
            if box_index < 0:
                return None
            box = doc.boxes[box_index]
            if box.kind == "child" or (box.kind == "attr" and box.attr in VISIBLE_ATTRS):
                return box
            return None

        open_brackets = {}  # box -> stack of brackets open at each token, to tell { key: 'value' } from a ? b : c

        def rendered(k, prev, nxt):
            if prev.text in COMPARISONS or nxt.text in COMPARISONS:
                return False
            if prev.text == ":" and (open_brackets.get(toks[k].box) or [None])[-1] == "{" and not ternary(k):
                return False
            return ((prev.kind == "jsx_expr_start" or prev.text in ("?", ":", "&&", "||", "??", "=>", "return"))
                    and (nxt.kind == "jsx_expr_end" or nxt.text in (":", ")", ",", ";", "}")))

        def ternary(k):
            """Whether the `:` before toks[k] closes a `?` at the same bracket depth."""
            depth = 0
            for j in range(k - 2, -1, -1):
                t = toks[j]
                if t.box != toks[k].box or t.kind == "jsx_expr_start":
                    return False
                if t.kind == "p" and t.text in (")", "]", "}"):
                    depth += 1
                elif t.kind == "p" and t.text in ("(", "[", "{"):
                    if depth == 0:
                        return False
                    depth -= 1
                elif depth == 0 and t.text == "?":
                    return True
                elif depth == 0 and t.text in (",", ";"):
                    return False
            return False

        joined = set()
        for k, tok in enumerate(toks):
            if tok.kind == "p" and tok.text in ("(", "[", "{"):
                open_brackets.setdefault(tok.box, []).append(tok.text)
            elif tok.kind == "p" and tok.text in (")", "]", "}") and open_brackets.get(tok.box):
                open_brackets[tok.box].pop()
            if tok.kind == "jsx_text":
                if RE_LETTER.search(RE_ENTITY.sub("", tok.text)):
                    self.add(doc, "literal-text", tok.line, tok.text[:80])
            elif tok.kind == "jsx_attr_str" and at(k - 1).text in VISIBLE_ATTRS:
                if RE_LETTER.search(tok.text):
                    self.add(doc, "literal-text", tok.line, f"{at(k - 1).text}=\"{tok.text[:60]}\"")
            elif tok.kind == "str" and visible(tok.box) and RE_LETTER.search(tok.text):
                prev, nxt = at(k - 1), at(k + 1)
                if prev.text == "+" or nxt.text == "+":
                    # One finding per container: 'a ' + b + ' c' is one sentence built by concatenation.
                    if RE_WORD.search(tok.text) and tok.box not in joined:
                        joined.add(tok.box)
                        self.add(doc, "concatenated-text", tok.line, tok.text[:60])
                elif rendered(k, prev, nxt):
                    self.add(doc, "literal-text", tok.line, tok.text[:60])
            elif tok.kind == "tpl_start" and visible(tok.box) and tok.end > k:
                static = tok.text.replace("\x00", " ")
                if not RE_LETTER.search(static) or not rendered(k, at(k - 1), at(tok.end + 1)):
                    continue
                if "\x00" in tok.text and RE_WORD.search(static):
                    self.add(doc, "concatenated-text", tok.line, static.strip()[:60])
                elif "\x00" not in tok.text:
                    self.add(doc, "literal-text", tok.line, static.strip()[:60])

    def check_css(self, doc):
        rel = doc.rel
        tokens, icons = self.owned("tokens", rel), self.owned("icons", rel)
        for decl in doc.decls:
            if decl.descriptor:
                continue
            if not tokens:
                found = css_literals(decl.prop, decl.value)
                if found:
                    self.add(doc, "design-literal", decl.line, ", ".join(found))
            for m in RE_VAR.finditer(decl.value):
                if m.group(2) == ",":
                    self.add(doc, "token-fallback", decl.line, m.group(1))
                if m.group(1) not in self.defined_tokens:
                    self.add(doc, "undefined-token", decl.line, m.group(1))
        if not icons:
            for text, line in doc.strings:
                if RE_EMOJI.search(text):
                    self.add(doc, "emoji", line, RE_EMOJI.search(text).group())

    def check_test(self, doc):
        toks, n = doc.toks, len(doc.toks)
        counted = set()  # a selector string already reported through the call that takes it

        def at(j):
            return toks[j] if 0 <= j < n else EXPR_END

        def locator(line, detail):
            self.add(doc, "test-locator", line, detail)

        def selector_arg(k):
            """(index, text) of the string selector passed as the first argument of the call at toks[k]."""
            arg = at(k + 2)
            if arg.kind == "str":
                return k + 2, arg.text
            if arg.kind == "tpl_start":
                return k + 2, arg.text.replace("\x00", "")
            return None, None

        for spec, _, line in doc.imports:
            if "jsdom" in spec or "happy-dom" in spec:
                self.add(doc, "dom-emulation", line, spec)
        for start, _, text in doc.comments:
            m = re.search(r"@(?:vitest|jest)-environment\s+(\S*(?:jsdom|happy-dom)\S*)", text)
            if m:
                self.add(doc, "dom-emulation", start, m.group(1))
        for k, tok in enumerate(toks):
            text = tok.text
            if tok.kind == "id":
                if "ByTestId" in text:
                    locator(tok.line, text)
                elif text in ("querySelector", "querySelectorAll", "getElementById", "getElementsByClassName",
                              "getElementsByTagName", "waitForSelector"):
                    locator(tok.line, text)
                elif text in ("$", "$$", "$eval", "$$eval") and at(k - 1).text in (".", "?.") and at(k + 1).text == "(":
                    locator(tok.line, f"{text}(")
                elif (text == "locator" or (text in PAGE_SELECTOR_METHODS and at(k - 1).text == "." and at(k - 2).text in ("page", "frame"))
                      or (text in ("get", "find") and at(k - 1).text == "." and at(k - 2).text == "cy")) and at(k + 1).text == "(":
                    index, selector = selector_arg(k)
                    if selector is not None and not RE_PERCEIVED_SELECTOR.match(selector):
                        counted.add(index)
                        locator(tok.line, f"{text}({selector[:40]!r})")
                elif text == "By" and at(k + 1).text == "." and at(k + 2).text in ("id", "css", "cssSelector", "xpath", "className", "tagName"):
                    locator(tok.line, f"By.{at(k + 2).text}")
            elif tok.kind in ("str", "tpl_start", "jsx_attr_str", "jsx_attr") and k not in counted \
                    and re.search(r"data-test-?id", text):
                locator(tok.line, "data-testid")

    def check_dom_configs(self):
        sections = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
        for rel in self.package_files:
            path = self.root / rel
            text = path.read_text(encoding="utf-8", errors="replace")
            try:
                data = json.loads(text)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            lines = text.split("\n")
            hits = [name for section in sections if isinstance(data.get(section), dict)
                    for name in data[section] if "jsdom" in name or "happy-dom" in name]
            jest = data.get("jest")
            if isinstance(jest, dict) and isinstance(jest.get("testEnvironment"), str) \
                    and re.search("jsdom|happy-dom", jest["testEnvironment"]):
                hits.append(jest["testEnvironment"])
            for name in hits:
                line = next((i + 1 for i, l in enumerate(lines) if f'"{name}"' in l), 1)
                self.findings.append(Finding(rel, line, "dom-emulation", snippet(lines, line), name))
        for rel in self.test_configs:
            doc = self.js.get(rel)
            if doc is None and rel.endswith(".json"):
                text = (self.root / rel).read_text(encoding="utf-8", errors="replace")
                for i, line_text in enumerate(text.split("\n"), 1):
                    if re.search("jsdom|happy-dom", line_text):
                        self.findings.append(Finding(rel, i, "dom-emulation", line_text.strip()[:200]))
                continue
            if doc is None or self.is_test(rel):
                continue
            for tok in doc.toks:
                if tok.kind in ("str", "tpl_chunk") and re.search("jsdom|happy-dom", tok.text):
                    self.add(doc, "dom-emulation", tok.line, tok.text[:60])

    def check_unused_exports(self):
        used = {rel: set() for rel in self.js}
        for rel, doc in self.js.items():
            for spec, names, _ in doc.imports:
                target = self.resolve(rel, spec)
                if target is None:
                    continue
                if names == EVERYTHING:
                    used[target] = EVERYTHING
                elif used[target] != EVERYTHING:
                    used[target] |= names
            for pattern, _ in doc.globs:
                negate = pattern.startswith("!")
                if negate or not pattern.startswith("."):
                    continue
                regex = glob_regex(posixpath.normpath(posixpath.join(posixpath.dirname(rel), pattern)))
                for target in self.js:
                    if regex.match(target):
                        used[target] = EVERYTHING
        entries = self.sets["entries"]
        for doc in self.sources():
            rel = doc.rel
            if used[rel] == EVERYTHING:
                continue
            entry = re.match(r"(?:main|index)\.", posixpath.basename(rel)) or rel in entries
            for name, line in doc.exports.items():
                if name in used[rel] or (name == "default" and entry):
                    continue
                self.add(doc, "unused-export", line, name)

    def streams(self):
        """Normalized token streams for copy detection: TSX/JSX markup and CSS declarations."""
        out = []
        for doc in self.sources():
            if not doc.rel.endswith((".tsx", ".jsx")) or self.owned("tokens", doc.rel):
                continue
            stream, toks, k = [], doc.toks, 0
            while k < len(toks):
                tok = toks[k]
                if tok.top and tok.kind == "id" and tok.text in ("import", "export") and k + 1 < len(toks) \
                        and (tok.text == "import" and toks[k + 1].text not in ("(", ".")
                             or tok.text == "export" and toks[k + 1].text in ("{", "*", "type") and self._reexport(toks, k)):
                    k = self._statement_end(toks, k)
                    continue
                kind = tok.kind
                if kind in ("str", "jsx_attr_str"):
                    norm = "$s"
                elif kind == "num":
                    norm = "$n"
                elif kind == "tpl_chunk":
                    norm = "$t"
                elif kind == "jsx_text":
                    norm = "$x"
                elif kind == "regex":
                    norm = "$r"
                elif kind == "jsx_open":
                    norm = "<" + tok.text
                elif kind == "jsx_close":
                    norm = "</" + tok.text
                elif kind == "jsx_attr":
                    norm = "@" + tok.text
                else:
                    norm = tok.text
                stream.append((norm, tok.line))
                k += 1
            out.append((doc, stream))
        for rel, doc in self.css.items():
            if rel in self.sets["roots"] and not self.owned("tokens", rel) and not self.is_test(rel):
                out.append((doc, [("css:" + t, line) for t, line in doc.body]))
        return out

    @staticmethod
    def _reexport(toks, k):
        for j in range(k + 1, min(len(toks), k + 400)):
            if toks[j].text == "from" and j + 1 < len(toks) and toks[j + 1].kind == "str":
                return True
            if toks[j].text in (";",) or (toks[j].kind == "id" and toks[j].text in ("export", "import", "const", "function")):
                return False
        return False

    @staticmethod
    def _statement_end(toks, k):
        for j in range(k + 1, len(toks)):
            if toks[j].kind == "str" and (toks[j - 1].text == "from" or j == k + 1):
                return j + 2 if j + 1 < len(toks) and toks[j + 1].text == ";" else j + 1
        return len(toks)

    def check_copies(self):
        width = MIN_COPY_TOKENS
        streams = [(doc, s) for doc, s in self.streams() if len(s) >= width]
        vocabulary, encoded = {}, []
        for _, stream in streams:
            encoded.append([vocabulary.setdefault(tok, len(vocabulary) + 1) for tok, _ in stream])
        base, modulus = 1_000_003, (1 << 61) - 1
        power = pow(base, width - 1, modulus)
        first, groups = {}, {}
        for f, ids in enumerate(encoded):
            h = 0
            for x in ids[:width]:
                h = (h * base + x) % modulus
            for p in range(len(ids) - width + 1):
                if p:
                    h = ((h - ids[p - 1] * power) * base + ids[p + width - 1]) % modulus
                if h in groups:
                    groups[h].append((f, p))
                elif h in first:
                    groups[h] = [first.pop(h), (f, p)]
                else:
                    first[h] = (f, p)
        sibling = {}
        for locations in groups.values():
            exact = {}
            for f, p in locations:
                exact.setdefault(tuple(encoded[f][p:p + width]), []).append((f, p))
            for same in exact.values():
                if len(same) < 2:
                    continue
                files = {}
                for f, p in same:
                    files.setdefault(f, []).append(p)
                for f, p in same:
                    other = next(((g, ps[0]) for g, ps in files.items() if g != f), None)
                    if other is None:
                        ps = files[f]
                        other = (f, ps[0]) if p - ps[0] >= width else (f, ps[-1]) if ps[-1] - p >= width else None
                    if other is not None:
                        sibling[(f, p)] = other
        by_file = {}
        for f, p in sibling:
            by_file.setdefault(f, []).append(p)
        for f, positions in by_file.items():
            positions.sort()
            doc, stream = streams[f]
            start = previous = positions[0]
            for p in positions[1:] + [None]:
                if p is not None and p == previous + 1:
                    previous = p
                    continue
                g, q = sibling[(f, start)]
                other_doc, other_stream = streams[g]
                size = previous - start + width
                self.add(doc, "copied-block", stream[start][1],
                         f"{size} tokens also at {other_doc.rel}:{other_stream[q][1]}")
                if p is not None:
                    start = previous = p

    def apply_allows(self):
        docs = dict(self.css)
        docs.update(self.js)
        by_file = {}
        for finding in self.findings:
            by_file.setdefault(finding.file, []).append(finding)
        for rel, doc in docs.items():
            allows = allows_in(doc.comments)
            if not allows:
                continue
            open_allows = []
            for end, rule, reason in allows:
                if rule not in RULES or rule == "allow-comment":
                    self.findings.append(Finding(rel, end, "allow-comment", snippet(doc.lines, end), f"unknown rule {rule!r}"))
                elif not RE_LETTER.search(reason):
                    self.findings.append(Finding(rel, end, "allow-comment", snippet(doc.lines, end), f"{rule}: no reason given"))
                else:
                    open_allows.append([end, rule, reason])
            for finding in sorted(by_file.get(rel, []), key=lambda f: f.line):
                for entry in open_allows:
                    if entry[1] == finding.rule and entry[0] in (finding.line, finding.line - 1):
                        finding.allowed = entry[2]
                        open_allows.remove(entry)
                        break


# --------------------------------------------------------------------------- baseline


def count(findings):
    counts = {}
    for finding in findings:
        if not finding.allowed:
            rules = counts.setdefault(finding.file, {})
            rules[finding.rule] = rules.get(finding.rule, 0) + 1
    return counts


def load_baseline(path):
    if not path.is_file():
        return None
    return parse_baseline(path.read_text(encoding="utf-8"), path.name)


def parse_baseline(text, name):
    try:
        data = json.loads(text)
    except ValueError as error:
        raise ConfigError(f"{name} is not valid JSON: {error}") from error
    counts = data.get("counts") if isinstance(data, dict) and data.get("version") == BASELINE_VERSION else None
    if not isinstance(counts, dict) or not all(
            isinstance(rules, dict) and all(isinstance(r, str) and type(c) is int and c > 0 for r, c in rules.items())
            for rules in counts.values()):
        raise ConfigError(f"{name} must be {{\"version\": {BASELINE_VERSION}, \"counts\": {{file: {{rule: positive count}}}}}}")
    return counts


def compare(counts, baseline):
    rises, falls = [], []
    for file, rules in counts.items():
        for rule, n in rules.items():
            allowed = baseline.get(file, {}).get(rule, 0)
            if n > allowed:
                rises.append({"file": file, "rule": rule, "count": n, "baseline": allowed})
    for file, rules in baseline.items():
        for rule, allowed in rules.items():
            n = counts.get(file, {}).get(rule, 0)
            if n < allowed:
                falls.append({"file": file, "rule": rule, "count": n, "baseline": allowed})
    return rises, falls


@contextlib.contextmanager
def baseline_lock(root):
    """Hold tmp/web-factoring.lock while the baseline is read, compared and rewritten."""
    path = root / "tmp" / "web-factoring.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temp, 0o644)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def baseline_text(counts):
    return json.dumps({"version": BASELINE_VERSION, "counts": counts}, indent=2, sort_keys=True) + "\n"


# --------------------------------------------------------------------------- trust

# The change being checked can also edit web-factoring.json and the baseline, so the gate
# walks their committed history from a recorded anchor commit (trustedFrom) through HEAD to
# the working tree, and refuses any step that lets more through than the step before it.
# Moving trustedFrom, alone in its own commit, is the recorded owner agreement that
# accepts everything before it.
#
# Added entries under these keys exempt more code; one that covers only files that did
# not exist yet (a new shared home, a new entry point) exempts nothing old. A new tests
# glob may not cover source under roots at all: that would exempt new code from every
# source rule.
NEW_PATH_KEYS = ("tests", "entries", "tokens", "primitives", "icons", "apiClient", "logger", "storage", "messages")
# Removed entries under these check less of what already existed.
COVERING_KEYS = ("roots", "tests", "vendorSdks")
# A change to these changes which literals and imports count at all.
SETTING_KEYS = ("styling", "iconLibrary")
# A new file may carry debt from a file whose count fell when at least this share of its
# lines with letters left that file in the same step: a rename, a move or a split. Git's
# own rename threshold is the same 50%.
CARRIED_SHARE = 0.5
CHECKER_PATH = "scripts/web-factoring-check.py"
# SHA-256 of every released checker since the trust walk began. A step whose committed
# checker is neither one of these nor this checker gets no allowance for debt newly in
# view, so a doctored copy cannot vouch for itself. scripts/test_web_factoring_check.py in
# agent-standards fails when a committed release is missing here.
KNOWN_RELEASES = frozenset({
})


class GitHistory:
    """Committed copies of repository files, read through git. A path that is not in a
    commit is None; every other git failure is an error that stops the run."""

    def __init__(self, root):
        self.root = root
        self.prefix = self.run("rev-parse", "--show-prefix").stdout.strip()
        self.top = Path(self.run("rev-parse", "--show-toplevel").stdout.strip())

    def run(self, *args, ok=(0,), cwd=None, env=None, timeout=60):
        try:
            done = subprocess.run(["git", "-C", str(cwd or self.root), *args], capture_output=True, text=True,
                                  timeout=timeout, env=env)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ConfigError(f"git {' '.join(args)}: {error}") from error
        if done.returncode not in ok:
            raise ConfigError(f"git {' '.join(args)} exited {done.returncode}: {done.stderr.strip()}")
        return done

    def commit(self, ref):
        return self.run("rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()

    def parent(self, commit):
        return self.commit(f"{commit}^")

    def is_ancestor(self, older, newer):
        return self.run("merge-base", "--is-ancestor", older, newer, ok=(0, 1)).returncode == 0

    def chain(self, anchor, head, paths):
        """First-parent commits after anchor up to head that change one of paths, oldest first."""
        # Pathspecs here are relative to the root (git -C root), not to the repository top.
        return self.run("rev-list", "--first-parent", "--reverse", f"{anchor}..{head}", "--", *sorted(paths)).stdout.split()

    def show(self, commit, rel):
        if commit is None:
            path = self.root / rel
            return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        listed = self.run("ls-tree", "--full-tree", commit, "--", self.prefix + rel).stdout
        if not listed.strip():
            return None
        return self.run("show", f"{commit}:{self.prefix}{rel}").stdout

    def files(self, commit):
        """Files of a commit, or of the working tree (tracked and untracked, not ignored) for None."""
        if commit is None:
            listed = self.run("ls-files", "-z", "--cached", "--others", "--exclude-standard").stdout
            return sorted({name for name in listed.split("\0") if name and (self.root / name).is_file()})
        scope = ("--", self.prefix) if self.prefix else ()
        listed = self.run("ls-tree", "--full-tree", "-r", "--name-only", "-z", commit, *scope).stdout
        return [name[len(self.prefix):] for name in listed.split("\0") if name]

    def extract(self, commit, into):
        """Write a commit's files into the folder `into` through a throwaway index, leaving the
        repository's own index and worktrees untouched. Returns this root's folder within it."""
        index = into / ".trust-index"
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        try:
            self.run("read-tree", commit, cwd=self.top, env=env, timeout=300)
            self.run("checkout-index", "--all", "--force", f"--prefix={into}/", cwd=self.top, env=env, timeout=300)
        finally:
            index.unlink(missing_ok=True)
        return into / self.prefix if self.prefix else into

    def changed(self, commit):
        """Files a commit changed, or that differ from HEAD in the working tree for None."""
        if commit is None:
            # "XY path" entries; a rename or copy is followed by its source path with no XY prefix.
            entries = iter(self.run("status", "--porcelain", "-z", "--untracked-files=all").stdout.split("\0"))
            names = []
            for entry in entries:
                if entry:
                    names.append(entry[3:])
                    if entry[0] in "RC" or entry[1] in "RC":
                        names.append(next(entries))
        else:
            names = self.run("diff-tree", "--no-commit-id", "-r", "--name-only", "-z", commit).stdout.split("\0")
        return sorted(n[len(self.prefix):] for n in names if n and n.startswith(self.prefix))


class Step:
    """The gate's inputs as one commit (or the working tree, commit None) left them."""

    def __init__(self, history, commit, config, baseline, checker, config_text=None):
        self.history, self.commit = history, commit
        self.config, self.baseline, self.checker = config, baseline, checker
        self.config_text = config_text
        self._files = None

    @property
    def files(self):
        if self._files is None:
            self._files = self.history.files(self.commit)
        return self._files

    def read(self, rel):
        return self.history.show(self.commit, rel)


def committed_step(history, commit, root):
    """The Step a commit left, or None before web-factoring.json existed."""
    text = history.show(commit, CONFIG_FILE)
    if text is None:
        return None
    try:
        config = parse_config(text, root, check_paths=False)
    except ConfigError as error:
        raise ConfigError(f"{CONFIG_FILE} at {commit[:12]}: {error}") from error
    source = history.show(commit, config["baseline"])
    baseline = {} if source is None else parse_baseline(source, f"{config['baseline']} at {commit[:12]}")
    return Step(history, commit, config, baseline, history.show(commit, CHECKER_PATH), text)


def totals(baseline):
    out = {}
    for rules in baseline.values():
        for rule, n in rules.items():
            out[rule] = out.get(rule, 0) + n
    return out


class NullAudit:
    def event(self, level, event, **fields):
        pass


def known_checker(text):
    """A committed checker text this run may execute to measure debt: a known release, or
    this checker itself. None (no checker committed) means this running checker."""
    if text is None or text == Path(__file__).read_text(encoding="utf-8"):
        return True
    return hashlib.sha256(text.encode("utf-8")).hexdigest() in KNOWN_RELEASES


def checker_module(text):
    """The checker a step committed, loaded from its text; this running checker when the
    step has none committed (a project that runs the template directly). Later releases
    call its parse_config(text, root, check_paths), Scanner(root, config, audit).run() and
    count(findings): keep those entry points stable."""
    if text is None:
        return sys.modules[__name__]
    module = type(sys)("web_factoring_check_committed")
    exec(compile(text, CHECKER_PATH, "exec"), module.__dict__)
    return module


class Debt(dict):
    """visible_debt's result: {(file, rule): count}, why it may be empty, and its cost."""
    refused = None
    elapsed_ms = 0


def visible_debt(history, parent, before, after, scratch):
    """Per (file, rule), how much more the `after` config and checker find than the `before`
    ones in the parent tree: debt that existed before the step and has just come into view.
    Code the step added is not in the parent tree, so it can never be counted here. Each
    step's config is read by that step's own checker, and only known releases are run."""
    debt = Debt()
    unknown = [s.commit or "working tree" for s in (before, after) if not known_checker(s.checker)]
    if unknown:
        debt.refused = f"{CHECKER_PATH} at {', '.join(c[:12] for c in unknown)} is not a known release"
        return debt
    started = time.monotonic()
    folder = Path(tempfile.mkdtemp(prefix="trust-", dir=scratch))
    try:
        tree = history.extract(parent, folder)
        counts = []
        for step in (before, after):
            module = checker_module(step.checker)
            config = module.parse_config(step.config_text, tree, check_paths=False)
            counts.append(module.count(module.Scanner(tree, config, NullAudit()).run()))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    old, new = counts
    for file, rules in new.items():
        for rule, n in rules.items():
            if n > old.get(file, {}).get(rule, 0):
                debt[(file, rule)] = n - old.get(file, {}).get(rule, 0)
    debt.elapsed_ms = round((time.monotonic() - started) * 1000)
    return debt


def worded(text):
    return {line.strip() for line in (text or "").splitlines() if re.search(r"[A-Za-z]", line)}


def carried_share(text, source_before, source_after):
    """The share of a new file's lines with letters that left the source file in this step."""
    lines = worded(text)
    left = worded(source_before) - worded(source_after)
    return len(lines & left) / len(lines) if lines else 0.0


def relaxations(before, after, parent, visible):
    """(relaxations, allowances): each way Step `after` lets through more than Step `before`,
    and each rise it was allowed. `parent` is `after`'s parent tree (files and read());
    visible() computes visible_debt for this step, called only when a rise needs it."""
    existing = parent.files
    old, new = before.config, after.config
    found, allowed = [], []

    def covering(entry, files):
        hit = PathSet([entry])
        return sorted(f for f in files if f in hit)[:5]

    for entry in sorted(set(new["exclude"]) - set(old["exclude"])):
        found.append({"key": "exclude", "added": entry})
    roots = PathSet(new["roots"])
    for key in NEW_PATH_KEYS:
        if key == "messages" and not old["messages"]:
            continue  # naming the first catalogue switches the text rules on
        for entry in sorted(set(new[key]) - set(old[key])):
            hit = covering(entry, existing)
            if key == "tests" and not hit:
                hit = [f for f in covering(entry, after.files) if f in roots]
            if hit:
                found.append({"key": key, "added": entry, "covers": hit})
    for key in COVERING_KEYS:
        for entry in sorted(set(old[key]) - set(new[key])):
            if key == "vendorSdks" or covering(entry, existing):
                found.append({"key": key, "removed": entry})
    if old["messages"] and not new["messages"]:
        found.append({"key": "messages", "removed": old["messages"], "effect": "text rules no longer apply"})
    for key in SETTING_KEYS:
        if old[key] != new[key]:
            found.append({"key": key, "was": old[key], "now": new[key]})

    falls = {}
    for file, rules in before.baseline.items():
        for rule, n in rules.items():
            drop = n - after.baseline.get(file, {}).get(rule, 0)
            if drop > 0:
                falls[(file, rule)] = drop
    rescoped = {k: v for k, v in old.items() if k != "trustedFrom"} != {k: v for k, v in new.items() if k != "trustedFrom"} \
        or before.checker != after.checker
    in_view = None
    existed = set(existing)
    for file, rules in sorted(after.baseline.items()):
        for rule, n in sorted(rules.items()):
            was = before.baseline.get(file, {}).get(rule, 0)
            rise = n - was
            if rise <= 0:
                continue
            if file not in existed:
                text = after.read(file)
                for (source, source_rule), drop in sorted(falls.items()):
                    if rise and source_rule == rule and drop and \
                            carried_share(text, parent.read(source), after.read(source)) >= CARRIED_SHARE:
                        moved = min(rise, drop)
                        falls[(source, rule)] -= moved
                        rise -= moved
                        allowed.append({"file": file, "rule": rule, "count": moved, "why": "carried", "from": source})
            if rise and rescoped:
                if in_view is None:
                    in_view = visible()
                seen = min(rise, in_view.get((file, rule), 0))
                if seen:
                    in_view[(file, rule)] -= seen
                    rise -= seen
                    allowed.append({"file": file, "rule": rule, "count": seen, "why": "existing debt newly in view"})
            if rise:
                refused = getattr(in_view, "refused", None)
                found.append({"key": "baseline", "file": file, "rule": rule, "count": n, "was": was,
                              **({"in_view": refused} if refused else {})})
    return found, allowed


def anchor_move(before, after, changed):
    """None, or the relaxation of a trustedFrom move that is not alone in its step."""
    if before.config["trustedFrom"] == after.config["trustedFrom"]:
        return None
    same = {k: v for k, v in before.config.items() if k != "trustedFrom"} == \
           {k: v for k, v in after.config.items() if k != "trustedFrom"}
    if changed == [CONFIG_FILE] and same and before.baseline == after.baseline:
        return None
    return {"key": "trustedFrom", "was": before.config["trustedFrom"], "now": after.config["trustedFrom"],
            "reason": "trustedFrom moves only in a commit that changes nothing else", "changed": changed[:10]}


def trust_walk(history, root, config, proposed, scratch):
    """Walk trustedFrom..HEAD, then the working tree whose baseline is `proposed` (the file
    on disk, or what --init-baseline/--update-baseline would write). Returns the anchor, the
    steps compared, relaxations, allowances and trustedFrom moves (each tagged with its
    commit) and the parent-tree scans made. Every run repeats the scans of every step
    since trustedFrom; moving trustedFrom forward is also how that history is shortened."""
    anchor = history.commit(config["trustedFrom"])
    head = history.commit("HEAD")
    if not history.is_ancestor(anchor, head):
        raise ConfigError(f"{CONFIG_FILE}: trustedFrom {config['trustedFrom']} is not an ancestor of HEAD")
    before = committed_step(history, anchor, root)
    paths = {CONFIG_FILE, CHECKER_PATH, config["baseline"]} | ({before.config["baseline"]} if before else set())
    working = Step(history, None, config, proposed, history.show(None, CHECKER_PATH), history.show(None, CONFIG_FILE))
    scans = []

    def measure(parent, b, a):
        debt = visible_debt(history, parent, b, a, scratch)
        scans.append({"parent": parent, "ms": debt.elapsed_ms, "refused": debt.refused})
        return debt

    found, allowed, moves, steps = [], [], [], 0
    for commit in history.chain(anchor, head, paths) + [None]:
        after = working if commit is None else committed_step(history, commit, root)
        if after is None:
            raise ConfigError(f"{commit[:12]} removed {CONFIG_FILE} after trustedFrom")
        if before is not None:
            label = commit or "working tree"
            move = anchor_move(before, after, history.changed(commit))
            if move:
                found.append(dict(move, commit=label))
            elif before.config["trustedFrom"] != after.config["trustedFrom"]:
                moves.append({"commit": label, "was": before.config["trustedFrom"], "now": after.config["trustedFrom"]})
            parent = head if commit is None else history.parent(commit)
            tree = Step(history, parent, None, None, None)
            relaxed, permitted = relaxations(before, after, tree, lambda b=before, a=after, p=parent: measure(p, b, a))
            found += [dict(r, commit=label) for r in relaxed]
            allowed += [dict(a, commit=label) for a in permitted]
            steps += 1
        before = after
    return {"anchor": anchor, "steps": steps, "relaxed": found, "allowed": allowed, "moves": moves, "scans": scans}


# --------------------------------------------------------------------------- CLI


class Audit:
    """One-line JSON audit records with a timestamp, severity and fixed event label."""

    def __init__(self, path):
        self.path = path
        self.handle = open(path, "a", encoding="utf-8")

    def event(self, level, event, **fields):
        record = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
                  "level": level, "event": event, **fields}
        self.handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.handle.flush()

    def close(self):
        self.handle.close()


EPILOG = """\
configuration (<root>/web-factoring.json, repo-relative paths; globs allowed where noted):
  roots         source folders to check (required)
  styling       "css-modules", "tailwind" or "plain-css" (required)
  tests         test file globs; only test-locator and dom-emulation apply there
  tokens        files that make up the token layer
  primitives    the shared primitives folder
  icons         the icon module file or folder; iconLibrary is its package (default lucide-react)
  apiClient, logger, storage, messages
                files or folders that own that concern; set messages only where localization
                applies: the text rules check components only when it is set
  vendorSdks    package-name prefixes only apiClient may import
  entries       entry-point globs whose default export needs no importer (main.* and index.* already are)
  exclude       globs never read
  baseline      baseline file (default web-factoring-baseline.json)
  trustedFrom   full commit SHA the trusted history is checked from (required)

rules:
""" + "\n".join(f"  {rule:<20}{text}" for rule, text in RULES.items()) + """

exceptions:
  A comment `web-factoring-allow: <rule-id> <reason>` on the line before a finding, or on
  its line, allows that one occurrence. A missing reason is itself a violation. Prefer the
  baseline; keep exceptions rare.

output:
  stdout prints only the audit log path, tmp/logs/web-factoring-<timestamp>.log. Every
  finding, with file, line, rule and snippet, is in tmp/logs/web-factoring-report.json.

trusted history:
  The change being checked can edit web-factoring.json and the baseline too, so every run
  walks their committed history from trustedFrom (a full commit SHA in web-factoring.json)
  through HEAD to the working tree, and a step fails the run when it:
    raises a (file, rule) count beyond debt that already existed and has just come into
    view (the step's parent tree scanned with the old and with the new config and checker:
    a new root, a removed exclusion, text rules switched on, a checker upgrade; only a
    checker that is a known release or this checker is run for that) or that a
    new file carries from a file whose count fell (half its worded lines left that file:
    a rename, move or split);
    adds an exclusion; adds an owner, tests or entries path covering files that already
    existed, or a tests glob covering source under roots; removes a root, tests glob or
    vendor SDK that covered existing files; drops the message catalogue; changes styling
    or iconLibrary; or moves trustedFrom together with any other change.
  Moving trustedFrom forward, alone in its own commit, is the owner's recorded agreement to
  everything before it; each run logs it. The walk needs history back to trustedFrom: a
  CI checkout must not be shallow, and every run repeats the scans of steps since
  trustedFrom. --update-baseline and --init-baseline write only what the walk allows.

exit status:
  0 pass, 1 a (file, rule) count above the baseline, a refused baseline change or a
  relaxation since trustedFrom, 2 usage or configuration error (including unusable history).

examples:
  python3 scripts/web-factoring-check.py
  python3 scripts/web-factoring-check.py --update-baseline --dry-run
  python3 scripts/web-factoring-check.py --init-baseline --yes
"""


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="web-factoring-check.py",
        description="Check a web package against the web-factoring standard and gate new violations "
                    "against a committed baseline that may only shrink. With no mode flag it checks.",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", help="repository root holding web-factoring.json "
                                       "(default: the parent of this script's folder)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update-baseline", action="store_true",
                      help="lower or remove baseline entries to the current counts; refuses (exit 1) if any count rose")
    mode.add_argument("--init-baseline", action="store_true",
                      help="write the first baseline from the current counts; only when none exists; needs --yes")
    parser.add_argument("--yes", action="store_true", help="confirm --init-baseline")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --update-baseline or --init-baseline, log the change without writing it")
    args = parser.parse_args(argv)
    if args.dry_run and not (args.update_baseline or args.init_baseline):
        parser.error("--dry-run applies only to --update-baseline and --init-baseline")
    if args.yes and not args.init_baseline:
        parser.error("--yes applies only to --init-baseline")
    if args.init_baseline and not (args.yes or args.dry_run):
        parser.error("--init-baseline writes the baseline file: pass --yes to confirm, or --dry-run")
    return args


def run(args, root, audit):
    with baseline_lock(root):
        return gate(args, root, audit, GitHistory(root))


def gate(args, root, audit, history):
    config = load_config(root)
    audit.event("info", "config.loaded", styling=config["styling"], roots=config["roots"], baseline=config["baseline"])
    scanner = Scanner(root, config, audit)
    findings = scanner.run()
    counts = count(findings)
    rule_totals = totals(counts)
    audit.event("info", "scan.summary", js_files=len(scanner.js), css_files=len(scanner.css),
                findings=sum(rule_totals.values()), allowed=sum(1 for f in findings if f.allowed), rules=rule_totals)
    baseline_path = root / config["baseline"]
    baseline = load_baseline(baseline_path)
    if baseline is None and not args.init_baseline:
        audit.event("warn", "baseline.missing", path=config["baseline"],
                    hint="create it with --init-baseline --yes; until then every finding counts as new")
    rises, falls = compare(counts, baseline or {})
    report = {"generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "root": str(root), "baseline": config["baseline"], "rules": rule_totals,
              "exceeded": rises, "reducible": falls, "findings": [f.record() for f in findings]}
    report_path = root / "tmp" / "logs" / REPORT_FILE
    write_atomic(report_path, json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    audit.event("info", "report.written", path=str(report_path))
    if scanner.unbalanced:
        audit.event("error", "scan.misread", files=scanner.unbalanced,
                    reason="findings after the misread point are unreliable, so the baseline is not consulted or written")
        return 1

    # What this run would leave as the baseline: the counts it writes, or the file as it is.
    # A baseline-writing mode proposes the measured counts; the trust walk decides whether
    # any rise among them is allowed (debt newly in view, or carried by a moved file).
    proposed = counts if args.init_baseline or args.update_baseline else baseline or {}
    walk = trust_walk(history, root, config, proposed, root / "tmp")
    relaxed, permitted, moves = walk["relaxed"], walk["allowed"], walk["moves"]
    audit.event("info", "trust.walked", trusted_from=walk["anchor"], steps=walk["steps"], relaxed=len(relaxed),
                scans=walk["scans"])
    for move in moves:
        audit.event("warn", "trust.anchor_moved", **move, note="the owner's recorded agreement to everything before it")
    for allowance in permitted:
        audit.event("info", "trust.allowed", **allowance)
    for change in relaxed:
        audit.event("error", "trust.relaxed", **change,
                    hint="the baseline may only shrink and the configuration may not exempt existing code; fix "
                         "the code, or with the owner's explicit agreement move trustedFrom past the change")
    if relaxed:
        if args.init_baseline or args.update_baseline:
            audit.event("error", "baseline.refused", path=config["baseline"],
                        reason="the baseline may only shrink, except for debt newly in view or carried by a moved file")
        return 1

    if args.init_baseline:
        if baseline is not None:
            audit.event("error", "baseline.refused", path=config["baseline"],
                        reason="a baseline already exists; it may only shrink, through --update-baseline")
            return 1
        if args.dry_run:
            audit.event("info", "baseline.dry_run", path=config["baseline"], entries=sum(len(r) for r in counts.values()))
            return 0
        write_atomic(baseline_path, baseline_text(counts))
        audit.event("info", "baseline.written", path=config["baseline"], entries=sum(len(r) for r in counts.values()))
        return 0

    by_key = {}
    for finding in findings:
        if not finding.allowed:
            by_key.setdefault((finding.file, finding.rule), []).append({"line": finding.line, "snippet": finding.snippet})
    if args.update_baseline:
        if baseline is None:
            audit.event("error", "baseline.refused", path=config["baseline"],
                        reason="no baseline to update; create the first with --init-baseline --yes")
            return 1
        # A rise over the baseline file needs the walk's allowance for this working tree;
        # with no committed baseline to compare against, nothing is allowed.
        room = {}
        for allowance in permitted:
            if allowance["commit"] == "working tree":
                key = (allowance["file"], allowance["rule"])
                room[key] = room.get(key, 0) + allowance["count"]
        unexplained = [r for r in rises if r["count"] - r["baseline"] > room.get((r["file"], r["rule"]), 0)]
        for rise in unexplained:
            audit.event("error", "baseline.exceeded", **rise, findings=by_key.get((rise["file"], rise["rule"]), [])[:20])
        if unexplained:
            audit.event("error", "baseline.refused", path=config["baseline"],
                        reason="counts rose; the baseline may only shrink", rises=len(unexplained))
            return 1
        for rise in rises:
            audit.event("warn", "baseline.raised", **rise)
        for fall in falls:
            audit.event("info", "baseline.lowered", **fall)
        if args.dry_run:
            audit.event("info", "baseline.dry_run", path=config["baseline"], lowered=len(falls))
            return 0
        if falls or rises:
            write_atomic(baseline_path, baseline_text(counts))
        audit.event("info", "baseline.written" if falls or rises else "baseline.unchanged", path=config["baseline"],
                    lowered=len(falls), raised=len(rises))
        return 0

    for rise in rises:
        audit.event("error", "baseline.exceeded", **rise, findings=by_key.get((rise["file"], rise["rule"]), [])[:20])
    for fall in falls:
        audit.event("info", "baseline.reducible", **fall, hint="run --update-baseline to lock in the improvement")
    return 1 if rises else 0


def main(argv=None):
    args = parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    if not root.is_dir():
        print(f"web-factoring-check: --root {root} is not a folder", file=sys.stderr)
        return 2
    logs = root / "tmp" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    audit = Audit(logs / f"web-factoring-{stamp}.log")
    print(audit.path)
    started = time.monotonic()
    mode = "init-baseline" if args.init_baseline else "update-baseline" if args.update_baseline else "check"
    audit.event("info", "run.start", mode=mode, dry_run=args.dry_run, root=str(root))
    try:
        status = run(args, root, audit)
    except ConfigError as error:
        audit.event("error", "config.invalid", error=str(error))
        print(f"web-factoring-check: {error}", file=sys.stderr)
        status = 2
    except Exception as error:  # the audit log keeps the cause and stack of any crash
        audit.event("error", "run.failed", error=repr(error), stack=traceback.format_exc())
        status = 1
    audit.event("info" if status == 0 else "error", "run.end", status="pass" if status == 0 else "fail",
                exit=status, duration_ms=round((time.monotonic() - started) * 1000))
    audit.close()
    return status


if __name__ == "__main__":
    sys.exit(main())
