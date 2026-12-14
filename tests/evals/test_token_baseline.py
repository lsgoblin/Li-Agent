import json

import pytest

from evals import token_baseline as baseline


def measurements():
    return json.loads((baseline.REPORT / "measurements.json").read_text(encoding="utf-8"))["samples"]


def test_cases_have_independent_splits_and_complete_groups():
    cases = dict(baseline.cases())
    assert len(cases) == 2 * 6 * 4
    assert len({baseline.fingerprint(m) for m in cases.values()}) == len(cases)
    for name, messages in cases.items():
        groups = baseline.group_messages(messages)
        assert groups[0][0]["role"] == "user"
        if name.endswith("/append"):
            assert messages[:len(cases[name.replace("/append", "/cold")])] == cases[name.replace("/append", "/cold")]
        if name.endswith("/summary"):
            assert messages[:1] + messages[2:] == cases[name.replace("/summary", "/trim")]


def test_frozen_usage_is_bound_to_the_previous_request_only():
    usage = measurements()
    assert len(usage) == 20
    rows = baseline.benchmark(usage)
    assert len(rows) == 96
    for row in rows:
        measured = row["id"].startswith("calibration/") and "image_meta" not in row["id"]
        assert (row["input"] is not None) == measured
        assert (row["source"] == "prefix_usage") == (measured and row["id"].endswith("/append"))
    usage["calibration/chinese/cold"]["input"] += 1
    changes = [b["id"] for a, b in zip(rows, baseline.benchmark(usage), strict=True)
               if a["estimate"] != b["estimate"]]
    assert changes == ["calibration/chinese/append"] * 2


@pytest.mark.parametrize("change", [{"digest": "mismatch"}, {"input": False}, {"input": 0}, {"finish": "length"}])
def test_reject_stale_or_invalid_measurement(change):
    usage = measurements()
    usage["calibration/code/trim"].update(change)
    with pytest.raises(ValueError):
        baseline.benchmark(usage)


def test_missing_measurements_cannot_be_used_as_zero_error():
    assert baseline.stats([(123, None), (1, 0), (90, 100), (150, 100)]) == {
        "n": 2, "unknown": 2, "median": .3, "p95": .5, "under": 1, "max_under": 10,
    }
    assert baseline.stats([(1, None)])["median"] is None


def test_history_replay_and_pressure_are_separate():
    segments = baseline.replay(baseline.REPORT / "history.csv")
    assert segments["fewer"]["n"] == 23 and segments["other"]["n"] == 459
    assert segments["fewer"]["median"] == pytest.approx(1.87644)
    assert segments["other"]["p95"] == pytest.approx(.368442)
    pressure = list(baseline.pressure())
    assert len(pressure) == 24
    for row in pressure:
        assert row["after"] <= row["budget"]
        assert row["kept"][0] == 1 and row["kept"][-1] == row["before_groups"]
        assert len(row["kept"]) == row["after_groups"]
        if row["budget"] == 964_000:
            assert row["before_digest"] == row["after_digest"]


def test_fixed_views_match_baseline_fingerprints():
    import csv

    for table, rows, field in (
        ("samples", baseline.benchmark(measurements()), "digest"),
        ("pressure", baseline.pressure(), "before_digest"),
    ):
        with (baseline.REPORT / f"{table}.csv").open(encoding="utf-8") as file:
            frozen = [(row["id"], int(row["budget"]), row[field]) for row in csv.DictReader(file)]
        assert [(row["id"], row["budget"], row[field]) for row in rows] == frozen
