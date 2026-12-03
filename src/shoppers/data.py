"""Проверка данных: две схемы pandera. Запуск:  python -m shoppers.data

ROWS    правила для каждой строки: типы, диапазоны, допустимые значения. Их можно проверить и на образце в CI.
EXPORT  правила для выгрузки целиком (те же колонки плюс уникальность строк): объём и распределения. На образце не проверить.

При нарушениях: failure_cases.csv артефактом в MLflow, у прогона тег valid=false, код выхода 1.
Проверяется «очищенный слой»: CSV из DVC (версия v2: полные дубли убраны в домашке 3, коммит 9e78314), колонки без
лишних пробелов. Идентификатора сессии в датасете нет, поэтому уникальность проверяется по строке целиком.
"""

import hashlib
import os
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from shoppers.training import FEATURES, TARGET

DATA_PATH = Path(os.getenv("DATA_PATH", "data/online_shoppers_intention.csv"))
EXPERIMENT = os.getenv("VALIDATE_EXPERIMENT", "shoppers-validate")

MONTHS = ["Feb", "Mar", "May", "June", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]  # в данных нет Jan и Apr
VISITORS = ["New_Visitor", "Returning_Visitor", "Other"]

# Границы совпадают с контрактом сервиса (schemas.Features): что прошло проверку данных, сервис не отвергнет.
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

# правила для каждой строки
ROWS = pa.DataFrameSchema(
    {
        **{name: pa.Column(int if name in INT_COLS else float, pa.Check.in_range(lo, hi)) for name, (lo, hi) in RANGES.items()},
        "Month": pa.Column(str, pa.Check.isin(MONTHS)),
        "VisitorType": pa.Column(str, pa.Check.isin(VISITORS)),
        "Weekend": pa.Column(bool),
        TARGET: pa.Column(bool),
    },
    strict=True,  # лишняя или потерянная колонка это ошибка
)

# Правила для выгрузки целиком. Объём почти бинарная проверка («выгрузка обрезана»). Остальные с порогом: он взят вокруг
# значения на текущих данных с запасом, чтобы честный дрейф проходил, а смена единиц или обнулённый признак нет.
MIN_ROWS = 10_000  # сейчас 12205; меньше 80% от нормы это обрезанная выгрузка
MSG_MEDIAN = "медиана ProductRelated_Duration вне 300..1200 с: сменились единицы?"  # сейчас 609 с; в минутах было бы около 10
MSG_REVENUE = "доля покупок вне 0.10..0.22: сдвинулся таргет"  # сейчас 0.156
MSG_PAGEVALUES = "доля сессий с PageValues > 0 вне 0.15..0.30: признак пустой или сломан"  # сейчас 0.224; пустой даёт 0


def msg_rows(min_rows: int) -> str:
    return f"меньше {min_rows} строк: выгрузка неполная"


def _measure(df: pd.DataFrame) -> dict[str, float]:
    """Измеренное значение для каждого сообщения: pandera не знает «плохого значения» у проверки всей выгрузки."""
    return {
        MSG_MEDIAN: float(df["ProductRelated_Duration"].median()),
        MSG_REVENUE: float(df[TARGET].mean()),
        MSG_PAGEVALUES: float((df["PageValues"] > 0).mean()),
    }


def export_schema(min_rows: int = MIN_ROWS) -> pa.DataFrameSchema:
    return pa.DataFrameSchema(
        ROWS.columns,
        checks=[
            pa.Check(lambda df: len(df) >= min_rows, error=msg_rows(min_rows)),
            pa.Check(lambda df: 300 <= df["ProductRelated_Duration"].median() <= 1200, error=MSG_MEDIAN),
            pa.Check(lambda df: 0.10 <= df[TARGET].mean() <= 0.22, error=MSG_REVENUE),
            pa.Check(lambda df: 0.15 <= (df["PageValues"] > 0).mean() <= 0.30, error=MSG_PAGEVALUES),
        ],
        unique=FEATURES + [TARGET],  # дубликаты строк целиком
        report_duplicates="all",
        strict=True,
    )


EXPORT = export_schema()


def file_md5(path: Path) -> str:
    """Тот же md5, что DVC пишет в .dvc-файл: по нему видно, на какой версии данных обучена модель."""
    return hashlib.md5(path.read_bytes()).hexdigest()


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = df.columns.str.strip()
    return df


def failure_cases(df: pd.DataFrame, min_rows: int = MIN_ROWS) -> pd.DataFrame | None:
    """None, если выгрузка в порядке; иначе таблица нарушений (failure_cases pandera, у проверок всей выгрузки подставлено измеренное)."""
    try:
        export_schema(min_rows).validate(df, lazy=True)
    except pa.errors.SchemaErrors as e:
        fc = e.failure_cases.copy()
        measured = _measure(df) if {"ProductRelated_Duration", TARGET, "PageValues"} <= set(df.columns) else {}
        fc["failure_case"] = [measured.get(str(c), v) for c, v in zip(fc["check"], fc["failure_case"], strict=True)]
        return fc
    return None


def main() -> int:
    import mlflow

    df = clean(pd.read_csv(DATA_PATH))
    md5 = file_md5(DATA_PATH)
    fc = failure_cases(df)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name="validate"):
        mlflow.log_params({"step": "validate", "data_path": DATA_PATH.as_posix(), "data_md5": md5})
        mlflow.log_metric("rows", len(df))
        if fc is not None:
            summary = fc.groupby(["column", "check"], dropna=False).size().rename("cases").reset_index()
            with tempfile.TemporaryDirectory() as tmp:
                fc.head(1000).to_csv(Path(tmp) / "failure_cases.csv", index=False)
                mlflow.log_artifact(str(Path(tmp) / "failure_cases.csv"))
            mlflow.log_metric("failed_checks", len(summary))
            mlflow.set_tag("valid", "false")
            print(f"данные не прошли проверку (data_md5={md5}), отчёт failure_cases.csv в MLflow:")
            print(summary.to_string(index=False))
            return 1
        mlflow.set_tag("valid", "true")
    print(f"данные в порядке: {len(df)} строк, data_md5={md5}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
