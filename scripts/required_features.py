#!/usr/bin/env python3
"""Discover Cargo `required-features` for Rust test targets and match nextest filtersets.

Reads workspace targets declaring `required-features` from `cargo metadata --no-deps
--format-version 1`, scans only those gated targets' Rust source files for test names,
and evaluates nextest filterset expressions against them.

Used by:
- `nextest_stress.py` (`make test-stress`) and `resumable_nextest.py`
  (`make test-select`) to auto-enable non-Postgres `required-features` before building
  and to print the exact `FEATURES=<crate/feature>` on empty selections;
- `postgres_store_hint.py` (`TEST_SELECT_HINT`) to warn before building when
  a filterset names a Postgres-gated `required-features` target;
- `flake_triage.py` (`make flake-triage`) to infer `FEATURES=` from `RUN=`
  failing binaries or `E=` filtersets.
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess


TEST_ATTR_RE = re.compile(r"^\s*(?:[A-Za-z_]\w*::)*(?:test|rstest|test_case)\b")
PATH_ATTR_RE = re.compile(r'\bpath\s*=\s*"([^"]+)"')
IDENT_START = re.compile(r"[A-Za-z_]")
IDENT_CONT = re.compile(r"[A-Za-z0-9_]")

_ANY_TEST = object()
_DUMMY_PKG = "__intent_unmatched_package__"
_DUMMY_BIN = "__intent_unmatched_binary__"
_DUMMY_TEST = "__intent_unmatched_test__"
_CARGO_METADATA_TIMEOUT = 30


@dataclass(frozen=True)
class GatedTarget:
    package: str
    name: str
    kind: str
    binary_id: str
    src_path: Path
    required_features: tuple[str, ...]
    raw_features: tuple[str, ...]
    default_features: frozenset[str]


def is_postgres_feature(feature: str) -> bool:
    return feature == "postgres" or feature.endswith("/postgres")


def parse_enabled_features(features: str | list[str] | None) -> set[str]:
    if not features:
        return set()
    items = [features] if isinstance(features, str) else list(features)
    enabled: set[str] = set()
    for item in items:
        for part in re.split(r"[ ,]+", (item or "").strip(" ,")):
            if part:
                enabled.add(part)
    return enabled


def merge_features(existing: str | None, extra: list[str]) -> str | None:
    merged: list[str] = []
    for item in [*(re.split(r"[ ,]+", (existing or "").strip(" ,")) if existing else []), *extra]:
        if item and item not in merged:
            merged.append(item)
    return ",".join(merged) if merged else None


def add_features_to_selection(selection: list[str], extra: list[str]) -> list[str]:
    """Return `selection` with `extra` Cargo features merged into its `--features` flag."""
    if not extra:
        return list(selection)
    result = list(selection)
    for index, arg in enumerate(result):
        if arg in ("--features", "-F") and index + 1 < len(result):
            result[index + 1] = merge_features(result[index + 1], extra) or ""
            return result
        if arg.startswith("--features="):
            current = arg.split("=", 1)[1]
            result[index] = f"--features={merge_features(current, extra) or ''}"
            return result
        if arg.startswith("-F") and len(arg) > 2:
            current = arg[2:].removeprefix("=")
            result[index] = f"-F{merge_features(current, extra) or ''}"
            return result
    insert_at = result.index("--workspace") + 1 if "--workspace" in result else 0
    result[insert_at:insert_at] = ["--features", merge_features(None, extra) or ""]
    return result


def load_metadata(intentd_dir: Path, env: dict[str, str] | None = None) -> dict | None:
    """Run `cargo metadata --no-deps --format-version 1` fail-soft; None if unavailable."""
    root = Path(intentd_dir)
    if not (root / "Cargo.toml").is_file():
        return None
    try:
        result = subprocess.run(
            ["cargo", "metadata", "--no-deps", "--format-version", "1"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=_CARGO_METADATA_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _target_kind_and_id(package: str, name: str, kinds: list[str]) -> tuple[str, str] | None:
    if "test" in kinds:
        return "test", f"{package}::{name}"
    if "bin" in kinds:
        return "bin", f"{package}::bin/{name}"
    if "example" in kinds:
        return "example", f"{package}::example/{name}"
    if "bench" in kinds:
        return "bench", f"{package}::bench/{name}"
    return None


def _expand_default_features(features_map: dict) -> frozenset[str]:
    if not isinstance(features_map, dict) or "default" not in features_map:
        return frozenset()
    expanded: set[str] = set()
    pending = list(features_map.get("default") or ())
    while pending:
        item = pending.pop()
        if not isinstance(item, str) or item in expanded:
            continue
        expanded.add(item)
        if item in features_map and isinstance(features_map[item], list):
            pending.extend(features_map[item])
    return frozenset(expanded)


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def gated_targets(metadata: dict) -> tuple[list[GatedTarget], dict[str, set[Path]]]:
    """Return (gated targets, per-package module paths shared by ungated test targets)."""
    members = set(metadata.get("workspace_members") or ())
    targets: list[GatedTarget] = []
    ungated_test_roots: dict[str, list[Path]] = {}
    packages_with_gated: set[str] = set()

    for pkg in metadata.get("packages") or ():
        if not isinstance(pkg, dict):
            continue
        if members and pkg.get("id") not in members:
            continue
        pkg_name = pkg.get("name")
        if not isinstance(pkg_name, str) or not pkg_name:
            continue
        defaults = _expand_default_features(pkg.get("features") or {})
        pkg_ungated_tests: list[Path] = []
        pkg_has_gated = False
        for target in pkg.get("targets") or ():
            if not isinstance(target, dict):
                continue
            if target.get("test") is False:
                continue
            kinds = [k for k in (target.get("kind") or ()) if isinstance(k, str)]
            name = target.get("name")
            src = target.get("src_path")
            if not isinstance(name, str) or not isinstance(src, str) or not name or not src:
                continue
            req = [f for f in (target.get("required-features") or ()) if isinstance(f, str) and f]
            if not req:
                if "test" in kinds:
                    pkg_ungated_tests.append(Path(src))
                continue
            classified = _target_kind_and_id(pkg_name, name, kinds)
            if classified is None:
                continue
            kind, binary_id = classified
            qualified = tuple(f if "/" in f else f"{pkg_name}/{f}" for f in req)
            targets.append(GatedTarget(
                package=pkg_name,
                name=name,
                kind=kind,
                binary_id=binary_id,
                src_path=Path(src),
                required_features=qualified,
                raw_features=tuple(req),
                default_features=defaults,
            ))
            pkg_has_gated = True
        if pkg_has_gated and pkg_ungated_tests:
            packages_with_gated.add(pkg_name)
            ungated_test_roots[pkg_name] = pkg_ungated_tests

    skip_map: dict[str, set[Path]] = {}
    for pkg_name in packages_with_gated:
        shared: set[Path] = set()
        for root_path in ungated_test_roots.get(pkg_name, ()):
            for mod_path in _direct_external_mods(root_path):
                shared.add(_safe_resolve(mod_path))
        if shared:
            skip_map[pkg_name] = shared
    return targets, skip_map


# --- Rust source scanner (for gated targets only) ----------------------------

def _tokenize_rust(text: str) -> list[tuple[str, str]]:
    """Minimal Rust tokenizer stripping comments and keeping strings, attrs, idents, punct."""
    tokens: list[tuple[str, str]] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    depth += 1
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        # Raw strings: r"...", r#"..."#, br"...", cr"..."
        if ch in ("r", "b", "c"):
            j = i
            if ch in ("b", "c") and j + 1 < n and text[j + 1] == "r":
                j += 1
            if text[j] == "r":
                k = j + 1
                while k < n and text[k] == "#":
                    k += 1
                if k < n and text[k] == '"':
                    hashes = "#" * (k - j - 1)
                    end = text.find('"' + hashes, k + 1)
                    if end == -1:
                        i = n
                    else:
                        tokens.append(("STR", text[k + 1:end]))
                        i = end + 1 + len(hashes)
                    continue
        if ch in ("b", "c") and i + 1 < n and text[i + 1] == '"':
            i += 1
            ch = '"'
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append(("STR", "".join(buf)))
            i = j
            continue
        if ch == "'":
            if i + 1 < n and text[i + 1] == "\\":
                j = i + 2
                while j < n and text[j] != "'":
                    j += 2 if text[j] == "\\" else 1
                i = min(j + 1, n)
                continue
            if i + 2 < n and text[i + 2] == "'" and text[i + 1] != "\n":
                i += 3
                continue
            # Lifetime token
            i += 1
            continue
        if ch == "#":
            j = i + 1
            inner = False
            while j < n and text[j].isspace():
                j += 1
            if j < n and text[j] == "!":
                inner = True
                j += 1
                while j < n and text[j].isspace():
                    j += 1
            if j < n and text[j] == "[":
                start = j + 1
                depth = 1
                j += 1
                while j < n and depth > 0:
                    c = text[j]
                    if c == '"':
                        j += 1
                        while j < n:
                            if text[j] == "\\" and j + 1 < n:
                                j += 2
                            elif text[j] == '"':
                                j += 1
                                break
                            else:
                                j += 1
                        continue
                    if c == "/" and j + 1 < n and text[j + 1] == "/":
                        nl = text.find("\n", j + 2)
                        j = n if nl == -1 else nl + 1
                        continue
                    if c == "[":
                        depth += 1
                    elif c == "]":
                        depth -= 1
                    j += 1
                body = text[start:max(start, j - 1)]
                if not inner:
                    tokens.append(("ATTR", body))
                i = j
                continue
            i += 1
            continue
        if IDENT_START.match(ch):
            j = i + 1
            while j < n and IDENT_CONT.match(text[j]):
                j += 1
            tokens.append(("IDENT", text[i:j]))
            i = j
            continue
        tokens.append(("PUNCT", ch))
        i += 1
    return tokens


def _resolve_mod_file(current: Path, is_root: bool, inline: list[str],
                      name: str, path_attr: str | None) -> Path | None:
    if is_root or current.name == "mod.rs":
        base_dirs = [current.parent]
        if is_root and current.stem not in ("lib", "main"):
            base_dirs.append(current.parent / current.stem)
    else:
        base_dirs = [current.parent / current.stem]
    search_dirs = [base.joinpath(*inline) for base in base_dirs]
    if path_attr:
        for directory in [current.parent, *search_dirs]:
            candidate = directory / path_attr
            if candidate.is_file():
                return candidate
        return None
    for directory in search_dirs:
        for candidate in (directory / f"{name}.rs", directory / name / "mod.rs"):
            if candidate.is_file():
                return candidate
    return None


def _skip_balanced(tokens: list[tuple[str, str]], index: int, open_ch: str, close_ch: str) -> int:
    depth = 1
    index += 1
    while index < len(tokens) and depth > 0:
        if tokens[index] == ("PUNCT", open_ch):
            depth += 1
        elif tokens[index] == ("PUNCT", close_ch):
            depth -= 1
        index += 1
    return index


def _direct_external_mods(path: Path) -> list[Path]:
    """External `mod <name>;` file paths declared at the top level of `path`."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    tokens = _tokenize_rust(text)
    found: list[Path] = []
    pending_attrs: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        kind, val = tokens[i]
        if kind == "ATTR":
            pending_attrs.append(val)
            i += 1
            continue
        if kind == "IDENT" and val == "pub":
            i += 1
            if i < n and tokens[i] == ("PUNCT", "("):
                i = _skip_balanced(tokens, i, "(", ")")
            continue
        if kind == "IDENT" and val == "mod" and i + 2 < n and tokens[i + 1][0] == "IDENT":
            mod_name = tokens[i + 1][1]
            if tokens[i + 2] == ("PUNCT", ";"):
                path_attr = None
                for attr in reversed(pending_attrs):
                    match = PATH_ATTR_RE.search(attr)
                    if match:
                        path_attr = match.group(1)
                        break
                resolved = _resolve_mod_file(path, True, [], mod_name, path_attr)
                if resolved is not None:
                    found.append(resolved)
                pending_attrs.clear()
                i += 3
                continue
        if (kind, val) == ("PUNCT", "{"):
            pending_attrs.clear()
            i = _skip_balanced(tokens, i, "{", "}")
            continue
        if (kind, val) == ("PUNCT", ";"):
            pending_attrs.clear()
        elif kind == "IDENT" and val not in ("unsafe", "async", "const", "default", "extern"):
            pending_attrs.clear()
        i += 1
    return found


