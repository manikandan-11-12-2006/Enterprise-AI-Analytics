# Render-ready all-in-one backend image: FastAPI (Python 3.10) + Cube Core (Node 22)
FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Install system dependencies and Node.js 22.x
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    gnupg \
  && mkdir -p /etc/apt/keyrings \
  && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
  && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main" > /etc/apt/sources.list.d/nodesource.list \
  && apt-get update && apt-get install -y --no-install-recommends nodejs \
  && apt-get purge -y --auto-remove gnupg \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1. Install Python dependencies
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# 2. Install Cube Core Node dependencies
COPY cube_core/package.json cube_core/package-lock.json /app/cube_core/
RUN cd /app/cube_core && npm ci --omit=dev

# 3. Build React + Vite Frontend (served by FastAPI on the same origin)
COPY frontend/package.json frontend/package-lock.json /app/frontend/
RUN cd /app/frontend && npm ci
COPY frontend /app/frontend
RUN cd /app/frontend && npm run build && rm -rf /app/frontend/node_modules

# 4. Copy backend, agent, ontology data, and Cube Core models/scripts
COPY backend /app/backend
COPY enterprise_analytics_agent /app/enterprise_analytics_agent
COPY data /app/data
COPY cube_core/cube.js /app/cube_core/cube.js
COPY cube_core/model /app/cube_core/model
COPY cube_core/scripts /app/cube_core/scripts
COPY start.sh /app/start.sh

# Normalize line endings (in case edited on Windows) and make start.sh executable
RUN sed -i 's/\r$//' /app/start.sh && chmod +x /app/start.sh

EXPOSE 8000

CMD ["/app/start.sh"]
