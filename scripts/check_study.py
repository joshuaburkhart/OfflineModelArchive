"""Check the bundled study against a local decision record without copying the report."""

import json
import re
import sys
from decimal import Decimal
from pathlib import Path


def check(record: Path) -> None:
    static = Path(__file__).resolve().parents[1] / "src/offline_model_archive/dashboard/static"
    study = json.loads((static / "study655.json").read_text(), parse_float=Decimal)
    raw = record.read_text()
    if f"job {study['job']}" not in raw.splitlines()[0]:
        raise ValueError("Unexpected study job")
    table = raw.split("### Amplitude 1 · decision", 1)[1].split("### Amplitude 2", 1)[0]
    for i, layout in enumerate(("all", "one")):
        rows = re.findall(
            rf"^\| {i} \| (\d+) \| [0-9.]+ \| ([0-9.]+) \| ([0-9.]+) \|$", table, re.M
        )
        if [int(row[0]) for row in rows] != study["sizes"]:
            raise ValueError("Unexpected study sizes")
        if any(max(rows, key=lambda r: Decimal(r[j]))[0] != "128" for j in (1, 2)):
            raise ValueError("Recheck the reduction to 128 candidates")
        margin = Decimal("0.000001")
        expected = [Decimal(rows[-1][1]) - margin, Decimal(rows[-1][2]) + margin]
        if study["layouts"][layout]["bounds"] != expected:
            raise ValueError(f"Study bounds differ for {layout}")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
    print("Study bounds match the archived unit-amplitude table.")