def target_tests(target: GatedTarget, *, skip_paths: set[Path] = frozenset()) -> tuple[str, ...]:
    """Return test names (with module paths) defined in `target` and its non-shared submodules."""
    tests: list[str] = []
    seen_tests: set[str] = set()
    visited: set[tuple[Path, tuple[str, ...]]] = set()

    def scan(path: Path, prefix: tuple[str, ...], is_root: bool) -> None:
        resolved = _safe_resolve(path)
        key = (resolved, prefix)
        if key in visited or (not is_root and resolved in skip_paths):
            return
        visited.add(key)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        tokens = _tokenize_rust(text)
        pending_attrs: list[str] = []
        mod_stack: list[str] = []
        i = 0
        n = len(tokens)
        while i < n:
            kind, val = tokens[i]
            if kind == "ATTR":
                pending_attrs.append(val)
                i += 1
                continue
            if kind == "IDENT" and val == "pub":
                i += 1
                if i < n and tokens[i] == ("PUNCT", "("):
                    i = _skip_balanced(tokens, i, "(", ")")
                continue
            if kind == "IDENT" and val in ("async", "unsafe", "const", "default"):
                i += 1
                continue
            if kind == "IDENT" and val == "extern":
                i += 1
                if i < n and tokens[i][0] == "STR":
                    i += 1
                continue
            if kind == "IDENT" and val == "mod" and i + 2 < n and tokens[i + 1][0] == "IDENT":
                mod_name = tokens[i + 1][1]
                nxt = tokens[i + 2]
                if nxt == ("PUNCT", ";"):
                    path_attr = None
                    for attr in reversed(pending_attrs):
                        match = PATH_ATTR_RE.search(attr)
                        if match:
                            path_attr = match.group(1)
                            break
                    mod_file = _resolve_mod_file(path, is_root, mod_stack, mod_name, path_attr)
                    pending_attrs.clear()
                    i += 3
                    if mod_file is not None:
                        scan(mod_file, (*prefix, *mod_stack, mod_name), False)
                    continue
                if nxt == ("PUNCT", "{"):
                    mod_stack.append(mod_name)
                    pending_attrs.clear()
                    i += 3
                    continue
            if kind == "IDENT" and val == "fn" and i + 1 < n and tokens[i + 1][0] == "IDENT":
                fn_name = tokens[i + 1][1]
                if any(TEST_ATTR_RE.match(attr) for attr in pending_attrs):
                    full = "::".join((*prefix, *mod_stack, fn_name))
                    if full not in seen_tests:
                        seen_tests.add(full)
                        tests.append(full)
                pending_attrs.clear()
                i += 2
                # Advance to function body `{` or declaration `;`, skipping signature parens/brackets.
                while i < n:
                    if tokens[i] == ("PUNCT", "("):
                        i = _skip_balanced(tokens, i, "(", ")")
                    elif tokens[i] == ("PUNCT", "["):
                        i = _skip_balanced(tokens, i, "[", "]")
                    elif tokens[i] == ("PUNCT", "{"):
                        i = _skip_balanced(tokens, i, "{", "}")
                        break
                    elif tokens[i] == ("PUNCT", ";"):
                        i += 1
                        break
                    else:
                        i += 1
                continue
            if (kind == "IDENT" and val == "include" and i + 4 < n
                    and tokens[i + 1] == ("PUNCT", "!") and tokens[i + 2] == ("PUNCT", "(")
                    and tokens[i + 3][0] == "STR" and tokens[i + 4] == ("PUNCT", ")")):
                rel = tokens[i + 3][1]
                pending_attrs.clear()
                i += 5
                included = path.parent / rel
                if included.is_file():
                    scan(included, (*prefix, *mod_stack), False)
                continue
            if (kind, val) == ("PUNCT", "{"):
                pending_attrs.clear()
                i = _skip_balanced(tokens, i, "{", "}")
                continue
            if (kind, val) == ("PUNCT", "}"):
                if mod_stack:
                    mod_stack.pop()
                pending_attrs.clear()
                i += 1
                continue
            if (kind, val) == ("PUNCT", ";"):
                pending_attrs.clear()
            else:
                pending_attrs.clear()
            i += 1

    scan(target.src_path, (), True)
    return tuple(tests)


