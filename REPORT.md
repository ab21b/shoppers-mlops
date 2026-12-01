# Платформа, реестр моделей, CI/CD в kind, DVC, HPA

Репозиторий: . Отчет по домашкам 1 и 2: [REPORT_HW1_HW2.md](REPORT_HW1_HW2.md).

## 1. Таблица предъявленного

| Пункт | Ссылка или скрин                                                               |
|---|--------------------------------------------------------------------------------|
| 2.1 `kubectl get pods,ingress -A` | ![get_pods](docs/screens/h3_01_get_pods_ingress.png)                           |
| 2.1 MLflow на http://mlflow.localhost, режим Model training | ![mlflow](docs/screens/h3_02_mlflow_home.png)                                  |
| 2.2 Три запуска `train.py` с решением гейта | ![trains](docs/screens/h3_03_train_runs.png), раздел 3                         |
| 2.2 Model registry: версии и колонка Aliases | ![aliases](docs/screens/h3_04_registry_aliases.png)                            |
| 2.2 Артефакт прогона (PR-кривая) | ![artifacts](docs/screens/h3_05_run_artifacts.png)                             |
| 2.3 `/health` до и после отката, время отката | раздел 4                                                                       |
| 2.4 Зеленый прогон, в логе deploy виден Runner name |https://github.com/ab21b/shoppers-mlops/actions/runs/44754498078/job/136667832251 Run set -euo pipefail
Runner name: hw3-kind                                                            |
| 2.4 Settings, Actions, Runners | ![runners](docs/screens/h3_06_runners.png)                                     |
| 2.5 Файл `data/online_shoppers_intention.csv.dvc` | в репозитории                                                                  |
| 2.5 `dvc push`, `dvc diff`, `dvc pull` в чистом клоне | ![dvcs](docs/screens/h3_07_dvc.png), раздел 5                                  |
| 2.5 Два прогона с разными `data_md5` | ![data_md5](docs/screens/h3_08_two_data_md5.png)                               |
| 2.6 HPA: реплики растут и падают, `describe hpa` | ![hpa](docs/screens/h3_09_hpa.png), ![k9s_hpa](docs/screens/h3_10_k9s_hpa.png) |
| 2.6 Таблица трех прогонов locust, requests до и после | раздел 6                                                                       |
| 2.7 Три красных прогона | раздел 7                                                                       |
| Восемь вопросов, журнал проблем | разделы 8 и 9                                                                  |

## 2. Как воспроизвести

Нужны: Docker Desktop, kind, kubectl, helm, uv, git (README, «Установка с нуля»).

1. `uv run python platform/up.py`: кластер `mlops` (порт 80), Traefik, MLflow, metrics-server.
2. `uv run dvc pull`: данные из хранилища DVC (рядом с репозиторием лежит папка `dvc-storage`).
3. Три запуска обучения (README, раздел «Платформа…»): MAX_DEPTH = 4, 2, 11.
4. Runner (токен берется в Settings, Actions, Runners, New self-hosted runner)
5. Push в `main` через pull request: tests и build идут в облаке, deploy на runner.

## 3. Обучение, реестр и гейт

**Метрика гейта: PR-AUC, `MIN_GAIN = 0.005`.** Покупают около 15.5% сессий, при таком дисбалансе ROC-AUC оптимистичен: огромное число «легких» отрицательных примеров почти не снижает его, даже когда покупатели находятся плохо. PR-AUC оценивает именно поиск покупателей. Запас взят из измеренного шума: при фиксированных данных и гиперпараметрах (`max_depth=11`) PR-AUC на отложенной выборке для восьми разных random_state леса дает среднее 0.7437, стандартное отклонение 0.0010, размах 0.0026 (*). `MIN_GAIN = 0.005` примерно в пять раз больше стандартного отклонения и вдвое больше всего размаха: улучшение меньше этого от случайности не отличить, и перевешивать `champion` ради него не стоит.

Три запуска:

| Запуск | MAX_DEPTH | PR-AUC | Версия | Решение гейта | Алиасы после |
|---|---|---|---|---|---|
| 1 | 4 | 0.7320 | 1 | champion еще нет: проходит | challenger=1, champion=1 |
| 2 | 2 | 0.6994 | 2 | хуже champion: не проходит | challenger=2, champion=1 |
| 3 | 11 | 0.7466 | 3 | лучше 0.7320 на 0.0146 > 0.005: проходит | challenger=3, champion=3 |

