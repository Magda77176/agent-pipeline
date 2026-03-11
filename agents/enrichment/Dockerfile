FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shared/ shared/
COPY agents/enrichment/ agents/enrichment/
ENV PORT=8080
CMD ["uvicorn", "agents.enrichment.main:app", "--host", "0.0.0.0", "--port", "8080"]
