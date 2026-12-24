#!/usr/bin/env python3
"""Regression proof for the monorepo PR/queue boundary and bootstrap selection."""
from pathlib import Path
import ast
import copy
import functools
import json
import os
import posixpath
import re
import shutil
import shlex
import subprocess
import tempfile
import unittest
from unittest import mock
import yaml

ROOT = Path(__file__).resolve().parents[1]
QUEUE_JOBS = {'bridge-test', 'shell-tests', 'shell-tests-bash3', 'bootstrap-install'}
RUNTIME_STEPS = {'Verify connected harnesses and source revisions', 'Prepare the connected test toolchains',
                 'Fetch locked crates (retries crates.io network errors)',
                 'Configure the self-hosted compiler cache', 'Install the selected renderer dependencies',
                 'Run the connected transfer selection contract'}


def workflow(name):
    return yaml.safe_load((ROOT / '.github/workflows' / name).read_text())


NODE_SUITE_SUFFIXES = ('.test.mjs', '.test.cjs', '.test.js')
# Directories whose node:test suites must run in the queue: top-level scripts/
# only, and every depth of the protocol fixtures and workflow helper scripts.
SUITE_ROOTS = (('scripts', False), ('docs/protocol/fixtures', True), ('.github/scripts', True))
# A suite path or glob, optionally `./`-prefixed; group 1 is an opening quote,
# which is what makes bash pass `**` to node (unquoted, bash has no globstar).
SUITE_PATH = re.compile(r'(?<![\w./-])(["\']?)(?:\./)?((?:\.github/|docs/|scripts/)[\w./*?!\[\]-]*)')
MAKE_VAR = re.compile(r'^[ \t]*(\w+)=["\']?\$\{MAKE(?::-make)?\}', re.M)
SHELL_LOOP = re.compile(r'^[ \t]*for[ \t]+\w+[ \t]+in[ \t]+\$\{?(\w+)\}?[ \t]*(?:;|\n)[ \t\n]*do\b(.*?)^[ \t]*done\b',
                        re.M | re.S)
MAKE_CALL = re.compile(r'(?:\bmake|\$\(MAKE\))(?:[ \t]+(?:-[Cf][ \t]*\S+|-\S+|[A-Z_]+=\S*))*[ \t]+([a-z][\w-]*)')
SCRIPT_FILE = re.compile(r'(?<![\w./-])(?:\.github/)?scripts/[\w./-]+\.(?:py|sh)\b')
PY_MODULE = re.compile(r'\bscripts\.(test_\w+)')


def python_tests_pathspec(step='Select Python test changes'):
    """The pathspec of a python-tests selection step's `git diff`, unquoted.

    A `$name` word is expanded from the step's `name=$(command)`, run here
    (the intentd step derives its helpers with rust_test_policy_manifest.py).
    """
    steps = workflow('ci.yml')['jobs']['python-tests']['steps']
    command = next(s['run'] for s in steps if s.get('name') == step)
    match = re.search(r'git diff --name-only [^\n]*? -- ([^\n)]*)\)', command)
    if not match:
        raise AssertionError(f'no `git diff --name-only ... -- <pathspec>)` in {step}')
    pathspec = []
    for word in shlex.split(match.group(1)):
        if not word.startswith('$'):
            pathspec.append(word)
            continue
        assignment = re.search(rf'^\s*{re.escape(word[1:])}=\$\(([^)\n]*)\)\s*$', command, re.M)
        if not assignment:
            raise AssertionError(f'{step}: {word} in the pathspec has no `{word[1:]}=$(...)` assignment')
        pathspec += subprocess.check_output(shlex.split(assignment.group(1)), cwd=ROOT, text=True).split()
    return pathspec


def working_tree_entries():
    """Tracked and untracked non-ignored path -> git mode (160000 is a submodule gitlink)."""
    out = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-s', '-z'], text=True)
    entries = {path: meta.split()[0] for meta, path in (e.split('\t', 1) for e in out.split('\0') if e)}
    untracked = subprocess.check_output(
        ['git', '-C', str(ROOT), 'ls-files', '--others', '--exclude-standard', '-z'], text=True
    )
    for path in untracked.split('\0'):
        if path and not path.endswith('/'):
            entries.setdefault(path, '100644')
    return entries


def pathspec_files(pathspec):
    """Tracked and untracked non-ignored working-tree files matching `pathspec`."""
    if not pathspec:
        return set()
    out = subprocess.check_output(
        ['git', '-C', str(ROOT), 'ls-files', '--cached', '--others', '--exclude-standard', '-z', '--', *pathspec],
        text=True,
    )
    return {path for path in out.split('\0') if path and not path.endswith('/')}


def test_scripts_modules():
    rule = re.search(r'^test-scripts:.*\n((?:\t.*\n)+)', (ROOT / 'Makefile').read_text(), re.M)
    if not rule:
        raise AssertionError('no Makefile test-scripts recipe')
    return re.findall(r'\bscripts\.(test_\w+)', rule.group(1))


def named_paths(source, module_dir, tracked):
    """(tracked path, literal) pairs a module names: a string resolved against its own
    directory, against the repo root when it has a `/` or is joined to a
    `Path(__file__)...parents[1]` name, a directory meaning every tracked file in it.
    The module's own directory and its ancestors are join bases, not reads."""
    tree = ast.parse(source)
    roots = {t.id for node in tree.body if isinstance(node, ast.Assign)
             for t in node.targets if isinstance(t, ast.Name)
             if '__file__' in ast.unparse(node.value) and 'parents[1]' in ast.unparse(node.value)}
    root_joined = {id(node.right) for node in ast.walk(tree)
                   if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                   and isinstance(node.left, ast.Name) and node.left.id in roots}
    bases = {'.'} | {str(p) for p in Path(module_dir).parents} | {module_dir}
    under = {}
    for path in tracked:
        for directory in [path, *(str(p) for p in Path(path).parents)]:
            under.setdefault(directory, []).append(path)
    named = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        literal = node.value
        if not literal or literal.startswith('/') or '\n' in literal:
            continue
        candidates = [posixpath.join(module_dir, literal)]
        if '/' in literal.rstrip('/') or id(node) in root_joined:
            candidates.append(literal)
        for candidate in candidates:
            candidate = posixpath.normpath(candidate)
            if candidate in bases or candidate.startswith('..'):
                continue
            named.update((path, literal) for path in under.get(candidate, ()))
    return named


def uncovered_test_reads(pathspec):
    """Working-tree files a make test-scripts module names that the pathspec misses:
    path -> sorted 'module (literal)' notes. Gitlinks are exempt: python-tests
    checks out without submodules, so a test that reads one skips there."""
    entries = working_tree_entries()
    covered = pathspec_files(pathspec)
    missing = {}
    for module in test_scripts_modules():
        source = (ROOT / 'scripts' / f'{module}.py').read_text()
        for path, literal in named_paths(source, 'scripts', entries):
            if path not in covered and entries.get(path) != '160000':
                missing.setdefault(path, set()).add(f'scripts/{module}.py ({literal!r})')
    return {path: sorted(notes) for path, notes in sorted(missing.items())}


def intentd_test_modules():
    """make test-scripts modules with a scripts/intentd_checkout.py marked class."""
    return [m for m in test_scripts_modules()
            if re.search(r'^[ \t]*@skip_unless_intentd\(', (ROOT / 'scripts' / f'{m}.py').read_text(), re.M)]


UNITTEST_NON_FILTER_FLAGS = {'-v', '--verbose', '-f', '--failfast', '-c', '--catch', '-b', '--buffer', '--locals'}
PYTHON_NOARG_FLAGS = {'-S', '-B', '-I', '-E', '-s', '-u', '-O', '-OO', '-v', '-q', '-b', '-bb', '-d', '-P'}
PYTHON_ARG_FLAGS = {'-W', '-X'}


def _effective_env(base_env, override_env):
    merged = dict(base_env) if isinstance(base_env, dict) else {}
    if isinstance(override_env, dict):
        merged.update(override_env)
    return merged


def _env_requires_intentd(env):
    value = env.get('INTENT_REQUIRE_INTENTD') if isinstance(env, dict) else None
    return not isinstance(value, bool) and str(value) == '1'


def _leading_env_assignments(tokens):
    env, idx = {}, 0
    while idx < len(tokens) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', tokens[idx]):
        key, value = tokens[idx].split('=', 1)
        env[key] = value
        idx += 1
    return env, idx


def _runs_unconditionally_on_merge_group(condition):
    """True only when a job/step `if:` always runs on merge_group (rejects conditional gates)."""
    if condition is None or condition is True:
        return True
    if condition is False or not isinstance(condition, str):
        return False
    text = condition.strip()
    if text.startswith('${{') and text.endswith('}}'):
        text = text[3:-2].strip()
    normalized = re.sub(r'\s+', '', text).replace('"', "'")
    return normalized in {
        'true',
        'success()',
        'always()',
        "github.event_name=='merge_group'",
        "github.event_name=='merge_group'&&success()",
        "success()&&github.event_name=='merge_group'",
    }


