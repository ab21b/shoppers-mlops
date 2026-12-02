"""Переобучение shoppers-rf: validate -> train -> promoted -> rollout.

validate  под из образа сервиса: dvc pull из S3 кластера и проверка данных pandera. Красный, если данные плохие:
          дальше задачи не идут, сервис остаётся на прежней модели.
train     под из образа сервиса: dvc pull, обучение, гейт; результат уходит в XCom (/airflow/xcom/return.json).
promoted  short_circuit: идём дальше, только если гейт сделал новую версию champion.
rollout   перезапуск деплоймента shoppers-service: новые поды при старте берут champion из реестра. Образ не пересобирается.

Образ берётся из переменной Airflow shoppers_image: её выставляет CI после сборки (job deploy).
Ключи S3 (для dvc) приходят в под из секрета s3-credentials. Руками: Airflow UI, Trigger DAG w/ config {"max_depth": 2}.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from airflow.providers.standard.operators.python import PythonOperator, ShortCircuitOperator
from airflow.sdk import DAG
from airflow.timetables.trigger import CronTriggerTimetable
from kubernetes.client import models as k8s

NAMESPACE = "default"
DEPLOYMENT = "shoppers-service"  # то же имя в platform/airflow.yaml (resourceNames) и k8s/deployment.yaml
MLFLOW_URI = "http://mlflow.mlops:5000"
IMAGE = "{{ var.value.shoppers_image }}"

PULL = "uv run --no-sync dvc pull -r cluster"


def _pod(task_id: str, command: str, **kwargs) -> KubernetesPodOperator:
    return KubernetesPodOperator(
        task_id=task_id,
        name=f"shoppers-{task_id}",
        namespace=NAMESPACE,
        image=IMAGE,
        image_pull_policy="IfNotPresent",  # образ уже загружен в kind job'ом deploy
        cmds=["sh", "-c"],
        arguments=[command],
        env_from=[k8s.V1EnvFromSource(secret_ref=k8s.V1SecretEnvSource(name="s3-credentials"))],
        env_vars=[
            k8s.V1EnvVar(name="MLFLOW_TRACKING_URI", value=MLFLOW_URI),
            k8s.V1EnvVar(name="MAX_DEPTH", value="{{ params.max_depth }}"),
        ],
        container_resources=k8s.V1ResourceRequirements(requests={"cpu": "200m", "memory": "512Mi"}, limits={"memory": "1500Mi"}),
        in_cluster=True,
        get_logs=True,
        on_finish_action="delete_pod",
        startup_timeout_seconds=300,
        **kwargs,
    )


def _promoted(ti) -> bool:
    result = ti.xcom_pull(task_ids="train")
    if isinstance(result, str):
        result = json.loads(result)
    promoted = bool(result and result.get("promoted"))
    print(f"гейт: promoted={promoted}, результат обучения: {result}")
    return promoted  # False: rollout и всё после него получают skipped


def _rollout() -> None:
    from kubernetes import client, config

    config.load_incluster_config()
    apps = client.AppsV1Api()
    stamp = datetime.now(UTC).isoformat()
    # то же, что делает `kubectl rollout restart`: меняем аннотацию шаблона, Deployment катит поды по одному
    apps.patch_namespaced_deployment(
        DEPLOYMENT, NAMESPACE, {"spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": stamp}}}}}
    )
    deadline = time.time() + 600
    while time.time() < deadline:
        d = apps.read_namespaced_deployment(DEPLOYMENT, NAMESPACE)
        s, want = d.status, d.spec.replicas
        done = (
            s.observed_generation >= d.metadata.generation
            and (s.updated_replicas or 0) == want
            and (s.replicas or 0) == want
            and (s.available_replicas or 0) == want
        )
        print(f"rollout: updated={s.updated_replicas} ready={s.ready_replicas} available={s.available_replicas} из {want}")
        if done:
            return
        time.sleep(5)
    raise TimeoutError(f"{DEPLOYMENT} не докатился за 10 минут")


with DAG(
    dag_id="shoppers_retrain",
    description="validate -> train (гейт) -> promoted -> rollout",
    # без start_date: CronTriggerTimetable запускает по расписанию с момента снятия с паузы, а не догоняет прошлое
    schedule=CronTriggerTimetable("0 3 * * *", timezone="UTC"),
    catchup=False,
    max_active_runs=1,
    params={"max_depth": 11},  # сценарий «гейт не пустил»: запустить с {"max_depth": 2}
    tags=["shoppers", "mlops"],
) as dag:
    validate = _pod("validate", f"{PULL} && uv run --no-sync python -m shoppers.data")
    train = _pod("train", f"{PULL} && uv run --no-sync python -m shoppers.train", do_xcom_push=True)
    promoted = ShortCircuitOperator(task_id="promoted", python_callable=_promoted)
    rollout = PythonOperator(task_id="rollout", python_callable=_rollout)

    validate >> train >> promoted >> rollout
