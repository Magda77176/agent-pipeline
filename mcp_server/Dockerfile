FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shared/ shared/
COPY mcp_server/ mcp_server/
ENV PORT=8080
CMD ["uvicorn", "mcp_server.server:app", "--host", "0.0.0.0", "--port", "8080"]
