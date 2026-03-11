"""
Observabilité avec OpenTelemetry.

Pourquoi ?
- Tu vois EXACTEMENT ce que chaque agent fait, combien de temps ça prend
- Si un agent plante, tu vois où dans le pipeline ça a merdé
- Les traces arrivent dans Google Cloud Monitoring (dashboard)

C'est ce que L'Oréal demande : "Implémenter l'observabilité (Cloud Logging, traces/métriques OpenTelemetry)"
"""

import os
import logging
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

# En local on log dans la console, en prod on envoie à Google Cloud
try:
    if os.getenv("ENABLE_CLOUD_TRACE"):
        from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
        exporter = CloudTraceSpanExporter()
    else:
        raise ImportError("Console mode")
except ImportError:
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter
    exporter = ConsoleSpanExporter()

# Setup du tracer
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(exporter))
trace.set_tracer_provider(provider)


def get_tracer(agent_name: str) -> trace.Tracer:
    """
    Chaque agent appelle get_tracer("orchestrator") ou get_tracer("enrichment").
    Ça crée un tracer nommé pour identifier les spans dans les dashboards.
    
    Usage:
        tracer = get_tracer("orchestrator")
        with tracer.start_as_current_span("process_lead"):
            # ton code ici
            pass
    """
    return trace.get_tracer(f"agent-pipeline.{agent_name}")


# Logger standard Python (pour les logs texte, pas les traces)
def get_logger(agent_name: str) -> logging.Logger:
    logger = logging.getLogger(f"agent-pipeline.{agent_name}")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(
            f"%(asctime)s [{agent_name}] %(levelname)s: %(message)s"
        ))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger
