"""Components may import plank.shared and themselves, never each other."""

import ast
from pathlib import Path

PLANK = Path(__file__).parents[2] / "src" / "plank"


def test_components_do_not_import_each_other():
    wrong = []
    for file in PLANK.glob("*/**/*.py"):
        component = file.relative_to(PLANK).parts[0]
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, f"{file}: write the full import, not a relative one"
                names = [f"{node.module}.{alias.name}" for alias in node.names]
            else:
                continue
            for name in names:
                parts = name.split(".")
                if parts[0] == "plank" and (len(parts) < 2 or parts[1] not in ("shared", component)):
                    wrong.append(f"{file.relative_to(PLANK)} imports {name}")
    assert wrong == []