# --- Nextest filterset parser & evaluator ------------------------------------

class _ParseError(Exception):
    pass


@dataclass(frozen=True)
class _Matcher:
    kind: str  # "=", "~", "/", "#"
    pattern: str
    compiled: re.Pattern | None = None

    def matches(self, value: str) -> bool:
        if self.kind == "=":
            return value == self.pattern
        if self.kind == "~":
            return self.pattern in value
        if self.kind == "/":
            assert self.compiled is not None
            return self.compiled.search(value) is not None
        if self.kind == "#":
            return fnmatch.fnmatchcase(value, self.pattern)
        return False


def _build_matcher(raw: str, default_kind: str) -> _Matcher:
    text = raw.strip()
    if text.startswith("/") and len(text) >= 2 and text.endswith("/"):
        pattern = text[1:-1].replace(r"\/", "/")
        try:
            return _Matcher("/", pattern, re.compile(pattern))
        except re.error as error:
            raise _ParseError(f"bad regex {pattern!r}: {error}") from error
    if text[:1] in ("=", "~", "#"):
        return _Matcher(text[0], _unescape_matcher(text[1:]))
    return _Matcher(default_kind, _unescape_matcher(text))


def _unescape_matcher(text: str) -> str:
    return re.sub(r"\\([()\\])", r"\1", text)


