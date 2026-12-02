"""Данные с нуля для проверяющего: из исходного CSV Kaggle в версию v2, на которую указывает data/*.dvc.

    uv run python scripts/prepare_data.py путь/к/online_shoppers_intention.csv
    uv run dvc status          # должно быть: Data and pipelines are up to date

v2 = исходный файл без полных дублей строк (12330 -> 12205). Если md5 не совпал, dvc status покажет изменение:
значит, взят не тот исходный файл.
"""

import sys
from pathlib import Path

import pandas as pd

OUT = Path("data/online_shoppers_intention.csv")


def main(src: str) -> None:
    df = pd.read_csv(src).drop_duplicates().reset_index(drop=True)
    OUT.parent.mkdir(exist_ok=True)
    df.to_csv(OUT, index=False)
    print(f"{OUT}: {len(df)} строк")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
