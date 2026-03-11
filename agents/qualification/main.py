"""
Agent Qualification — Score les leads avec Vertex AI (Gemini).

C'est ICI que Vertex AI entre en jeu.
L'agent envoie le lead enrichi à Gemini, qui retourne un score et une justification.

C'est l'équivalent de ton eval-outbound.js, mais avec un LLM cloud au lieu de Qwen local.

Ce que L'Oréal demande : "Intégrer avec Vertex AI pour les appels de modèles,
les filtres de sécurité et les évaluations"
"""

from fastapi import FastAPI
from contextlib import asynccontextmanager
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from shared.schemas import Lead, APIResponse
from shared.tracing import get_tracer, get_logger

tracer = get_tracer("qualification")
logger = get_logger("qualification")

# --- Vertex AI Setup ---
# vertexai.init() utilise automatiquement les Application Default Credentials
# qu'on a configurées avec gcloud auth application-default login
PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "jarvis-v2-488311")
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")

gemini_model = None

def init_vertex():
    """
    Initialise le client Vertex AI.
    On fait ça au démarrage, pas à chaque requête.
    
    vertexai.init() fait 3 choses :
    1. Se connecte à GCP avec tes credentials
    2. Sélectionne le projet et la région
    3. Prépare le client pour appeler les modèles
    """
    global gemini_model
    try:
        import vertexai
        from vertexai.generative_models import GenerativeModel, SafetySetting, HarmCategory, HarmBlockThreshold

        vertexai.init(project=PROJECT_ID, location=LOCATION)
        
        # Gemini 2.0 Flash = rapide et quasi gratuit
        # SafetySettings = les guardrails de base (bloquer contenu dangereux)
        gemini_model = GenerativeModel(
            "gemini-2.0-flash-001",
            safety_settings=[
                SafetySetting(
                    category=HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
                    threshold=HarmBlockThreshold.BLOCK_LOW_AND_ABOVE
                ),
            ]
        )
        logger.info(f"✅ Vertex AI initialisé (projet: {PROJECT_ID}, région: {LOCATION})")
        return True
    except Exception as e:
        logger.warning(f"⚠️ Vertex AI non disponible: {e} — mode fallback")
        return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_vertex()
    logger.info("⚖️ Agent Qualification démarré")
    yield

app = FastAPI(title="Qualification Agent", lifespan=lifespan)


def build_qualification_prompt(lead: Lead) -> str:
    """
    Construit le prompt pour Gemini.
    
    C'est du prompt engineering appliqué au scoring de leads.
    On donne au LLM toutes les infos du lead enrichi et on demande un score.
    
    Le format JSON en sortie est CRUCIAL — sinon tu galères à parser.
    """
    return f"""Tu es un expert en qualification de leads B2B.

Analyse ce lead et donne un score de 0 à 100 basé sur :
- Pertinence du secteur (tech, beauty, healthcare = bonus)
- Taille de l'entreprise (PME > 20 employés = bonus)
- Présence web (site moderne, technologies récentes = bonus)
- Email vérifié (bonus si oui)

LEAD À ANALYSER :
- Entreprise : {lead.company_name}
- Site web : {lead.website or 'Non renseigné'}
- Email : {lead.email or 'Non renseigné'}
- Secteur : {lead.industry or 'Non détecté'}
- Employés : {lead.employee_count or 'Inconnu'}
- Technologies : {', '.join(lead.technologies) if lead.technologies else 'Non détectées'}
- Description : {lead.description or 'Aucune'}

Réponds UNIQUEMENT en JSON valide, rien d'autre :
{{"score": <0-100>, "reason": "<explication courte>", "priority": "<high|medium|low>"}}"""


