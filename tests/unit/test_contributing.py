"""CONTRIBUTING.md stays true: its Python examples run, in order, as written,
and every file it names exists."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "CONTRIBUTING.md").read_text()


def test_the_python_examples_run_in_order():
    blocks = re.findall(r"```python\n(.*?)```", PAGE, re.DOTALL)
    assert len(blocks) == 5
    namespace: dict = {"__name__": "contributing_examples"}
    for number, block in enumerate(blocks, 1):
        exec(compile(block, f"CONTRIBUTING.md python block {number}", "exec"), namespace)  # noqa: S102 - our own documentation
    assert namespace["DEFINITION"].approved_changes == ("PUPTCH-1",)


def test_named_files_and_links_exist():
    named = set(re.findall(r"`((?:src|tests|docs|scripts)/[^`<>\s]+)`", PAGE))
    linked = {t.split("#")[0] for t in re.findall(r"\]\(([^)#][^)]*)\)", PAGE) if not t.startswith("http")}
    assert named and linked
    assert sorted(p for p in named | linked if not (ROOT / p).exists()) == []


def test_the_registers_and_names_it_cites_exist():
    from sspi import adjustments
    from sspi.indicators import strategy
    from tests.golden import parity

    assert all(hasattr(strategy, name) for name in ("SeriesFillThenScore", "ImputeInputsThenScore", "ConstantFillInputsThenScore", "SeriesFillInputsThenScore", "ExtrapolateInputsForwardThenScore", "ExtrapolateScores"))
    assert hasattr(adjustments, "Cap") and hasattr(adjustments, "DropObservations") and parity.APPROVED_SOURCE_CORRECTIONS
    assert "## Template for a new entry" in (ROOT / "docs" / "methodology-conflicts.md").read_text()
