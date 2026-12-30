FROM node:22-alpine AS deps
WORKDIR /app
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
COPY apps/web/scripts/copy-pdf-worker.mjs ./scripts/copy-pdf-worker.mjs
# Activate the packageManager pin before install so Corepack cannot float to latest pnpm.
RUN corepack prepare --activate && pnpm install --frozen-lockfile

FROM node:22-alpine AS build
WORKDIR /app
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
COPY --from=deps /app/node_modules ./node_modules
COPY apps/web/ .
COPY CHANGELOG.md ./CHANGELOG.md
RUN corepack prepare --activate
ENV NEXT_TELEMETRY_DISABLED=1
RUN pnpm run copy-worker && pnpm build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=8080 \
    HOSTNAME=0.0.0.0 \
    API_URL=http://localhost:8000
COPY --from=build /app/public ./public
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/CHANGELOG.md ./CHANGELOG.md
RUN adduser -D -u 10001 paperloom \
    && chown -R paperloom:paperloom /app
USER paperloom
EXPOSE 8080
CMD ["node", "server.js"]
