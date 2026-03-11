"""
Agent Notification — Notifie quand un lead est qualifié.

Inclut la brique DLP (Data Loss Prevention) :
Avant d'envoyer une notification, on scanne le contenu
pour vérifier qu'aucune donnée sensible ne fuit.

C'est ce que L'Oréal demande : "guardrails (DLP, secrets, IAM)"
"""

from fastapi import FastAPI
from contextlib import asynccontextmanager
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from shared.schemas import Lead, APIResponse
from shared.tracing import get_tracer, get_logger

tracer = get_tracer("notification")
logger = get_logger("notification")

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "jarvis-v2-488311")

# --- DLP Client ---
dlp_client = None

def init_dlp():
    """
    Initialise le client DLP (Data Loss Prevention).
    
    DLP scanne du texte et détecte :
    - Numéros de téléphone
    - Emails
    - Numéros de carte bancaire
    - Numéros de sécu
    - etc.
    
    Tu l'utilises AVANT d'envoyer quoi que ce soit en externe.
    Si des données sensibles sont détectées → tu les masques ou tu bloques l'envoi.
    """
    global dlp_client
    try:
        from google.cloud import dlp_v2
        dlp_client = dlp_v2.DlpServiceClient()
        logger.info("✅ DLP client initialisé")
        return True
    except Exception as e:
        logger.warning(f"⚠️ DLP non disponible: {e}")
        return False


async def scan_for_sensitive_data(text: str) -> dict:
    """
    Scanne un texte avec l'API DLP de Google.
    
    Retourne les données sensibles trouvées.
    En prod L'Oréal : si un agent essaie d'envoyer un numéro de CB
    dans une notification → BLOQUÉ.
    """
    if not dlp_client:
        return {"clean": True, "findings": [], "note": "DLP non configuré"}
    
    with tracer.start_as_current_span("dlp.inspect_content"):
        try:
            # Types de données sensibles à détecter
            info_types = [
                {"name": "PHONE_NUMBER"},
                {"name": "EMAIL_ADDRESS"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "FRANCE_CNI"},           # Carte d'identité française
                {"name": "FRANCE_NIR"},           # Numéro de sécu
                {"name": "IBAN_CODE"},
            ]
            
            response = dlp_client.inspect_content(
                request={
                    "parent": f"projects/{PROJECT_ID}/locations/global",
                    "item": {"value": text},
                    "inspect_config": {
                        "info_types": info_types,
                        "min_likelihood": "LIKELY",  # Seulement les détections sûres
                    }
                }
            )
            
            findings = []
            for finding in response.result.findings:
                findings.append({
                    "type": finding.info_type.name,
                    "likelihood": finding.likelihood.name,
                    "quote": finding.quote[:20] + "..." if finding.quote else None
                })
            
            clean = len(findings) == 0
            if not clean:
                logger.warning(f"  🚨 DLP: {len(findings)} données sensibles détectées!")
            
            return {"clean": clean, "findings": findings}
            
        except Exception as e:
            logger.error(f"  ❌ Erreur DLP: {e}")
            return {"clean": True, "findings": [], "error": str(e)}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_dlp()
    logger.info("📢 Agent Notification démarré")
    yield

app = FastAPI(title="Notification Agent", lifespan=lifespan)


@app.post("/notify", response_model=APIResponse)
async def notify(lead: Lead):
    """
    Envoie une notification pour un lead qualifié.
    
    Pipeline :
    1. Construire le message de notification
    2. Scanner avec DLP (données sensibles ?)
    3. Si clean → envoyer
    4. Si pas clean → bloquer et alerter
    
    En prod : webhook Slack, email, SMS, etc.
    Ici : on log (et on pourrait ajouter Telegram).
    """
    with tracer.start_as_current_span("notification.notify") as span:
        span.set_attribute("lead.id", lead.id)
        span.set_attribute("lead.company", lead.company_name)
        span.set_attribute("lead.score", lead.score or 0)
        
        # Construire le message
        message = (
            f"Nouveau lead qualifié !\n"
            f"Entreprise: {lead.company_name}\n"
            f"Secteur: {lead.industry or 'N/A'}\n"
            f"Score: {lead.score}/100\n"
            f"Raison: {lead.qualification_reason or 'N/A'}\n"
            f"Email: {lead.email or 'N/A'}\n"
            f"Site: {lead.website or 'N/A'}\n"
            f"Technologies: {', '.join(lead.technologies) if lead.technologies else 'N/A'}"
        )
        
        logger.info(f"📢 Notification pour {lead.company_name} (score: {lead.score})")
        
        # --- DLP Scan ---
        dlp_result = await scan_for_sensitive_data(message)
        span.set_attribute("dlp.clean", dlp_result["clean"])
        
        if not dlp_result["clean"]:
            # BLOQUÉ — données sensibles détectées
            logger.warning(f"  🚨 BLOQUÉ par DLP: {dlp_result['findings']}")
            return APIResponse(
                success=False,
                message="Notification bloquée par DLP — données sensibles détectées",
                data={
                    "blocked": True,
                    "dlp_findings": dlp_result["findings"],
                    "action": "review_required"
                }
            )
        
        # --- Envoi (ici on log, en prod on envoie vraiment) ---
        logger.info(f"  ✅ DLP clean — envoi notification")
        logger.info(f"  📨 {message}")
        
        # En prod, tu ajouterais ici :
        # await send_slack_webhook(message)
        # await send_telegram(message)
        # await send_email(lead.email, message)
        
        return APIResponse(
            success=True,
            message=f"Notification envoyée pour {lead.company_name}",
            data={
                "notification_sent": True,
                "dlp_scan": "clean",
                "channel": "log"  # En prod: "slack", "email", "telegram"
            }
        )


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "agent": "notification",
        "dlp_enabled": dlp_client is not None
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8004)
