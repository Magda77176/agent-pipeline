"""
Agent Orchestrateur — Le chef d'orchestre du pipeline.

Rôle : reçoit un lead, le route vers les bons agents dans l'ordre.
C'est l'équivalent de Jarvis dans ton système actuel.

Pipeline : Lead → Enrichment → Qualification → Notification

Deux modes de communication :
1. RPC (synchrone) : POST direct vers l'agent — simple, on attend la réponse
2. Event-based (asynchrone) : Pub/Sub — découplé, l'agent traite quand il peut

On implémente les DEUX pour montrer qu'on maîtrise.
"""

from fastapi import FastAPI, HTTPException
from contextlib import asynccontextmanager
import httpx
import uuid
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from shared.schemas import Lead, LeadStatus, AgentMessage, APIResponse
from shared.tracing import get_tracer, get_logger

# --- Config ---
ENRICHMENT_URL = os.getenv("ENRICHMENT_URL", "http://localhost:8002")
QUALIFICATION_URL = os.getenv("QUALIFICATION_URL", "http://localhost:8003")
NOTIFICATION_URL = os.getenv("NOTIFICATION_URL", "http://localhost:8004")
MCP_TOOLS_URL = os.getenv("MCP_TOOLS_URL", "http://localhost:8001")

tracer = get_tracer("orchestrator")
logger = get_logger("orchestrator")

# --- Pub/Sub setup (optionnel, pour le mode event-based) ---
pubsub_publisher = None

try:
    from google.cloud import pubsub_v1
    PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "jarvis-v2-488311")
    pubsub_publisher = pubsub_v1.PublisherClient()
    TOPIC_PATH = pubsub_publisher.topic_path(PROJECT_ID, "agent-messages")
    logger.info("✅ Pub/Sub connecté")
except Exception as e:
    logger.warning(f"⚠️ Pub/Sub non disponible: {e} — mode RPC uniquement")


# --- App ---

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🚀 Orchestrateur démarré")
    logger.info(f"  Enrichment: {ENRICHMENT_URL}")
    logger.info(f"  Qualification: {QUALIFICATION_URL}")
    logger.info(f"  Notification: {NOTIFICATION_URL}")
    logger.info(f"  MCP Tools: {MCP_TOOLS_URL}")
    yield
    logger.info("👋 Orchestrateur arrêté")


app = FastAPI(
    title="Orchestrator Agent",
    description="Route les leads vers les agents spécialisés",
    version="1.0.0",
    lifespan=lifespan
)


# ============================================================
# MODE 1 : RPC (synchrone) — POST direct vers chaque agent
# C'est simple : on appelle chaque agent et on attend la réponse.
# Comme ton sessions_spawn mode "run".
# ============================================================

