"""Проверка данных без датасета: в CI его нет (он в DVC), правила гоняем на образце из tests/fixtures (300 строк)."""

import pandas as pd
import pandera.pandas as pa
import pytest

from shoppers.data import MIN_ROWS, MSG_MEDIAN, ROWS, clean, failure_cases, msg_rows
from tests.conftest import ROOT


@pytest.fixture()
def sample() -> pd.DataFrame:
    return clean(pd.read_csv(ROOT / "tests" / "fixtures" / "sessions_sample.csv"))


def test_good_rows_pass(sample):
    ROWS.validate(sample, lazy=True)  # не бросает
    # объём подгоняем под образец, остальные пороги настоящие: образец должен им удовлетворять
    assert failure_cases(sample, min_rows=len(sample)) is None


def test_corrupted_value_is_caught(sample):
    bad = sample.copy()
    bad.loc[3, "BounceRates"] = -1.0  # вне [0, 1]
    bad.loc[7, "Month"] = "Jan"  # такого месяца в данных нет
    with pytest.raises(pa.errors.SchemaErrors) as e:
        ROWS.validate(bad, lazy=True)
    assert set(e.value.failure_cases["column"]) == {"BounceRates", "Month"}


def test_small_export_is_rejected(sample):
    assert len(sample) < MIN_ROWS
    fc = failure_cases(sample)  # 300 строк это «обрезанная выгрузка»
    assert fc is not None
    assert msg_rows(MIN_ROWS) in set(fc["check"])


def test_wrong_units_are_caught_by_distribution(sample):
    # типы те же, значения в допустимых диапазонах, но длительность в минутах вместо секунд
    bad = sample.assign(ProductRelated_Duration=sample["ProductRelated_Duration"] / 60)
    fc = failure_cases(bad, min_rows=len(bad))
    assert fc is not None
    row = fc[fc["check"] == MSG_MEDIAN]
    assert len(row) == 1 and row["failure_case"].iloc[0] < 300
