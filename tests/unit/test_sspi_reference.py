"""docs/sspi-reference.md stays complete and its links work.

Adding a public method or property to ``SSPI``, or an exception to
``sspi.errors``, fails here until the reference page documents it.
"""

import inspect
import re
from pathlib import Path

import sspi.errors
from sspi import SSPI

DOCS = Path(__file__).parents[2] / "docs"
PAGE = (DOCS / "sspi-reference.md").read_text(encoding="utf-8")


def github_slug(heading: str) -> str:
    text = heading.strip().lower().replace("`", "")
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def test_every_public_method_and_property_is_documented():
    public = [name for name, _ in inspect.getmembers(SSPI) if not name.startswith("_")]
    assert public, "SSPI has no public members?"
    missing = [name for name in public if f"[`{name}" not in PAGE or f"`{name}" not in "".join(re.findall(r"^### .*$", PAGE, re.MULTILINE))]
    assert missing == [], f"add these to docs/sspi-reference.md (the table and a ### section): {missing}"


def test_every_error_and_warning_is_in_the_tables():
    classes = [name for name, obj in inspect.getmembers(sspi.errors, inspect.isclass) if issubclass(obj, (sspi.errors.SSPIError, Warning)) and obj.__module__ == "sspi.errors"]
    base_classes = {"SSPIError", "IngestionError"}  # named in the sentence above the table
    assert all(f"`except {name}`" in PAGE for name in base_classes)
    missing = [name for name in classes if name not in base_classes and f"| `{name}` |" not in PAGE]
    assert missing == [], f"add these to the errors table of docs/sspi-reference.md: {missing}"


def test_anchor_links_point_at_headings():
    slugs = {github_slug(h) for h in re.findall(r"^#{2,3} (.+)$", PAGE, re.MULTILINE)}
    broken = sorted({a for a in re.findall(r"\]\(#([^)]+)\)", PAGE) if a not in slugs})
    assert broken == []


def test_file_links_exist():
    targets = [t.split("#")[0] for t in re.findall(r"\]\(([^)#][^)]*)\)", PAGE) if not t.startswith("http")]
    missing = [t for t in targets if not (DOCS / t).exists()]
    assert targets and missing == []
