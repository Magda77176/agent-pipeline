"""
Tests du pipeline agent-pipeline.

On teste :
1. Les schémas (validation Pydantic)
2. Les agents individuellement (unit tests)
3. Le pipeline complet (integration test)
"""

import pytest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ============================================================
# Tests des schémas
# ============================================================

class TestSchemas:
    """Vérifie que les schémas Pydantic valident correctement."""

    def test_lead_creation(self):
        from shared.schemas import Lead, LeadStatus
        lead = Lead(id="test-1", company_name="Acme Corp")
        assert lead.id == "test-1"
        assert lead.company_name == "Acme Corp"
        assert lead.status == LeadStatus.RECEIVED
        assert lead.score is None

    def test_lead_with_all_fields(self):
        from shared.schemas import Lead
        lead = Lead(
            id="test-2",
            company_name="L'Oréal",
            website="https://loreal.com",
            email="contact@loreal.com",
            industry="Beauty & Cosmetics",
            employee_count=80000,
            technologies=["React", "Python"],
            score=85.0
        )
        assert lead.employee_count == 80000
        assert "React" in lead.technologies
        assert lead.score == 85.0

    def test_lead_missing_required_field(self):
        from shared.schemas import Lead
        with pytest.raises(Exception):
            Lead(id="test-3")  # company_name manquant

    def test_agent_message(self):
        from shared.schemas import AgentMessage, Lead
        lead = Lead(id="test-4", company_name="Test Corp")
        msg = AgentMessage(
            message_id="msg-1",
            from_agent="orchestrator",
            to_agent="enrichment",
            action="enrich",
            lead=lead
        )
        assert msg.from_agent == "orchestrator"
        assert msg.to_agent == "enrichment"
        assert msg.retry_count == 0

    def test_agent_message_serialization(self):
        """Les messages doivent être sérialisables en JSON (pour Pub/Sub)."""
        from shared.schemas import AgentMessage, Lead
        import json
        
        lead = Lead(id="test-5", company_name="Serialize Corp")
        msg = AgentMessage(
            message_id="msg-2",
            from_agent="orchestrator",
            to_agent="qualification",
            action="qualify",
            lead=lead
        )
        
        # Sérialiser → désérialiser → vérifier
        json_str = json.dumps(msg.model_dump(mode="json"))
        parsed = json.loads(json_str)
        msg2 = AgentMessage(**parsed)
        
        assert msg2.from_agent == "orchestrator"
        assert msg2.lead.company_name == "Serialize Corp"


# ============================================================
# Tests des agents (avec FastAPI TestClient)
# ============================================================

class TestMCPServer:
    """Tests du MCP Tools Server."""

    def test_health(self):
        from fastapi.testclient import TestClient
        from mcp_server.server import app
        
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"

    def test_list_tools(self):
        from fastapi.testclient import TestClient
        from mcp_server.server import app
        
        client = TestClient(app)
        resp = client.get("/tools")
        assert resp.status_code == 200
        tools = resp.json()["tools"]
        assert len(tools) == 3
        tool_names = [t["name"] for t in tools]
        assert "search_company" in tool_names
        assert "analyze_website" in tool_names
        assert "verify_email" in tool_names

    def test_verify_email_valid(self):
        from fastapi.testclient import TestClient
        from mcp_server.server import app
        
        client = TestClient(app)
        resp = client.post("/tools/verify_email", json={"email": "test@google.com"})
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["format_valid"] is True

    def test_verify_email_invalid(self):
        from fastapi.testclient import TestClient
        from mcp_server.server import app
        
        client = TestClient(app)
        resp = client.post("/tools/verify_email", json={"email": "not-an-email"})
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["format_valid"] is False


class TestEnrichmentAgent:
    """Tests de l'agent Enrichment."""

    def test_health(self):
        from fastapi.testclient import TestClient
        from agents.enrichment.main import app
        
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_enrich_basic(self):
        """L'enrichissement retourne toujours un résultat, même sans MCP."""
        from fastapi.testclient import TestClient
        from agents.enrichment.main import app
        
        client = TestClient(app)
        resp = client.post("/enrich", json={
            "id": "test-enrich",
            "company_name": "Test Corp",
        })
        assert resp.status_code == 200
        assert resp.json()["success"] is True


class TestQualificationAgent:
    """Tests de l'agent Qualification."""

    def test_health(self):
        from fastapi.testclient import TestClient
        from agents.qualification.main import app
        
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_fallback_scoring(self):
        """Le scoring fallback fonctionne sans Vertex AI."""
        from agents.qualification.main import _fallback_scoring
        from shared.schemas import Lead
        
        lead = Lead(
            id="test-fallback",
            company_name="Big Tech Co",
            website="https://bigtech.com",
            email="info@bigtech.com",
            industry="Technology",
            technologies=["React", "Python"],
            employee_count=500
        )
        
        result = _fallback_scoring(lead)
        assert result.success is True
        score = result.data["score"]
        assert score >= 60  # Tech + website + email + technos + employees
        assert result.data["priority"] in ["high", "medium", "low"]


class TestNotificationAgent:
    """Tests de l'agent Notification."""

    def test_health(self):
        from fastapi.testclient import TestClient
        from agents.notification.main import app
        
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
