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
 
Всё от чистого клона до ответа сервиса через Ingress. Блоки ниже выполняйте **по одному, по порядку**, дожидаясь конца
предыдущего (не вставляйте весь раздел в терминал разом). В блоках нет подстановок, кроме шага 7 (runner). Команды в bash
(Windows: Git Bash). Время на весь путь с нуля: см. REPORT.md, раздел 3.1.
 
### 0. Инструменты
 
Нужны docker, kind, kubectl, helm, uv, git и свободный порт 80.
 
- Windows (PowerShell, по одной команде): `winget install Docker.DockerDesktop`, `winget install Kubernetes.kind`,
  `winget install Kubernetes.kubectl`, `winget install Helm.Helm`, `winget install astral-sh.uv`; после установки откройте новый терминал.
- macOS: `brew install kind kubectl helm uv`.
- Linux (amd64; Docker уже установлен):
 
```bash
sudo curl -sSLo /usr/local/bin/kind    https://kind.sigs.k8s.io/dl/v0.33.0/kind-linux-amd64
sudo curl -sSLo /usr/local/bin/kubectl https://dl.k8s.io/v1.37.0/bin/linux/amd64/kubectl
sudo chmod +x /usr/local/bin/kind /usr/local/bin/kubectl
curl -sSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
```
 
Проверка: `docker version`, `kind version`, `kubectl version --client`, `helm version --short`, `uv --version` отвечают без ошибок.
 
### 1. Клон и зависимости
 
```bash
git clone https://github.com/ab21b/shoppers-mlops.git
cd shoppers-mlops
uv sync
```
 
В GitHub Codespaces репозиторий уже склонирован в `/workspaces/...`: `git clone` не нужен, откройте терминал в этой папке.
 
### 2. Имена `*.localhost`
 
Нужны `dvc` и клиенту MLflow (Python сам не отправляет `*.localhost` на 127.0.0.1). Linux, macOS, Codespaces:
 
```bash
echo "127.0.0.1 mlflow.localhost s3.localhost s3-console.localhost grafana.localhost airflow.localhost shoppers.localhost" | sudo tee -a /etc/hosts
```
 
Windows: проверьте `uv run python -c "import socket; print(socket.gethostbyname('s3.localhost'))"`. Если ответ не `127.0.0.1`,
добавьте ту же строку в `C:\Windows\System32\drivers\etc\hosts` (редактор от администратора).
 
### 3. Платформа одной командой (10-15 минут)
 
kind, Traefik, MLflow, S3 (RustFS), Prometheus, Grafana, Airflow, Ingress сервиса. Windows PowerShell:
`& "C:\Program Files\Git\bin\bash.exe" platform/up.sh`.
 
```bash
bash platform/up.sh
kubectl --context kind-mlops get pods -A
```
 
Все поды `Running` (или `Completed`). `kind: command not found` в Git Bash при том, что в PowerShell работает: в PowerShell
`(Get-Command kind).Source` покажет папку; в Git Bash `echo 'export PATH="$PATH:/c/Users/<вы>/<папка>"' >> ~/.bashrc` и новый терминал.
 
### 4. Данные
 
Файл данных в git не хранится (в git только указатель `data/online_shoppers_intention.csv.dvc`). Нужен исходный CSV
(12330 строк): [UCI](https://archive.ics.uci.edu/dataset/468/online+shoppers+purchasing+intention+dataset) или
[Kaggle](https://www.kaggle.com/datasets/imakash3011/online-shoppers-purchasing-intention-dataset). Скрипт убирает полные дубли
(12330 -> 12205), записывает файл так же, как при версионировании, и сверяет md5 с указателем:
 
```bash
curl -L -o /tmp/online_shoppers_raw.csv https://archive.ics.uci.edu/static/public/468/data.csv
uv run python scripts/prepare_data.py /tmp/online_shoppers_raw.csv
```
 
Ожидается строка `OK: совпадает с указателем .dvc`. Если там `НЕ СОВПАЛ`, скачайте файл с Kaggle руками и запустите скрипт с путём к нему.
 
### 5. Данные в S3 кластера (DVC)
 
```bash
uv run dvc remote modify --local laptop access_key_id dvcadmin
uv run dvc remote modify --local laptop secret_access_key dvc-secret-123
uv run dvc add data/online_shoppers_intention.csv
uv run dvc push
uv run dvc status -c
```
 
`dvc add` кладёт файл в локальный кэш DVC (указатель `.dvc` не меняется, `git status` чист), `dvc push` отправляет его в бакет,
последняя команда отвечает `in sync`.
 
### 6. Первый champion в реестре
 
Нужен до первого деплоя: сервис при старте берёт `champion`.
 
```bash
export MLFLOW_TRACKING_URI=http://mlflow.localhost
uv run python -m shoppers.data
uv run python -m shoppers.train
```
 
PowerShell: `$env:MLFLOW_TRACKING_URI = "http://mlflow.localhost"`. Если `uv run python -m ...` отвечает
`No module named 'shoppers'` (так было на Windows), добавьте `export PYTHONPATH=src` (PowerShell: `$env:PYTHONPATH = "src"`).
Результат: в MLflow (http://mlflow.localhost) прогон `validate` с `valid=true` и версия 1 модели `shoppers-rf` с алиасом `champion`.
 
### 7. Runner для deploy (в своём форке репозитория)
 
Токен: репозиторий, Settings, Actions, Runners, New self-hosted runner (в команде `config.sh` значение после `--token`).
Runner запускается контейнером в сети `kind` с доступом к Docker-сокету. **Единственный блок с подстановками**: замените
`<ЛОГИН>`, `<РЕПОЗИТОРИЙ>` и `<ТОКЕН>`, угловые скобки уберите.
 
```bash
# TODO(автор): вставьте свою рабочую команду запуска runner (метка kind, --network kind, сокет Docker)
```
 
### 8. Первый деплой
 
GitHub, вкладка Actions, Shoppers CI/CD, Run workflow, ветка `main` (или push в `main`). Дождитесь зелёного `deploy`.
DAG появляется в Airflow через 1-2 минуты. Если через 3 минуты его нет, `kubectl -n mlops rollout restart deploy/airflow`. Если задача
падает с `Variable shoppers_image not found`:
 
```bash
kubectl -n mlops exec deploy/airflow -- airflow variables set shoppers_image "$(kubectl get deploy shoppers-service -o jsonpath='{.spec.template.spec.containers[0].image}')"
```
 
### 9. Ответ сервиса через Ingress
 
```bash
curl -H "Host: shoppers.localhost" http://127.0.0.1/health
curl -H "Host: shoppers.localhost" -H "Content-Type: application/json" --data @good.json http://127.0.0.1/v1/predict
```
 
**Удалённый кластер (Codespaces, VPS).** Порт 80 нужно пробросить на `127.0.0.1:80` вашего компьютера (вкладка Ports в VS Code,
подключённом к Codespace, или `gh codespace ports forward 80:80`); адрес вида `*.devtunnels.ms` не подходит, Traefik выбирает
сервис по имени хоста.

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