def _is_parallel_suites_invocation(prefix):
    """Return `(True, inline_env)` only when `prefix` runs python/python3 on scripts/run_parallel_suites.py."""
    try:
        lexer = shlex.shlex(prefix, posix=True, punctuation_chars=';&|<>')
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return False, {}
    if not tokens or any(any(c in tok for c in ';&|<>') for tok in tokens):
        return False, {}
    inline_env, idx = _leading_env_assignments(tokens)
    if idx >= len(tokens) or Path(tokens[idx]).name not in ('python', 'python3'):
        return False, {}
    idx += 1
    while idx < len(tokens) and tokens[idx].startswith('-'):
        tok = tokens[idx]
        if tok in PYTHON_NOARG_FLAGS or (not tok.startswith('--') and len(tok) > 1
                                         and all(f'-{c}' in PYTHON_NOARG_FLAGS for c in tok[1:])):
            idx += 1
        elif tok in PYTHON_ARG_FLAGS:
            idx += 2
        elif len(tok) > 2 and tok[:2] in PYTHON_ARG_FLAGS:
            idx += 1
        else:
            return False, {}
    if idx >= len(tokens) or tokens[idx].removeprefix('./') != 'scripts/run_parallel_suites.py':
        return False, {}
    idx += 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in ('-j', '--jobs') and idx + 1 < len(tokens):
            idx += 2
        elif tok.startswith('--jobs='):
            idx += 1
        else:
            return False, {}
    return True, inline_env


def _command_lines_from_run(run_text, base_env):
    """Yield `(line, env, parallel)` for executable commands in a step's `run:` text.

    Skips blank lines, `#` comments, and heredoc bodies except those fed to
    `scripts/run_parallel_suites.py` (which run concurrently with `parallel=True`).
    """
    heredoc_tag = None
    heredoc_env = None
    for raw in run_text.splitlines():
        line = raw.strip()
        if heredoc_tag is not None:
            if line == heredoc_tag:
                heredoc_tag, heredoc_env = None, None
                continue
            if heredoc_env is not None and line and not line.startswith('#'):
                yield line, heredoc_env, True
            continue
        if not line or line.startswith('#'):
            continue
        heredoc = re.search(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", line)
        if heredoc:
            heredoc_tag = heredoc.group(2)
            prefix = line[:heredoc.start()].strip()
            trailing = line[heredoc.end():].strip()
            if not trailing or trailing.startswith('#'):
                ok, inline_env = _is_parallel_suites_invocation(prefix)
                heredoc_env = _effective_env(base_env, inline_env) if ok else None
            else:
                heredoc_env = None
            continue
        yield line, base_env, False


def _line_checks_out_intentd(line):
    try:
        lexer = shlex.shlex(line, posix=True, punctuation_chars=';&|<>')
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return False
    if any(any(c in tok for c in ';&|<>') for tok in tokens):
        return False
    _, idx = _leading_env_assignments(tokens)
    args = tokens[idx:]
    return args[:3] == ['git', 'submodule', 'update'] and 'packages/intentd' in args[3:]


def _full_python_test_modules(line, base_env):
    """Return `(modules, requires_intentd)` when `line` runs full `scripts/test_*.py` module(s)."""
    try:
        lexer = shlex.shlex(line, posix=True, punctuation_chars=';&|<>')
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return set(), False
    if not tokens or any(any(c in tok for c in ';&|<>') for tok in tokens):
        return set(), False

    inline_env, idx = _leading_env_assignments(tokens)
    env = _effective_env(base_env, inline_env)
    if idx >= len(tokens) or Path(tokens[idx]).name not in ('python', 'python3'):
        return set(), False
    idx += 1

    while idx < len(tokens) and tokens[idx].startswith('-'):
        tok = tokens[idx]
        if tok == '-m':
            idx += 1
            if idx >= len(tokens) or tokens[idx] != 'unittest':
                return set(), False
            idx += 1
            modules = set()
            while idx < len(tokens):
                arg = tokens[idx]
                if arg in UNITTEST_NON_FILTER_FLAGS:
                    idx += 1
                    continue
                match = re.fullmatch(r'scripts\.(test_\w+)', arg)
                if not match:
                    return set(), False
                modules.add(match.group(1))
                idx += 1
            return modules, _env_requires_intentd(env)
        if tok in PYTHON_NOARG_FLAGS or (not tok.startswith('--') and len(tok) > 1
                                         and all(f'-{c}' in PYTHON_NOARG_FLAGS for c in tok[1:])):
            idx += 1
        elif tok in PYTHON_ARG_FLAGS:
            idx += 2
        elif len(tok) > 2 and tok[:2] in PYTHON_ARG_FLAGS:
            idx += 1
        else:
            return set(), False

    if idx >= len(tokens):
        return set(), False
    script = tokens[idx].removeprefix('./')
    match = re.fullmatch(r'scripts/(test_\w+)\.py', script)
    if not match:
        return set(), False
    if any(arg not in UNITTEST_NON_FILTER_FLAGS for arg in tokens[idx + 1:]):
        return set(), False
    return {match.group(1)}, _env_requires_intentd(env)


def uncovered_queue_intentd_modules(doc=None, modules=None):
    """intentd-marked modules not run in full by ci.yml's shell-tests job with
    packages/intentd checked out and INTENT_REQUIRE_INTENTD=1: module -> reason."""
    if doc is None:
        doc = workflow('ci.yml')
    modules = sorted(intentd_test_modules() if modules is None else modules)
    if not modules:
        return {}
    job = doc.get('jobs', {}).get('shell-tests')
    if not isinstance(job, dict) or job.get('continue-on-error') or not _runs_unconditionally_on_merge_group(job.get('if')):
        return {m: 'shell-tests job does not block merge_group' for m in modules}
    job_env = _effective_env(doc.get('env'), job.get('env'))
    checked_out = False
    ran_with_require = set()
    ran_without_require = set()
    for step in job.get('steps', []):
        if step.get('continue-on-error') or not _runs_unconditionally_on_merge_group(step.get('if')):
            continue
        run = step.get('run')
        if not run:
            continue
        step_env = _effective_env(job_env, step.get('env'))
        for line, line_env, parallel in _command_lines_from_run(run, step_env):
            if not parallel and _line_checks_out_intentd(line):
                checked_out = True
                continue
            if not checked_out:
                continue
            found, required = _full_python_test_modules(line, line_env)
            if required:
                ran_with_require |= found
            else:
                ran_without_require |= found
    if not checked_out:
        return {m: 'shell-tests does not check out packages/intentd' for m in modules}
    missing = {}
    for module in modules:
        if module in ran_with_require:
            continue
        if module in ran_without_require:
            missing[module] = 'invoked in shell-tests without INTENT_REQUIRE_INTENTD=1'
        else:
            missing[module] = 'not invoked in full by shell-tests after packages/intentd checkout'
    return missing


PATH_CALLS = {'Path', 'PurePath', 'PosixPath', 'join', 'joinpath'}


def callee(call):
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', None)


def scope_nodes(statements):
    """Nodes of these statements, not descending into nested defs, classes or lambdas."""
    stack = list(statements)
    while stack:
        node = stack.pop()
        yield node
        stack.extend(c for c in ast.iter_child_nodes(node)
                     if not isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)))


def reads_names(expr, names):
    return any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(expr))


def is_path_node(node):
    return isinstance(node, (ast.BinOp, ast.JoinedStr)) and (not isinstance(node, ast.BinOp)
                                                              or isinstance(node.op, ast.Div)) \
        or isinstance(node, ast.Call) and callee(node) in PATH_CALLS \
        and not (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Constant))