Артефакты прогона, которых не было на семинаре: `pr_curve.png` (PR-кривая с отмеченным порогом) и `feature_importance.png`. В параметрах прогона есть `data_md5` и `git_commit`.

## 4. Сервис по алиасу и откат модели

Сервис при старте спрашивает у реестра `shoppers-rf@champion`; без `MODEL_NAME` грузит файл (так идут тесты в CI).

| Момент | `/health`                                                                                                              |
|---|------------------------------------------------------------------------------------------------------------------------|
| До отката | {"status":"ok", "model_version": "shoppers-rf-v3", "model_source": "registry", "prediction                             _threshold":0.3726} |
| После отката (champion перевешен на версию 1, `rollout restart`) | health: {'status': 'ok', 'model version': 'shoppers-rf-v1', 'model source: 'registry', 'prediction_threshold': 0.4103} |

От клика в UI до ответа старой версии прошло несколько секунд (`scripts/rollback_timer.py`).

## 5. Данные в DVC

- v1: исходный файл, md5 `.dvc\cache\files\md5\54\28f8d61fd65304b6ceb08a9bcefce2`, 12330 строк.
- v2: убраны полные дубли (125 строк), md5 `.dvc\cache\files\md5\aa\d39ccafa885f5c4fb248f78c31ee11`, 12205 строк. `dvc diff HEAD~1` показывает `Modified: data/online_shoppers_intention.csv`.
- Откат туда и обратно, `dvc pull` в чистом клоне: ![](docs/screens/h3_.png)
- Прогоны в MLflow: v1 `data_md5 = 5428f8d61fd65304b6ceb08a9bcefce2`, v2 `data_md5 = aad39ccafa885f5c4fb248f78c31ee11`.

## 6. Автомасштабирование

| Прогон locust | Пользователи | Макс Реплики | p95, мс | CPU на под (`kubectl top pods`) |
|---------------|--------------|--------------|---------|---------------------------------|
| 1             | 10           | 6            | 1600    | около 500m (HPA 224%)           |
| 2             | 20           | 6            | 5400    | около 500m (HPA 205%)           |
| 3             | 30           | 6            | 25000   | около 500m, затем метрики устарели                           |

u30 перегрузил машину. Тем не менее пропускная способность не растет с числом пользователей (9 -> 10,5 -> 5,7 req/s). HPA добавляет реплики, но все они делят CPU одного ноутбука и одного узла kind. Поэтому p95 растет, а не падает. Память пода под нагрузкой 278 MiB (у вас запрос 256Mi, то есть он занижен), 278 * 4/3 = 370, округляем до 384Mi. Для CPU под выходил на 500m при запросе 100m, поэтому HPA и показывает 200%+.

## 7. Три красных прогона с диагнозом

Для каждой поломки: какой job красный, на каком шаге, статус пода, что напечатал лог.

### 7.1 Модели нет в реестре (`MODEL_ALIAS: prod`)

- Красный: https://github.com/ab21b/shoppers-mlops/actions/runs/45031077083. Зеленый после починки: https://github.com/ab21b/shoppers-mlops/actions/runs/45032915964.

### 7.2 Runner не видит кластер (неверный `KIND_CLUSTER`)

- Красный: https://github.com/ab21b/shoppers-mlops/actions/runs/45350773896. Зеленый после починки: https://github.com/ab21b/shoppers-mlops/actions/runs/45353169749.
- Шаг: deploy / Connect to the kind cluster, самый первый шаг после инструментов.
- Как понять причину по логу: Step Connect to the kind cluster пишет: ERROR: could not locate any control plane nodes for cluster named 'nmlops'. Use the --name option to select a different cluster.

### 7.3 host в `k8s/ingress.yaml` не тот, что в smoke

- Красный: https://github.com/ab21b/shoppers-mlops/actions/runs/45355085505. Зеленый после починки: https://github.com/ab21b/shoppers-mlops/actions/runs/45356864880.
- Шаг и статус пода: deploy: Smoke through Ingress; все поды `Running` и Ready, rollout прошел.
- Лог: curl: (22) The requested URL returned error: 404  Error: Process completed with exit code 22.
- Как понять причину без diff: сервис здоров, но Traefik не нашел правило для этого Host и отвечает 404; значит, дело не в подах, а в Ingress.

## 8. Восемь вопросов

**1. Почему tests и build идут в облаке GitHub, а deploy не может? Какие еще есть способы доставить код в кластер за NAT и почему мы выбрали runner?**
Tests и build ничего не требуют от вашего ноутбука: код и реестр доступны из интернета. Deploy должен достучаться до API-сервера kind, а он слушает только на вашей машине за NAT, и облако GitHub не может открыть к нему соединение. Альтернативы: открыть кластер наружу через туннель (ngrok, Cloudflare Tunnel) или VPN (Tailscale), что публикует API-сервер, либо pull-подход (Argo CD или Flux внутри кластера сами следят за репозиторием). Runner выбран потому, что он сам делает исходящее соединение к GitHub, ничего не открывая наружу, и укладывается в тот же workflow.

**2. Зачем runner запущен с `--network kind`, сокетом Docker и `--group-add 0`? Что сломается без каждого из трех?**
`--network kind`: runner должен видеть узел кластера по имени (`mlops-control-plane:6443` для API и `:30080` для Ingress); без этого `kubectl` и smoke дают `no such host` или таймаут. Сокет Docker: `docker pull` и `kind load` работают с демоном хоста, где живут контейнеры-узлы kind; без сокета будет `Cannot connect to the Docker daemon`. `--group-add 0`: сокет принадлежит группе root, а процесс runner работает от обычного пользователя; без группы будет `permission denied while trying to connect to the Docker daemon socket`.

**3. Почему `create secret` заменили на `--dry-run=client -o yaml | kubectl apply`? Что будет при втором деплое без этой замены?**
`kubectl create` падает, если объект уже есть: на втором деплое будет `Error from server (AlreadyExists): secrets "shoppers-db" already exists`. Связка с `apply` одинаково работает на первом и втором деплое: создает секрет или обновляет, а значит и смена пароля в GitHub Secrets доедет до кластера.

**4. Чем challenger отличается от champion? Почему сервис просит алиас, а не номер версии? Сравните откат модели через алиас с откатом кода через `rollout undo`.**
Challenger это свежая версия-кандидат (получает его каждая новая версия), champion это версия, которая прошла гейт и обслуживает трафик. Сервис просит алиас, потому что смена модели становится изменением метаданных реестра: не нужно ни править ConfigMap, ни коммитить, ни пересобирать образ. Откат модели: перевесить алиас и `rollout restart` (поды при старте заново спросят реестр), образ и манифесты не трогаются. `rollout undo` откатывает Deployment к предыдущему ReplicaSet, то есть образ и конфигурацию кода, а модель (она в реестре) остается прежней.

**5. Что будет, если задеплоить сервис в кластер, где никто еще не обучил модель? Как это увидеть в k9s и в логе CI?**
Алиаса `champion` нет, при старте реестр отвечает `Registered model alias champion not found`, исключение в lifespan роняет процесс, под уходит в `CrashLoopBackOff` и никогда не становится Ready, поэтому трафик на него не идет. В k9s такие поды красные с растущим числом рестартов, в логе CI `rollout status` упирается в таймаут, а шаг диагностики печатает ту же ошибку из `kubectl logs`.

**6. Проследите запрос от браузера до пода MLflow. Зачем MLflow нужны `--allowed-hosts` и `--cors-allowed-origins`, и почему порт 80 задается при создании кластера?**
Браузер идет на `http://mlflow.localhost`, порт 80, Host `mlflow.localhost`; ОС отправляет имя на 127.0.0.1. Docker пробрасывает порт 80 хоста в контейнер-узел kind на порт 30080 (`extraPortMappings`). Там NodePort Service Traefik; под Traefik (Ingress-контроллер) смотрит на правила Ingress, по Host выбирает `Service mlflow:5000`, а тот ведет на под MLflow (порт 5000). `--allowed-hosts` защищает от DNS-rebinding: сервер отвечает только на перечисленные имена хоста (иначе `Invalid Host header`), а `--cors-allowed-origins` разрешает интерфейсу в браузере ходить в API со страницы `http://mlflow.localhost`. Порт 80 нужен при создании кластера, потому что проброс портов узла задается при создании контейнера и изменить его на работающем нельзя: придется пересоздавать кластер.

**7. Посчитайте по формуле из лекции 3.1, сколько реплик HPA должен был выставить при вашей загрузке CPU, и сравните с тем, что он выставил. Почему вниз реплики уходили дольше, чем вверх?**
Формула: `desired = ceil(current × текущая_загрузка / целевая)`. У меня при 2 репликах и 137% получаем ceil(2×137/60)=5, а HPA поставил 3. При 3 репликах и 211% получаем 11, ограничение maxReplicas даёт 6, а HPA поставил 4. Вероятная причина: новые поды долго стартуют и HPA не учитывает неготовые. Вниз реплики уходили дольше: сработало окно стабилизации, около 5 минут, чтобы не дергать число реплик на каждом провале.

**8. Что лежит в git, а что в хранилище DVC? Как восстановить ровно те данные, на которых обучена версия N модели?**
В git лежат код, `.dvc/config` и маленький указатель `data/online_shoppers_intention.csv.dvc` с md5 и размером; сам CSV в `.gitignore`. Содержимое файла лежит в хранилище DVC (папка `../dvc-storage`) под своим md5. Восстановление: 1) в MLflow открыть версию N, перейти к ее прогону и взять параметр `data_md5`; 2) найти коммит, где в указателе был этот md5: `git log -S<md5> -- data/online_shoppers_intention.csv.dvc`; 3) `git checkout <коммит> -- data/online_shoppers_intention.csv.dvc`; 4) `uv run dvc checkout` (или `dvc pull`); 5) проверить, что md5 файла совпал с `data_md5` из прогона.

