# Architecture — Agent Pipeline

## Vue d'ensemble

Système multi-agents de qualification de leads déployé sur Google Cloud Platform.
5 microservices indépendants communiquant via HTTP (RPC) et Pub/Sub (événements).

```
                          ┌─────────────────┐
                          │   Client HTTP    │
                          └────────┬────────┘
                                   │ POST /leads
                                   ▼
                    ┌──────────────────────────────┐
                    │    ORCHESTRATOR (Cloud Run)   │
                    │    Route + coordonne           │
                    └──┬──────────┬──────────┬──────┘
                       │          │          │
              ┌────────▼───┐ ┌───▼────────┐ ┌▼───────────────┐
              │ ENRICHMENT │ │QUALIFICATION│ │  NOTIFICATION  │
              │ (Cloud Run)│ │ (Cloud Run) │ │  (Cloud Run)   │
              └─────┬──────┘ └─────┬──────┘ └────────────────┘
                    │              │
              ┌─────▼──────┐ ┌────▼─────────┐
              │ MCP TOOLS  │ │  VERTEX AI   │
              │ (Cloud Run)│ │  (Gemini)    │
              └────────────┘ └──────────────┘
```

## Services

| Service | Port local | Cloud Run URL | Rôle |
|---------|-----------|---------------|------|
| Orchestrator | 8000 | orchestrator-*.run.app | Point d'entrée, routing |
| MCP Tools | 8001 | mcp-tools-*.run.app | Outils partagés (3 tools) |
| Enrichment | 8002 | enrichment-*.run.app | Enrichit les leads via MCP |
| Qualification | 8003 | qualification-*.run.app | Score via Vertex AI Gemini |
| Notification | 8004 | notification-*.run.app | Notifie + DLP scan |

## Flux de données

### Mode synchrone (RPC)
```
1. Client POST /leads {company_name, website, email}
2. Orchestrator → POST enrichment/enrich
   2a. Enrichment → POST mcp-tools/tools/search_company
   2b. Enrichment → POST mcp-tools/tools/analyze_website
   2c. Enrichment → POST mcp-tools/tools/verify_email
   2d. Enrichment → retourne {industry, technologies, description}
3. Orchestrator → POST qualification/qualify
   3a. Qualification → vertexai.generate_content(prompt + lead data)
   3b. Qualification → retourne {score, reason, priority}
4. Si score >= 60 : Orchestrator → POST notification/notify
   4a. Notification → DLP scan du message
   4b. Si clean → envoie notification
   4c. Si données sensibles → BLOQUE
5. Orchestrator → retourne le lead final au client
```

### Mode asynchrone (Pub/Sub)
```
1. Client POST /leads/async
2. Orchestrator → publie sur topic "agent-messages"
3. Worker Enrichment écoute "enrichment-sub" → traite → publie résultat
4. Worker Qualification écoute "qualification-sub" → traite → publie résultat
5. Worker Notification écoute "notification-sub" → envoie
```

## Schémas de messages

### Lead (donnée centrale)
```json
{
  "id": "uuid",
  "company_name": "string (required)",
  "website": "string | null",
  "email": "string | null",
  "source": "string",
  "status": "received|enriching|enriched|qualifying|qualified|rejected|notified",
  "industry": "string | null",
  "employee_count": "int | null",
  "technologies": ["string"],
  "score": "float | null",
  "qualification_reason": "string | null"
}
```

### AgentMessage (communication inter-agents)
```json
{
  "message_id": "uuid",
  "from_agent": "orchestrator|enrichment|qualification|notification",
  "to_agent": "orchestrator|enrichment|qualification|notification",
  "action": "enrich|qualify|notify",
  "lead": { Lead },
  "timestamp": "ISO 8601",
  "retry_count": 0
}
```

## Stack technique

| Composant | Technologie | Justification |
|-----------|-------------|---------------|
| Framework API | FastAPI (Python) | Async natif, auto-doc Swagger, validation Pydantic |
| Modèle IA | Gemini 2.0 Flash via Vertex AI | Gratuit tier, rapide, multilingue |
| Messaging | Google Cloud Pub/Sub | Découplé, retry auto, scalable |
| Conteneurisation | Docker + Cloud Run | Serverless, auto-scale, zero infra |
| Observabilité | OpenTelemetry → Cloud Trace | Standard industrie, traces distribuées |
| Sécurité données | Cloud DLP API | Détection IBAN, CB, NIR, téléphone |
| Guardrails IA | Vertex AI SafetySettings | Filtrage contenu dangereux natif |
| Schémas | Pydantic v2 | Validation, sérialisation JSON, doc auto |
| Tests | pytest + FastAPI TestClient | 14 tests unitaires + intégration |
| CI/CD | GitHub Actions | Build → Test → Deploy automatique |

## Sécurité

### Authentification
- Cloud Run : `--allow-unauthenticated` pour la démo
- Prod : IAM + service-to-service auth via tokens OIDC

### Guardrails IA
- Vertex AI SafetySettings : BLOCK_LOW_AND_ABOVE pour contenu dangereux
- DLP scan sur tous les outputs avant envoi externe
- Fallback rule-based si Vertex AI indisponible

### Secrets
- Application Default Credentials (pas de clés JSON en dur)
- En prod : Secret Manager pour les API keys

## Observabilité

### Traces (OpenTelemetry)
Chaque agent crée des spans nommés :
```
orchestrator.process_lead
  ├── step.enrichment
  │     ├── call_tool.search_company
  │     ├── call_tool.analyze_website
  │     └── call_tool.verify_email
  ├── step.qualification
  │     └── vertex_ai.generate
  └── step.notification
        └── dlp.inspect_content
```

### Logs
Format structuré : `{timestamp} [{agent_name}] {level}: {message}`

### Métriques clés
- Latence pipeline end-to-end
- Score moyen des leads
- Taux de qualification (qualified / total)
- Taux de blocage DLP
- Erreurs Vertex AI / fallback rate

## Runbook opérationnel

### Démarrage local
```bash
cd projects/agent-pipeline
python3 -m uvicorn mcp_server.server:app --port 8001 &
python3 -m uvicorn agents.enrichment.main:app --port 8002 &
python3 -m uvicorn agents.qualification.main:app --port 8003 &
python3 -m uvicorn agents.notification.main:app --port 8004 &
python3 -m uvicorn agents.orchestrator.main:app --port 8000 &
```

### Test
```bash
curl -X POST http://localhost:8000/leads \
  -H "Content-Type: application/json" \
  -d '{"id":"test","company_name":"Acme","website":"https://acme.com","email":"info@acme.com"}'
```

### Déploiement
```bash
gcloud run deploy <service> --source . --region us-central1 --project jarvis-v2-488311
```

### Rollback
```bash
gcloud run services update-traffic <service> --to-revisions=<previous-revision>=100
```

### Incident : Vertex AI down
Le scoring bascule automatiquement en mode fallback (rule-based).
Vérifier dans les logs : "Scoring rule-based (Vertex AI non disponible)"
Action : vérifier le statut Vertex AI sur https://status.cloud.google.com/
