# Итоговый проект: shoppers-service с данными под версиями, проверкой данных, переобучением и мониторингом

Репозиторий: https://github.com/ab21b/shoppers-mlops. Модель: Random Forest, вероятность покупки в интернет-магазине (датасет Online Shoppers Purchasing Intention).

Где выполнялась проверка: платформа сначала поднималась на ноутбуке (Windows, WSL2, 7,7 ГБ ОЗУ), но кластер там работал нестабильно (см. журнал, пункты 8 и 9), поэтому финальный стенд и все прогоны выполнены в GitHub Codespaces (4 ядра, 16 ГБ ОЗУ, Ubuntu): kind-кластер, runner для deploy и интерфейсы с пробросом порта 80 на ноутбук.

## 1. Схема системы

```mermaid
flowchart LR
  user[клиент / scripts/traffic.py] -->|Host: shoppers.localhost| traefik[Traefik Ingress :80]
  traefik --> svc[shoppers-service x2, FastAPI]
  svc -->|champion при старте| mlflow[(MLflow: реестр + прогоны)]
  svc -->|лог запросов| pg[(Postgres predictions)]
  prom[Prometheus] -->|ServiceMonitor, /metrics| svc
  graf[Grafana] --> prom
  af[Airflow shoppers_retrain] -->|поды validate, train из образа сервиса| pods[поды validate / train]
  pods -->|dvc pull -r cluster| s3[(S3 RustFS: бакет dvc)]
  pods -->|прогоны, модель, алиасы| mlflow
  af -->|promoted -> patch Deployment| svc
  dev[разработчик] -->|dvc push| s3
  dev -->|git push, PR| gh[GitHub Actions] -->|образ| ghcr[(GHCR)]
  gh -->|deploy на runner| kind[kind: манифесты, ConfigMap с DAG, переменная образа]
```

Кто кого вызывает. Клиент идёт через Traefik в сервис. Сервис при старте спрашивает у MLflow версию с алиасом `champion` и на каждый запрос пишет строку в Postgres. Prometheus по ServiceMonitor раз в 15 секунд забирает `/metrics`, Grafana рисует. Airflow (один под в namespace `mlops`) по расписанию или кнопкой запускает поды из образа сервиса в том же namespace: они забирают данные из S3 кластера (`dvc pull`), проверяют их, обучают и регистрируют модель в MLflow. Если гейт пропустил новую версию, Airflow перезапускает деплоймент `shoppers-service`, и новые поды берут нового `champion`.

Где что запущено: namespace `default`: сервис (2 пода, HPA), Postgres, ServiceMonitor, Ingress сервиса; `mlops`: MLflow, RustFS (S3), Airflow; `monitoring`: Prometheus, Grafana, оператор; `traefik`: Ingress-контроллер.

## 2. Кто что хранит

| Что | Где лежит | Как найти нужную версию |
|---|---|---|
| Код | git, GitHub, ветка и PR в `main` | коммит; в прогоне MLflow параметр `git_commit` (в образе берётся из `ARG GIT_SHA`) |
| Данные | S3 кластера, бакет `dvc` (RustFS); в git только указатель `data/online_shoppers_intention.csv.dvc` | `md5` в файле `.dvc`; в прогоне MLflow параметр `data_md5` |
| Модель | MLflow Model Registry, `shoppers-rf`, алиасы `champion` и `challenger` | версия N, у неё `run_id`; сервис отдаёт `shoppers-rf-vN` в `/health` и в метке `shoppers_model_info{version}` |
| Образ | GHCR: `ghcr.io/ab21b/shoppers-mlops:<полный SHA коммита>` | тег равен SHA коммита, из которого собран образ; текущий образ в переменной Airflow `shoppers_image` и в Deployment |
| Логи запросов | Postgres, база `shoppers`, таблица `predictions` (под `deploy/postgres`) | по `request_id`, который сервис возвращает в ответе; поле `model_version` показывает, какая модель ответила |
| Проверки данных | MLflow, эксперимент `shoppers-validate`: тег `valid`, артефакт `failure_cases.csv` | прогон `validate` с нужным `data_md5` |

