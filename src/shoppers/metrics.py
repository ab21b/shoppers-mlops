from prometheus_client import Counter, Gauge, Histogram
from prometheus_fastapi_instrumentator import Instrumentator

LATENCY_BUCKETS = (0.005, 0.01, 0.02, 0.03, 0.05, 0.075, 0.1, 0.15, 0.25, 0.5, 1.0, 2.5)

# Скор модели в [0, 1]; порог покупки у нас около 0.4, поэтому шаг мельче в середине
SCORE_BUCKETS = (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)

MODEL_INFO = Gauge("shoppers_model_info", "Версия модели, загруженной в этот под (значение всегда 1)", ["version"])
SCORE = Histogram("shoppers_score", "Распределение вероятности покупки в ответах модели", buckets=SCORE_BUCKETS)
PREDICTIONS = Counter("shoppers_predictions_total", "Ответы модели по классу", ["purchase"])


def set_model_version(version: str) -> None:
    MODEL_INFO.clear()  # после перезагрузки модели в поде должна остаться одна версия
    MODEL_INFO.labels(version=version).set(1)


def observe_prediction(score: float, purchase: bool) -> None:
    SCORE.observe(score)
    PREDICTIONS.labels(purchase="true" if purchase else "false").inc()


def setup(app) -> None:
    """HTTP-метрики и /metrics. Служебные ручки не считаем: пробы kubelet шумели бы в графиках.
    Штатные бакеты задержки (0.1, 0.5, 1 с) слишком грубые для ручки в десятки миллисекунд, поэтому свои."""
    Instrumentator(excluded_handlers=["/metrics", "/health", "/ready"]).instrument(
        app, latency_lowr_buckets=LATENCY_BUCKETS
    ).expose(app, include_in_schema=False)
