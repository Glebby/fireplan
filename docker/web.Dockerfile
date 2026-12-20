# syntax=docker/dockerfile:1
# Build context: repository root. Builds the Expo web app and serves it with nginx,
# which also proxies /api to the backend so the browser sees a single origin.

FROM node:26-alpine AS build
RUN npm install -g pnpm@12.30.1
WORKDIR /app
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .npmrc* ./
COPY apps/mobile/package.json apps/mobile/
COPY packages/api-client/package.json packages/api-client/
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
COPY packages/api-client packages/api-client
COPY apps/mobile apps/mobile
# Empty = same origin (nginx proxies /api).
ENV EXPO_PUBLIC_API_URL=""
# Few Metro workers: Docker Desktop VMs often have ~2 GB RAM.
RUN pnpm --filter @fireplan/mobile build:web --max-workers 2

FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/mobile/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s CMD wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1

