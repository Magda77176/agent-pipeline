"""
MCP Server — Expose les outils internes aux agents.

MCP = Model Context Protocol (standard Anthropic).
C'est un serveur qui expose des "tools" que n'importe quel LLM peut appeler.

Pourquoi un MCP Server séparé ?
- Les outils sont centralisés (un seul endroit à maintenir)
- N'importe quel agent peut les appeler
- Sécurisé : l'agent n'accède pas directement aux bases de données
- Standard : compatible Claude, Gemini, GPT, etc.

C'est ce que L'Oréal demande : "Développer des serveurs MCP pour exposer de manière sécurisée
les outils et données internes aux agents"
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import Optional
import httpx
import os
import sys

# Ajouter le parent au path pour importer shared
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from shared.tracing import get_tracer, get_logger
from shared.schemas import APIResponse

app = FastAPI(
    title="MCP Tools Server",
    description="Outils internes exposés aux agents via MCP",
    version="1.0.0"
)

tracer = get_tracer("mcp-tools")
logger = get_logger("mcp-tools")


# ============================================================
# TOOL 1 : Rechercher une entreprise
# ============================================================

class SearchCompanyRequest(BaseModel):
    query: str  # Ex: "L'Oréal Paris" ou "startup IA Lyon"

class CompanyInfo(BaseModel):
    name: str
    website: Optional[str] = None
    description: Optional[str] = None
    industry: Optional[str] = None
    employee_count: Optional[int] = None


@app.post("/tools/search_company", response_model=APIResponse)
async def search_company(req: SearchCompanyRequest):
    """
    Tool MCP : Cherche des infos sur une entreprise.
    En prod, ça appellerait une API d'enrichissement (Clearbit, Societe.com, etc.)
    Ici on utilise un appel web basique pour la démo.
    """
    with tracer.start_as_current_span("tool.search_company") as span:
        span.set_attribute("company.query", req.query)
        logger.info(f"🔍 Recherche entreprise: {req.query}")
        
        try:
            # Simulation d'enrichissement (en prod : appel API Societe.com, Clearbit, etc.)
            async with httpx.AsyncClient() as client:
                # On utilise Google Search pour trouver des infos basiques
                response = await client.get(
                    f"https://www.google.com/search?q={req.query}+site+officiel",
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=10.0
                )
            
            return APIResponse(
                success=True,
                message=f"Recherche terminée pour {req.query}",
                data={
                    "name": req.query,
                    "source": "web_search",
                    "raw_status": response.status_code
                }
            )
        except Exception as e:
            logger.error(f"❌ Erreur recherche: {e}")
            span.set_attribute("error", True)
            raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# TOOL 2 : Analyser un site web
# ============================================================

class AnalyzeWebsiteRequest(BaseModel):
    url: str  # Ex: "https://www.loreal.com"

@app.post("/tools/analyze_website", response_model=APIResponse)
async def analyze_website(req: AnalyzeWebsiteRequest):
    """
    Tool MCP : Analyse un site web pour extraire des infos.
    Détecte les technos, le secteur, etc.
    """
    with tracer.start_as_current_span("tool.analyze_website") as span:
        span.set_attribute("website.url", req.url)
        logger.info(f"🌐 Analyse site: {req.url}")
        
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                response = await client.get(
                    req.url,
                    headers={"User-Agent": "Mozilla/5.0 AgentPipeline/1.0"},
                    timeout=15.0
                )
            
            html = response.text[:5000]  # On prend les 5000 premiers chars
            
            # Détection basique de technos
            technologies = []
            tech_markers = {
                "WordPress": ["wp-content", "wordpress"],
                "Shopify": ["shopify", "cdn.shopify"],
                "React": ["react", "_next"],
                "Vue.js": ["vue", "__vue"],
                "Next.js": ["_next/static", "next/"],
                "Python": ["django", "flask"],
                "PHP": [".php", "php"],
            }
            
            html_lower = html.lower()
            for tech, markers in tech_markers.items():
                if any(m in html_lower for m in markers):
                    technologies.append(tech)
            
            result = {
                "url": req.url,
                "status_code": response.status_code,
                "technologies": technologies,
                "title": "",  # À extraire du HTML
                "content_length": len(response.text)
            }
            
            # Extraire le titre
            import re
            title_match = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE)
            if title_match:
                result["title"] = title_match.group(1).strip()
            
            span.set_attribute("website.technologies", str(technologies))
            
            return APIResponse(
                success=True,
                message=f"Site analysé: {req.url}",
                data=result
            )
        except Exception as e:
            logger.error(f"❌ Erreur analyse: {e}")
            raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# TOOL 3 : Vérifier un email
# ============================================================

class VerifyEmailRequest(BaseModel):
    email: str

@app.post("/tools/verify_email", response_model=APIResponse)
async def verify_email(req: VerifyEmailRequest):
    """
    Tool MCP : Vérifie si un email est valide.
    En prod : appel Hunter.io, ZeroBounce, etc.
    Ici : validation basique de format + DNS.
    """
    with tracer.start_as_current_span("tool.verify_email") as span:
        span.set_attribute("email.address", req.email)
        logger.info(f"📧 Vérification email: {req.email}")
        
        import re
        
        # Validation format
        email_regex = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        is_valid_format = bool(re.match(email_regex, req.email))
        
        # Vérification DNS du domaine
        domain = req.email.split("@")[-1] if "@" in req.email else ""
        dns_valid = False
        
        if is_valid_format:
            try:
                import socket
                socket.getaddrinfo(domain, None)
                dns_valid = True
            except socket.gaierror:
                dns_valid = False
        
        result = {
            "email": req.email,
            "format_valid": is_valid_format,
            "dns_valid": dns_valid,
            "deliverable": is_valid_format and dns_valid,  # Simplifié
            "confidence": 0.9 if (is_valid_format and dns_valid) else 0.1
        }
        
        return APIResponse(
            success=True,
            message=f"Email vérifié: {req.email}",
            data=result
        )


# ============================================================
# Health check
# ============================================================

@app.get("/health")
async def health():
    return {"status": "healthy", "agent": "mcp-tools"}


# ============================================================
# Liste des tools disponibles (endpoint MCP standard)
# ============================================================

@app.get("/tools")
async def list_tools():
    """
    Liste tous les tools disponibles.
    C'est le endpoint que les agents appellent pour découvrir les tools.
    Standard MCP : le client demande la liste, puis appelle le tool qu'il veut.
    """
    return {
        "tools": [
            {
                "name": "search_company",
                "description": "Recherche des informations sur une entreprise",
                "endpoint": "/tools/search_company",
                "parameters": SearchCompanyRequest.model_json_schema()
            },
            {
                "name": "analyze_website",
                "description": "Analyse un site web (technologies, titre, contenu)",
                "endpoint": "/tools/analyze_website",
                "parameters": AnalyzeWebsiteRequest.model_json_schema()
            },
            {
                "name": "verify_email",
                "description": "Vérifie la validité d'un email",
                "endpoint": "/tools/verify_email",
                "parameters": VerifyEmailRequest.model_json_schema()
            }
        ]
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
