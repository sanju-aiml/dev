"""Documentation examples must stay valid: every Python block compiles and every
``from devguard... import`` names something that exists."""

from __future__ import annotations

import ast
import importlib
import re
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))] if (ROOT / "docs").is_dir() else []
BLOCK = re.compile(r"```python\n(.*?)```", re.S)

BLOCKS = [
    pytest.param(code, id=f"{path.name}#{i}")
    for path in DOCS
    for i, code in enumerate(BLOCK.findall(path.read_text(encoding="utf-8")))
]


def _parse(code: str) -> ast.Module:
    try:
        return ast.parse(code)
    except SyntaxError:
        # Top-level ``await`` is used in examples; check it inside an async function.
        return ast.parse("async def _example():\n" + textwrap.indent(code, "    "))


@pytest.mark.skipif(not BLOCKS, reason="documentation not present (installed package)")
@pytest.mark.parametrize("code", BLOCKS)
def test_doc_example_compiles_and_imports_exist(code: str) -> None:
    tree = _parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "devguard":
            module = importlib.import_module(node.module)
            for alias in node.names:
                assert hasattr(module, alias.name), f"{node.module} has no {alias.name}"


@pytest.mark.skipif(not DOCS, reason="documentation not present (installed package)")
def test_readme_examples_run() -> None:
    pytest.importorskip("starlette")
    import asyncio

    from starlette.applications import Starlette

    ns: dict[str, object] = {
        "account_id": "a1",
        "user_id": "u1",
        "body": b"amount=5",
        "get_balance": lambda a: 10,
        "create_charge": lambda b: {"id": "ch_1"},
        "request": type("Req", (), {"headers": {"Idempotency-Key": "key-123456"}})(),
        "app": Starlette(),
    }

    async def aget_balance(a: str) -> int:
        return 10

    ns["aget_balance"] = aget_balance
    for code in BLOCK.findall((ROOT / "README.md").read_text(encoding="utf-8")):
        if "await " in code:
            wrapped = "async def _example():\n" + textwrap.indent(code, "    ") + "\n    return locals()\n"
            exec(wrapped, ns)  # noqa: S102 - our own README
            ns.update(asyncio.run(ns["_example"]()))  # type: ignore[operator]
        else:
            exec(code, ns)  # noqa: S102 - our own README
    assert ns["balance"] == 10 and ns["charge"] == {"id": "ch_1"}
