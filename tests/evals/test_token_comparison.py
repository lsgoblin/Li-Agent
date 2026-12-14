import csv
import json

from evals.token_baseline import REPORT, benchmark, pressure
from evals.token_comparison import comparison


def test_legacy_algorithm_matches_frozen_measurements():
    samples = json.loads((REPORT / "measurements.json").read_text(encoding="utf-8"))["samples"]
    for name, rows in (("samples", benchmark(samples)), ("pressure", pressure())):
        with (REPORT / f"{name}.csv").open(encoding="utf-8") as file:
            for old, current in zip(csv.DictReader(file), rows, strict=True):
                assert old == {k: str(v) if v is not None else "" for k, v in current.items()}


def test_independent_measurements_and_retention():
    result = comparison()
    assert result["metrics"]["all"]["after"]["n"] == 20
    for row in result["samples"]:
        if "image_meta" in row["id"]:
            assert row["input"] is None
        else:
            assert row["input"] > 0
            assert row["after"] <= 64_000 and row["input"] <= 64_000
    changed = result["metrics"]["changed"]
    for metric in ("median", "p95"):
        assert changed["after"][metric] < changed["before"][metric]
    assert result["metrics"]["all"]["after"]["under"] == 0
    assert len(result["pressure"]) == 24
    for row in result["pressure"]:
        assert row["estimate"] <= row["budget"]
        assert row["over_budget"] is not True
    old, new = [row for row in result["pressure"] if row["input"] is not None]
    assert old["kind"] == new["kind"] == "chinese"
    assert old["budget"] == new["budget"] == 64_000
    assert old["groups"] < new["groups"]
    assert old["digest"] != new["digest"]
    assert old["input"] < new["input"] <= new["budget"]
