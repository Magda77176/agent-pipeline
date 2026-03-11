# Formation Complète — Agent Pipeline sur GCP

## Ce document

Tu as construit ce projet. Ce doc te permet de répondre à N'IMPORTE QUELLE question technique en entretien. Chaque section = un concept que L'Oréal peut te demander.

---

## 1. ARCHITECTURE MULTI-AGENTS

### Qu'est-ce qu'un agent IA ?

Un agent = un programme qui :
1. Reçoit une tâche
2. Réfléchit (appelle un LLM)
3. Agit (appelle des outils)
4. Retourne un résultat

La différence avec un simple appel API à un LLM : l'agent a des **outils** et peut **décider** lequel utiliser.

### Pourquoi plusieurs agents et pas un seul ?

Un seul agent qui fait tout = un monolithe. Problèmes :
- Si le scoring plante, l'enrichissement plante aussi
- Impossible de scaler indépendamment
- Code spaghetti impossible à maintenir

Plusieurs agents spécialisés = microservices. Avantages :
- Chaque agent fait UNE chose bien
- On peut scaler le scoring sans toucher à l'enrichissement
- On peut remplacer un agent sans toucher aux autres
- Équipes différentes peuvent travailler sur des agents différents

### Notre architecture

```
Client → Orchestrator → Enrichment → MCP Tools
                      → Qualification → Vertex AI (Gemini)
                      → Notification → DLP
```

5 services, chacun dans son container Docker, déployé sur Cloud Run.

### Si on te demande : "Pourquoi pas un seul service ?"

> "Dans un PoC, un monolithe suffit. En production, les agents doivent être indépendants pour le scaling, le monitoring, et la résilience. Si Vertex AI est lent, je ne veux pas que ça bloque les enrichissements. Chaque agent scale indépendamment selon sa charge."

---

## 2. FASTAPI + PYTHON ASYNC

### Pourquoi FastAPI ?

- **Async natif** : gère des centaines de requêtes simultanées sans bloquer
- **Pydantic intégré** : validation automatique des données entrantes
- **Swagger auto** : documentation API générée à partir du code
- **Standard industrie** : utilisé par Netflix, Uber, Microsoft

### async/await — comment ça marche

```python
# SYNC (bloquant) — le serveur attend chaque appel
def process():
    result1 = call_enrichment()    # Attend 2 secondes
    result2 = call_qualification()  # Attend 3 secondes
    # Total : 5 secondes

# ASYNC (non-bloquant) — le serveur fait autre chose en attendant
async def process():
    result1 = await call_enrichment()    # Lance et libère le thread
    result2 = await call_qualification()  # Lance et libère le thread
    # Le serveur peut traiter d'autres requêtes pendant qu'il attend
```

Avec `async`, un seul process Python peut gérer des centaines de connexions simultanées. Sans `async`, il en gère une à la fois.

### Si on te demande : "Pourquoi pas Django / Flask ?"

> "Django est sync par défaut, lourd pour des microservices API. Flask est léger mais n'a pas de validation native. FastAPI combine : async natif, validation Pydantic, et doc Swagger auto. Pour des agents IA qui font beaucoup d'appels HTTP (LLM, tools, bases de données), l'async est indispensable."

---

## 3. PYDANTIC — SCHÉMAS DE MESSAGES

### C'est quoi

Pydantic = bibliothèque Python qui valide les données. Tu définis un modèle, et si les données ne correspondent pas, ça plante immédiatement au lieu de propager des erreurs silencieuses.

### Nos schémas

```python
class Lead(BaseModel):
    id: str                              # Obligatoire
    company_name: str                    # Obligatoire
    website: Optional[str] = None        # Optionnel
    email: Optional[str] = None          # Optionnel
    score: Optional[float] = None        # Rempli par l'agent Qualification
    status: LeadStatus = LeadStatus.RECEIVED  # Enum avec valeur par défaut

class AgentMessage(BaseModel):
    message_id: str
    from_agent: str      # Qui envoie
    to_agent: str        # Qui reçoit
    action: str          # Quoi faire
    lead: Lead           # Les données
    retry_count: int = 0 # Gestion des erreurs
```