def path_parts(node):
    """A path expression as string segments and ('base', expr) tokens, in order."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [s for s in node.value.split('/') if s not in ('', '.')]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return path_parts(node.left) + path_parts(node.right)
    if isinstance(node, ast.JoinedStr):
        return [p for v in node.values for p in path_parts(v.value if isinstance(v, ast.FormattedValue) else v)]
    if isinstance(node, ast.Call) and is_path_node(node):
        receiver = path_parts(node.func.value) if callee(node) == 'joinpath' else []
        return receiver + [p for a in node.args for p in path_parts(a)]
    return [('base', node)]


def reads_intentd(expr, names, roots):
    """expr reads an intentd name or a repo packages/intentd path: one built on
    __file__ or a name derived from it, or relative (make test-scripts runs from
    the repo root). A fixture such as `temp / "packages/intentd"` is not one, nor
    is a string that only names the path, as in `f.startswith("packages/intentd")`."""
    if reads_names(expr, names):
        return True

    def repo_intentd(parts):
        for i in range(len(parts) - 1):
            if parts[i:i + 2] == ['packages', 'intentd']:
                before = [p for p in parts[:i] if p != '..']
                if not before or isinstance(before[-1], tuple) and reads_names(before[-1][1], roots | {'__file__'}):
                    return True
        return False

    def visit(node):
        if is_path_node(node):
            parts = path_parts(node)
            return repo_intentd(parts) or any(visit(p[1]) for p in parts if isinstance(p, tuple))
        return any(visit(c) for c in ast.iter_child_nodes(node))

    return visit(expr) or isinstance(expr, ast.Constant) and repo_intentd(path_parts(expr))


def derived_names(statements, known, derives):
    """`known` plus the names these statements assign from a value `derives(value, names)` accepts."""
    names, assigns = set(known), [n for n in scope_nodes(statements) if isinstance(n, (ast.Assign, ast.AnnAssign))]
    while True:
        new = {t.id for n in assigns if n.value is not None and derives(n.value, names)
               for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)} - names
        if not new:
            return names
        names |= new


def intentd_scope(statements, names, roots):
    """(intentd names, repo-root names) visible in these statements."""
    roots = derived_names(statements, roots, lambda value, found: reads_names(value, found | {'__file__'}))
    return derived_names(statements, names, lambda value, found: reads_intentd(value, found, roots)), roots


def skip_guards(fn, node, parents):
    """What decides whether `node`, a skip in `fn`, runs: enclosing if/while tests,
    the try body of an enclosing except, earlier operands of an enclosing
    `and`/`or`, and the tests of earlier sibling ifs that return."""
    guards, at = [], node
    while at is not fn:
        child, at = at, parents[at]
        if isinstance(at, (ast.If, ast.While, ast.IfExp)) and child is not at.test:
            guards.append(at.test)
        elif isinstance(at, ast.ExceptHandler):
            guards += parents[at].body
        elif isinstance(at, ast.BoolOp):
            guards += at.values[:at.values.index(child)]
        for block in ('body', 'orelse', 'finalbody'):
            statements = getattr(at, block, None)
            if isinstance(statements, list) and child in statements:
                guards += [s.test for s in statements[:statements.index(child)] if isinstance(s, ast.If)
                           and any(isinstance(n, ast.Return) for n in scope_nodes(s.body + s.orelse))]
    return guards


def hand_written_intentd_skips(source):
    """'Owner (line N)' for each skip whose condition reads packages/intentd
    outside a scripts/intentd_checkout.py @skip_unless_intentd class or method.
    Skips: skipIf/skipUnless decorators on a class or method, and self.skipTest()
    or raise SkipTest in a method or module-level function (guards: skip_guards).
    A version-pin skip ("the pinned intentd predates ...") needs the marker too,
    so it skips only for an old pin, never for a missing checkout."""
    tree = ast.parse(source)
    imported = {a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom)
                and n.module == 'intentd_checkout' for a in n.names if a.name == 'INTENTD'}
    module_names, module_roots = intentd_scope(tree.body, imported, set())
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

    def marked(node):
        return any(isinstance(d, ast.Call) and callee(d) == 'skip_unless_intentd' for d in node.decorator_list)

    def class_marked(cls, seen=frozenset()):
        return marked(cls) or any(isinstance(b, ast.Name) and b.id in classes and b.id not in seen
                                  and class_marked(classes[b.id], seen | {cls.name}) for b in cls.bases)

    def decorator_skips(node):
        for d in node.decorator_list:
            if isinstance(d, ast.Call) and callee(d) in ('skipUnless', 'skipIf') and d.args \
                    and reads_intentd(d.args[0], module_names, module_roots):
                yield d.lineno

    def body_skips(fn):
        names, roots = intentd_scope(fn.body, module_names, module_roots)
        parents = {c: p for p in ast.walk(fn) for c in ast.iter_child_nodes(p)}
        for node in ast.walk(fn):
            exc = node.exc.func if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) else \
                getattr(node, 'exc', None)
            if isinstance(node, ast.Raise) and (getattr(exc, 'attr', None) or getattr(exc, 'id', None)) == 'SkipTest' \
                    or isinstance(node, ast.Call) and callee(node) == 'skipTest':
                if any(reads_intentd(g, names, roots) for g in skip_guards(fn, node, parents)):
                    yield node.lineno

    found = []
    for top in tree.body:
        if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found += [f'{top.name} (line {line})' for line in body_skips(top)]
    for cls in classes.values():
        if class_marked(cls):
            continue
        found += [f'{cls.name} (line {line})' for line in decorator_skips(cls)]
        for fn in cls.body:
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and not marked(fn):
                found += [f'{cls.name}.{fn.name} (line {line})' for line in [*decorator_skips(fn), *body_skips(fn)]]
    return sorted(found)


def uncovered_intentd_test_reads(pathspec):
    """Files the intentd-marked modules read (named paths, the module itself, the
    marker and ci.yml) that the "Select intentd test changes" pathspec misses."""
    entries = working_tree_entries()
    covered = pathspec_files(pathspec)
    missing = {}
    for path in ('.github/workflows/ci.yml', 'scripts/intentd_checkout.py'):
        if path not in covered:
            missing.setdefault(path, set()).add('the intentd test selection')
    for module in intentd_test_modules():
        source = (ROOT / 'scripts' / f'{module}.py').read_text()
        reads = named_paths(source, 'scripts', entries) | {(f'scripts/{module}.py', 'itself')}
        for path, literal in reads:
            if path not in covered and entries.get(path) != '160000':
                missing.setdefault(path, set()).add(f'scripts/{module}.py ({literal!r})')
    return {path: sorted(notes) for path, notes in sorted(missing.items())}


def runs_on_merge_group(condition):
    """Whether a job/step `if:` can run on merge_group (False only when it pins another event)."""
    if condition is None or condition is True:
        return True
    if condition is False:
        return False
    text = re.sub(r'\s+', '', str(condition)).replace('"', "'")
    events = re.findall(r"github\.event_name(==|!=)'(\w+)'", text)
    if events and '||' in text:
        raise AssertionError(f'unsupported event condition, extend runs_on_merge_group: {condition}')
    return not any((op == '==' and event != 'merge_group') or (op == '!=' and event == 'merge_group')
                   for op, event in events)


def without_comments(text):
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))


def queue_step_commands(name='ci.yml'):
    """Run text of every blocking step that can execute on merge_group, following local reusable workflows.

    In ci.yml only jobs the `gate` job needs count, and `continue-on-error`
    jobs/steps never do: a failing suite there would not block the queue.
    """
    commands = []
    jobs = workflow(name)['jobs']
    required = set(jobs['gate']['needs']) if name == 'ci.yml' else set(jobs)
    for job_name, job in jobs.items():
        if job_name not in required or job.get('continue-on-error') or not runs_on_merge_group(job.get('if')):
            continue
        uses = job.get('uses', '')
        if uses.startswith('./.github/workflows/'):
            commands += queue_step_commands(uses.rsplit('/', 1)[1])
        commands += [step['run'] for step in job.get('steps', [])
                     if 'run' in step and not step.get('continue-on-error') and runs_on_merge_group(step.get('if'))]
    return commands


@functools.lru_cache(maxsize=None)
def makefile_rules():
    """Root Makefile target -> prerequisites (first line) plus recipe, comments dropped."""
    rules, current = {}, []
    for line in (ROOT / 'Makefile').read_text().splitlines():
        if current and line.startswith('\t'):
            for target in current:
                rules[target] += '\n' + line
            continue
        if current and (not line.strip() or line.lstrip().startswith('#')):
            continue
        current = []
        match = re.match(r'^([\w.-]+(?:[ \t]+[\w.-]+)*)[ \t]*:(?![:=])(.*)$', line)
        if match:
            current = match.group(1).split()
            for target in current:
                rules[target] = rules.get(target, '') + match.group(2).split('##')[0]
    return {target: without_comments(text) for target, text in rules.items()}


def expand_reachable(commands):
    """Text executed by `commands`, following make targets and scripts/*.py|*.sh helpers.

    Make targets are followed only from CI steps and Makefile rules (helper
    prose such as "run make bootstrap-dev-host" is not an invocation); this
    file is never followed because it names suites in prose.
    """
    seen = {('file', f'scripts/{Path(__file__).name}')}
    pending = [('text', without_comments(c)) for c in commands]
    reached = []
    while pending:
        kind, chunk = pending.pop()
        reached.append(chunk)
        refs = []
        if kind in ('text', 'rule'):
            refs += [('make', t) for t in MAKE_CALL.findall(chunk)]
        if kind == 'rule':
            refs += [('make', t) for t in chunk.split('\n', 1)[0].split()]
        if kind == 'file':
            refs += [('make', t) for t in looped_make_targets(chunk)]
        refs += [('file', f) for f in SCRIPT_FILE.findall(chunk)]
        refs += [('file', f'scripts/{m}.py') for m in PY_MODULE.findall(chunk)]
        for ref in refs:
            if ref in seen:
                continue
            seen.add(ref)
            ref_kind, name = ref
            if ref_kind == 'make' and name in makefile_rules():
                pending.append(('rule', makefile_rules()[name]))
            elif ref_kind == 'file' and (ROOT / name).is_file():
                pending.append(('file', without_comments((ROOT / name).read_text())))
    return '\n'.join(reached)


def node_suites():
    """Repo-relative paths of every node:test suite under SUITE_ROOTS."""
    suites = []
    for root, recursive in SUITE_ROOTS:
        files = (ROOT / root).rglob('*') if recursive else (ROOT / root).iterdir()
        suites += [p.relative_to(ROOT).as_posix() for p in files
                   if p.is_file() and p.name.endswith(NODE_SUITE_SUFFIXES) and 'node_modules' not in p.parts]
    return sorted(suites)


def glob_regex(pattern, globstar=True):
    """Shell glob -> regex: `*`/`?` stay within one path segment; `**` crosses them only with globstar.

    Brace expansion is not modelled, so `{a,b}` stays literal and fails closed.
    """
    if not globstar:
        pattern = re.sub(r'\*{2,}', '*', pattern)
    out, i = '', 0
    while i < len(pattern):
        if pattern.startswith('**/', i):
            out, i = out + '(?:.*/)?', i + 3
        elif pattern.startswith('**', i):
            out, i = out + '.*', i + 2
        elif pattern[i] == '*':
            out, i = out + '[^/]*', i + 1
        elif pattern[i] == '?':
            out, i = out + '[^/]', i + 1
        elif pattern[i] == '[' and ']' in pattern[i + 1:]:
            end = pattern.index(']', i + 1)
            body = pattern[i + 1:end]
            body = '^' + body[1:] if body[:1] in '!^' and body else body
            out, i = out + '[' + body.replace('\\', '\\\\') + ']', end + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out)


