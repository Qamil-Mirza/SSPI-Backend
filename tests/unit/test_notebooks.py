"""The committed notebooks run, top to bottom, on the committed data.

Each code cell is executed in order in one namespace with the notebook's
directory as working directory, as Jupyter would; plots go to a non-interactive
backend. Skipped when matplotlib is not installed (pip install -e ".[notebooks]").
"""

import json
import os
from pathlib import Path

import pytest

NOTEBOOKS = Path(__file__).parents[2] / "notebooks"


def run_notebook(path: Path) -> dict:
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
    namespace = {"__name__": "__main__"}
    before = Path.cwd()
    os.chdir(path.parent)
    try:
        for index, cell in enumerate(cells):
            if cell["cell_type"] == "code":
                exec(compile("".join(cell["source"]), f"{path.name}[{index}]", "exec"), namespace)
                plt.close("all")
    finally:
        os.chdir(before)
    return namespace


def test_the_sensitivity_notebook_runs_on_the_committed_snapshot():
    ns = run_notebook(NOTEBOOKS / "sensitivity_analysis.ipynb")
    assert ns["SOURCE"] == "snapshot" and len(ns["run"].included) == 33
    assert len(ns["leave_one_out"]) == 33
    assert set(ns["summary"].index) == set(ns["SCENARIOS"]) and len(ns["SCENARIOS"]) == 6
    assert ns["summary"].loc["MSWGEN goalposts observed P5-P95", "rank correlation"] < 1


def test_committed_notebooks_hold_no_local_paths():
    for path in NOTEBOOKS.glob("*.ipynb"):
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text and "/private/" not in text, f"{path.name} contains a local path"
