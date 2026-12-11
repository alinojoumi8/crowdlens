#!/usr/bin/env python3
"""Zero-dependency Python static safety & type-check helper for CrowdLens backend.

Catches bug classes that ruff alone does not inspect:
1. Syntax / bytecode compilation across backend/app and backend/scripts.
2. Calls to undefined methods on `cls.<name>(...)` inside `@classmethod` methods
   (such as the real `cls.get_simulation_dir(...)` AttributeError caught in live testing).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple


REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = REPO_ROOT / "backend"
SCAN_DIRS = [BACKEND_ROOT / "app", BACKEND_ROOT / "scripts"]


def _collect_python_files() -> List[Path]:
    files: List[Path] = []
    for root in SCAN_DIRS:
        if root.exists():
            files.extend(sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts))
    return files


def _defined_class_members(class_node: ast.ClassDef) -> Set[str]:
    members: Set[str] = set()
    for stmt in class_node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            members.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    members.add(target.id)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            members.add(stmt.target.id)
    return members


def _is_classmethod(fn: ast.AST) -> bool:
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    for dec in fn.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "classmethod":
            return True
    return False


def _has_external_bases(class_node: ast.ClassDef, local_classes: Dict[str, ast.ClassDef]) -> bool:
    for base in class_node.bases:
        if isinstance(base, ast.Name):
            if base.id in ("object",):
                continue
            if base.id not in local_classes:
                return True
        else:
            return True
    return False


def _resolve_local_members(
    class_node: ast.ClassDef,
    local_classes: Dict[str, ast.ClassDef],
    visited: Set[str] | None = None,
) -> Set[str]:
    visited = visited or set()
    if class_node.name in visited:
        return set()
    visited.add(class_node.name)
    members = _defined_class_members(class_node)
    for base in class_node.bases:
        if isinstance(base, ast.Name) and base.id in local_classes:
            members |= _resolve_local_members(local_classes[base.id], local_classes, visited)
    return members


def check_file(path: Path) -> List[str]:
    errors: List[str] = []
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
        compile(tree, str(path), "exec")
    except SyntaxError as exc:
        errors.append(f"{path.relative_to(REPO_ROOT)}:{exc.lineno}: SyntaxError: {exc.msg}")
        return errors

    local_classes: Dict[str, ast.ClassDef] = {
        node.name: node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    }

    for class_node in local_classes.values():
        # Skip classes inheriting from external/imported base classes (e.g. BaseModel, Enum, BaseModelBackend)
        # where class attributes/methods may come from the base class.
        if _has_external_bases(class_node, local_classes):
            continue
        known = _resolve_local_members(class_node, local_classes)
        # Also allow standard Python type/class dunder & builtin methods
        known |= {
            "__name__", "__qualname__", "__module__", "__doc__", "__dict__",
            "__mro__", "__bases__", "__subclasses__", "__annotations__", "__init__",
            "__new__", "__class__", "mro",
        }
        for stmt in class_node.body:
            if not _is_classmethod(stmt):
                continue
            if not stmt.args.args:
                continue
            cls_param = stmt.args.args[0].arg
            for node in ast.walk(stmt):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == cls_param
                ):
                    attr = node.func.attr
                    if attr not in known:
                        rel = path.relative_to(REPO_ROOT)
                        errors.append(
                            f"{rel}:{node.lineno}: undefined classmethod call "
                            f"`{cls_param}.{attr}(...)` on `{class_node.name}`"
                        )
    return errors


def main() -> int:
    files = _collect_python_files()
    all_errors: List[str] = []
    for path in files:
        all_errors.extend(check_file(path))
    if all_errors:
        for err in all_errors:
            print(err, file=sys.stderr)
        print(f"Backend static check failed with {len(all_errors)} issue(s) across {len(files)} files.", file=sys.stderr)
        return 1
    print(f"Backend static check passed ({len(files)} Python files verified).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
