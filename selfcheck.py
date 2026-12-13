"""
Start-up check: do the deployed files belong together?

When a release touches several files, copying only some of them leaves the bot running with, say, a new flow.py
calling a function that the old tgsync.py doesn't have -- it starts fine, then breaks the first time someone
reaches that step. This reads the source of every .py file next to it (nothing is run) and checks that every
`module.something` one file uses really exists in that other module. If not, the bot says exactly which file is
out of date and refuses to start, instead of failing later in front of a customer.

Set SKIP_SELFCHECK=1 to bypass it (e.g. while experimenting).
"""
import ast
import glob
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def _target_names(target) -> set:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        return set().union(*[_target_names(t) for t in target.elts]) if target.elts else set()
    return set()


def _defined_names(tree: ast.Module) -> set:
    """Everything a module defines at its top level (functions, classes, variables, imports), including inside if/try."""
    names = set()

    def visit(statements):
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    names.update(_target_names(t))
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                names.update(_target_names(node.target))
            elif isinstance(node, ast.Import):
                for a in node.names:
                    names.add((a.asname or a.name).split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    names.add(a.asname or a.name)
            elif isinstance(node, (ast.If, ast.For, ast.While, ast.With, ast.AsyncWith, ast.Try)):
                for block in ("body", "orelse", "finalbody"):
                    visit(getattr(node, block, []) or [])
                for handler in getattr(node, "handlers", []) or []:
                    visit(handler.body)

    visit(tree.body)
    return names


def _uses(tree: ast.Module, project_modules: set) -> list:
    """[(module, attribute, line)] for every `module.attribute` read where `module` was brought in with `import module`."""
    local_to_module = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in project_modules:
                    local_to_module[a.asname or a.name] = a.name
    # a variable that happens to share a module's name somewhere in the file isn't that module
    shadowed = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    shadowed |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.arguments)
                 for a in n.args + n.kwonlyargs + n.posonlyargs}
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)
                and isinstance(node.value, ast.Name) and node.value.id in local_to_module
                and node.value.id not in shadowed):
            found.append((local_to_module[node.value.id], node.attr, node.lineno))
    return found


def check_sources(sources: dict) -> list:
    """sources: {"flow.py": "<source text>", ...}. Returns human-readable problems (empty list = all consistent)."""
    trees, modules = {}, set()
    for filename, text in sources.items():
        try:
            trees[filename] = ast.parse(text)
            modules.add(filename[:-3])
        except SyntaxError as e:
            return [f"{filename} has a syntax error (line {e.lineno}): it was probably only partly copied."]
    defined = {f[:-3]: _defined_names(t) for f, t in trees.items()}

    missing = {}   # module -> {attribute: {files that need it}}
    for filename, tree in trees.items():
        for module, attr, _line in _uses(tree, modules - {filename[:-3]}):
            if attr not in defined[module]:
                missing.setdefault(module, {}).setdefault(attr, set()).add(filename)
    problems = []
    for module in sorted(missing):
        needs = "; ".join(f"{', '.join(sorted(files))} need `{attr}`" for attr, files in sorted(missing[module].items()))
        problems.append(f"{module}.py is out of date or from a different release — {needs}.")
    return problems


def check(directory: str = HERE) -> list:
    sources = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.py"))):
        with open(path, encoding="utf-8") as f:
            sources[os.path.basename(path)] = f.read()
    return check_sources(sources)


def explain(problems: list) -> str:
    return ("The bot's files don't belong together (a release was only partly copied):\n  - "
            + "\n  - ".join(problems)
            + "\nCopy the latest version of every file from the same release, then redeploy.")
