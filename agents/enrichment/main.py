"""
Agent Enrichment — Enrichit les leads avec les MCP Tools.

Reçoit un lead avec juste un nom d'entreprise.
Appelle les tools MCP pour récupérer : site web, technos, secteur, email.
Renvoie le lead enrichi.

C'est l'équivalent de ton agent "prospection" qui appelle Serper + Societe.com.
Sauf qu'ici les outils sont centralisés dans un MCP Server.
"""

from fastapi import FastAPI
from contextlib import asynccontextmanager
import httpx
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from shared.schemas import Lead, APIResponse
from shared.tracing import get_tracer, get_logger

MCP_TOOLS_URL = os.getenv("MCP_TOOLS_URL", "http://localhost:8001")

tracer = get_tracer("enrichment")
logger = get_logger("enrichment")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"🔬 Agent Enrichment démarré (MCP: {MCP_TOOLS_URL})")
    yield

app = FastAPI(title="Enrichment Agent", lifespan=lifespan)


@app.post("/enrich", response_model=APIResponse)
async def enrich_lead(lead: Lead):
    """
    Pipeline d'enrichissement :
    1. search_company → trouver des infos générales
    2. analyze_website → détecter les technos et le secteur
    3. verify_email → vérifier si l'email est livrable
    
    Chaque étape appelle un tool MCP via HTTP.
    En prod chez L'Oréal, ces tools accèdent aux bases internes.
    """
    with tracer.start_as_current_span("enrichment.enrich_lead") as span:
        span.set_attribute("lead.id", lead.id)
        span.set_attribute("lead.company", lead.company_name)
        logger.info(f"🔬 Enrichissement: {lead.company_name}")

        enriched = {
            "industry": None,
            "employee_count": None,
            "technologies": [],
            "description": None,
        }

        async with httpx.AsyncClient(timeout=20.0) as client:

            # --- Tool 1 : Recherche entreprise ---
            with tracer.start_as_current_span("call_tool.search_company"):
                try:
                    resp = await client.post(
                        f"{MCP_TOOLS_URL}/tools/search_company",
                        json={"query": lead.company_name}
                    )
                    if resp.status_code == 200:
                        data = resp.json().get("data", {})
                        enriched["description"] = f"Recherche OK pour {lead.company_name}"
                        logger.info(f"  ✅ Recherche entreprise OK")
                except Exception as e:
                    logger.warning(f"  ⚠️ search_company échoué: {e}")

            # --- Tool 2 : Analyse site web ---
            if lead.website:
                with tracer.start_as_current_span("call_tool.analyze_website"):
                    try:
                        resp = await client.post(
                            f"{MCP_TOOLS_URL}/tools/analyze_website",
                            json={"url": lead.website}
                        )
                        if resp.status_code == 200:
                            data = resp.json().get("data", {})
                            enriched["technologies"] = data.get("technologies", [])
                            # Déduire le secteur depuis le titre/contenu
                            title = data.get("title", "").lower()
                            if any(w in title for w in ["santé", "médic", "pharma", "health"]):
                                enriched["industry"] = "Healthcare"
                            elif any(w in title for w in ["tech", "software", "cloud", "ia", "ai"]):
                                enriched["industry"] = "Technology"
                            elif any(w in title for w in ["beauté", "beauty", "cosmét"]):
                                enriched["industry"] = "Beauty & Cosmetics"
                            elif any(w in title for w in ["finance", "banque", "bank", "invest"]):
                                enriched["industry"] = "Finance"
                            else:
                                enriched["industry"] = "Other"
                            logger.info(f"  ✅ Site analysé: {enriched['industry']}, technos: {enriched['technologies']}")
                    except Exception as e:
                        logger.warning(f"  ⚠️ analyze_website échoué: {e}")

            # --- Tool 3 : Vérification email ---
            if lead.email:
                with tracer.start_as_current_span("call_tool.verify_email"):
                    try:
                        resp = await client.post(
                            f"{MCP_TOOLS_URL}/tools/verify_email",
                            json={"email": lead.email}
                        )
                        if resp.status_code == 200:
                            data = resp.json().get("data", {})
                            if not data.get("deliverable"):
                                logger.warning(f"  ⚠️ Email non livrable: {lead.email}")
                            else:
                                logger.info(f"  ✅ Email vérifié: {lead.email}")
                    except Exception as e:
                        logger.warning(f"  ⚠️ verify_email échoué: {e}")

        logger.info(f"📤 Enrichissement terminé: {lead.company_name}")
        
        return APIResponse(
            success=True,
            message=f"Lead enrichi: {lead.company_name}",
            data=enriched
        )


@app.get("/health")
async def health():
    return {"status": "healthy", "agent": "enrichment"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)