class _FilterParser:
    def __init__(self, source: str) -> None:
        self.s = source
        self.n = len(source)
        self.i = 0

    def _skip_ws(self) -> None:
        while self.i < self.n and self.s[self.i].isspace():
            self.i += 1

    def _peek_word(self) -> str | None:
        self._skip_ws()
        if self.i < self.n and IDENT_START.match(self.s[self.i]):
            j = self.i + 1
            while j < self.n and IDENT_CONT.match(self.s[j]):
                j += 1
            return self.s[self.i:j]
        return None

    def parse(self):
        node = self._parse_union()
        self._skip_ws()
        if self.i != self.n:
            raise _ParseError(f"unexpected trailing input at {self.i}: {self.s[self.i:]!r}")
        return node

    def _parse_union(self):
        left = self._parse_inter()
        while True:
            self._skip_ws()
            if self.i < self.n and self.s[self.i] in ("|", "+"):
                self.i += 1
                left = ("or", left, self._parse_inter())
            elif self._consume_keyword("or"):
                left = ("or", left, self._parse_inter())
            else:
                return left

    def _parse_inter(self):
        left = self._parse_unary()
        while True:
            self._skip_ws()
            if self.i < self.n and self.s[self.i] == "&":
                self.i += 1
                left = ("and", left, self._parse_unary())
            elif self.i < self.n and self.s[self.i] == "-":
                self.i += 1
                left = ("and", left, ("not", self._parse_unary()))
            elif self._consume_keyword("and"):
                left = ("and", left, self._parse_unary())
            else:
                return left

    def _parse_unary(self):
        self._skip_ws()
        if self.i < self.n and self.s[self.i] == "!":
            self.i += 1
            return ("not", self._parse_unary())
        if self._consume_keyword("not"):
            return ("not", self._parse_unary())
        return self._parse_primary()

    def _consume_keyword(self, word: str) -> bool:
        self._skip_ws()
        if self._peek_word() != word:
            return False
        end = self.i + len(word)
        # Do not consume a predicate name like `not(...)` if followed by `(`.
        j = end
        while j < self.n and self.s[j].isspace():
            j += 1
        if j < self.n and self.s[j] == "(":
            return False
        self.i = end
        return True

    def _parse_primary(self):
        self._skip_ws()
        if self.i >= self.n:
            raise _ParseError("unexpected end of filterset")
        if self.s[self.i] == "(":
            self.i += 1
            node = self._parse_union()
            self._skip_ws()
            if self.i >= self.n or self.s[self.i] != ")":
                raise _ParseError("unclosed '('")
            self.i += 1
            return node
        name = self._peek_word()
        if not name:
            raise _ParseError(f"expected predicate at {self.i}: {self.s[self.i:]!r}")
        self.i += len(name)
        self._skip_ws()
        if self.i >= self.n or self.s[self.i] != "(":
            raise _ParseError(f"expected '(' after {name!r}")
        self.i += 1
        arg = self._read_predicate_arg()
        return self._build_predicate(name, arg)

    def _read_predicate_arg(self) -> str:
        start = self.i
        self._skip_ws()
        if self.i < self.n and self.s[self.i] == "/":
            # Regex matcher: scan until unescaped `/` then closing `)`.
            regex_start = self.i
            self.i += 1
            while self.i < self.n:
                if self.s[self.i] == "\\" and self.i + 1 < self.n:
                    self.i += 2
                elif self.s[self.i] == "/":
                    self.i += 1
                    break
                else:
                    self.i += 1
            else:
                raise _ParseError("unclosed regex '/'")
            raw = self.s[regex_start:self.i]
            self._skip_ws()
            if self.i >= self.n or self.s[self.i] != ")":
                raise _ParseError("expected ')' after regex")
            self.i += 1
            return raw
        self.i = start
        buf: list[str] = []
        depth = 1
        while self.i < self.n and depth > 0:
            ch = self.s[self.i]
            if ch == "\\" and self.i + 1 < self.n:
                buf.append(ch)
                buf.append(self.s[self.i + 1])
                self.i += 2
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return "".join(buf)
            buf.append(ch)
            self.i += 1
        raise _ParseError("unclosed predicate '('")

    def _build_predicate(self, name: str, arg: str):
        if name in ("all", "default"):
            if arg.strip():
                raise _ParseError(f"{name}() takes no arguments")
            return ("const", True)
        if name == "none":
            if arg.strip():
                raise _ParseError("none() takes no arguments")
            return ("const", False)
        if name == "platform":
            return ("const", True)
        if name == "test":
            return ("pred", "test", _build_matcher(arg, "~"))
        if name in ("package", "binary", "binary_id", "kind"):
            return ("pred", name, _build_matcher(arg, "="))
        return ("const", None)


