# syntax=docker/dockerfile:1
FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS frontend
WORKDIR /frontend
COPY frontend/package*.json ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi && \
    npm ci --ignore-scripts --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.13.18-slim AS runtime

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATABASE_PATH=/data/bot.db
WORKDIR /app
COPY web/requirements.txt .
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi && \
    python -m pip install --no-cache-dir --require-hashes -r requirements.txt && python -m pip check

RUN useradd --system --uid 10001 bot && mkdir /data && chown bot /data
COPY web/app ./app
COPY web/config/storage.py ./config/storage.py
COPY web/bot.py .
COPY --from=frontend /frontend/dist /frontend/dist
RUN chmod -R a+rX /app /frontend/dist
USER bot

ARG APP_VERSION=0.0.0-local
ENV APP_VERSION=${APP_VERSION}
LABEL org.opencontainers.image.version=${APP_VERSION}

FROM runtime AS tests
COPY --chown=bot web/tests ./tests
CMD ["python", "-m", "unittest", "discover", "-v"]

FROM runtime AS production
ARG VCS_REF=local
LABEL org.opencontainers.image.url="https://github.com/stqpro/mroyabot" \
      org.opencontainers.image.revision=${VCS_REF}
CMD ["python", "bot.py"]
