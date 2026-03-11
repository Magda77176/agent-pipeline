# Dockerfile — Agent Orchestrateur
# Cloud Run lance ce container et route le traffic HTTP vers le port 8080

FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Code partagé
COPY shared/ shared/

# Code de l'agent
COPY agents/orchestrator/ agents/orchestrator/

# Cloud Run utilise la variable PORT (8080 par défaut)
ENV PORT=8080

# Commande de démarrage
# uvicorn = le serveur ASGI qui fait tourner FastAPI
CMD ["uvicorn", "agents.orchestrator.main:app", "--host", "0.0.0.0", "--port", "8080"]