def _has_test_predicate(node) -> bool:
    tag = node[0]
    if tag == "pred":
        return node[1] == "test"
    if tag == "not":
        return _has_test_predicate(node[1])
    if tag in ("and", "or"):
        return _has_test_predicate(node[1]) or _has_test_predicate(node[2])
    return False


def _eval_filter(node, *, package: str, binary: str, binary_id: str,
                 kind: str, test_name: str | object) -> bool | None:
    tag = node[0]
    if tag == "const":
        return node[1]
    if tag == "not":
        val = _eval_filter(node[1], package=package, binary=binary, binary_id=binary_id,
                           kind=kind, test_name=test_name)
        return None if val is None else (not val)
    if tag == "and":
        left = _eval_filter(node[1], package=package, binary=binary, binary_id=binary_id,
                            kind=kind, test_name=test_name)
        if left is False:
            return False
        right = _eval_filter(node[2], package=package, binary=binary, binary_id=binary_id,
                             kind=kind, test_name=test_name)
        if right is False:
            return False
        return True if (left is True and right is True) else None
    if tag == "or":
        left = _eval_filter(node[1], package=package, binary=binary, binary_id=binary_id,
                            kind=kind, test_name=test_name)
        if left is True:
            return True
        right = _eval_filter(node[2], package=package, binary=binary, binary_id=binary_id,
                             kind=kind, test_name=test_name)
        if right is True:
            return True
        return False if (left is False and right is False) else None
    if tag == "pred":
        field, matcher = node[1], node[2]
        if field == "package":
            return matcher.matches(package)
        if field == "binary":
            return matcher.matches(binary)
        if field == "binary_id":
            return matcher.matches(binary_id)
        if field == "kind":
            return matcher.matches(kind)
        if field == "test":
            return True if test_name is _ANY_TEST else matcher.matches(str(test_name))
    return None