### Pourquoi c'est crucial

1. **Validation** : si un agent envoie `score: "abc"` au lieu d'un float → erreur immédiate
2. **Documentation** : FastAPI génère le Swagger depuis ces modèles
3. **Sérialisation** : `model.model_dump(mode="json")` → JSON pour Pub/Sub
4. **Contrat** : tous les agents parlent le même langage

### Si on te demande : "Comment vous gérez l'évolution des schémas ?"

> "Les champs optionnels avec valeurs par défaut permettent l'évolution rétrocompatible. Si j'ajoute un nouveau champ `phone: Optional[str] = None`, les anciens messages sans ce champ sont toujours valides. Pour les breaking changes, je versionne l'API (/v1/leads, /v2/leads)."

---

## 4. MCP SERVER (Model Context Protocol)

### C'est quoi MCP

Standard créé par Anthropic. Un MCP Server expose des **tools** (outils) que n'importe quel LLM peut appeler. C'est comme une API, mais avec un protocole standard pour que les agents IA découvrent et utilisent les outils automatiquement.

### Pourquoi un serveur de tools séparé ?

Sans MCP : chaque agent code ses propres intégrations.
- L'agent Enrichment code l'appel à Societe.com
- L'agent Qualification code AUSSI l'appel à Societe.com
- Duplication, maintenance double

Avec MCP : un seul serveur centralise les outils.
- L'agent appelle `POST /tools/search_company`
- Le MCP Server gère l'intégration
- Un seul endroit à maintenir

### Nos 3 tools

```
GET /tools              → Liste tous les tools disponibles
POST /tools/search_company   → Recherche info entreprise
POST /tools/analyze_website  → Analyse site web (technos, titre)
POST /tools/verify_email     → Vérifie validité email
```

### Le endpoint de découverte

```json
GET /tools
{
  "tools": [
    {
      "name": "search_company",
      "description": "Recherche des informations sur une entreprise",
      "endpoint": "/tools/search_company",
      "parameters": { "type": "object", "properties": { "query": { "type": "string" } } }
    }
  ]
}
```

L'agent appelle `/tools` pour savoir quels outils existent, puis appelle le tool qu'il veut. C'est le même principe que le function calling d'OpenAI/Anthropic, mais côté serveur.

### Si on te demande : "Quelle est la différence entre MCP et une API REST classique ?"

> "Fonctionnellement, un MCP Server EST une API REST. La différence est le protocole : MCP standardise la façon dont les agents découvrent et appellent les tools. Le endpoint /tools liste les outils avec leurs schémas, ce qui permet à n'importe quel agent compatible MCP de les utiliser sans configuration manuelle. C'est comme Swagger mais optimisé pour les LLMs."

---

## 5. VERTEX AI — APPELS DE MODÈLES

### C'est quoi Vertex AI

La plateforme IA de Google Cloud. Elle donne accès à :
- **Gemini** (modèles Google)
- **Claude** (Anthropic) — oui, via Vertex aussi
- **Llama, Mistral** (open source)
- **Tes propres modèles** (fine-tuned)

Tout via la même API, le même billing, les mêmes guardrails.

### Comment on l'utilise

```python
import vertexai
from vertexai.generative_models import GenerativeModel

# 1. Initialiser (une seule fois au démarrage)
vertexai.init(project="jarvis-v2-488311", location="us-central1")

# 2. Charger le modèle
model = GenerativeModel("gemini-2.0-flash-001")

# 3. Appeler
response = model.generate_content("Analyse ce lead et donne un score")
print(response.text)  # → '{"score": 85, "reason": "..."}'
```

### Les credentials

Vertex AI utilise les **Application Default Credentials (ADC)** :
- En local : `gcloud auth application-default login` crée un fichier JSON dans `~/.config/gcloud/`
- Sur Cloud Run : les credentials sont automatiques (le service account du projet)
- Pas de clé API, pas de token à gérer manuellement

### Notre utilisation : scoring de leads

