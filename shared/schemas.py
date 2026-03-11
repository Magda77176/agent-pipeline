"""
Schémas de messages partagés entre tous les agents.

Pourquoi Pydantic ?
- Validation automatique des données (si un agent envoie de la merde, ça plante tout de suite)
- Sérialisation JSON native (pour Pub/Sub, REST, etc.)
- Documentation auto (FastAPI génère le Swagger depuis ces modèles)

C'est exactement ce que L'Oréal demande : "Définir les schémas de messages"
"""

from pydantic import BaseModel, Field
from enum import Enum
from datetime import datetime
from typing import Optional


# --- Statuts d'un lead dans le pipeline ---

class LeadStatus(str, Enum):
    """Chaque lead passe par ces étapes dans l'ordre."""
    RECEIVED = "received"          # Vient d'arriver
    ENRICHING = "enriching"        # Agent Enrichment travaille dessus
    ENRICHED = "enriched"          # Enrichissement terminé
    QUALIFYING = "qualifying"      # Agent Qualification analyse
    QUALIFIED = "qualified"        # Score >= seuil → bon lead
    REJECTED = "rejected"          # Score < seuil → poubelle
    NOTIFIED = "notified"          # Notification envoyée


# --- Le modèle Lead : la donnée centrale ---

class Lead(BaseModel):
    """
    Un lead = un prospect potentiel.
    Ce modèle circule entre TOUS les agents.
    """
    id: str = Field(description="UUID unique du lead")
    company_name: str = Field(description="Nom de l'entreprise")
    website: Optional[str] = Field(default=None, description="URL du site web")
    email: Optional[str] = Field(default=None, description="Email de contact")
    phone: Optional[str] = Field(default=None, description="Téléphone")
    source: str = Field(default="manual", description="D'où vient le lead (api, scraping, manual)")
    status: LeadStatus = Field(default=LeadStatus.RECEIVED)
    created_at: datetime = Field(default_factory=datetime.utcnow)

    # Champs remplis par l'agent Enrichment
    industry: Optional[str] = Field(default=None, description="Secteur d'activité")
    employee_count: Optional[int] = Field(default=None, description="Nombre d'employés")
    technologies: list[str] = Field(default_factory=list, description="Stack technique détectée")
    description: Optional[str] = Field(default=None, description="Description de l'entreprise")

    # Champs remplis par l'agent Qualification
    score: Optional[float] = Field(default=None, description="Score 0-100 donné par Gemini")
    qualification_reason: Optional[str] = Field(default=None, description="Explication du score")


# --- Messages inter-agents (Pub/Sub) ---

class AgentMessage(BaseModel):
    """
    Message échangé entre agents via Pub/Sub.
    
    C'est le "protocole" de communication agent-to-agent.
    Chaque message a :
    - un expéditeur (from_agent)
    - un destinataire (to_agent)  
    - une action demandée (action)
    - les données (payload = le lead)
    """
    message_id: str = Field(description="UUID du message")
    from_agent: str = Field(description="Qui envoie : orchestrator, enrichment, qualification, notification")
    to_agent: str = Field(description="Qui reçoit")
    action: str = Field(description="Ce qu'on demande : enrich, qualify, notify")
    lead: Lead = Field(description="Le lead concerné")
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    retry_count: int = Field(default=0, description="Nombre de tentatives (pour la gestion d'erreurs)")


# --- Réponse API standard ---

class APIResponse(BaseModel):
    """Réponse standard de tous les endpoints."""
    success: bool
    message: str
    data: Optional[dict] = None
