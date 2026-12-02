#!/usr/bin/env bash
# Платформа одной командой: kind (порт 80), Traefik, MLflow, S3 (RustFS), Prometheus+Grafana, Airflow.
#   bash platform/up.sh                 # кластер mlops
#   CLUSTER=other bash platform/up.sh   # другое имя (то же имя нужно в ci.yml, KIND_CLUSTER)
# Повторный запуск безопасен. Нужны: docker, kind, kubectl, helm.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER="${CLUSTER:-mlops}"
CTX="kind-${CLUSTER}"
TRAEFIK_CHART=41.6.0
METRICS_CHART=3.14.0
PROM_CHART=75.15.1
AIRFLOW_CHART=1.18.0
S3_USER=dvcadmin
S3_PASS=dvc-secret-123   # учебные ключи, как в задании; в реальном проекте они были бы в секрете CI

for t in docker kind kubectl helm; do
  command -v "$t" >/dev/null || { echo "не найден '$t' в PATH"; exit 1; }
done
k() { kubectl --context "$CTX" "$@"; }
h() { helm --kube-context "$CTX" "$@"; }

echo "== кластер ${CLUSTER}"
if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --name "$CLUSTER" --config platform/kind-config.yaml
fi

echo "== репозитории helm"
helm repo add traefik https://traefik.github.io/charts >/dev/null 2>&1 || true
helm repo add metrics-server https://kubernetes-sigs.github.io/metrics-server/ >/dev/null 2>&1 || true
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo add apache-airflow https://airflow.apache.org >/dev/null 2>&1 || true
helm repo update >/dev/null

echo "== Traefik"
h upgrade --install traefik traefik/traefik --version "$TRAEFIK_CHART" -n traefik --create-namespace \
  -f platform/traefik-values.yaml --wait

echo "== MLflow и S3 (RustFS)"
k apply -f platform/mlflow.yaml
k apply -f platform/s3.yaml
k apply -f platform/ingress.yaml
k -n mlops rollout status deploy/rustfs --timeout=5m
k -n mlops rollout status deploy/mlflow --timeout=10m

echo "== бакет dvc"
k -n mlops delete job create-bucket --ignore-not-found >/dev/null
k apply -f platform/bucket-job.yaml
k -n mlops wait --for=condition=complete job/create-bucket --timeout=3m

echo "== ключи S3 для подов (DVC в Airflow-задачах и в сервисе)"
k create secret generic s3-credentials \
  --from-literal=AWS_ACCESS_KEY_ID="$S3_USER" --from-literal=AWS_SECRET_ACCESS_KEY="$S3_PASS" \
  --dry-run=client -o yaml | k apply -f -

echo "== metrics-server"
h upgrade --install metrics-server metrics-server/metrics-server --version "$METRICS_CHART" -n kube-system \
  -f platform/metrics-server-values.yaml --wait

echo "== Prometheus и Grafana"
h upgrade --install monitoring prometheus-community/kube-prometheus-stack --version "$PROM_CHART" \
  -n monitoring --create-namespace -f platform/monitoring-values.yaml --wait --timeout 10m

echo "== Airflow"
k create namespace airflow --dry-run=client -o yaml | k apply -f -
k apply -f platform/airflow.yaml
h upgrade --install airflow apache-airflow/airflow --version "$AIRFLOW_CHART" -n airflow \
  -f platform/airflow-values.yaml --timeout 15m --wait

k get pods -A
echo
echo "MLflow  http://mlflow.localhost      Grafana http://grafana.localhost (admin/admin)"
echo "Airflow http://airflow.localhost     S3 консоль http://s3-console.localhost (${S3_USER}/${S3_PASS})"