```python
prompt = f"""Tu es un expert en qualification de leads B2B.
Analyse ce lead et donne un score de 0 à 100 :
- Entreprise : {lead.company_name}
- Secteur : {lead.industry}
- Technologies : {lead.technologies}
Réponds en JSON : {{"score": <0-100>, "reason": "<explication>"}}"""

response = model.generate_content(prompt)
result = json.loads(response.text)
# result = {"score": 85, "reason": "Secteur tech, site moderne..."}
```

### SafetySettings (guardrails natifs)

```python
from vertexai.generative_models import SafetySetting, HarmCategory, HarmBlockThreshold

model = GenerativeModel(
    "gemini-2.0-flash-001",
    safety_settings=[
        SafetySetting(
            category=HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            threshold=HarmBlockThreshold.BLOCK_LOW_AND_ABOVE
        ),
    ]
)
```

Si le modèle génère du contenu dangereux → bloqué automatiquement. Pas besoin de post-processing.

### Fallback

Si Vertex AI est down ou plante, notre agent bascule automatiquement en **scoring rule-based** :

```python
if gemini_model:
    # Appeler Gemini
else:
    # Scoring basé sur des règles (site web = +15, email = +10, etc.)
```

Résultat moins précis mais le pipeline ne s'arrête jamais.

### Si on te demande : "Pourquoi Gemini et pas GPT-4 ?"

> "Sur Vertex AI, Gemini est le modèle natif — latence minimale, pas de surcoût réseau. Gemini 2.0 Flash est quasi gratuit (15 req/min free tier) et suffisant pour du scoring de leads. Si le use case nécessite un modèle plus puissant, Vertex AI donne aussi accès à Claude et aux modèles open source, sans changer l'infrastructure."

---

## 6. COMMUNICATION AGENT-TO-AGENT

### Les deux patterns

**Pattern 1 : RPC (synchrone)**
- Agent A appelle Agent B en HTTP POST
- Agent A attend la réponse
- Simple, prévisible

```python
# L'orchestrateur appelle l'enrichissement
resp = await client.post(f"{ENRICHMENT_URL}/enrich", json=lead.model_dump())
enriched_data = resp.json()
```

**Pattern 2 : Event-based (asynchrone via Pub/Sub)**
- Agent A publie un message sur un topic
- Agent B écoute et traite quand il peut
- Découplé, résilient

```python
# L'orchestrateur publie un message
publisher.publish(topic_path, data=json.dumps(message).encode())
# L'enrichissement écoute et traite quand il reçoit
```

### Quand utiliser quoi

| Critère | RPC (sync) | Pub/Sub (async) |
|---------|-----------|-----------------|
| Le client attend la réponse | ✅ Oui | ❌ Non |
| Un agent est down | ❌ Erreur | ✅ Message attend dans la queue |
| Besoin de retry auto | ❌ À coder | ✅ Natif |
| Latence | Basse | Plus élevée |
| Complexité | Simple | Plus complexe |
| Scalabilité | Limitée | Haute |

### Notre implémentation

- `POST /leads` → mode RPC (synchrone, le client attend le résultat)
- `POST /leads/async` → mode Pub/Sub (le client reçoit un ID, le traitement est asynchrone)

### Pub/Sub — détails

```
Topic : "agent-messages" (un seul topic pour tous les messages)
Subscriptions :
  - enrichment-sub → l'agent Enrichment écoute
  - qualification-sub → l'agent Qualification écoute
  - notification-sub → l'agent Notification écoute
```

Chaque message a des **attributs** (from_agent, to_agent, action) qui permettent de filtrer.

### Si on te demande : "Comment vous gérez les erreurs dans la communication inter-agents ?"

> "En mode RPC, si un agent ne répond pas dans les 30 secondes, l'orchestrateur catch l'erreur et continue le pipeline sans cette étape. En mode Pub/Sub, si le traitement échoue, le message est nack et Pub/Sub le re-livre automatiquement (backoff exponentiel, jusqu'à 7 jours). On a aussi un retry_count dans le schéma de message pour limiter les tentatives."

---

## 7. CLOUD RUN — DÉPLOIEMENT SERVERLESS

### C'est quoi

Cloud Run = Docker serverless. Tu push un container, Google le run. Pas de serveur à gérer.

### Comment ça marche

