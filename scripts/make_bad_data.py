"""Портит CSV так, чтобы ничего не падало: файл читается, типы те же, а значения нет. Для сценария 3 в Airflow.

    uv run python scripts/make_bad_data.py units      # длительности в минутах вместо секунд
    uv run python scripts/make_bad_data.py category   # сдвиг категории: VisitorType Returning_Visitor -> Returning
    uv run python scripts/make_bad_data.py empty      # PageValues пустой признак (все нули)

Портит data/online_shoppers_intention.csv на месте; дальше: dvc add, коммит, dvc push, push в git.
"""

import sys
from pathlib import Path

import pandas as pd

PATH = Path("data/online_shoppers_intention.csv")


def main(kind: str) -> None:
    df = pd.read_csv(PATH)
    if kind == "units":
        for c in ("Administrative_Duration", "Informational_Duration", "ProductRelated_Duration"):
            df[c] = df[c] / 60
    elif kind == "category":
        df["VisitorType"] = df["VisitorType"].replace({"Returning_Visitor": "Returning"})
    elif kind == "empty":
        df["PageValues"] = 0.0
    else:
        sys.exit("kind: units | category | empty")
    df.to_csv(PATH, index=False)
    print(f"испорчено ({kind}): {PATH}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
