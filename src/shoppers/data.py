"""Проверка данных: две схемы pandera. Запуск:  python -m shoppers.data

ROW_SCHEMA   правила для строк: типы, диапазоны, допустимые значения, уникальность строк.
TABLE_SCHEMA правила для выгрузки целиком: объём и распределения (медиана, доли).

При нарушениях: failure_cases.csv артефактом в MLflow, у прогона тег valid=false, код выхода 1.
Проверяется «очищенный слой»: CSV из DVC (версия v2, полные дубли убраны в домашке 3, коммит 9e78314),
Weekend и Revenue приведены к bool. Идентификатора сессии в датасете нет, поэтому уникальность проверяется по всей строке.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
from pandera.errors import SchemaErrors

from shoppers.training import FEATURES, TARGET

DATA_PATH = Path(os.getenv("DATA_PATH", "data/online_shoppers_intention.csv"))
EXPERIMENT = os.getenv("VALIDATE_EXPERIMENT", "shoppers-validate")

MONTHS = ["Feb", "Mar", "May", "June", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]  # в данных нет Jan и Apr
VISITORS = ["New_Visitor", "Returning_Visitor", "Other"]

# Границы совпадают с контрактом сервиса (schemas.Features): то, что прошло проверку данных, сервис не отвергнет.
# По смыслу: счётчики страниц и длительности не отрицательны, доли в [0, 1]. По данным (12205 строк): максимум
# Administrative 27, ProductRelated 705, PageValues 362, BounceRates и ExitRates 0.2, поэтому верхние границы с запасом.
RANGES: dict[str, tuple[float, float]] = {
    "Administrative": (0, 100),
    "Administrative_Duration": (0, 100_000),
    "Informational": (0, 100),
    "Informational_Duration": (0, 100_000),
    "ProductRelated": (0, 5000),
    "ProductRelated_Duration": (0, 500_000),
    "BounceRates": (0, 1),
    "ExitRates": (0, 1),
    "PageValues": (0, 10_000),
    "SpecialDay": (0, 1),
    "OperatingSystems": (1, 8),
    "Browser": (1, 13),
    "Region": (1, 9),
    "TrafficType": (1, 20),
}
INT_COLS = {"Administrative", "Informational", "ProductRelated", "OperatingSystems", "Browser", "Region", "TrafficType"}


def _columns() -> dict[str, pa.Column]:
    cols: dict[str, pa.Column] = {}
    for name, (lo, hi) in RANGES.items():
        cols[name] = pa.Column(int if name in INT_COLS else float, pa.Check.in_range(lo, hi), nullable=False)
    cols["Month"] = pa.Column(str, pa.Check.isin(MONTHS), nullable=False)
    cols["VisitorType"] = pa.Column(str, pa.Check.isin(VISITORS), nullable=False)
    cols["Weekend"] = pa.Column(bool, nullable=False)
    cols[TARGET] = pa.Column(bool, nullable=False)
    return cols


ROW_SCHEMA = pa.DataFrameSchema(
    _columns(),
    strict=True,  # лишняя или потерянная колонка это ошибка
    unique=FEATURES + [TARGET],  # дубликаты строк целиком
    report_duplicates="all",
)

# Пороги выгрузки: (имя, функция-измеритель, нижняя граница, верхняя граница, зачем).
# Объём это почти бинарная проверка («выгрузка обрезана»). Остальные с порогом: он взят вокруг значения
# на текущих данных с запасом, чтобы честный дрейф проходил, а смена единиц измерения или обнулённый признак нет.
MIN_ROWS = 10_000  # сейчас 12205; меньше 80% от нормы это обрезанная выгрузка
TABLE_RULES: list[tuple[str, Callable[[pd.DataFrame], float], float, float]] = [
    ("median_ProductRelated_Duration", lambda d: float(d["ProductRelated_Duration"].median()), 300, 1200),  # сейчас 609 с; в минутах было бы ~10
    ("share_Revenue", lambda d: float(d[TARGET].mean()), 0.10, 0.22),  # сейчас 0.156; сдвиг таргета ломает гейт
    ("share_PageValues_positive", lambda d: float((d["PageValues"] > 0).mean()), 0.15, 0.30),  # сейчас 0.224; пустой признак даёт 0
]


def _table_checks(min_rows: int) -> list[pa.Check]:
    checks = [pa.Check(lambda d, n=min_rows: len(d) >= n, name="min_rows")]
    for name, fn, lo, hi in TABLE_RULES:
        checks.append(pa.Check(lambda d, f=fn, lo=lo, hi=hi: lo <= f(d) <= hi, name=name))
    return checks


def table_schema(min_rows: int = MIN_ROWS) -> pa.DataFrameSchema:
    return pa.DataFrameSchema({}, checks=_table_checks(min_rows))


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = df.columns.str.strip()
    return df


def _observed(df: pd.DataFrame) -> dict[str, float]:
    out = {"min_rows": float(len(df))}
    out.update({name: fn(df) for name, fn, _, _ in TABLE_RULES})
    return out


def validate(df: pd.DataFrame, min_rows: int = MIN_ROWS) -> tuple[bool, pd.DataFrame]:
    """Возвращает (всё ли в порядке, failure_cases). Собираем нарушения обеих схем разом (lazy)."""
    parts = []
    try:
        ROW_SCHEMA.validate(df, lazy=True)
    except SchemaErrors as e:
        parts.append(e.failure_cases.assign(level="row"))
    try:
        table_schema(min_rows).validate(df, lazy=True)
    except SchemaErrors as e:
        fc = e.failure_cases.assign(level="table")
        observed = _observed(df)
        # для проверок всей выгрузки pandera не знает «плохого значения»: подставляем измеренное
        fc["failure_case"] = [observed.get(str(c), v) for c, v in zip(fc["check"], fc["failure_case"], strict=True)]
        parts.append(fc)
    if not parts:
        return True, pd.DataFrame()
    return False, pd.concat(parts, ignore_index=True)


def file_md5(path: Path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def _log_to_mlflow(ok: bool, failure_cases: pd.DataFrame, md5: str, rows: int) -> None:
    import mlflow

    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name="validate"):
        mlflow.set_tag("valid", str(ok).lower())
        mlflow.log_params({"data_md5": md5, "data_rows": rows, "data_path": DATA_PATH.as_posix()})
        mlflow.log_metric("failure_cases", len(failure_cases))
        if not ok:
            mlflow.log_text(failure_cases.to_csv(index=False), "failure_cases.csv")


def main() -> int:
    df = clean(pd.read_csv(DATA_PATH))
    md5 = file_md5(DATA_PATH)
    ok, failure_cases = validate(df)
    if os.getenv("MLFLOW_TRACKING_URI"):
        _log_to_mlflow(ok, failure_cases, md5, len(df))
    if ok:
        print(f"данные в порядке: {len(df)} строк, data_md5={md5}")
        return 0
    print(f"ДАННЫЕ НЕ ПРОШЛИ ПРОВЕРКУ, data_md5={md5}, нарушений: {len(failure_cases)}", file=sys.stderr)
    cols = [c for c in ("level", "schema_context", "column", "check", "failure_case") if c in failure_cases]
    print(failure_cases[cols].drop_duplicates(["column", "check"]).head(20).to_string(index=False), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