1. Tu as un `Dockerfile`
2. Tu fais `gcloud run deploy --source .`
3. Google Cloud Build construit l'image Docker
4. L'image est stockée dans Artifact Registry
5. Cloud Run lance le container
6. Tu reçois une URL HTTPS avec SSL automatique

### Scaling automatique

- **0 instance** quand personne n'appelle (coût = $0)
- **Scale up** automatiquement quand les requêtes arrivent
- **Max instances** configurable (on a mis 3)
- **Cold start** : ~2-5 secondes pour la première requête

### Nos 5 services

```
mcp-tools      → https://mcp-tools-794000877968.us-central1.run.app
enrichment     → https://enrichment-794000877968.us-central1.run.app
qualification  → https://qualification-794000877968.us-central1.run.app
notification   → https://notification-794000877968.us-central1.run.app
orchestrator   → https://orchestrator-794000877968.us-central1.run.app
```

### Variables d'environnement

Chaque service connaît les URLs des autres via des env vars :

```bash
gcloud run deploy orchestrator \
  --set-env-vars "ENRICHMENT_URL=https://enrichment-*.run.app,
                  QUALIFICATION_URL=https://qualification-*.run.app,
                  NOTIFICATION_URL=https://notification-*.run.app,
                  MCP_TOOLS_URL=https://mcp-tools-*.run.app"
```

### Si on te demande : "Comment vous gérez l'authentification service-to-service ?"

> "En démo, les services sont publics (--allow-unauthenticated). En production, chaque service a un service account IAM. Pour les appels inter-services, Cloud Run génère automatiquement un token OIDC via le metadata server. L'agent appelant ajoute un header Authorization: Bearer <token> et le service appelé vérifie le token via IAM. Zéro secret à gérer."

---

## 8. OBSERVABILITÉ — OPENTELEMETRY

### C'est quoi

OpenTelemetry = standard pour tracer ce qui se passe dans ton système. Chaque action crée un **span** (segment de temps). Les spans s'emboîtent pour former une **trace**.

### Notre implémentation

```python
from opentelemetry import trace

tracer = trace.get_tracer("agent-pipeline.orchestrator")

# Créer un span
with tracer.start_as_current_span("process_lead") as span:
    span.set_attribute("lead.id", "lead-001")
    span.set_attribute("lead.company", "L'Oréal")
    
    # Span enfant
    with tracer.start_as_current_span("call_enrichment"):
        result = await call_enrichment(lead)
```

### Ce que ça produit (trace complète)

```
orchestrator.process_lead (850ms)
  ├── step.enrichment (400ms)
  │     ├── call_tool.search_company (150ms)
  │     ├── call_tool.analyze_website (200ms)
  │     └── call_tool.verify_email (50ms)
  ├── step.qualification (350ms)
  │     └── vertex_ai.generate (320ms)
  └── step.notification (100ms)
        └── dlp.inspect_content (80ms)
```

Tu vois exactement : quel agent a pris combien de temps, où ça a bloqué, où c'est lent.

### En local vs en prod

- **Local** : les traces s'affichent dans la console (ConsoleSpanExporter)
- **Prod** : les traces vont dans Google Cloud Trace (CloudTraceSpanExporter)
- Le switch est automatique via une variable d'environnement

### Si on te demande : "Comment vous debuggez un problème en production ?"

> "Chaque requête génère un trace ID unique qui se propage à travers tous les agents. Si un lead échoue, je cherche son trace ID dans Cloud Trace et je vois exactement quel agent a planté, à quelle étape, avec les attributs (lead.id, lead.company, error message). En complément, Cloud Logging capture tous les logs structurés des agents."

---

## 9. GUARDRAILS — DLP + SAFETY

### DLP (Data Loss Prevention)

Scanne du texte pour détecter des données sensibles AVANT de les envoyer.

```python
from google.cloud import dlp_v2

dlp = dlp_v2.DlpServiceClient()

response = dlp.inspect_content(
    request={
        "parent": f"projects/{PROJECT_ID}/locations/global",
        "item": {"value": "Mon numéro est 06 12 34 56 78"},
        "inspect_config": {
            "info_types": [
                {"name": "PHONE_NUMBER"},
                {"name": "EMAIL_ADDRESS"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "FRANCE_NIR"},       # Numéro de sécu
                {"name": "IBAN_CODE"},
            ],
            "min_likelihood": "LIKELY",
        }
    }
)

# response.result.findings = [{type: PHONE_NUMBER, quote: "06 12 34 56 78"}]
```