## 3. Доказательства по пунктам задания

Скриншоты лежат в `docs/screens/`, файлы-доказательства в `docs/evidence/`.

| Пункт | Раздел с доказательством |
|---|---|
| 1. Платформа | [3.1](#31-платформа-одной-командой) |
| 2. Метрики и дашборд | [3.2](#32-метрики-и-дашборд) |
| 3. Данные в DVC и S3 | [3.3](#33-данные-в-dvc-и-s3-кластера) |
| 4. Проверка данных | [3.4](#34-проверка-данных) |
| 5. Конвейер в Airflow | [3.5](#35-конвейер-переобучения-в-airflow) |
| 6. CI/CD | [3.6](#36-cicd-целиком) |

### 3.1. Платформа одной командой

Раздел Quickstart: [README.md](README.md#quickstart). Платформа поднимается командой `bash platform/up.sh`.

Время подъёма с нуля по README (удаление кластера, затем Quickstart сверху вниз, Codespaces): **N минут** (замерьте `date` до и после, подставьте число).

Вывод `kubectl get pods -A`, все поды `Running`:

![kubectl get pods -A](docs/screens/h4_01_pods.png)

### 3.2. Метрики и дашборд

Метрики: [src/shoppers/metrics.py](src/shoppers/metrics.py) (бакеты задержки под ручку, версия модели, распределение скора, доля положительного класса). ServiceMonitor и дашборд: [k8s/monitoring/](k8s/monitoring/). Генератор трафика: [scripts/traffic.py](scripts/traffic.py). Smoke в CI проверяет метрику версии модели.

Дашборд под трафиком (запросы в секунду, задержка p50 и p95, панели про модель, версия модели в подах):

![Дашборд под трафиком](docs/screens/h4_02_dashboard.png)

### 3.3. Данные в DVC и S3 кластера

Указатель на данные: [data/online_shoppers_intention.csv.dvc](data/online_shoppers_intention.csv.dvc). Два remote на один бакет: [.dvc/config](.dvc/config). В образ едут только указатели.

Бакет `dvc` в консоли S3:

![Бакет dvc в консоли S3](docs/screens/h4_03_s3_bucket.png)

Содержимое папки данных в образе (вывод `docker run --rm <образ> ls data`, только указатель `.dvc`):

```
online_shoppers_intention.csv.dvc
```
Файл данных в git не хранится; очищенная версия (md5 aad39ccafa885f5c4fb248f78c31ee11) лежит вложением релиза data-v2

### 3.4. Проверка данных

Схемы: [src/shoppers/data.py](src/shoppers/data.py), тесты без датасета: [tests/test_data_validation.py](tests/test_data_validation.py).

Пороги выгрузки подобраны по самим данным (12205 строк):

| Проверка | Тип | Порог | Откуда порог |
|---|---|---|---|
| типы, диапазоны 14 числовых признаков, `Month` и `VisitorType` из списка, строки уникальны | бинарные, по строкам | границы как в контракте сервиса | по смыслу (счётчики и длительности не отрицательны, доли в [0, 1]); максимумы в данных намного ниже границ |
| число строк | почти бинарная | не меньше 10 000 | сейчас 12 205; меньше 80% нормы значит выгрузка обрезана |
| медиана `ProductRelated_Duration` | с порогом | от 300 до 1200 | сейчас 609 с; значения в минутах дали бы около 10 |
| доля `Revenue = True` | с порогом | от 0.10 до 0.22 | сейчас 0.156 |
| доля `PageValues > 0` | с порогом | от 0.15 до 0.30 | сейчас 0.224; обнулённый признак даёт 0 |

Идентификатора сессии в датасете нет, поэтому уникальность проверяется по строке целиком.

Прогон `validate` с `valid=false` в MLflow:

![Прогон validate с valid=false](docs/screens/h4_09_validate_false.png)

Файл нарушений: [docs/evidence/failure_cases.csv](docs/evidence/failure_cases.csv).

Зелёный прогон CI с тестами: [прогон tests](https://github.com/ab21b/shoppers-mlops/actions/runs/47227017824).

### 3.5. Конвейер переобучения в Airflow

DAG: [dags/shoppers_retrain.py](dags/shoppers_retrain.py). Задачи: `validate`, `train` (оба в подах из образа сервиса, перед каждой `dvc pull -r cluster`), `promoted` (short_circuit), `rollout`. Расписание `CronTriggerTimetable` без `start_date`.

**Сценарий 1. Новая версия лучше** (`max_depth = 11`, champion до этого обучен с глубиной 4). Все четыре задачи зелёные:

![Граф DAG, сценарий 1](docs/screens/h4_04_dag_ok.png)

Дашборд в момент переключения версии:

![Переключение версии на дашборде](docs/screens/h4_08_dashboard_switch.png)

Вывод генератора трафика за время выката: [docs/evidence/traffic_scenario1.txt](docs/evidence/traffic_scenario1.txt) (во всех строках `errors=0`).

Model registry, колонка Aliases:

![Model registry, Aliases](docs/screens/h4_07_registry.png)

**Сценарий 2. Гейт не пустил** (`max_depth = 2`). `rollout` пропущен, у новой версии только `challenger`, поды не перезапускались:

![Граф DAG, сценарий 2](docs/screens/h4_05_dag_gate.png)

![Model registry после сценария 2](docs/screens/h4_07b_registry_gate.png)

Поды до и после: [pods_before_scenario2.txt](docs/evidence/pods_before_scenario2.txt), [pods_after_scenario2.txt](docs/evidence/pods_after_scenario2.txt).

**Сценарий 3. Плохая выгрузка** (длительности в минутах вместо секунд: файл читается, типы те же). `validate` красный, остальные задачи не запускались, сервис отвечал прежней моделью:

![Граф DAG, сценарий 3](docs/screens/h4_06_dag_bad_data.png)

Откат (`git revert`, `dvc checkout`, деплой), DAG снова зелёный:

![Граф DAG после отката](docs/screens/h4_10_dag_after_revert.png)

### 3.6. CI/CD целиком

Workflow: [.github/workflows/ci.yml](.github/workflows/ci.yml). Зелёный прогон `deploy` на своём runner (в логе видно имя runner и все шаги, включая «Monitoring and DAG» и smoke через Ingress): [прогон deploy](https://github.com/ab21b/shoppers-mlops/actions/runs/47227130488).

## 4. Восемь вопросов

**1. У вас в реестре версия N модели. По шагам: как восстановить ровно тот код и те данные, на которых она обучена?** В реестре у версии N есть `run_id`. В этом прогоне MLflow параметр `git_commit` указывает на коммит кода, а `data_md5` на версию данных. Делаю `git checkout <git_commit>`: в этом коммите лежит `data/online_shoppers_intention.csv.dvc` с тем же `md5`, затем `dvc pull`, и получается ровно тот файл. Нужны поля прогона `git_commit`, `data_md5` и гиперпараметры (`n_estimators`, `max_depth` и другие), а в git файлы `*.dvc`, `uv.lock` и `src/`.

**2. Почему данные не в образе, а указатели в образе? Что сломается, если сделать `git push` раньше `dvc push`?** Данные меняются чаще кода и весят много: образ с данными пересобирался бы на каждую правку выгрузки, а версию данных нельзя было бы выбрать отдельно. Указатель `.dvc` и адрес хранилища весят байты, а `dvc pull` в поде берёт то, что указано в указателе. Если `git push` сделать раньше `dvc push`, CI соберёт образ с указателем на md5, которого нет в S3. Мы видели этот симптом во втором запуске DAG: задача `validate` падала с `failed to pull data from the cloud - Checkout failed for following targets: data/online_shoppers_intention.csv` (в нашем случае файл не попал в бакет, потому что в локальном кэше DVC его не было, но для пода это выглядит так же).

**3. Какие проверки схемы бинарные, а какие с порогом? Как выбирали пороги, что будет, если порог слишком строгий?** Бинарные: типы, диапазоны, допустимые значения, уникальность строк, объём не меньше нормы. Нарушена одна строка, значит выгрузка плохая. С порогом: медиана длительности, доля покупок, доля сессий с положительным `PageValues`: честный дрейф данных двигает их понемногу. Пороги взяты вокруг текущих значений с запасом (таблица в 3.4). Слишком строгий порог будет краснеть на нормальных обновлениях данных, и ему перестанут верить; слишком мягкий пропустит смену единиц измерения.

**4. Чем проверка pandera в конвейере отличается от Pydantic-схемы в сервисе? Зачем нужны обе?** Pydantic проверяет один запрос на входе в сервис: есть ли нужные поля и лежат ли значения в допустимых границах. Pandera проверяет всю выгрузку обучающих данных целиком, в том числе распределения (медиана, доли), которые для одной строки не имеют смысла. Нужны обе: плохие данные испортят модель при обучении, а плохой запрос даст бессмысленный ответ в проде. Границы строк в pandera специально совпадают с контрактом сервиса.

**5. Почему обучение идёт в отдельном поде из образа сервиса, а не внутри Airflow? Почему выкат новой модели не требует пересборки образа?** В поде из образа сервиса те же версии библиотек, что в проде, поэтому модель, обученная там, загрузится в сервисе без сюрпризов. Обучение занимает процессор и память, поэтому лучше отдельный под со своими лимитами, чем сам Airflow, который мог бы умереть от нехватки памяти. Модель лежит в реестре MLflow, а не в образе: сервис при старте берёт `champion`, поэтому для выката достаточно перезапустить деплоймент.

**6. Какие метрики на дашборде про инфраструктуру, какие про сервис, какие про модель? Почему `request_id` нельзя класть в метку Prometheus?** Инфраструктура: CPU и память подов, число подов. Сервис: запросы в секунду по статусам, задержка p50 и p95, доля 5xx. Модель: `shoppers_model_info{version}`, распределение `shoppers_score`, доля `purchase=true`. Каждое значение метки создаёт отдельный временной ряд, а `request_id` уникален для каждого запроса: рядов будут миллионы, и Prometheus упрётся в память. Уникальное для запроса лежит в логах (Postgres), а не в метриках.

**7. Что происходит с подами и с запросами во время выката новой модели? Зачем preStop и что вы видели без него?** `rollout` меняет аннотацию шаблона, Deployment поднимает новый под, ждёт его готовности и только потом останавливает старый. Остановка идёт параллельно с удалением пода из балансировки, поэтому Traefik ещё какое-то время может слать в него запросы. `preStop` с паузой 5 секунд даёт балансировщику время убрать под, пока он ещё отвечает. Эксперимент (`scripts/traffic.py --rps 10`, выкат через `kubectl rollout restart`): без `preStop` ошибок 4, с `preStop` ошибок 0 (файлы [без](docs/evidence/traffic_without_prestop.txt) и [с](docs/evidence/traffic_with_prestop.txt)). Если ошибок не было ни там, ни там, это значит, что нагрузка была слишком слабой, чтобы поймать окно гонки.

**8. Какой отказ вашего проекта в проде самый вероятный? Где и через сколько вы его заметите, что сделаете первым?** Самый вероятный отказ: выгрузка данных портится молча (сменились единицы или категория) или входные данные уходят от обучающих (дрейф). Испорченную выгрузку поймает `validate` при ближайшем запуске DAG (раз в сутки, поэтому до суток), дрейф виден на дашборде по доле `purchase=true` и распределению скора, обычно за часы. Первым делом смотрю дашборд и последний прогон `validate` в MLflow; если виновата модель, перевешиваю `champion` на прошлую версию и перезапускаю деплоймент. Из собственного опыта: второй по вероятности отказ это нехватка ресурсов узла, она проявляется перезапусками подов и таймаутами `kubectl` (см. журнал, пункт 9).

## 5. Журнал проблем

| № | Что не получилось | Текст ошибки | Как нашли причину | Как починили |
|---|---|---|---|---|
| 1 | Проверка кода линтером упала из-за длинных строк | `E501 Line too long (150 > 130)` в `dags/shoppers_retrain.py:31` и `:68`; `scripts/traffic.py:66`; `src/shoppers/data.py:112`; `src/shoppers/metrics.py:17` | вывод `ruff check` показал файл, строку и длину; лимит 130 задан в `pyproject.toml` (`line-length`) | длинные строки перенесены вручную, выражения разбиты на несколько строк (коммит `b0e6a2a`) |
| 2 | Job `tests` в CI красный после `git push -u origin hw4-final` | `Run uv run ruff check src tests`, `Found 2 errors`: `E501` в `src/shoppers/data.py:112` и `src/shoppers/metrics.py:17` | лог шага ruff в Actions: две строки остались длиннее лимита после первой ручной правки | оставшиеся строки сокращены (коммит `5c4d4f0`) |
| 3 | Тот же job снова красный | `I001 [*] Import block is un-sorted or un-formatted` в `src/shoppers/metrics.py:1:1`, `1 fixable with --fix` | после ручной правки сбились пустые строки после импортов; сам ruff подсказал `--fix` | `uv run ruff check --fix src tests` (коммит `5f6f751`), после этого job зелёный |
| 4 | Запуск модулей локально не находит пакет | `Error while finding module specification for 'shoppers.data' (ModuleNotFoundError: No module named 'shoppers')`, то же для `shoppers.train`; команды: `$env:MLFLOW_TRACKING_URI = "http://mlflow.localhost"`, `uv run python -m shoppers.data`, `$env:MAX_DEPTH = "4"; uv run python -m shoppers.train` | интерпретатор из `.venv` не видел пакет `shoppers` (он лежит в `src/`). Почему пакет не оказался установленным в `.venv`, не выяснено: в `pyproject.toml` описан `build-system`, и `uv run` обычно ставит пакет сам | `$env:PYTHONPATH = "src"` перед запуском (в bash `export PYTHONPATH=src`); после этого обе команды отработали. Строка добавлена в Quickstart README |
| 5 | Лишняя папка `clean-check` в репозитории: на GitHub она подсвечивалась как папка, которую нельзя открыть (ошибка, похожая на 404) | папка появилась на диске 19 ноября 2026 в 23:05 во время домашки 3, в git попала только при полном коммите в этой домашке | по датам: это артефакт домашки 3; то, что `.gitignore` не помог, говорит о том, что git уже отслеживал папку, а `.gitignore` на отслеживаемые пути не действует (вероятно, внутри лежал вложенный репозиторий; не проверено) | первая попытка через `.gitignore` не сработала (коммит `d61e750`); папка удалена с диска и из индекса (коммит `fe3c386`) |
| 6 | Job `deploy` не укладывался в лимит времени при первом деплое | job обрывался по `timeout-minutes` | первый деплой тянет большой образ и поднимает базу и сервис, на ноутбуке с малыми ресурсами это дольше лимита | в `ci.yml` `timeout-minutes` увеличен до 30 (коммит `43f88f0`) |
| 7 | `bash platform/up.sh` в Git Bash не нашёл инструменты | `kind: command not found` (в PowerShell `kind` работал, кластер удалился) | `(Get-Command kind).Source` показал папку в `AppData\Local\Microsoft\WinGet\Packages\...`, её нет в PATH у Git Bash | папки `kind`, `helm`, `kubectl`, `docker` добавлены в PATH Git Bash через `~/.bashrc` (`cygpath -u "$LOCALAPPDATA"`); в `up.sh` добавлена проверка инструментов в начале |
| 8 | `up.sh` оборвался на установке Traefik | `Error: failed to install CRD crds/traefik.io_tlsoptions.yaml: server-side apply failed ... etcdserver: request timed out` | ошибка из etcd кластера, а не из чарта: узел на ноутбуке не успевал обслуживать запросы (связано с пунктом 9) | `platform/up.sh` изменён под малые ресурсы, README обновлён (коммит `6918399`; что именно изменено: ждем control plane и поды mlops, --timeout 10m); повторный запуск дошел дальше |
| 9 | Кластер на ноутбуке нестабилен | `Unable to connect to the server: net/http: TLS handshake timeout`; `leaderelection lost`; `context deadline exceeded` в логах `kube-controller-manager` и `kube-scheduler`; перезапуски: apiserver 20, controller-manager 61, scheduler 67, metrics-server 62; в логе etcd 997 записей `took too long` | `docker stats`: узел kind использует 408% CPU и 3,6 из 4,8 ГиБ памяти; диск ноутбука NVMe SSD, 99 ГБ свободно, часы синхронны (расхождение 1 с). Значит, не диск и не время, а нехватка процессора и памяти на ноутбуке с 7,7 ГБ ОЗУ при 4 ядрах | попытки `.wslconfig` (память 5-6 ГБ, swap), закрытие приложений, отключение kube-state-metrics и лимит памяти Prometheus 768 Мб в `platform/monitoring-values.yaml` (коммит `9fe4c1e`) не помогли; стенд перенесён в GitHub Codespaces (4 ядра, 16 ГБ), где все поды стабильны |
| 10 | Деплой в Actions упал на Postgres | `error: timed out waiting for the condition` после `Waiting for deployment "postgres" rollout to finish`; событие `Pulling image "postgres:16-alpine"` пришло, когда ожидание уже кончилось | в выводе диагностики виден под в `ContainerCreating`, образ ещё скачивался; узел при этом перезапускал компоненты (пункт 9) | образ скачался сам, повторный прогон (Re-run) прошёл; таймаут `rollout status postgres` увеличен со 120 до 300 секунд |
| 11 | Не открывался порт 80 с ноутбука | `curl: (7) Failed to connect to 127.0.0.1:80`; `gh` не установлен; во вкладке Ports адрес вида `https://...euw.devtunnels.ms/` | порт был проброшен в браузерной версии: она даёт публичный адрес, а Traefik выбирает сервис по имени хоста (`grafana.localhost`) и такой адрес отвергнет | подключение к Codespace из VS Code на ноутбуке, где порт 80 пробрасывается как `127.0.0.1:80`; проверка `curl -H "Host: grafana.localhost" http://127.0.0.1/api/health` вернула `200 OK` |
| 12 | В Airflow не было ни одного DAG после зелёного деплоя | на главной «Процессор Dag-а» красный, «Dag-и с ошибками: 0», в списке «0 Dag-ов»; переменная `shoppers_image` при этом была | красный процессор Dag-а при отсутствии ошибок импорта значит, что он не работал. Вероятная причина: под Airflow стартовал до появления ConfigMap с DAG, папки `..data` на старте не было (подтверждено только тем, что после рестарта DAG появился) | `kubectl -n mlops rollout restart deploy/airflow`, затем `kubectl -n mlops rollout status deploy/airflow --timeout=300s`: DAG появился. ConfigMap `airflow-dags` создаётся заранее в `platform/airflow.yaml` (коммит `4354de9`) |
| 13 | Задача `validate` упала в первом запуске DAG | `AirflowRuntimeError: VARIABLE_NOT_FOUND: Variable shoppers_image not found` в шаблоне `{{ var.value.shoppers_image }}` | `airflow variables list` показывает ключ, а `airflow variables get` отвечает `does not exist`: так Airflow ведёт себя, когда не может расшифровать значение. Ключ шифрования не был задан, после перезапуска пода сгенерировался новый | в `platform/airflow.yaml` добавлен постоянный `AIRFLOW__CORE__FERNET_KEY` (коммит `4354de9`); порядок: применить манифест, дождаться рестарта, заново `airflow variables set shoppers_image` |
| 14 | Задача `validate` упала во втором запуске | `WARNING: Some of the cache files do not exist neither locally nor on remote`; `ERROR: failed to pull data from the cloud - Checkout failed for following targets: data/online_shoppers_intention.csv` | под доходит до `dvc pull`, значит образ и переменная в порядке. Файла с `md5: aad39ccafa885f5c4fb248f78c31ee11` нет в бакете `dvc`: в новом Codespace файл был скопирован в `data/` вручную, а в локальном кэше DVC его не было, поэтому `dvc push` ничего не отправил | `dvc add data/online_shoppers_intention.csv` (указатель не меняется, `git status` чист), затем `dvc push`; строка `dvc add` добавлена в Quickstart README |

Красные прогоны не удалялись, каждый чинился следующим коммитом.