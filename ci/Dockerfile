FROM node:22-bookworm-slim AS node
FROM python:3.13-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && apt-get update && apt-get install -y --no-install-recommends chromium git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt /opt/test/backend/requirements.txt
COPY ci/requirements.txt /opt/test/ci/requirements.txt
RUN pip install --no-cache-dir -r /opt/test/ci/requirements.txt && useradd -m tester
USER tester
ENV FLEET_CHROMIUM_EXECUTABLE=/usr/bin/chromium
WORKDIR /home/tester
