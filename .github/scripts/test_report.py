"""Write a Markdown summary of test results and coverage for a GitHub Actions run page.

    python .github/scripts/test_report.py "Unit tests: api-service" reports/*.xml >> "$GITHUB_STEP_SUMMARY"

Reads JUnit XML (pytest --junitxml, Vitest's junit reporter) and Cobertura coverage XML (pytest-cov
--cov-report=xml, Vitest's cobertura reporter), telling them apart by their root element. Missing files are
reported, not fatal, so the summary still appears when a step failed before writing its report.
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MIN_COVERAGE = 70  # percent of lines; the same as ci.yml's --cov-fail-under


def junit_totals(root):
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "time": 0.0}
    for suite in suites:
        for key in ("tests", "failures", "errors", "skipped"):
            totals[key] += int(suite.get(key, 0))
        totals["time"] += float(suite.get("time", 0))
    return totals


def main(title, paths):
    lines = [f"### {title}", ""]
    tests, coverage, missing = [], [], []
    for path in map(Path, paths):
        if not path.exists():
            missing.append(path.name)
            continue
        root = ET.parse(path).getroot()
        if root.tag == "coverage":
            coverage.append((path.name, float(root.get("line-rate", 0)) * 100))
        else:
            tests.append((path.name, junit_totals(root)))

    if tests:
        lines += ["| Report | Passed | Failed | Errors | Skipped | Time |", "|---|---:|---:|---:|---:|---:|"]
        for name, t in tests:
            passed = t["tests"] - t["failures"] - t["errors"] - t["skipped"]
            mark = "✅" if t["failures"] == t["errors"] == 0 else "❌"
            lines.append(
                f"| {mark} `{name}` | {passed} | {t['failures']} | {t['errors']} | {t['skipped']} | {t['time']:.1f} s |"
            )
        lines.append("")
    for name, percent in coverage:
        mark = "✅" if percent >= MIN_COVERAGE else "❌"
        lines.append(f"{mark} **Line coverage: {percent:.1f}%** (`{name}`, minimum {MIN_COVERAGE}%)")
    if missing:
        lines.append(f"⚠️ No report written: {', '.join(missing)}")
    print("\n".join(lines) + "\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