def match_filterset(
    targets: list[GatedTarget],
    skip_map: dict[str, set[Path]],
    filterset: str,
    *,
    allow_package_broad: bool = False,
) -> list[GatedTarget]:
    """Return gated targets matched by `filterset`.

    By default only specific matches count (narrowed by `test()`, `binary()`, or
    `binary_id()`), so broad expressions such as `all()` or `package(intentd)` do
    not auto-enable optional features. `allow_package_broad=True` also accepts
    package-narrowed expressions (such as `package(intentd-server)`) for hints.
    """
    if not targets or not (filterset or "").strip():
        return []
    try:
        ast = _FilterParser(filterset).parse()
    except _ParseError:
        return []
    uses_test = _has_test_predicate(ast)
    matched: list[GatedTarget] = []
    for target in targets:
        dummy_same_bin_id = f"{target.package}::{_DUMMY_BIN}"
        bin_real = _eval_filter(ast, package=target.package, binary=target.name,
                                binary_id=target.binary_id, kind=target.kind, test_name=_ANY_TEST)
        bin_dummy = _eval_filter(ast, package=target.package, binary=_DUMMY_BIN,
                                 binary_id=dummy_same_bin_id, kind=target.kind, test_name=_ANY_TEST)
        if bin_real is True and bin_dummy is False:
            matched.append(target)
            continue
        if uses_test:
            test_dummy = _eval_filter(ast, package=target.package, binary=_DUMMY_BIN,
                                      binary_id=dummy_same_bin_id, kind=target.kind, test_name=_DUMMY_TEST)
            if test_dummy is False:
                names = target_tests(target, skip_paths=skip_map.get(target.package, frozenset()))
                if any(_eval_filter(ast, package=target.package, binary=target.name,
                                    binary_id=target.binary_id, kind=target.kind, test_name=name) is True
                       for name in names):
                    matched.append(target)
                    continue
        if allow_package_broad:
            other_pkg_any = _eval_filter(ast, package=_DUMMY_PKG, binary=_DUMMY_BIN,
                                         binary_id=f"{_DUMMY_PKG}::{_DUMMY_BIN}", kind=target.kind,
                                         test_name=_ANY_TEST)
            if bin_real is True and other_pkg_any is False:
                matched.append(target)
                continue
            pkg_real_dummy = _eval_filter(ast, package=target.package, binary=target.name,
                                          binary_id=target.binary_id, kind=target.kind,
                                          test_name=_DUMMY_TEST)
            other_pkg_dummy = _eval_filter(ast, package=_DUMMY_PKG, binary=_DUMMY_BIN,
                                           binary_id=f"{_DUMMY_PKG}::{_DUMMY_BIN}", kind=target.kind,
                                           test_name=_DUMMY_TEST)
            if pkg_real_dummy is True and other_pkg_dummy is False:
                matched.append(target)
    return matched


