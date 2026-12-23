"""Static check: a detector imports only the standard library, numpy, sklearn, threadpoolctl and
plantmon.detect.

So it cannot reach the evaluation code, the incident schedule or the database. The name of the
label table must not occur either. importlib and __import__ are refused too. Known limit: other
dynamic ways to load a module, such as exec or runpy, are not seen.
"""

import ast
import sys
from pathlib import Path

import pytest

PACKAGE = Path("src/plantmon/detect")
FORBIDDEN_TEXTS = ("incident_labels", "__import__")
THIRD_PARTY = {"numpy", "sklearn", "threadpoolctl"}


def allowed(module: str) -> bool:
    return (
        module.split(".")[0] in (sys.stdlib_module_names | THIRD_PARTY) - {"importlib"}
        or module == "plantmon.detect"
        or module.startswith("plantmon.detect.")
    )


def violations(source: str) -> list[str]:
    found = [text for text in FORBIDDEN_TEXTS if text in source]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if not allowed(alias.name)]
        elif isinstance(node, ast.ImportFrom):
            if node.level or not allowed(node.module):
                found.append("." * node.level + (node.module or ""))
    return found


def check_package(root: Path) -> list[str]:
    paths = sorted(root.rglob("*.py"))
    assert paths, f"no module under {root}: the check would check nothing"
    return [f"{p}: {v}" for p in paths for v in violations(p.read_text(encoding="utf-8"))]


def test_detectors_import_nothing_forbidden():
    names = {p.name for p in PACKAGE.rglob("*.py")}
    assert names >= {"ranges.py", "control_chart.py", "autoencoder.py"}
    assert check_package(PACKAGE) == []


@pytest.mark.parametrize(
    "source",
    [
        "import psycopg",
        "import math, psycopg",
        "import plantmon",
        "import plantmon.evaluation.events",
        "from plantmon import evaluation",
        "from plantmon.evaluation.events import merge_alerts",
        "from plantmon.sim.schedule import Incident",
        "from ..evaluation import events",
        "from . import ranges",
        "import plantmon.detection",
        "import pandas",
        "import scipy",
        "def f():\n    from plantmon.sim import schedule",
        "x = 1  # reads incident_labels",
        "import importlib",
        "from importlib import import_module",
        "events = __import__('plantmon.evaluation.events')",
    ],
)
def test_the_check_finds_a_bad_source(source):
    assert violations(source)


@pytest.mark.parametrize(
    "source",
    [
        "import math\nfrom collections.abc import Sequence",
        "import numpy as np\nfrom numpy.lib.stride_tricks import sliding_window_view",
        "from plantmon.detect.ranges import range_alerts\nimport plantmon.detect",
        "from sklearn.neural_network import MLPRegressor",
        "from threadpoolctl import threadpool_limits",
    ],
)
def test_the_check_accepts_a_good_source(source):
    assert violations(source) == []


def test_the_check_walks_subfolders_and_refuses_an_empty_package(tmp_path):
    with pytest.raises(AssertionError):
        check_package(tmp_path)
    (tmp_path / "inner").mkdir()
    (tmp_path / "inner" / "bad.py").write_text("import psycopg\n", encoding="utf-8")
    assert len(check_package(tmp_path)) == 1


def test_only_the_evaluation_package_reads_the_labels():
    root = Path("src/plantmon")
    readers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "read_incidents" in path.read_text(encoding="utf-8")
    }
    assert readers == {"core/store.py", "evaluation/validation.py"}
