# Agent Pipeline — Multi-Agent System on GCP

Système multi-agents de qualification de leads déployé sur Google Cloud.
Projet de démonstration couvrant : Vertex AI, MCP Servers, Cloud Run, Pub/Sub, OpenTelemetry, DLP.

## Architecture

```
Orchestrator Agent (Cloud Run)
  ├── Enrichment Agent (Cloud Run) → MCP Tools Server
  ├── Qualification Agent (Cloud Run) → Vertex AI (Gemini)
  └── Notification Agent (Cloud Run) → Email/Webhook
  
Pub/Sub : communication event-based entre agents
Firestore : état des leads
OpenTelemetry → Cloud Logging/Monitoring
DLP API : filtrage données sensibles
```

## Stack
- Python 3.12 + FastAPI + async
- Google Cloud Run (serverless containers)
- Vertex AI (Gemini 2.0 Flash)
- MCP Protocol (Model Context Protocol)
- Pub/Sub (agent-to-agent messaging)
- OpenTelemetry (traces + metrics)
- DLP API (guardrails)

## Deploy
```bash
gcloud run deploy orchestrator --source agents/orchestrator/
gcloud run deploy enrichment --source agents/enrichment/
gcloud run deploy qualification --source agents/qualification/
gcloud run deploy mcp-tools --source mcp_server/
```
