#!/usr/bin/env python3
"""Show how the app's standard settings differ from the team's.

The app's copy is ``standard_settings.yaml`` in the backend. The team's are the
section ``nzcvm`` of ``workflow/default_parameters/root/defaults.yaml`` in
ucgmsim/workflow. To take over a change, copy the section again and write the
new commit at the top of the file.
"""

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

DEFAULTS = "workflow/default_parameters/root/defaults.yaml"
STANDARD = (
    Path(__file__).parents[1]
    / "nzcvm_webapp/nzcvm_webapp_backend/standard_settings.yaml"
)


def differences(
    ours: Any, theirs: Any, where: str = "nzcvm"
) -> list[str]:  # Any YAML value
    """List where two parsed YAML values differ.

    Parameters
    ----------
    ours : Any
        The app's value.
    theirs : Any
        The team's value.
    where : str
        The place of both values in the settings.

    Returns
    -------
    list[str]
        One line for each difference.
    """
    if isinstance(ours, dict) and isinstance(theirs, dict):
        lines = []
        for key in sorted(ours.keys() | theirs.keys()):
            place = f"{where}.{key}"
            if key not in theirs:
                lines.append(f"{place}: only here, {ours[key]!r}")
            elif key not in ours:
                lines.append(f"{place}: only there, {theirs[key]!r}")
            else:
                lines += differences(ours[key], theirs[key], place)
        return lines
    if isinstance(ours, list) and isinstance(theirs, list) and len(ours) == len(theirs):
        lines = []
        for index, (one, other) in enumerate(zip(ours, theirs, strict=True)):
            lines += differences(one, other, f"{where}[{index}]")
        return lines
    if ours != theirs:
        return [f"{where}: here {ours!r}, there {theirs!r}"]
    return []


def main() -> int:
    """Compare, print the differences, and return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workflow_repo", type=Path, help="a clone of ucgmsim/workflow")
    parser.add_argument("revision", nargs="?", default="origin/pegasus")
    arguments = parser.parse_args()
    shown = subprocess.run(
        [
            "git",
            "-C",
            arguments.workflow_repo,
            "show",
            f"{arguments.revision}:{DEFAULTS}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if shown.returncode:
        print(
            f"Could not read {DEFAULTS} at {arguments.revision}: {shown.stderr.strip()}",
            file=sys.stderr,
        )
        return 2
    theirs = yaml.safe_load(shown.stdout)["nzcvm"]
    ours = yaml.safe_load(STANDARD.read_text())["nzcvm"]
    lines = differences(ours, theirs)
    print("\n".join(lines), end="\n" if lines else "")
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
