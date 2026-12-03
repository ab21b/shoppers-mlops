"""Переобучение shoppers-rf: validate -> train -> promoted -> rollout.

validate  под из образа сервиса: dvc pull из S3 кластера и проверка данных pandera (shoppers.data).
          Красный: дальше задачи не идут, сервис остаётся на прежней модели.
train     под из образа сервиса: dvc pull, shoppers.train, всё в MLflow; результат уходит в XCom.
promoted  дальше идём, только если гейт в train.py отдал новой версии алиас champion
rollout   перезапуск shoppers-service: новые поды загрузят нового champion из реестра (образ не пересобирается)

Образ берётся из переменной Airflow shoppers_image, её выставляет CI при каждом деплое.
Ключи S3 для dvc приходят в под из секрета s3-credentials (namespace mlops).
"""

import time
from datetime import UTC, datetime

from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from airflow.sdk import CronTriggerTimetable, Param, dag, task
from kubernetes.client import models as k8s

PULL = "uv run --no-sync dvc pull -r cluster data/online_shoppers_intention.csv && "
MLFLOW = {"MLFLOW_TRACKING_URI": "http://mlflow.mlops:5000"}
COMMON = dict(namespace="mlops", in_cluster=True, image="{{ var.value.shoppers_image }}", image_pull_policy="IfNotPresent",
              env_from=[k8s.V1EnvFromSource(secret_ref=k8s.V1SecretEnvSource(name="s3-credentials"))],
              get_logs=True, on_finish_action="delete_pod")


@dag(
    # каждый день в 03:00 по Москве; пропущенные запуски не догоняем, в том числе при снятии с паузы
    schedule=CronTriggerTimetable("0 3 * * *", timezone="Europe/Moscow"),
    catchup=False,
    params={"max_depth": Param(11, type="integer", minimum=1, maximum=30, description="глубина RandomForest")},
    tags=["shoppers"],
)
def shoppers_retrain():
    validate = KubernetesPodOperator(
        task_id="validate", name="shoppers-validate", env_vars=MLFLOW,
        cmds=["sh", "-c", PULL + "uv run --no-sync python -m shoppers.data"], **COMMON,
    )
    train = KubernetesPodOperator(
        task_id="train", name="shoppers-train", env_vars={**MLFLOW, "MAX_DEPTH": "{{ params.max_depth }}"}, do_xcom_push=True,
        cmds=["sh", "-c", PULL + "uv run --no-sync python -m shoppers.train"], **COMMON,
    )

    @task.short_circuit
    def promoted(result: dict) -> bool:
        print(f"версия {result['version']}, pr_auc {result['pr_auc']}, champion до этого {result['champion_before']}, "
              f"promoted={result['promoted']}")
        return result["promoted"]

    @task
    def rollout():
        from kubernetes import client, config

        config.load_incluster_config()
        apps = client.AppsV1Api()
        now = datetime.now(UTC).isoformat()
        apps.patch_namespaced_deployment(
            "shoppers-service", "default",
            {"spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": now}}}}},
        )
        print("shoppers-service перезапущен", now)
        # ждём, пока все поды станут новыми: зелёный rollout означает, что выкат закончен
        deadline = time.time() + 600
        while time.time() < deadline:
            d = apps.read_namespaced_deployment("shoppers-service", "default")
            s, want = d.status, d.spec.replicas
            print(f"updated={s.updated_replicas} available={s.available_replicas} из {want}")
            rolled_out = (
                (s.observed_generation or 0) >= d.metadata.generation
                and (s.updated_replicas or 0) == want == (s.replicas or 0) == (s.available_replicas or 0)
            )
            if rolled_out:
                return
            time.sleep(5)
        raise TimeoutError("shoppers-service не докатился за 10 минут")

    validate >> train
    promoted(train.output) >> rollout()


shoppers_retrain()