def suite_is_run(path, text):
    """Repo-relative `path` appears whole in `text`, or a path glob in `text` matches it."""
    for quote, token in SUITE_PATH.findall(text):
        if token == path or (any(c in token for c in '*?[') and glob_regex(token, bool(quote)).fullmatch(path)):
            return True
    return False


def looped_make_targets(text):
    """Targets of a shell `for t in $LIST; do ... $make_var ...; done` where make_var=${MAKE:-make}.

    scripts/consumer-checks.sh runs its checks this way, so `make consumer-checks`
    reaches each listed target only through LIST's literal assignment.
    """
    make_vars = MAKE_VAR.findall(text)
    targets = []
    for list_var, body in SHELL_LOOP.findall(text):
        if not any(re.search(r'\$\{?' + var + r'\b', body) for var in make_vars):
            continue
        assigned = re.findall(r'^[ \t]*' + list_var + r'=(.*)$', text, re.M)
        literal = re.fullmatch(r'(["\'])([\w\s-]*)\1', assigned[0].strip()) if len(assigned) == 1 else None
        if not literal:
            raise AssertionError(f'make loop over ${list_var} needs one literal quoted assignment, '
                                 f'extend looped_make_targets: {assigned}')
        targets += literal.group(2).split()
    return targets


class EventPolicy(unittest.TestCase):
    def test_queue_jobs_are_reachable_and_required_without_pr_execution(self):
        jobs = workflow('ci.yml')['jobs']
        for name in QUEUE_JOBS:
            self.assertEqual(jobs[name]['if'], "github.event_name == 'merge_group'")
            self.assertIn(name, jobs['gate']['needs'])
            self.assertFalse(jobs[name].get('continue-on-error'))
        self.assertEqual(jobs['consumer-checks-exercise']['if'], "github.event_name == 'merge_group' && needs.consumer-checks-prepare.outputs.selected == 'true'")
        self.assertIn('consumer-checks-exercise', jobs['gate']['needs'])
        self.assertEqual(jobs['bootstrap-install']['uses'], './.github/workflows/bootstrap-install.yml')
        self.assertEqual(jobs['bootstrap-install']['permissions'], {'contents': 'read', 'actions': 'read'})

    def test_every_scripts_node_suite_runs_in_the_merge_queue(self):
        # check-app-ui-targets.test.mjs landed (#6830) without any CI step, and
        # the breaking-token / submodule-pins unit suites ran only in their
        # pull_request-only jobs, so the queue never re-tested them on the
        # merged tree. Nine docs/protocol/fixtures suites likewise never ran in
        # any CI job. Every node:test suite under SUITE_ROOTS must be reached
        # from a step that runs on merge_group, directly or via make / helpers.
        suites = node_suites()
        for root, _ in SUITE_ROOTS:
            self.assertTrue(any(s.startswith(root + '/') for s in suites), root)
        reached = expand_reachable(queue_step_commands())
        missing = [path for path in suites if not suite_is_run(path, reached)]
        self.assertEqual(missing, [], 'node:test suites not run by any merge_group step of '
                         '.github/workflows/ci.yml (add a `node --test` step to a job that runs in the queue)')

    def test_queue_suite_scan_rejects_mentions_and_pr_only_steps(self):
        self.assertTrue(runs_on_merge_group(None))
        self.assertTrue(runs_on_merge_group("github.event_name == 'merge_group' && needs.x.outputs.y == 'true'"))
        self.assertTrue(runs_on_merge_group("github.event_name != 'pull_request'"))
        self.assertTrue(runs_on_merge_group("steps.check.outcome == 'failure'"))
        self.assertFalse(runs_on_merge_group("github.event_name=='pull_request'"))
        self.assertFalse(runs_on_merge_group(False))
        self.assertTrue(suite_is_run('scripts/ref.test.mjs', 'node --test scripts/ref.test.mjs'))
        self.assertFalse(suite_is_run('scripts/ref.test.mjs', 'node --test scripts/submodule-ref.test.mjs'))
        self.assertFalse(suite_is_run('scripts/a.test.mjs', 'node --test scripts/a.test.mjs.bak'))
        self.assertFalse(suite_is_run('scripts/a.test.mjs', 'node --test other/scripts/a.test.mjs'))
        self.assertTrue(suite_is_run('scripts/a.test.mjs', 'node --test scripts/*.test.mjs'))
        self.assertFalse(suite_is_run('scripts/a.test.mjs', expand_reachable(['# node --test scripts/a.test.mjs'])))
        fixture = 'docs/protocol/fixtures/nodes/enrollment.test.mjs'
        self.assertTrue(suite_is_run(fixture, f"node --test '{fixture}'"))
        self.assertTrue(suite_is_run(fixture, 'node --test docs/protocol/fixtures/nodes/*.test.mjs'))
        self.assertFalse(suite_is_run(fixture, 'node --test docs/protocol/fixtures/*.test.mjs'))
        self.assertTrue(suite_is_run(fixture, 'node --test "docs/protocol/fixtures/**/*.test.mjs"'))
        self.assertFalse(suite_is_run(fixture, 'node --test docs/protocol/fixtures/**/**/*.test.mjs'))
        self.assertTrue(suite_is_run(fixture, 'node --test docs/protocol/fixtures/**/*.test.mjs'))
        self.assertFalse(suite_is_run('docs/protocol/fixtures/a.test.mjs', 'node --test docs/protocol/fixtures/**/*.test.mjs'))
        self.assertTrue(suite_is_run(fixture, f'node --test ./{fixture}'))
        self.assertTrue(suite_is_run(fixture, 'node --test docs/protocol/fixtures/nodes/[!x]nrollment.test.mjs'))
        self.assertFalse(suite_is_run(fixture, 'node --test docs/protocol/fixtures/nodes/[!e]nrollment.test.mjs'))
        self.assertFalse(suite_is_run(fixture, 'node --test docs/protocol/fixtures/nodes/enrollment.test.mjs.orig'))
        self.assertTrue(suite_is_run('.github/scripts/t/a.test.js', 'node --test .github/scripts/t/[ab].test.js'))
        self.assertFalse(suite_is_run('.github/scripts/t/a.test.js', 'node --test scripts/t/a.test.js'))
        self.assertTrue(suite_is_run('scripts/agent-worker-contract.test.mjs',
                                     expand_reachable(['make RUSTUP_CARGO= check-agent-worker-contract'])))
        self.assertEqual(SCRIPT_FILE.findall('bash .github/scripts/t/run.sh && scripts/x.py other/scripts/y.sh'),
                         ['.github/scripts/t/run.sh', 'scripts/x.py'])
        self.assertTrue(suite_is_run('scripts/runner-policy.test.cjs',
                                     expand_reachable(['python3 -S -B scripts/test_hosted_runners.py'])))
        self.assertTrue(suite_is_run('docs/protocol/fixtures/notes/truncated-read.test.mjs',
                                     expand_reachable(['make consumer-checks'])))
        rules = makefile_rules()
        self.assertIn('check-agent-worker-contract', rules)
        self.assertNotIn('#', ''.join(line[:1] for line in rules['docs-check'].splitlines()))

    def test_queue_steps_skip_unblocking_jobs_and_steps(self):
        jobs = {'gate': {'needs': ['a', 'b']},
                'a': {'steps': [{'run': 'node --test a1'}, {'run': 'node --test a2', 'continue-on-error': True}]},
                'b': {'continue-on-error': True, 'steps': [{'run': 'node --test b'}]},
                'c': {'steps': [{'run': 'node --test c'}]}}
        with mock.patch.dict(globals(), workflow=lambda name: {'jobs': jobs}):
            self.assertEqual(queue_step_commands(), ['node --test a1'])

    def test_looped_make_targets_follow_only_make_invoking_loops(self):
        script = '\n'.join([
            'make_bin=${MAKE:-make}', 'checks="lint docs-check"', 'other="not-a-target"',
            'for t in $other; do', '  echo "$t"', 'done',
            'for target in $checks; do', '  $make_bin --no-print-directory $target || status=$?', 'done'])
        self.assertEqual(looped_make_targets(script), ['lint', 'docs-check'])
        self.assertEqual(looped_make_targets(script.replace('$make_bin', 'echo')), [])
        self.assertEqual(looped_make_targets(script.replace('$checks; do', '$checks\ndo')), ['lint', 'docs-check'])
        with self.assertRaises(AssertionError):
            looped_make_targets(script + '\nchecks="$checks extra"')
        with self.assertRaises(AssertionError):
            looped_make_targets(script.replace('checks="lint docs-check"', 'checks=$(list)'))
        self.assertIn('check-note-truncated-read-contract',
                      looped_make_targets((ROOT / 'scripts/consumer-checks.sh').read_text()))

    def test_reusable_contract_has_static_pr_checks_and_required_queue_runtime(self):
        jobs = workflow('consumer-checks.yml')['jobs']
        steps = {s.get('name'): s for s in jobs['consumer-checks']['steps']}
        self.assertEqual(steps['Run the consumer checks (upstream context)']['if'], "steps.monorepo.outcome == 'success'")
        for name in RUNTIME_STEPS:
            self.assertEqual(steps[name]['if'], "github.event_name == 'merge_group' && steps.monorepo.outcome == 'success'")
            self.assertFalse(steps[name].get('continue-on-error'))

    def test_bootstrap_is_queue_callable_and_remains_scheduled_and_manual(self):
        doc = workflow('bootstrap-install.yml')
        self.assertEqual(set(doc.get('on', doc.get(True))), {'workflow_call', 'workflow_dispatch', 'schedule'})
        steps = doc['jobs']['bootstrap-install']['steps']
        install = next(s for s in steps if s.get('name') == 'Install and check in clean Ubuntu')
        self.assertEqual(install['if'], "steps.select.outputs.selected == 'true'")
        self.assertFalse(install.get('continue-on-error'))

    def test_bootstrap_selection_executes_real_diff_and_fails_closed(self):
        steps = workflow('bootstrap-install.yml')['jobs']['bootstrap-install']['steps']
        command = next(s['run'] for s in steps if s.get('name') == 'Select bootstrap changes')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], text=True, stderr=subprocess.DEVNULL).strip()
            git('init', '-q')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'commit.gpgsign', 'false')
            git('commit', '-q', '--allow-empty', '-m', 'test: base')
            base = git('rev-parse', 'HEAD')
            def run(event, head, queue_base=base):
                output = root/'output'
                output.unlink(missing_ok=True)
                result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', command], cwd=root,
                    env={**os.environ, 'EVENT':event, 'QUEUE_BASE':queue_base, 'QUEUE_HEAD':head, 'GITHUB_OUTPUT':str(output)}, capture_output=True)
                return result.returncode, output.read_text() if output.exists() else ''
            self.assertEqual(run('merge_group', base), (0, 'selected=false\n'))
            (root/'scripts').mkdir()
            file = root/'scripts/bootstrap-dev-host.sh'
            file.write_text('fixture')
            git('add', '.')
            git('commit', '-qm', 'test: relevant')
            head = git('rev-parse', 'HEAD')
            self.assertEqual(run('merge_group', head), (0, 'selected=true\n'))
            for event in ('schedule','workflow_dispatch'):
                self.assertEqual(run(event, ''), (0, 'selected=true\n'))
            for bad_base, bad_head in [('',head), ('f'*40,head), (base,'e'*40)]:
                status, output = run('merge_group',bad_head,bad_base)
                self.assertNotEqual(status,0)
                self.assertEqual(output,'')
            git('rm','scripts/bootstrap-dev-host.sh')
            git('commit','-qm','test: removal')
            self.assertEqual(run('merge_group',git('rev-parse','HEAD'),head), (0, 'selected=true\n'))

    def test_python_tests_run_on_pull_requests_and_always_in_the_queue(self):
        # intent PR 8290 changed scripts/nextest_stress.py, but python-tests ran
        # only in merge_group, so its tests first ran after the PR was queued.
        doc = workflow('ci.yml')
        job = doc['jobs']['python-tests']
        self.assertNotIn('if', job)
        self.assertIn('python-tests', doc['jobs']['gate']['needs'])
        self.assertFalse(job.get('continue-on-error'))
        route = next(line for line in (ROOT / '.github/workflows/ci.yml').read_text().splitlines()
                     if '"key":"python-tests"' in line)
        self.assertNotIn('"events"', route)
        steps = job['steps']
        self.assertEqual(steps[0]['with'].get('fetch-depth'), 2)
        tests = next(s for s in steps if s.get('run') == 'make test-scripts')
        self.assertEqual(tests['if'], "steps.select.outputs.selected == 'true'")

    def test_python_tests_selection_executes_real_diff_and_fails_open(self):
        steps = workflow('ci.yml')['jobs']['python-tests']['steps']
        command = next(s['run'] for s in steps if s.get('name') == 'Select Python test changes')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], text=True, stderr=subprocess.DEVNULL).strip()
            git('init', '-q', '-b', 'main')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'commit.gpgsign', 'false')
            (root/'scripts').mkdir()
            (root/'scripts/nextest_stress.py').write_text('x = 1\n')
            (root/'docs.md').write_text('a\n')
            git('add', '.')
            git('commit', '-qm', 'test: base')
            def run(event):
                output = root/'output'
                output.unlink(missing_ok=True)
                result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', command], cwd=root,
                    env={**os.environ, 'EVENT': event, 'GITHUB_OUTPUT': str(output)}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return output.read_text()
            def pr_merge(path, text):
                git('checkout', '-q', '-B', 'pr', 'main')
                (root/path).parent.mkdir(parents=True, exist_ok=True)
                (root/path).write_text(text)
                git('add', '.')
                git('commit', '-qm', 'test: pr ' + path)
                git('checkout', '-q', 'main')
                git('checkout', '-q', '--detach', 'main')
                git('merge', '-q', '--no-ff', '--no-edit', 'pr')
            pr_merge('docs.md', 'b\n')
            self.assertEqual(run('pull_request'), 'selected=false\n')
            self.assertEqual(run('merge_group'), 'selected=true\n')
            for path in ('scripts/nextest_stress.py', 'scripts/test_host_load.py', 'scripts/with-test-policy.sh',
                         'scripts/fixtures/a.json', 'scripts/_vendor/tomli/LICENSE',
                         'scripts/_vendor/tomli.provenance.json', 'scripts/check-transfer-selection-contract.mjs', 'scripts/test-env.mjs',
                         'docs/protocol/fixtures/transfer-selection/contract.json', 'Makefile',
                         '.github/workflows/ci.yml'):
                pr_merge(path, 'changed ' + path + '\n')
                self.assertEqual(run('pull_request'), 'selected=true\n', path)
            git('checkout', '-q', 'main')
            self.assertEqual(run('pull_request'), 'selected=true\n', 'a non-merge checkout must run the tests')

    def test_terraform_check_runs_on_stack_changes_and_always_in_the_queue(self):
        doc = workflow('ci.yml')
        job = doc['jobs']['terraform-check']
        self.assertNotIn('if', job)
        self.assertIn('terraform-check', doc['jobs']['gate']['needs'])
        self.assertFalse(job.get('continue-on-error'))
        route = next(line for line in (ROOT / '.github/workflows/ci.yml').read_text().splitlines()
                     if '"key":"terraform-check"' in line)
        self.assertNotIn('"events"', route)
        steps = job['steps']
        self.assertEqual(steps[0]['with'].get('fetch-depth'), 2)
        check = next(s for s in steps if 'infra/server/terraform/check.sh' in s.get('run', ''))
        self.assertEqual(check['if'], "steps.select.outputs.selected == 'true'")
        self.assertTrue((ROOT / 'infra/server/terraform/check.sh').is_file())
        command = next(s['run'] for s in steps if s.get('name') == 'Select Terraform changes')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], text=True, stderr=subprocess.DEVNULL).strip()
            git('init', '-q', '-b', 'main')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'commit.gpgsign', 'false')
            (root/'docs.md').write_text('a\n')
            git('add', '.')
            git('commit', '-qm', 'test: base')
            def run(event):
                output = root/'output'
                output.unlink(missing_ok=True)
                result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', command], cwd=root,
                    env={**os.environ, 'EVENT': event, 'GITHUB_OUTPUT': str(output)}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return output.read_text()
            def pr_merge(path, text):
                git('checkout', '-q', '-B', 'pr', 'main')
                (root/path).parent.mkdir(parents=True, exist_ok=True)
                (root/path).write_text(text)
                git('add', '.')
                git('commit', '-qm', 'test: pr ' + path)
                git('checkout', '-q', 'main')
                git('checkout', '-q', '--detach', 'main')
                git('merge', '-q', '--no-ff', '--no-edit', 'pr')
            for path in ('docs.md', 'infra/runners/x.sh', 'infra/server/other.md'):
                pr_merge(path, 'changed ' + path + '\n')
                self.assertEqual(run('pull_request'), 'selected=false\n', path)
            self.assertEqual(run('merge_group'), 'selected=true\n')
            for path in ('infra/server/terraform/eks.tf', 'infra/server/terraform/.trivyignore.yaml',
                         '.github/workflows/ci.yml'):
                pr_merge(path, 'changed ' + path + '\n')
                self.assertEqual(run('pull_request'), 'selected=true\n', path)
            git('checkout', '-q', 'main')
            self.assertEqual(run('pull_request'), 'selected=true\n', 'a non-merge checkout must run the checks')

    def test_helm_check_runs_on_chart_changes_and_static_checks_always_in_the_queue(self):
        doc = workflow('ci.yml')
        job = doc['jobs']['helm-check']
        self.assertNotIn('if', job)
        self.assertIn('helm-check', doc['jobs']['gate']['needs'])
        self.assertFalse(job.get('continue-on-error'))
        route = next(line for line in (ROOT / '.github/workflows/ci.yml').read_text().splitlines()
                     if '"key":"helm-check"' in line)
        self.assertNotIn('"events"', route)
        steps = job['steps']
        self.assertEqual(steps[0]['with'].get('fetch-depth'), 2)
        check = next(s for s in steps if 'infra/server/helm/check.sh' in s.get('run', '')
                     and 'shellcheck' in s.get('run', ''))
        self.assertEqual(check['if'], "steps.select.outputs.selected == 'true'")
        smoke = next(s for s in steps if 'infra/server/helm/smoke-kind.sh "' in s.get('run', ''))
        self.assertEqual(smoke['if'], "steps.select.outputs.smoke == 'true'")
        for script in ('check.sh', 'tools.sh', 'smoke-kind.sh', 'contract.py'):
            self.assertTrue((ROOT / 'infra/server/helm' / script).is_file(), script)
        command = next(s['run'] for s in steps if s.get('name') == 'Select Helm changes')
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as out_dir:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], text=True, stderr=subprocess.DEVNULL).strip()
            git('init', '-q', '-b', 'main')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'commit.gpgsign', 'false')
            (root/'docs.md').write_text('a\n')
            git('add', '.')
            git('commit', '-qm', 'test: base')
            def run(event):
                # Outside the repository: pr_merge's `git add .` must not commit it.
                output = Path(out_dir)/'output'
                output.unlink(missing_ok=True)
                result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', command], cwd=root,
                    env={**os.environ, 'EVENT': event, 'GITHUB_OUTPUT': str(output)}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return output.read_text()
            def pr_merge(path, text):
                git('checkout', '-q', '-B', 'pr', 'main')
                (root/path).parent.mkdir(parents=True, exist_ok=True)
                (root/path).write_text(text)
                git('add', '.')
                git('commit', '-qm', 'test: pr ' + path)
                git('checkout', '-q', 'main')
                git('checkout', '-q', '--detach', 'main')
                git('merge', '-q', '--no-ff', '--no-edit', 'pr')
            for path in ('docs.md', 'infra/server/terraform/eks.tf', 'infra/server/other.md'):
                pr_merge(path, 'changed ' + path + '\n')
                self.assertEqual(run('pull_request'), 'selected=false\nsmoke=false\n', path)
                self.assertEqual(run('merge_group'), 'selected=true\nsmoke=false\n', path)
            for path in ('infra/server/helm/intentd/values.yaml', 'infra/server/helm/smoke/values.yaml',
                         '.github/workflows/ci.yml'):
                pr_merge(path, 'changed ' + path + '\n')
                self.assertEqual(run('pull_request'), 'selected=true\nsmoke=true\n', path)
                self.assertEqual(run('merge_group'), 'selected=true\nsmoke=true\n', path)
            git('checkout', '-q', 'main')
            self.assertEqual(run('pull_request'), 'selected=true\nsmoke=true\n',
                             'a non-merge checkout must run the checks')

    def test_python_tests_selection_covers_every_file_a_test_names(self):
        # intent PR 8294: test_compact_gate reads the vendored tomli files, but the
        # first pathspec omitted scripts/_vendor; only a review caught it.
        steps = workflow('ci.yml')['jobs']['python-tests']['steps']
        checkout = next(s for s in steps if str(s.get('uses', '')).startswith('actions/checkout@'))
        self.assertIs(checkout.get('with', {}).get('submodules'), False,
                      'gitlinks are exempt only because python-tests checks out without submodules')
        missing = uncovered_test_reads(python_tests_pathspec())
        if missing:
            self.fail('add these files a make test-scripts module names to the python-tests '
                      '"Select Python test changes" pathspec in ci.yml:\n'
                      + '\n'.join(f'  {path}: named by {", ".join(notes)}' for path, notes in missing.items()))

    def test_python_tests_run_intentd_tests_with_the_checkout_required(self):
        # intent#10293: test_rust_test_policy skipped on the PR (no intentd) and
        # the queue ejected it for a stale clippy count.
        # intent#11598: test_check_changed had to be added to shell-tests by hand
        # because this check only asserted test_rust_test_policy and did not
        # require INTENT_REQUIRE_INTENTD=1 on shell-tests.
        doc = workflow('ci.yml')
        steps = doc['jobs']['python-tests']['steps']
        names = [s.get('name') or s.get('run') or s.get('uses') for s in steps]
        select = steps[names.index('Select intentd test changes')]
        self.assertEqual((select['id'], select['if']), ('intentd', "steps.select.outputs.selected == 'true'"))
        checkout = steps[names.index('git submodule update --init --depth=1 packages/intentd')]
        self.assertEqual(checkout['if'], "steps.intentd.outputs.selected == 'true'")
        tests = steps[names.index('make test-scripts')]
        self.assertEqual(tests['env'], {'INTENT_REQUIRE_INTENTD':
                                        "${{ steps.intentd.outputs.selected == 'true' && '1' || '0' }}"})
        modules = intentd_test_modules()
        self.assertTrue(modules)
        missing = uncovered_queue_intentd_modules(doc, modules)
        if missing:
            self.fail('every @skip_unless_intentd test module must run in full in ci.yml shell-tests '
                      'with packages/intentd checked out and INTENT_REQUIRE_INTENTD=1:\n'
                      + '\n'.join(f'  scripts/{m}.py: {reason}' for m, reason in missing.items()))
        self.assertLess(names.index('Select intentd test changes'), names.index('make test-scripts'))
        self.assertLess(names.index('git submodule update --init --depth=1 packages/intentd'),
                        names.index('make test-scripts'))
        intentd = pathspec_files(python_tests_pathspec('Select intentd test changes'))
        self.assertTrue(intentd)
        self.assertEqual(intentd - pathspec_files(python_tests_pathspec()), set(),
                         'the intentd step runs only when the Python selection already ran')

    def test_queue_intentd_module_scan_rejects_omissions_and_missing_flag(self):
        real_workflow = workflow
        base = real_workflow('ci.yml')
        modules = intentd_test_modules()
        self.assertTrue({'test_rust_test_policy', 'test_resumable_nextest', 'test_check_changed'} <= set(modules))
        self.assertEqual(uncovered_queue_intentd_modules(base, modules), {})

        omitted = copy.deepcopy(base)
        for step in omitted['jobs']['shell-tests']['steps']:
            if 'run' in step:
                step['run'] = '\n'.join(
                    line for line in step['run'].splitlines()
                    if 'scripts/test_resumable_nextest.py' not in line
                )
        self.assertIn('test_resumable_nextest', uncovered_queue_intentd_modules(omitted, modules))
        with mock.patch.dict(globals(), workflow=lambda name: omitted if name == 'ci.yml' else real_workflow(name)):
            with self.assertRaisesRegex(AssertionError, 'scripts/test_resumable_nextest.py'):
                self.test_python_tests_run_intentd_tests_with_the_checkout_required()

        for bad_env in (None, {}, {'INTENT_REQUIRE_INTENTD': '0'}, {'INTENT_REQUIRE_INTENTD': True}):
            with self.subTest(bad_env=bad_env):
                doc = copy.deepcopy(base)
                for step in doc['jobs']['shell-tests']['steps']:
                    if 'scripts/run_parallel_suites.py' in step.get('run', ''):
                        if bad_env is None:
                            step.pop('env', None)
                        else:
                            step['env'] = bad_env
                missing = uncovered_queue_intentd_modules(doc, modules)
                self.assertEqual(set(missing), set(modules))
                for reason in missing.values():
                    self.assertIn('INTENT_REQUIRE_INTENTD=1', reason)

        for label, replacement in (
            ('inline override', 'INTENT_REQUIRE_INTENTD=0 python3 -S -B scripts/test_check_changed.py'),
            ('commented out', '# python3 -S -B scripts/test_check_changed.py'),
            ('partial class filter', 'python3 -S -B scripts/test_check_changed.py RealIntentdEdgesTests'),
            ('pattern filter', 'python3 -S -B scripts/test_check_changed.py -k parity'),
            ('failure suppressed', 'python3 -S -B scripts/test_check_changed.py || true'),
        ):
            with self.subTest(case=label):
                doc = copy.deepcopy(base)
                for step in doc['jobs']['shell-tests']['steps']:
                    if 'run' in step:
                        step['run'] = step['run'].replace(
                            'python3 -S -B scripts/test_check_changed.py', replacement
                        )
                self.assertIn('test_check_changed', uncovered_queue_intentd_modules(doc, modules))

        reordered = copy.deepcopy(base)
        reordered['jobs']['shell-tests']['steps'].reverse()
        self.assertEqual(set(uncovered_queue_intentd_modules(reordered, modules)), set(modules))

        non_blocking = copy.deepcopy(base)
        for step in non_blocking['jobs']['shell-tests']['steps']:
            if 'scripts/run_parallel_suites.py' in step.get('run', ''):
                step['continue-on-error'] = True
        self.assertEqual(set(uncovered_queue_intentd_modules(non_blocking, modules)), set(modules))

        for label, bad_header in (
            ('heredoc trailing || true', "python3 -S -B scripts/run_parallel_suites.py <<'SUITES' || true"),
            ('heredoc conditional prefix', "false && python3 -S -B scripts/run_parallel_suites.py <<'SUITES'"),
            ('heredoc wrong executable', "cat scripts/run_parallel_suites.py <<'SUITES'"),
            ('redirected non-suite heredoc', "cat <<'SUITES' > /tmp/fake"),
        ):
            with self.subTest(heredoc=label):
                doc = copy.deepcopy(base)
                for step in doc['jobs']['shell-tests']['steps']:
                    if 'run' in step:
                        step['run'] = step['run'].replace(
                            "python3 -S -B scripts/run_parallel_suites.py <<'SUITES'", bad_header
                        )
                self.assertEqual(set(uncovered_queue_intentd_modules(doc, modules)), set(modules))

        for bad_if in ("steps.select.outputs.selected == 'true'", 'failure()', 'false', '${{ false }}'):
            with self.subTest(step_if=bad_if):
                doc = copy.deepcopy(base)
                for step in doc['jobs']['shell-tests']['steps']:
                    if 'scripts/run_parallel_suites.py' in step.get('run', ''):
                        step['if'] = bad_if
                self.assertEqual(set(uncovered_queue_intentd_modules(doc, modules)), set(modules))

        synthetic = {
            'jobs': {
                'shell-tests': {
                    'if': "github.event_name == 'merge_group'",
                    'steps': [
                        {'run': 'git submodule update --init --depth=1 packages/intentd'},
                        {'run': 'INTENT_REQUIRE_INTENTD=1 python3 -S -B scripts/test_alpha.py -v'},
                        {'env': {'INTENT_REQUIRE_INTENTD': '1'},
                         'run': 'python3 -S -B -m unittest -v scripts.test_beta'},
                    ],
                },
            },
        }
        self.assertEqual(uncovered_queue_intentd_modules(synthetic, ['test_alpha', 'test_beta']), {})

    def test_intentd_test_selection_covers_every_file_a_marked_test_reads(self):
        self.assertTrue({'test_rust_test_policy', 'test_resumable_nextest', 'test_check_changed'} <= set(intentd_test_modules()))
        missing = uncovered_intentd_test_reads(python_tests_pathspec('Select intentd test changes'))
        if missing:
            self.fail('add these files to the python-tests "Select intentd test changes" pathspec in ci.yml:\n'
                      + '\n'.join(f'  {path}: read by {", ".join(notes)}' for path, notes in missing.items()))

    def test_intentd_test_coverage_scan_sees_the_makefile_and_module(self):
        pathspec = python_tests_pathspec('Select intentd test changes')
        missing = uncovered_intentd_test_reads([p for p in pathspec if p not in
                                                ('Makefile', 'scripts/test_rust_test_policy.py')])
        self.assertIn("scripts/test_rust_test_policy.py ('Makefile')", missing['Makefile'])
        self.assertIn("scripts/test_rust_test_policy.py ('itself')", missing['scripts/test_rust_test_policy.py'])

    def test_uncommitted_files_are_checked_and_gitlinks_stay_exempt(self):
        # Adding a new @skip_unless_intentd test before committing used to crash
        # uncovered_intentd_test_reads with KeyError (intent#11962) and miss
        # untracked helper files.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            def git(*args, cwd=root):
                return subprocess.check_output(
                    ['git', '-C', str(cwd), *args], text=True, stderr=subprocess.DEVNULL
                ).strip()

            git('init', '-q', '-b', 'main')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'commit.gpgsign', 'false')

            submodule = root / 'packages/intentd'
            submodule.mkdir(parents=True)
            git('init', '-q', '-b', 'main', cwd=submodule)
            git('config', 'user.name', 'Fixture', cwd=submodule)
            git('config', 'user.email', 'fixture@example.invalid', cwd=submodule)
            git('config', 'commit.gpgsign', 'false', cwd=submodule)
            (submodule / 'Cargo.toml').write_text('[workspace]\n')
            git('add', 'Cargo.toml', cwd=submodule)
            git('commit', '-qm', 'test: submodule base', cwd=submodule)
            (submodule / 'untracked.txt').write_text('inside submodule\n')

            (root / '.gitignore').write_text('*.ignored\n')
            (root / 'Makefile').write_text(
                'test-scripts:\n\tpython3 -I -B -m unittest -v scripts.test_new_intentd\n'
            )
            (root / '.github/workflows').mkdir(parents=True)
            (root / '.github/workflows/ci.yml').write_text('name: CI\n')
            (root / 'scripts').mkdir(parents=True)
            (root / 'scripts/intentd_checkout.py').write_text(
                'def skip_unless_intentd(*_a, **_kw):\n    return lambda c: c\n'
            )
            git('add', '.gitignore', 'Makefile', '.github/workflows/ci.yml',
                'scripts/intentd_checkout.py', 'packages/intentd')
            git('commit', '-qm', 'test: base')

            (root / 'scripts/test_new_intentd.py').write_text(
                'from pathlib import Path\n'
                'import unittest\n'
                'from intentd_checkout import skip_unless_intentd\n'
                'ROOT = Path(__file__).resolve().parents[1]\n'
                '@skip_unless_intentd("Cargo.toml", "needs intentd")\n'
                'class NewIntentdTests(unittest.TestCase):\n'
                '    def test_reads(self):\n'
                '        _ = ROOT / "packages/intentd"\n'
                '        _ = ROOT / "docs/new_helper.json"\n'
                '        _ = "new_helper.py"\n'
                '        _ = "scratch.ignored"\n'
            )
            (root / 'scripts/new_helper.py').write_text('VALUE = 1\n')
            (root / 'docs').mkdir(parents=True)
            (root / 'docs/new_helper.json').write_text('{}\n')
            (root / 'scripts/scratch.ignored').write_text('ignored\n')

            with mock.patch.dict(globals(), ROOT=root):
                entries = working_tree_entries()
                self.assertEqual(entries['packages/intentd'], '160000')
                self.assertIn('scripts/test_new_intentd.py', entries)
                self.assertIn('scripts/new_helper.py', entries)
                self.assertIn('docs/new_helper.json', entries)
                self.assertNotIn('scripts/scratch.ignored', entries)
                self.assertNotIn('packages/intentd/Cargo.toml', entries)
                self.assertNotIn('packages/intentd/untracked.txt', entries)
                self.assertEqual(pathspec_files([]), set())

                base_intentd = ['Makefile', '.github/workflows/ci.yml', 'scripts/intentd_checkout.py']
                self.assertEqual(
                    uncovered_intentd_test_reads(base_intentd),
                    {
                        'docs/new_helper.json': ["scripts/test_new_intentd.py ('docs/new_helper.json')"],
                        'scripts/new_helper.py': ["scripts/test_new_intentd.py ('new_helper.py')"],
                        'scripts/test_new_intentd.py': ["scripts/test_new_intentd.py ('itself')"],
                    },
                )
                full_intentd = [*base_intentd, 'scripts/test_new_intentd.py',
                                'scripts/new_helper.py', 'docs/new_helper.json']
                self.assertEqual(uncovered_intentd_test_reads(full_intentd), {})

                python_pathspec = ['Makefile', '.github/workflows/ci.yml', 'scripts/*.py']
                self.assertEqual(
                    uncovered_test_reads(python_pathspec),
                    {'docs/new_helper.json': ["scripts/test_new_intentd.py ('docs/new_helper.json')"]},
                )
                self.assertEqual(uncovered_test_reads([*python_pathspec, 'docs/new_helper.json']), {})
                self.assertEqual(uncovered_test_reads([*python_pathspec, 'docs']), {})

                self.assertEqual(
                    pathspec_files(full_intentd) - pathspec_files(python_pathspec),
                    {'docs/new_helper.json'},
                )
                self.assertEqual(
                    pathspec_files(full_intentd) - pathspec_files([*python_pathspec, 'docs/new_helper.json']),
                    set(),
                )

    def test_intentd_skips_use_the_shared_marker(self):
        # intent#10319 review: CallbackValidatorPortabilityTests kept an inline
        # skipTest on an intentd path, so it skipped on PRs that required intentd.
        found = {f'scripts/{m}.py: {site}' for m in test_scripts_modules()
                 for site in hand_written_intentd_skips((ROOT / 'scripts' / f'{m}.py').read_text())}
        if found:
            self.fail('mark these classes @skip_unless_intentd (scripts/intentd_checkout.py) instead of '
                      'skipping on the intentd checkout by hand:\n' + '\n'.join(f'  {s}' for s in sorted(found)))

    def test_intentd_skip_scan_rules(self):
        header = ('import sys, unittest\nfrom pathlib import Path\n'
                  'from intentd_checkout import skip_unless_intentd\n'
                  'SCRIPT = Path(__file__).resolve()\nROOT = SCRIPT.parents[1]\n'
                  'COMPONENT = ROOT / "packages/intentd"\nHELPERS = COMPONENT / "scripts"\n')
        cases = {
            'incident': ('class CallbackValidatorPortabilityTests(unittest.TestCase):\n'
                         '    def test_a(self):\n'
                         '        path = SCRIPT.parents[1] / "packages/intentd/scripts/x.py"\n'
                         '        if not path.is_file() or sys.platform != "linux":\n'
                         '            self.skipTest("needs intentd and Linux")\n',
                         ['CallbackValidatorPortabilityTests.test_a (line 12)']),
            'class decorator via a derived constant': (
                '@unittest.skipUnless((HELPERS / "x.sh").is_file(), "initialize intentd")\n'
                'class A(unittest.TestCase):\n    def test_a(self): pass\n', ['A (line 8)']),
            'method skipIf': ('class A(unittest.TestCase):\n'
                              '    @unittest.skipIf(not COMPONENT.is_dir(), "initialize intentd")\n'
                              '    def test_a(self): pass\n', ['A.test_a (line 9)']),
            'bare import and raise': ('from unittest import skipUnless, SkipTest\nclass A(unittest.TestCase):\n'
                                      '    @skipUnless(Path("packages/intentd/x").exists(), "r")\n'
                                      '    def test_a(self): pass\n'
                                      '    def setUp(self):\n'
                                      '        if not COMPONENT.exists():\n'
                                      '            raise SkipTest("r")\n',
                                      ['A.setUp (line 14)', 'A.test_a (line 10)']),
            'marked class': ('@skip_unless_intentd("scripts/x.sh", "r")\nclass A(unittest.TestCase):\n'
                             '    def setUp(self):\n'
                             '        if not (COMPONENT / "y").is_file():\n'
                             '            self.skipTest("r")\n', []),
            'marked base and method': ('@skip_unless_intentd("scripts/x.sh", "r")\nclass A(unittest.TestCase):\n'
                                       '    pass\nclass B(A):\n'
                                       '    @unittest.skipUnless(COMPONENT.is_dir(), "r")\n'
                                       '    def test_b(self): pass\n'
                                       'class C(unittest.TestCase):\n'
                                       '    @skip_unless_intentd("scripts/x.sh", "r")\n'
                                       '    @unittest.skipUnless(COMPONENT.is_dir(), "r")\n'
                                       '    def test_c(self): pass\n', []),
            'version pin needs the marker': ('class A(unittest.TestCase):\n'
                                             '    @unittest.skipUnless((COMPONENT / "scripts/new.py").is_file(),\n'
                                             '                         "the pinned intentd predates intentd#3103")\n'
                                             '    def test_a(self): pass\n'
                                             '    @skip_unless_intentd("scripts/x.sh", "r")\n'
                                             '    @unittest.skipUnless((COMPONENT / "scripts/new.py").is_file(),\n'
                                             '                         "the pinned intentd predates intentd#3103")\n'
                                             '    def test_b(self): pass\n', ['A.test_a (line 9)']),
            'path spellings': ('import os\nclass A(unittest.TestCase):\n'
                               '    @unittest.skipUnless((ROOT / "packages" / "intentd").is_dir(), "r")\n'
                               '    def test_a(self): pass\n'
                               '    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "packages", "intentd")), "r")\n'
                               '    def test_b(self): pass\n'
                               '    @unittest.skipUnless(Path(f"{ROOT}/packages/intentd").is_dir(), "r")\n'
                               '    def test_c(self): pass\n'
                               '    @unittest.skipUnless(ROOT.joinpath("packages/intentd").is_dir(), "r")\n'
                               '    def test_d(self): pass\n'
                               '    @unittest.skipUnless((SCRIPT.parent / ".." / "packages/intentd").is_dir(), "r")\n'
                               '    def test_e(self): pass\n',
                               [f'A.test_{t} (line {n})' for t, n in zip('abcde', (10, 12, 14, 16, 18))]),
            'control flow and helpers': ('import unittest as ut\ndef need():\n'
                                         '    if not COMPONENT.is_dir():\n'
                                         '        raise ut.SkipTest\n'
                                         'class A(unittest.TestCase):\n'
                                         '    def test_a(self):\n'
                                         '        try:\n'
                                         '            (COMPONENT / "x").read_text()\n'
                                         '        except OSError:\n'
                                         '            self.skipTest("r")\n'
                                         '    def test_b(self):\n'
                                         '        COMPONENT.is_dir() or self.skipTest("r")\n'
                                         '    def test_c(self):\n'
                                         '        if COMPONENT.is_dir():\n'
                                         '            return\n'
                                         '        self.skipTest("r")\n',
                                         ['A.test_a (line 17)', 'A.test_b (line 19)', 'A.test_c (line 23)',
                                          'need (line 11)']),
            'unrelated skips and scoped locals': ('import shutil\nclass A(unittest.TestCase):\n'
                                                  '    @unittest.skipUnless(shutil.which("cargo"), "needs Cargo")\n'
                                                  '    def test_a(self):\n'
                                                  '        path = COMPONENT / "x"\n'
                                                  '    def test_b(self):\n'
                                                  '        path = ROOT / "Makefile"\n'
                                                  '        if not path.is_file() or sys.platform != "linux":\n'
                                                  '            self.skipTest("needs Linux")\n'
                                                  '        if COMPONENT.is_dir():\n'
                                                  '            pass\n'
                                                  '    def test_c(self):\n'
                                                  '        component = self.root / "mono/packages/intentd"\n'
                                                  '        fixture = self.root / "packages/intentd"\n'
                                                  '        done = run(cwd=component)\n'
                                                  '        if done.returncode or not fixture.is_dir():\n'
                                                  '            self.skipTest("needs Rust")\n'
                                                  '    def test_d(self):\n'
                                                  '        d = self.tmp.joinpath("packages/intentd")\n'
                                                  '        if not d.is_dir() or f.startswith("packages/intentd/"):\n'
                                                  '            self.skipTest("r")\n', []),
        }
        for name, (body, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(hand_written_intentd_skips(header + body), expected)

    def test_intentd_test_selection_executes_real_diff_on_pull_requests(self):
        steps = workflow('ci.yml')['jobs']['python-tests']['steps']
        command = next(s['run'] for s in steps if s.get('name') == 'Select intentd test changes')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], text=True, stderr=subprocess.DEVNULL).strip()
            git('init', '-q', '-b', 'main')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'commit.gpgsign', 'false')
            # The step derives its helpers from the Makefile with the manifest,
            # following them (resumable_nextest.py imports gate_storage), so the
            # base holds the real files as a PR checkout would.
            for path in python_tests_pathspec('Select intentd test changes'):
                source, target = ROOT/path, root/path
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
                elif source.is_file():
                    shutil.copy(source, target)
            git('add', '.')
            git('commit', '-qm', 'test: base')
            def run(event):
                output = root/'.git/step-output'
                output.unlink(missing_ok=True)
                result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', command], cwd=root,
                    env={**os.environ, 'EVENT': event, 'GITHUB_OUTPUT': str(output)}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return output.read_text()
            def pr_merge(path):
                git('checkout', '-q', '-B', 'pr', 'main')
                (root/path).parent.mkdir(parents=True, exist_ok=True)
                (root/path).write_text('changed ' + path + '\n')
                git('add', '.')
                git('commit', '-qm', 'test: pr ' + path)
                git('checkout', '-q', '--detach', 'main')
                git('merge', '-q', '--no-ff', '--no-edit', 'pr')
            for path in ('scripts/test_flake_triage.py', 'scripts/flake_triage.py', 'scripts/fixtures/a.json'):
                pr_merge(path)
                self.assertEqual(run('pull_request'), 'selected=false\n', path)
            for path in ('Makefile', '.github/workflows/ci.yml', 'scripts/test_rust_test_policy.py',
                         'scripts/resumable_nextest.py', 'scripts/intentd_checkout.py',
                         'scripts/source_lint_selection.py', 'scripts/gate_storage.py',
                         'scripts/_vendor/tomli/LICENSE', 'docs/protocol/fixtures/transfer-selection/contract.json'):
                pr_merge(path)
                self.assertEqual(run('pull_request'), 'selected=true\n', path)
            # #10741 review: deleting a helper reached only through an import
            # (resumable_nextest.py -> gate_storage.py, _vendor) still selects.
            for path in ('scripts/gate_storage.py', 'scripts/_vendor'):
                git('checkout', '-q', '-B', 'pr', 'main')
                git('rm', '-rq', path)
                git('commit', '-qm', 'test: delete ' + path)
                git('checkout', '-q', '--detach', 'main')
                git('merge', '-q', '--no-ff', '--no-edit', 'pr')
                self.assertEqual(run('pull_request'), 'selected=true\n', path)
            # The queue's shell-tests runs these with intentd; do not run them twice.
            self.assertEqual(run('merge_group'), 'selected=false\n')
            git('checkout', '-q', 'main')
            self.assertEqual(run('pull_request'), 'selected=true\n', 'a non-merge checkout must run the tests')

    def test_python_tests_coverage_scan_sees_the_vendored_tomli_reads(self):
        pathspec = python_tests_pathspec()
        self.assertIn('scripts/_vendor', pathspec)
        missing = uncovered_test_reads([p for p in pathspec if p != 'scripts/_vendor'])
        for path in ('scripts/_vendor/tomli/LICENSE', 'scripts/_vendor/tomli.provenance.json'):
            self.assertIn(path, missing)
            self.assertIn("scripts/test_compact_gate.py ('scripts/_vendor')", missing[path])

    def test_named_paths_resolution_rules(self):
        tracked = {'Makefile': '100644', 'LICENSE': '100644', 'scripts/a.py': '100644',
                   'scripts/sub/x.json': '100644', 'docs/f/one.json': '100644', 'scripts/b.mjs': '100644'}
        source = ('from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n'
                  'ROOT / "Makefile"\nROOT / "scripts" / "b.mjs"\n"a.py"\n"LICENSE"\n"sub"\n'
                  '"docs/f"\n"/abs/path"\n"../escape"\n"scripts/"\n')
        self.assertEqual({path for path, _ in named_paths(source, 'scripts', tracked)},
                         {'Makefile', 'scripts/a.py', 'scripts/b.mjs', 'scripts/sub/x.json', 'docs/f/one.json'})

    def test_bootstrap_container_receives_ci_without_a_terminal(self):
        steps = workflow('bootstrap-install.yml')['jobs']['bootstrap-install']['steps']
        command = next(s['run'] for s in steps if s.get('name') == 'Install and check in clean Ubuntu')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            capture = root / 'args.json'
            sudo = root / 'sudo'
            sudo.write_text('#!/usr/bin/env python3\nimport json, os, sys\n'
                            'with open(os.environ["CAPTURE"], "w") as f:\n'
                            '    json.dump(sys.argv[1:], f)\n')
            sudo.chmod(0o755)
            result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', command],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                env={**os.environ, 'PATH': temp + os.pathsep + os.environ['PATH'],
                     'CAPTURE': str(capture), 'GITHUB_WORKSPACE': '/runner/source with spaces', 'CI': 'true'})
            self.assertEqual(result.returncode, 0, result.stderr)
            args = json.loads(capture.read_text())
            self.assertEqual(args[:4], ['-n', 'docker', 'run', '--rm'])
            options = args[4:args.index('ubuntu:24.04')]
            environment = [options[i + 1] for i, arg in enumerate(options) if arg in ('--env', '-e')]
            self.assertIn('CI=true', environment, 'Docker does not inherit the runner CI environment')
            self.assertIn('type=bind,source=/runner/source with spaces,target=/source,readonly', options)


if __name__ == '__main__':
    unittest.main()