def target_missing_features(
    target: GatedTarget,
    enabled: set[str],
    *,
    all_features: bool = False,
    no_default_features: bool = False,
) -> list[str]:
    if all_features:
        return []
    missing: list[str] = []
    for raw, qualified in zip(target.raw_features, target.required_features):
        if qualified in enabled or raw in enabled:
            continue
        if not no_default_features and raw in target.default_features:
            continue
        missing.append(qualified)
    return missing


def auto_features_for_filterset(
    intentd_dir: Path,
    filterset: str,
    enabled_features: str | list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    include_postgres: bool = False,
) -> tuple[list[str], list[str]]:
    """Return `(missing_features, matched_binary_ids)` to auto-enable before building.

    Skips any target whose missing features include a `postgres` feature unless
    `include_postgres=True` (used by `flake_triage`, which also adds `PG=1`).
    """
    metadata = load_metadata(intentd_dir, env=env)
    if metadata is None:
        return [], []
    targets, skip_map = gated_targets(metadata)
    matched = match_filterset(targets, skip_map, filterset, allow_package_broad=False)
    if not matched:
        return [], []
    enabled = parse_enabled_features(enabled_features)
    features: list[str] = []
    binary_ids: list[str] = []
    for target in matched:
        missing = target_missing_features(target, enabled)
        if not missing:
            continue
        if not include_postgres and any(is_postgres_feature(f) for f in missing):
            continue
        if target.binary_id not in binary_ids:
            binary_ids.append(target.binary_id)
        for feat in missing:
            if feat not in features:
                features.append(feat)
    return features, binary_ids


