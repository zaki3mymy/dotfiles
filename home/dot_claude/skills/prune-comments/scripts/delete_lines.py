#!/usr/bin/env python3
"""Delete comment lines after checking every line still holds the expected text.

Spec (JSON): {"delete": {"<path>": {"<line>": "<substring>"}}}

Nothing is written unless every listed line matches, so stale line numbers
cannot remove the wrong code.
"""

import json
import sys
from pathlib import Path


def main(spec_path: str) -> int:
    delete: dict[str, dict[str, str]] = json.loads(Path(spec_path).read_text())["delete"]

    files: dict[str, list[str]] = {}
    errors = []
    for path, expected_lines in delete.items():
        lines = Path(path).read_text().split("\n")
        files[path] = lines
        for line_no, expected in expected_lines.items():
            n = int(line_no)
            actual = lines[n - 1] if 0 < n <= len(lines) else "<out of range>"
            if expected not in actual:
                errors.append(f"{path}:{n}: expected {expected!r}, found {actual!r}")
    if errors:
        print("No files changed. Mismatched lines:", *errors, sep="\n  ", file=sys.stderr)
        return 1

    removed = 0
    for path, lines in files.items():
        for n in sorted(map(int, delete[path]), reverse=True):
            del lines[n - 1]
            removed += 1
        Path(path).write_text("\n".join(lines))

    print(f"Deleted {removed} line(s) in {len(files)} file(s).")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} <spec.json>")
    sys.exit(main(sys.argv[1]))