@app.post("/qualify", response_model=APIResponse)
async def qualify_lead(lead: Lead):
    """
    Score un lead avec Gemini via Vertex AI.
    
    Pipeline :
    1. Construire le prompt avec les données enrichies
    2. Appeler Gemini
    3. Parser le JSON de réponse
    4. Retourner score + raison
    """
    with tracer.start_as_current_span("qualification.qualify_lead") as span:
        span.set_attribute("lead.id", lead.id)
        span.set_attribute("lead.company", lead.company_name)
        logger.info(f"⚖️ Qualification: {lead.company_name}")

        # --- Appel Vertex AI (Gemini) ---
        if gemini_model:
            with tracer.start_as_current_span("vertex_ai.generate") as ai_span:
                try:
                    prompt = build_qualification_prompt(lead)
                    ai_span.set_attribute("prompt.length", len(prompt))
                    
                    # L'APPEL À VERTEX AI — c'est ici que la magie opère
                    response = gemini_model.generate_content(prompt)
                    
                    raw_text = response.text.strip()
                    ai_span.set_attribute("response.length", len(raw_text))
                    logger.info(f"  🤖 Gemini a répondu: {raw_text[:100]}...")
                    
                    # Parser le JSON
                    # Gemini peut wrapper dans ```json ... ```, on nettoie
                    clean = raw_text.replace("```json", "").replace("```", "").strip()
                    result = json.loads(clean)
                    
                    score = float(result.get("score", 50))
                    reason = result.get("reason", "Pas de raison fournie")
                    priority = result.get("priority", "medium")
                    
                    ai_span.set_attribute("lead.score", score)
                    ai_span.set_attribute("lead.priority", priority)
                    
                    logger.info(f"  ✅ Score: {score}/100 ({priority}) — {reason}")
                    
                    return APIResponse(
                        success=True,
                        message=f"Lead qualifié: {score}/100",
                        data={
                            "score": score,
                            "reason": reason,
                            "priority": priority,
                            "model": "gemini-2.0-flash-001",
                            "provider": "vertex-ai"
                        }
                    )
                    
                except json.JSONDecodeError as e:
                    logger.error(f"  ❌ Gemini a renvoyé du JSON invalide: {raw_text}")
                    # Fallback : score par défaut
                    return APIResponse(
                        success=True,
                        message="Qualification fallback (JSON parse error)",
                        data={"score": 50.0, "reason": f"JSON parse error: {str(e)}", "priority": "medium"}
                    )
                except Exception as e:
                    logger.error(f"  ❌ Erreur Vertex AI: {e}")
                    span.set_attribute("error", True)
                    # Fallback si Vertex AI plante
                    return _fallback_scoring(lead)
        else:
            # Mode fallback sans Vertex AI (scoring rule-based)
            return _fallback_scoring(lead)


def _fallback_scoring(lead: Lead) -> APIResponse:
    """
    Scoring sans LLM — basé sur des règles simples.
    C'est ton eval-outbound.js : rule-based, $0, toujours disponible.
    
    En prod, le fallback est crucial : si Vertex AI est down,
    le pipeline continue de tourner avec des scores approximatifs.
    """
    score = 30  # Base

    # Bonus site web
    if lead.website:
        score += 15
    
    # Bonus email
    if lead.email:
        score += 10
    
    # Bonus secteur
    high_value_sectors = ["Technology", "Beauty & Cosmetics", "Healthcare", "Finance"]
    if lead.industry in high_value_sectors:
        score += 20
    
    # Bonus technos détectées
    if lead.technologies:
        score += min(len(lead.technologies) * 5, 15)
    
    # Bonus taille entreprise
    if lead.employee_count and lead.employee_count > 20:
        score += 10

    priority = "high" if score >= 70 else "medium" if score >= 50 else "low"
    
    logger.info(f"  📊 Score fallback: {score}/100 ({priority})")
    
    return APIResponse(
        success=True,
        message=f"Lead qualifié (fallback): {score}/100",
        data={
            "score": float(score),
            "reason": "Scoring rule-based (Vertex AI non disponible)",
            "priority": priority,
            "model": "fallback-rules",
            "provider": "local"
        }
    )


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "agent": "qualification",
        "vertex_ai": gemini_model is not None,
        "project": PROJECT_ID,
        "location": LOCATION
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8003)