## 9. Журнал проблем

Формат: что не получилось, текст ошибки, как нашли причину, как починили. Только реально случившееся.

| #   | Ошибка                                                                                                                                                                                                                                                             | Причина                                                                  | Исправлено                                                                                                                  |
|-----|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------|
|     | Failed to resolve 'mlflow.localhost' (Errno 11001)                                                                                                                                                                                                                 | Python на Windows не резолвит *.localhost                                | kubectl --context kind-mlops -n mlops port-forward svc/mlflow 5000:5000  $env:MLFLOW_TRACKING_URI = "http://127.0.0.1:5000" |
|     | ModuleNotFoundError: No module named 'shoppers'                                                                                                                                                                                                                    | путь проекта с кириллицей                                                | $env:PYTHONPATH = "src"                                                                                                     |
|     | job deploy «Waiting for a runner»: runner был Offline                                                                                                                                                                                                              | контейнер Restarting (0) из-за самообновления runner                     | пересоздать контейнер на свежем образе                                                                                      |
|     | deploy красный: шаг Postgres Waiting for deployment spec update to be observed... timed out и 502/503 в smoke                                                                                                                                                      | причина в docker stats: Docker выдано 3.68 ГБ, лишние контейнеры из ДЗ 1 | починили освобождением ресурсов, пробами и maxSurge: 1                                                                      |
|     | HPA показывал <unknown>/60%, , ошибка missing request for cpu in container api of Pod ...                                                                                                                                                                          | у контейнера не было requests.cpu                                        | Временная починка: kubectl set resources, постоянная: правка k8s/deployment.yaml через PR                                   |
|     | Под нагрузкой 60 пользователей Traefik рестартовал (91 рестарт, exit code 137, Liveness probe failed: context deadline exceeded, timeout 2 с), клиенты получали RemoteDisconnected (82% ошибок)                                                                    | сильно ограниченные ресурсы машины                                       | терпимые пробы и requests для Traefik, behavior.scaleUp по одному поду, плавный старт locust                                |
|     | Под нагрузкой HPA поднял реплики с 2 до 6 за 35 секунд, но задержка выросла (p95 12 с, 1.65% ошибок): на одном узле kind с общими ядрами новые поды не добавили мощности, стартовали по 3-4 минуты (startup probe убивала их), у API-сервера TLS handshake timeout | общий узел и недостаток CPU у Docker.                                    | окно старта 5 минут, мягче liveness, scaleUp по одному поду, более лёгкая нагрузка locust, проверка числа ядер Docker       |
|     |                                                                                                                                                                                                                                                                    |                                                                          |                                                                                                                             |
