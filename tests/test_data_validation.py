"""Проверка данных без датасета: правила для строк гоняем на образце из tests/fixtures (300 строк)."""

import pandas as pd
import pytest

from shoppers.data import MIN_ROWS, ROW_SCHEMA, clean, validate
from tests.conftest import ROOT


@pytest.fixture()
def sample() -> pd.DataFrame:
    return clean(pd.read_csv(ROOT / "tests" / "fixtures" / "sessions_sample.csv"))


def test_good_rows_pass(sample):
    ROW_SCHEMA.validate(sample, lazy=True)  # не бросает
    ok, failures = validate(sample, min_rows=len(sample))  # объём подгоняем под образец, остальные пороги настоящие
    assert ok, failures.to_string()


def test_corrupted_value_is_caught(sample):
    bad = sample.copy()
    bad.loc[3, "BounceRates"] = -1.0  # вне [0, 1]
    bad.loc[7, "Month"] = "Jan"  # такого месяца в данных нет
    ok, failures = validate(bad, min_rows=len(bad))
    assert not ok
    caught = set(failures.loc[failures["level"] == "row", "column"])
    assert {"BounceRates", "Month"} <= caught


def test_small_extract_is_rejected(sample):
    assert len(sample) < MIN_ROWS
    ok, failures = validate(sample)  # образец из 300 строк это «обрезанная выгрузка»
    assert not ok
    assert "min_rows" in set(failures["check"])


def test_wrong_units_are_caught_by_distribution(sample):
    # типы те же, значения в допустимых диапазонах, но длительность в минутах вместо секунд
    bad = sample.copy()
    bad["ProductRelated_Duration"] = bad["ProductRelated_Duration"] / 60
    ok, failures = validate(bad, min_rows=len(bad))
    assert not ok
    assert "median_ProductRelated_Duration" in set(failures["check"])
    assert failures.loc[failures["check"] == "median_ProductRelated_Duration", "failure_case"].iloc[0] < 300
