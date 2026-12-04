# shoppers-service: вероятность покупки в интернет-магазине

[![ci](https://github.com/ab21b/shoppers-mlops/actions/workflows/ci.yml/badge.svg)](https://github.com/ab21b/shoppers-mlops/actions/workflows/ci.yml)

**Что за сервис.** FastAPI-сервис `POST /v1/predict`: по признакам одной сессии интернет-магазина (страницы, длительности,
доли отказов, месяц, тип посетителя) отвечает вероятностью покупки и классом по порогу из паспорта модели. Каждый запрос
(и успешный, и 422/500) пишется в Postgres с `request_id`. Сервис живёт в Kubernetes (kind) за Traefik Ingress, отдаёт
метрики Prometheus, дашборд в Grafana.

**Что за модель.** Random Forest (200 деревьев) в одном `sklearn.Pipeline` с препроцессингом на датасете
[Online Shoppers Purchasing Intention](https://www.kaggle.com/datasets/imakash3011/online-shoppers-purchasing-intention-dataset)
(12205 сессий, покупают около 15.6%). Модель лежит в реестре MLflow (`shoppers-rf`), сервис берёт версию с алиасом
`champion`. Переобучение идёт в Airflow: проверка данных, обучение с гейтом по PR-AUC, выкат. Данные под версиями в DVC,
хранилище S3 внутри кластера. Отчёт: [REPORT.md](REPORT.md); отчёт по HW3: [REPORT_HW3.md](REPORT_HW3.md).

## Требования

Docker Desktop (или Docker Engine), kind, kubectl, helm, uv, git, bash (Git Bash на Windows). Свободный порт 80.
Windows: *.localhost для Python, см. примечание ниже.

## Quickstart

Всё от чистого клона до ответа сервиса через Ingress. Команды в bash (Windows: Git Bash; PowerShell:
`& "C:\Program Files\Git\bin\bash.exe" platform/up.sh`).

```bash
# 1. клон и зависимости
git clone https://github.com/ab21b/shoppers-mlops.git && cd shoppers-mlops
uv sync

# 2. платформа одной командой: kind, Traefik, MLflow, S3 (RustFS), Prometheus, Grafana, Airflow, Ingress сервиса (10-15 минут)
bash platform/up.sh
kubectl --context kind-mlops get pods -A        # всё Running/Completed

# 3. данные: файл должен лежать в data/ (см. «Данные» ниже), затем в S3 кластера
uv run dvc remote modify --local laptop access_key_id dvcadmin
uv run dvc remote modify --local laptop secret_access_key dvc-secret-123
uv run dvc push                                  # git хранит только data/*.dvc
uv run dvc add data/online_shoppers_intention.csv   # кладёт файл в локальный кэш DVC; указатель .dvc не меняется (git status чист)

# 4. первый champion в реестре (нужен до первого деплоя: сервис при старте берёт champion)
export MLFLOW_TRACKING_URI=http://mlflow.localhost      # PowerShell: $env:MLFLOW_TRACKING_URI = "http://mlflow.localhost"
export PYTHONPATH=src                                   # PowerShell: $env:PYTHONPATH = "src"  (иначе No module named 'shoppers')
uv run python -m shoppers.data                           # проверка данных, прогон в MLflow (valid=true)
uv run python -m shoppers.train                          # версия 1 -> champion

# 5. runner для deploy (в своём форке): токен в Settings, Actions, Runners, New self-hosted runner
docker run -d --name gh-runner --restart unless-stopped --network kind \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -e REPO_URL=https://github.com/<ваш_логин>/<репозиторий> \
  -e RUNNER_TOKEN=<токен> -e RUNNER_NAME=codespace-kind -e LABELS=kind \
  myoung34/github-runner:latest

# 6. первый деплой по кнопке: Actions, Shoppers CI/CD, Run workflow (main). Или push в main.
#    DAG появляется в Airflow через 1-2 минуты. Если через 3 минуты его нет: kubectl -n mlops rollout restart deploy/airflow
#    Если задача падает с Variable shoppers_image not found:
#    kubectl -n mlops exec deploy/airflow -- airflow variables set shoppers_image "$(kubectl get deploy shoppers-service -o jsonpath='{.spec.template.spec.containers[0].image}')"

# 7. ответ сервиса через Ingress
curl -H "Host: shoppers.localhost" http://127.0.0.1/health
curl -H "Host: shoppers.localhost" -H "Content-Type: application/json" --data @good.json http://127.0.0.1/v1/predict
```

**Данные.** Файл `data/online_shoppers_intention.csv` в git не хранится (в git только указатель `.dvc`). Если его нет:
скачать исходный CSV с Kaggle (ссылка выше, 12330 строк) и выполнить
`uv run python scripts/prepare_data.py <скачанный.csv>`. Скрипт убирает полные дубли (12330 -> 12205), записывает файл так же,
как это было сделано при версионировании, и сам сверяет md5 с указателем: должно быть `OK: совпадает с указателем .dvc`.

**Windows: имена `*.localhost`.** Если `uv run python -c "import socket; print(socket.gethostbyname('s3.localhost'))"`
печатает не `127.0.0.1`, добавьте в `C:\Windows\System32\drivers\etc\hosts` строку
`127.0.0.1 mlflow.localhost s3.localhost s3-console.localhost grafana.localhost airflow.localhost shoppers.localhost`.
(`scripts/traffic.py` и curl из Quickstart ходят на `127.0.0.1` с заголовком Host, им hosts не нужен; он нужен `dvc` и клиенту MLflow.)
Linux и Codespaces. Те же имена: echo "127.0.0.1 mlflow.localhost s3.localhost s3-console.localhost grafana.localhost airflow.localhost shoppers.localhost" | sudo tee -a /etc/hosts. Удалённый кластер: порт 80 нужно пробросить на 127.0.0.1:80 ноутбука (вкладка Ports в VS Code, подключённом к Codespace, или gh codespace ports forward 80:80); адрес вида *.devtunnels.ms не подходит, Traefik выбирает сервис по имени хоста.

## Адреса интерфейсов

| Что | Адрес |
|---|---|
| Сервис, Swagger | http://shoppers.localhost/docs |
| MLflow | http://mlflow.localhost |
| Airflow (без логина) | http://airflow.localhost |
| Grafana (admin / admin) | http://grafana.localhost, дашборд `shoppers-service` |
| S3, консоль (dvcadmin / dvc-secret-123) | http://s3-console.localhost/rustfs/console/index.html |

## Переобучение руками

В Airflow DAG `shoppers_retrain` (снять с паузы; по расписанию идёт в 03:00 UTC): Trigger DAG, в конфиге по умолчанию
`{"max_depth": 11}`. Задачи: `validate` -> `train` -> `promoted` -> `rollout`.

```bash
# сценарий «гейт не пустил»: модель хуже champion, rollout skipped
# Airflow UI: Trigger DAG w/ config {"max_depth": 2}

# сценарий «плохая выгрузка»: данные испорчены так, что ничего не падает; validate красный, дальше задачи не идут
uv run python scripts/make_bad_data.py units          # или category, empty
uv run dvc add data/online_shoppers_intention.csv
uv run dvc push                                       # СНАЧАЛА push данных...
git add data/*.dvc && git commit -m "data: бракованная выгрузка (units)" && git push   # ...ПОТОМ git push
# откат
git revert HEAD --no-edit && uv run dvc checkout --force && git push
```

Трафик для дашборда и проверки выката (в соседнем терминале): `uv run python scripts/traffic.py --rps 5`.
Ошибок (`errors=`) во время выката быть не должно.

## Проверка и тесты

`uv run pytest` (без датасета и без кластера; интеграционные тесты с базой пропускаются без `DATABASE_URL`).
`uv run python -m shoppers.data` проверяет данные из `data/` схемами pandera.

Откат модели без пересборки образа: в MLflow перевесить `champion` на прошлую версию и
`kubectl --context kind-mlops rollout restart deploy/shoppers-service`.

В конце: `kind delete cluster --name mlops`.