### Notre utilisation

L'agent Notification scanne CHAQUE message avant envoi :
1. Construire le message de notification
2. Scanner avec DLP
3. Si clean → envoyer
4. Si données sensibles détectées → **BLOQUER** + alerter

### Safety Settings Vertex AI

Les guardrails du LLM lui-même :

```python
SafetySetting(
    category=HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
    threshold=HarmBlockThreshold.BLOCK_LOW_AND_ABOVE
)
```

Si Gemini essaie de générer du contenu dangereux → bloqué au niveau du modèle, avant même que le code ne reçoive la réponse.

### Si on te demande : "Comment vous empêchez un agent de leaker des données internes ?"

> "Trois couches de protection : 1) Les agents n'ont accès qu'aux tools MCP qu'on expose explicitement — pas d'accès direct aux bases de données. 2) DLP scanne tous les outputs avant envoi externe — si un numéro de CB ou un IBAN apparaît, c'est bloqué. 3) IAM : chaque service a un service account avec le minimum de permissions nécessaires (principe du moindre privilège)."

---

## 10. CI/CD — GITHUB ACTIONS

### Le pipeline

```
Push sur main
  → Job 1 : Tests (pytest, 14 tests)
  → Job 2 : Deploy (si tests OK)
       → Auth GCP
       → Deploy MCP Tools
       → Deploy Enrichment
       → Deploy Qualification
       → Deploy Notification
       → Deploy Orchestrator
       → Smoke Test (health checks + test pipeline)
```

### Pourquoi dans cet ordre

MCP Tools d'abord → les autres agents en dépendent.
Orchestrateur en dernier → il a besoin des URLs des autres agents.

### Le smoke test

Après déploiement, on vérifie que tout marche :
1. Health check sur les 5 services
2. Envoi d'un lead test dans le pipeline
3. Vérification que la réponse est `success: true`

Si le smoke test échoue → le déploiement est marqué comme failed.

### Si on te demande : "Comment vous faites un rollback ?"

> "Cloud Run garde l'historique des revisions. Un rollback = une commande : `gcloud run services update-traffic orchestrator --to-revisions=orchestrator-00001=100`. Ça reroute 100% du traffic vers la version précédente en quelques secondes."

---

## 11. PUB/SUB — DÉTAILS TECHNIQUES

### Concepts

- **Topic** : un canal de messages (comme une boîte aux lettres)
- **Subscription** : un abonnement à un topic (chaque subscriber a le sien)
- **Message** : les données + des attributs de filtrage
- **Ack** : "j'ai bien traité le message" → Pub/Sub le supprime
- **Nack** : "j'ai échoué" → Pub/Sub re-livre plus tard

### Notre configuration

```
Topic : agent-messages
  ├── Subscription : enrichment-sub (écoute par l'agent Enrichment)
  ├── Subscription : qualification-sub (écoute par l'agent Qualification)
  └── Subscription : notification-sub (écoute par l'agent Notification)
```

### Garanties

- **At-least-once delivery** : chaque message est livré au moins une fois (peut être livré 2 fois si ack timeout)
- **Ack deadline** : 60 secondes pour traiter le message
- **Retention** : 7 jours si le subscriber est down
- **Ordering** : pas garanti par défaut (possible avec ordering key)

### Si on te demande : "Comment vous gérez les messages dupliqués ?"

> "Pub/Sub garantit at-least-once, pas exactly-once. Pour gérer les doublons, chaque AgentMessage a un message_id unique. L'agent vérifie si ce message_id a déjà été traité (idempotency check via Firestore). Si oui, il ack sans re-traiter."

---

## 12. QUESTIONS PIÈGES PROBABLES

### "Quelle est la latence du pipeline ?"

> "En mode RPC synchrone : ~3-5 secondes end-to-end (dont ~2s pour Gemini). L'enrichissement prend ~1s (3 appels MCP en séquence — en prod je les ferais en parallèle avec asyncio.gather). Le DLP scan prend ~100ms."

