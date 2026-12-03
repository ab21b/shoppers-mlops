FROM python:3.11-slim
# GIT_PYTHON_REFRESH: в образе нет git, без этого GitPython (его тянет DVC) падает при импорте в mlflow
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 GIT_PYTHON_REFRESH=quiet

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

# 1) слой зависимостей: меняется только при правке pyproject.toml / uv.lock
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

# 2) слой кода: правка кода пересобирает только его, зависимости берутся из кэша
COPY src/ src/
RUN uv sync --frozen --no-dev

# 3) артефакт модели (для тестов и режима без реестра)
COPY artifact/ artifact/

# 4) данные в образ НЕ едут: только указатели .dvc и адрес хранилища (.dvc/config).
#    Сами файлы поды validate и train забирают командой `dvc pull -r cluster`.
COPY .dvc/config .dvc/config
COPY data/*.dvc data/
# в образе нет git: без этого dvc pull падает с "is not a git repository"
RUN uv run --no-sync dvc config --local core.no_scm true

# коммит, из которого собран образ: train.py пишет его в параметр git_commit прогона MLflow
ARG GIT_SHA=unknown
ENV GIT_COMMIT=$GIT_SHA

EXPOSE 8000
CMD ["uv", "run", "--no-sync", "uvicorn", "shoppers.service.app:app", "--host", "0.0.0.0", "--port", "8000"]
