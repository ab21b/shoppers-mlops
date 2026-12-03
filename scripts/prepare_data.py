"""Данные с нуля для проверяющего: из исходного CSV Kaggle в версию v2, на которую указывает data/*.dvc.

    uv run python scripts/prepare_data.py путь/к/online_shoppers_intention.csv

v2 = исходный файл без полных дублей строк (12330 -> 12205), записанный с переводами строк CRLF (так он был сделан
на Windows в домашке 3; от этого зависит md5). Скрипт сам сверяет md5 с указателем data/*.dvc и пишет OK или НЕ СОВПАЛ.
"""

import hashlib
import re
import sys
from pathlib import Path

import pandas as pd

OUT = Path("data/online_shoppers_intention.csv")
POINTER = Path("data/online_shoppers_intention.csv.dvc")


def main(src: str) -> int:
    df = pd.read_csv(src).drop_duplicates().reset_index(drop=True)
    OUT.parent.mkdir(exist_ok=True)
    df.to_csv(OUT, index=False, lineterminator="\r\n")
    got = hashlib.md5(OUT.read_bytes()).hexdigest()
    want = re.search(r"md5:\s*([0-9a-f]{32})", POINTER.read_text()).group(1)
    print(f"{OUT}: {len(df)} строк, md5 {got}")
    if got == want:
        print("OK: совпадает с указателем .dvc")
        return 0
    print(f"НЕ СОВПАЛ: в {POINTER} ожидался {want}. Проверьте, что взят исходный файл с Kaggle (12330 строк).")
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
