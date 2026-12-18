FROM python:3.13-slim
ARG MCP_VERSION
RUN pip install --no-cache-dir "mcp==${MCP_VERSION}" uvicorn
WORKDIR /app
COPY server_v1.py server_v2.py ./
ARG SERVER=server_v2
ENV SERVER=${SERVER}
CMD ["sh", "-c", "uvicorn ${SERVER}:app --host 0.0.0.0 --port 8000 --log-level warning"]
