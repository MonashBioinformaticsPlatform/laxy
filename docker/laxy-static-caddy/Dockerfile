#
# Builds the web frontend and serves it with Caddy, which also reverse-proxies the API
# and obtains its own TLS certificates. The Django admin static files come from a
# pre-built laxy:latest image.
#

FROM node:24.22.1 AS frontend_build
ARG GIT_COMMIT=unspecified
ARG LAXY_FRONTEND_URL=http://localhost:8002
ARG LAXY_FRONTEND_API_URL=http://localhost:8001
ARG LAXY_FRONTEND_GOOGLE_OAUTH_CLIENT_ID=""
ARG LAXY_ENV=prod

ENV LAXY_VERSION=$GIT_COMMIT
ENV LAXY_FRONTEND_URL=$LAXY_FRONTEND_URL
ENV LAXY_FRONTEND_API_URL=$LAXY_FRONTEND_API_URL
ENV LAXY_FRONTEND_GOOGLE_OAUTH_CLIENT_ID=$LAXY_FRONTEND_GOOGLE_OAUTH_CLIENT_ID
ENV LAXY_ENV=$LAXY_ENV

ADD laxy_frontend /app/laxy_frontend
WORKDIR /app/laxy_frontend

RUN rm -rf node_modules && \
    rm -rf dist && \
    touch ../.env && \
    npm install --legacy-peer-deps && \
    npm run build:$LAXY_ENV

FROM caddy:2.11.9-builder-alpine AS caddy_build
ARG CADDY_WAF_VERSION=v0.4.19
# A file capability on the binary stops it starting under cap_drop ALL. Docker already
# lets non-root processes bind ports below 1024 inside the container.
ENV XCADDY_SETCAP=0
# Patched so the per-request log line doesn't record ?access_token= values (and sensitive
# values keep a short prefix for debugging). The patch is here to meet AGPL-3.0 source terms.
COPY docker/laxy-static-caddy/caddy-waf-redact-uri.patch /tmp/
RUN apk add --no-cache jq patch && \
    dir=$(go mod download -json github.com/fabriziosalmi/caddy-waf@${CADDY_WAF_VERSION} | jq -r .Dir) && \
    cp -r "$dir" /src-caddy-waf && chmod -R u+w /src-caddy-waf && \
    patch -d /src-caddy-waf -p1 </tmp/caddy-waf-redact-uri.patch && \
    xcaddy build --with github.com/fabriziosalmi/caddy-waf=/src-caddy-waf --output /usr/bin/caddy
# The curated rules plus the per-category bundles, all set to log only so we can learn
# what normal traffic matches before blocking anything. Response-phase rules are left
# out because they make the WAF hold response bodies in memory.
RUN src=/src-caddy-waf && \
    mkdir -p /etc/caddy/waf && \
    jq -s 'add | unique_by(.id) | map(select(.phase <= 2) | .action = "log")' \
        $src/rules.json $src/rules/*.json >/etc/caddy/waf/rules.json && \
    jq length /etc/caddy/waf/rules.json

FROM caddy:2.11.9-alpine
ARG GIT_COMMIT=unspecified
LABEL git_commit=$GIT_COMMIT

# Alpine ca-certificates before 20261020-r0 still trusts the compromised
# eMudhra intermediates. Upgrade at build time so a stale base tag is not enough.
RUN apk add --no-cache --upgrade ca-certificates

COPY --from=caddy_build /usr/bin/caddy /usr/bin/caddy
COPY --from=caddy_build /etc/caddy/waf/ /etc/caddy/waf/
COPY docker/laxy-static-caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=frontend_build /app/laxy_frontend/dist/ /srv/frontend/
# collectstatic already ran in the laxy (django) image build
COPY --from=laxy:latest /usr/share/nginx/html/backend_static /srv/frontend/backend_static

# Certificates, the ACME account and logs live under /data, which must be a persistent volume
RUN mkdir -p /data/logs && chown -R 1000:1000 /data /config
USER 1000:1000

RUN LAXY_FRONTEND_URL=https://laxy.example LAXY_FRONTEND_API_URL=https://api.laxy.example \
    caddy validate --config /etc/caddy/Caddyfile && \
    rm -f /data/logs/*
