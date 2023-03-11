"""Test package for nmea-toolkit.

Shared helpers live here rather than in a separate support module so the suite
stays one test module per package module plus ``test_cli``.
"""

from __future__ import annotations

import contextlib
import io
from collections.abc import Sequence
from pathlib import Path

from nmea_toolkit.cli import main
from nmea_toolkit.sentences import Decoded, Sentence, decode, parse_sentence

DATA = Path(__file__).parent / "data"


def data_path(name: str) -> Path:
    """Absolute path of a fixture, guarding against a typo in a test."""
    path = DATA / name
    if not path.exists():  # pragma: no cover - only on a broken checkout
        raise FileNotFoundError(f"missing fixture: {path}")
    return path


def fixture(name: str) -> str:
    """Fixture path as a string, ready for ``argv``."""
    return str(data_path(name))


def lines_of(name: str) -> list[str]:
    """Raw lines of a fixture, split the way the CLI splits them."""
    text = data_path(name).read_text(encoding="utf-8")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def sentences_of(name: str) -> list[Sentence]:
    """Every sentence that frames from a fixture."""
    return [item for item in (parse_sentence(line) for line in lines_of(name)) if item is not None]


def decoded_of(name: str) -> list[Decoded]:
    """Every decoded sentence from a fixture."""
    result: list[Decoded] = []
    for sentence in sentences_of(name):
        value = decode(sentence)
        if value is not None:
            result.append(value)
    return result


def run_cli(argv: Sequence[str]) -> tuple[int, str, str]:
    """Run the CLI in-process and capture ``(exit code, stdout, stderr)``."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()