def postgres_required_for_filterset(
    intentd_dir: Path,
    filterset: str,
    enabled_features: str | list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    """Return missing `postgres` `required-features` and matching target binary IDs for `filterset`."""
    metadata = load_metadata(intentd_dir, env=env)
    if metadata is None:
        return [], []
    targets, skip_map = gated_targets(metadata)
    matched = match_filterset(targets, skip_map, filterset, allow_package_broad=True)
    if not matched:
        return [], []
    enabled = parse_enabled_features(enabled_features)
    features: list[str] = []
    binary_ids: list[str] = []
    for target in matched:
        missing = [f for f in target_missing_features(target, enabled) if is_postgres_feature(f)]
        if not missing:
            continue
        if target.binary_id not in binary_ids:
            binary_ids.append(target.binary_id)
        for feat in missing:
            if feat not in features:
                features.append(feat)
    return features, binary_ids


def features_for_binaries(
    intentd_dir: Path,
    tests: list[tuple[str, str]],
    *,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Return `required-features` (as `<crate>/<feature>`) needed by `(binary_id, test)` pairs."""
    if not tests:
        return []
    metadata = load_metadata(intentd_dir, env=env)
    if metadata is None:
        return []
    targets, _ = gated_targets(metadata)
    by_id = {target.binary_id: target for target in targets}
    features: list[str] = []
    for binary_id, _ in tests:
        target = by_id.get(binary_id)
        if target is None:
            continue
        for feat in target_missing_features(target, set()):
            if feat not in features:
                features.append(feat)
    return features


def _parse_selection(selection: list[str]) -> dict:
    enabled: set[str] = set()
    all_features = False
    no_default_features = False
    filtersets: list[str] = []
    packages: set[str] = set()
    test_names: set[str] = set()
    bin_names: set[str] = set()
    example_names: set[str] = set()
    bench_names: set[str] = set()
    args = iter(selection)
    for arg in args:
        if arg in ("--features", "-F"):
            enabled |= parse_enabled_features(next(args, ""))
        elif arg.startswith("--features="):
            enabled |= parse_enabled_features(arg.split("=", 1)[1])
        elif arg.startswith("-F") and len(arg) > 2:
            enabled |= parse_enabled_features(arg[2:].removeprefix("="))
        elif arg == "--all-features":
            all_features = True
        elif arg == "--no-default-features":
            no_default_features = True
        elif arg in ("-E", "--filterset", "--filter-expr"):
            expr = next(args, "")
            if expr:
                filtersets.append(expr)
        elif arg.startswith(("--filterset=", "--filter-expr=")):
            expr = arg.split("=", 1)[1]
            if expr:
                filtersets.append(expr)
        elif arg.startswith("-E") and len(arg) > 2:
            expr = arg[2:].removeprefix("=")
            if expr:
                filtersets.append(expr)
        elif arg in ("-p", "--package"):
            val = next(args, "")
            if val:
                packages.add(val)
        elif arg.startswith("--package="):
            val = arg.split("=", 1)[1]
            if val:
                packages.add(val)
        elif arg == "--test":
            val = next(args, "")
            if val:
                test_names.add(val)
        elif arg.startswith("--test="):
            val = arg.split("=", 1)[1]
            if val:
                test_names.add(val)
        elif arg == "--bin":
            val = next(args, "")
            if val:
                bin_names.add(val)
        elif arg.startswith("--bin="):
            val = arg.split("=", 1)[1]
            if val:
                bin_names.add(val)
        elif arg == "--example":
            val = next(args, "")
            if val:
                example_names.add(val)
        elif arg.startswith("--example="):
            val = arg.split("=", 1)[1]
            if val:
                example_names.add(val)
        elif arg == "--bench":
            val = next(args, "")
            if val:
                bench_names.add(val)
        elif arg.startswith("--bench="):
            val = arg.split("=", 1)[1]
            if val:
                bench_names.add(val)
    return {
        "enabled": enabled,
        "all_features": all_features,
        "no_default_features": no_default_features,
        "filtersets": filtersets,
        "packages": packages,
        "test_names": test_names,
        "bin_names": bin_names,
        "example_names": example_names,
        "bench_names": bench_names,
    }


def missing_features_hint(
    intentd_dir: Path,
    selection: list[str],
    *,
    env: dict[str, str] | None = None,
) -> str | None:
    """Explain which `FEATURES=<crate/feature>` a zero-match `selection` missed, or None."""
    metadata = load_metadata(intentd_dir, env=env)
    if metadata is None:
        return None
    targets, skip_map = gated_targets(metadata)
    if not targets:
        return None
    parsed = _parse_selection(selection)
    if parsed["all_features"]:
        return None
    candidates = targets
    if parsed["packages"]:
        candidates = [t for t in candidates if t.package in parsed["packages"]]
    explicit_targets = (parsed["test_names"] or parsed["bin_names"]
                        or parsed["example_names"] or parsed["bench_names"])
    if explicit_targets:
        candidates = [
            t for t in candidates
            if (t.kind == "test" and t.name in parsed["test_names"])
            or (t.kind == "bin" and t.name in parsed["bin_names"])
            or (t.kind == "example" and t.name in parsed["example_names"])
            or (t.kind == "bench" and t.name in parsed["bench_names"])
        ]
    if parsed["filtersets"]:
        expr = " & ".join(f"({item})" for item in parsed["filtersets"])
        matched = match_filterset(candidates, skip_map, expr, allow_package_broad=True)
    elif parsed["packages"] or explicit_targets:
        matched = candidates
    else:
        matched = []
    features: list[str] = []
    binary_ids: list[str] = []
    for target in matched:
        missing = target_missing_features(
            target,
            parsed["enabled"],
            all_features=parsed["all_features"],
            no_default_features=parsed["no_default_features"],
        )
        if not missing:
            continue
        if target.binary_id not in binary_ids:
            binary_ids.append(target.binary_id)
        for feat in missing:
            if feat not in features:
                features.append(feat)
    if not features:
        return None
    feature_arg = ",".join(features)
    pg_prefix = "PG=1 " if any(is_postgres_feature(f) for f in features) else ""
    return (
        f"matched target(s) built only with FEATURES={feature_arg} "
        f"({', '.join(binary_ids)}); rerun with {pg_prefix}FEATURES={feature_arg}"
    )
