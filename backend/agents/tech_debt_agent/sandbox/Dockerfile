# tech-debt-sandbox: donde corre senior-cleanup en modo PR. Sin secretos; la red la pone el host.
# Se construye con:  docker compose -f docker-compose.sandbox.yml --profile build build sandbox
# (el contexto "skill" es tools/skills/senior-cleanup).
FROM node:26.13.1-slim@sha256:abe7e5a82b61a8ef67b315b85497c9e65173387ccf2f4a029248184b8e020be5 AS node

FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && apt-get update && apt-get install -y --no-install-recommends git ca-certificates libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g @anthropic-ai/claude-code@2.1.332 && npm cache clean --force \
    && useradd --uid 10001 --create-home --shell /bin/bash cleanup

COPY --from=skill --chown=cleanup:cleanup . /home/cleanup/.claude/skills/senior-cleanup/
COPY --chmod=755 entrypoint.sh /entrypoint.sh
# CRLF si el repo se sacó en Windows con autocrlf: rompería el shebang
RUN sed -i 's/\r$//' /entrypoint.sh \
    && rm -rf /home/cleanup/.claude/skills/senior-cleanup/scripts/__pycache__

USER cleanup
# /work viene de un montaje con otro dueño; la identidad firma los commits de cada lote
RUN git config --global --add safe.directory /work \
    && git config --global user.name "senior-cleanup" \
    && git config --global user.email "senior-cleanup@users.noreply.github.com"
WORKDIR /work
ENTRYPOINT ["/entrypoint.sh"]