### "Comment vous testez ?"

> "3 niveaux : 1) Tests unitaires Pydantic (validation des schémas). 2) Tests d'intégration avec FastAPI TestClient (chaque agent isolément). 3) Smoke test post-deploy (pipeline complet en prod). 14 tests au total, lancés automatiquement sur chaque push."

### "Comment vous monitorez en production ?"

> "OpenTelemetry envoie les traces à Cloud Trace. Les logs structurés vont dans Cloud Logging. Je peux créer des alertes sur : latence > 10s, taux d'erreur > 5%, scoring fallback activé (= Vertex AI down), DLP blocking rate > 0 (= un agent essaie de leaker des données)."

### "Comment vous gérez les secrets ?"

> "Pas de clés en dur dans le code. En local : Application Default Credentials via gcloud CLI. Sur Cloud Run : service account automatique. En prod L'Oréal : Secret Manager pour les API keys, accédé via la lib google-cloud-secret-manager. Les secrets sont montés comme variables d'environnement au démarrage du container."

### "Si Vertex AI est down, que se passe-t-il ?"

> "Le scoring bascule automatiquement en mode fallback rule-based. Le pipeline continue de tourner. Les leads sont scorés avec des règles simples (site web = +15, email vérifié = +10, secteur tech = +20). Moins précis mais le business ne s'arrête pas. L'alerte monitoring notifie l'équipe pour investigation."

### "Comment vous ajoutez un nouvel agent ?"

> "1) Créer un nouveau dossier agents/mon-agent/ avec main.py (FastAPI). 2) Définir les schémas d'input/output dans shared/schemas.py. 3) Ajouter un Dockerfile. 4) Deployer sur Cloud Run. 5) Mettre à jour l'orchestrateur pour router vers le nouvel agent. 6) Ajouter la subscription Pub/Sub. Temps estimé : 2-3 heures."

### "Quelle est la différence entre votre stack custom et LangChain/LangGraph ?"

> "LangChain fournit des abstractions génériques (chains, agents, tools). Ma stack est plus spécialisée : chaque agent est un microservice indépendant avec son propre container, ses propres tests, son propre scaling. LangChain c'est du glue code Python dans un seul process. Ma stack c'est du distributed systems. Pour un PoC, LangChain est plus rapide. Pour la production, une architecture microservices est plus robuste, plus observable, et plus facile à maintenir par une équipe."

### "Pourquoi Python et pas Go/Rust pour les agents ?"

> "L'écosystème IA est en Python : Vertex AI SDK, LangChain, OpenAI, Anthropic — tous ont leur SDK principal en Python. Go/Rust seraient plus performants pour le networking, mais le bottleneck d'un agent IA c'est l'appel LLM (2-5 secondes), pas le code Python (< 10ms). Async Python avec FastAPI donne des performances suffisantes pour 99% des use cases agents."

---

## 13. CE QUE TU PEUX DIRE EN ENTRETIEN

### Phrase d'accroche

> "J'ai un système multi-agents en production avec 15 agents spécialisés qui tournent 24/7. Pour ce projet démo, j'ai reproduit l'architecture sur GCP avec Vertex AI, MCP Servers, Cloud Run, et Pub/Sub — tout ce que vous demandez dans la fiche de poste. Le code est open source sur GitHub, les services sont live, et les tests passent."

### Montrer le repo

https://github.com/Magda77176/agent-pipeline

### Montrer un appel live

```bash
curl -X POST https://orchestrator-794000877968.us-central1.run.app/leads \
  -H "Content-Type: application/json" \
  -d '{"id":"demo","company_name":"L Oreal","website":"https://loreal.com","email":"contact@loreal.com"}'
```

→ Réponse en ~3 secondes avec score Gemini 85/100.

### Les chiffres à retenir

- 5 services Cloud Run
- 14 tests automatisés
- 3 tools MCP
- Score Gemini : 85/100 sur le lead L'Oréal test
- Latence pipeline : ~3-5 secondes
- Coût : $0 (free tier)
- Temps de construction : 1 jour
