"""Task 8.1: every requirement of the PC version has a test that really exists."""

import re

from refundsafe.config import PROJECT
from requirements_map import BY_HAND, PROOF


def wanted() -> set[str]:
    """The IDs in the requirements document, without those for the later version."""
    found = set()
    for line in (PROJECT / "docs/01-requirements.md").read_text(encoding="utf-8").splitlines():
        table = re.match(r"\| ([FRQT][0-9]+) \|", line)
        rule = re.match(r"- \*\*(A[0-9]+):\*\*", line)
        if table and not line.rstrip().endswith("| Later |"):
            found.add(table[1])
        elif rule:
            found.add(rule[1])
    return found


def test_every_requirement_has_a_test():
    assert len(wanted()) == 43
    assert wanted() == set(PROOF) | BY_HAND


def test_every_named_test_exists():
    names = set()
    for file in (PROJECT / "tests").glob("test_*.py"):
        names |= set(re.findall(r"^def (test_\w+)", file.read_text(encoding="utf-8"), re.M))
    assert {name for proof in PROOF.values() for name in proof} <= names


def test_the_report_has_a_result_for_every_test():
    report = (PROJECT / "docs/06-test-report.md").read_text(encoding="utf-8")
    assert all(re.search(rf"^\| {t} \|", report, re.M) for t in PROOF if t.startswith("T"))