@app.post("/leads", response_model=APIResponse)
async def process_lead_sync(lead: Lead):
    """
    Pipeline synchrone : Lead → Enrich → Qualify → Notify
    Chaque étape attend la précédente.
    """
    with tracer.start_as_current_span("orchestrator.process_lead") as span:
        span.set_attribute("lead.id", lead.id)
        span.set_attribute("lead.company", lead.company_name)
        logger.info(f"📥 Nouveau lead: {lead.company_name} (ID: {lead.id})")

        async with httpx.AsyncClient(timeout=30.0) as client:
            
            # --- Étape 1 : Enrichissement ---
            with tracer.start_as_current_span("step.enrichment"):
                logger.info(f"  → Enrichissement de {lead.company_name}...")
                lead.status = LeadStatus.ENRICHING
                
                try:
                    resp = await client.post(
                        f"{ENRICHMENT_URL}/enrich",
                        json=lead.model_dump(mode="json")
                    )
                    if resp.status_code == 200:
                        enriched_data = resp.json()["data"]
                        # Mettre à jour le lead avec les données enrichies
                        lead.industry = enriched_data.get("industry")
                        lead.employee_count = enriched_data.get("employee_count")
                        lead.technologies = enriched_data.get("technologies", [])
                        lead.description = enriched_data.get("description")
                        lead.status = LeadStatus.ENRICHED
                        logger.info(f"  ✅ Enrichi: {lead.industry}, {len(lead.technologies)} technos")
                    else:
                        logger.warning(f"  ⚠️ Enrichissement échoué: {resp.status_code}")
                except httpx.ConnectError:
                    logger.warning("  ⚠️ Agent Enrichment non disponible, skip")

            # --- Étape 2 : Qualification ---
            with tracer.start_as_current_span("step.qualification"):
                logger.info(f"  → Qualification de {lead.company_name}...")
                lead.status = LeadStatus.QUALIFYING
                
                try:
                    resp = await client.post(
                        f"{QUALIFICATION_URL}/qualify",
                        json=lead.model_dump(mode="json")
                    )
                    if resp.status_code == 200:
                        qual_data = resp.json()["data"]
                        lead.score = qual_data.get("score")
                        lead.qualification_reason = qual_data.get("reason")
                        lead.status = (
                            LeadStatus.QUALIFIED if lead.score >= 60
                            else LeadStatus.REJECTED
                        )
                        logger.info(f"  ✅ Score: {lead.score}/100 → {lead.status.value}")
                    else:
                        logger.warning(f"  ⚠️ Qualification échouée: {resp.status_code}")
                except httpx.ConnectError:
                    logger.warning("  ⚠️ Agent Qualification non disponible, skip")

            # --- Étape 3 : Notification (si qualifié) ---
            if lead.status == LeadStatus.QUALIFIED:
                with tracer.start_as_current_span("step.notification"):
                    logger.info(f"  → Notification pour {lead.company_name} (score: {lead.score})...")
                    try:
                        resp = await client.post(
                            f"{NOTIFICATION_URL}/notify",
                            json=lead.model_dump(mode="json")
                        )
                        if resp.status_code == 200:
                            lead.status = LeadStatus.NOTIFIED
                            logger.info(f"  ✅ Notification envoyée")
                    except httpx.ConnectError:
                        logger.warning("  ⚠️ Agent Notification non disponible, skip")

        logger.info(f"📤 Lead traité: {lead.company_name} → {lead.status.value}")
        
        return APIResponse(
            success=True,
            message=f"Lead {lead.company_name} traité → {lead.status.value}",
            data=lead.model_dump(mode="json")
        )


# ============================================================
# MODE 2 : Event-based (asynchrone) — via Pub/Sub
# On publie un message, l'agent le consomme quand il veut.
# Découplé : si un agent est down, le message attend dans la queue.
# ============================================================

@app.post("/leads/async", response_model=APIResponse)
async def process_lead_async(lead: Lead):
    """
    Pipeline asynchrone : publie le lead sur Pub/Sub.
    L'agent Enrichment écoute le topic et traite quand il peut.
    """
    if not pubsub_publisher:
        raise HTTPException(status_code=503, detail="Pub/Sub non configuré")

    with tracer.start_as_current_span("orchestrator.publish_lead"):
        message = AgentMessage(
            message_id=str(uuid.uuid4()),
            from_agent="orchestrator",
            to_agent="enrichment",
            action="enrich",
            lead=lead
        )
        
        # Publier sur Pub/Sub
        data = json.dumps(message.model_dump(mode="json")).encode("utf-8")
        future = pubsub_publisher.publish(TOPIC_PATH, data=data)
        msg_id = future.result()
        
        logger.info(f"📨 Lead publié sur Pub/Sub: {msg_id}")
        
        return APIResponse(
            success=True,
            message=f"Lead {lead.company_name} publié pour traitement async",
            data={"pubsub_message_id": msg_id}
        )


# ============================================================
# Endpoints utilitaires
# ============================================================

@app.get("/health")
async def health():
    """Health check — appelé par Cloud Run pour vérifier que l'agent est vivant."""
    return {"status": "healthy", "agent": "orchestrator"}


@app.get("/agents")
async def list_agents():
    """Liste les agents disponibles (pour debug)."""
    return {
        "agents": [
            {"name": "enrichment", "url": ENRICHMENT_URL, "role": "Enrichit les leads"},
            {"name": "qualification", "url": QUALIFICATION_URL, "role": "Score les leads via Gemini"},
            {"name": "notification", "url": NOTIFICATION_URL, "role": "Notifie si lead qualifié"},
            {"name": "mcp-tools", "url": MCP_TOOLS_URL, "role": "Outils partagés (search, analyze, verify)"},
        ]
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
