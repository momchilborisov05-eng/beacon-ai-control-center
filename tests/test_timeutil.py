import pandas as pd

from beacon.timeutil import to_utc


def test_three_source_formats_give_the_same_instant():
    series = pd.Series(
        [
            "2026-10-29T17:23:32Z",
            "2026-10-29 17:23:32",
            "2026-10-29T17:23:32+00:00",
        ]
    )
    out = to_utc(series)
    assert str(out.dt.tz) == "UTC"
    assert out.nunique() == 1
    assert out.iloc[0] == pd.Timestamp("2026-10-29 17:23:32", tz="UTC")


def test_other_zone_is_converted_and_fraction_kept():
    out = to_utc(pd.Series(["2026-10-29T19:23:32+02:00", "2026-11-22T19:56:58.317Z"]))
    assert out.iloc[0] == pd.Timestamp("2026-10-29 17:23:32", tz="UTC")
    assert out.iloc[1].microsecond == 317000


def test_empty_and_bad_values():
    out = to_utc(pd.Series(["", None, "not a date"], dtype="object"))
    assert out.isna().all()
    assert str(to_utc(pd.Series([], dtype="object")).dt.tz) == "UTC"
