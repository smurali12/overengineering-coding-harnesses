FROM node:24-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 ca-certificates && rm -rf /var/lib/apt/lists/*
ARG VERSION
RUN npm install -g "@openai/codex@${VERSION}" && test "$(codex --version)" = "codex-cli ${VERSION}" && \
    exe="$(find "$(npm root -g)/@openai/codex" -type f -path '*/vendor/*/bin/codex' | head -1)" && \
    test -x "$exe" && cp "$exe" /opt/pinned-codex && /opt/pinned-codex --version
WORKDIR /app
CMD ["sleep","infinity"]
