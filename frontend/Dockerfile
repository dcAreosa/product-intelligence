FROM node:22-alpine AS build

WORKDIR /app

RUN corepack enable pnpm && corepack prepare pnpm@10.28.2 --activate

COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY index.html tsconfig.json tsconfig.app.json tsconfig.node.json vite.config.ts ./
COPY public ./public
COPY src ./src

RUN pnpm build

FROM nginxinc/nginx-unprivileged:1.27-alpine

ENV NGINX_ENVSUBST_FILTER=FRONTEND_CSP_IMG_ORIGINS
ENV FRONTEND_CSP_IMG_ORIGINS=""

COPY --chmod=0755 docker-entrypoint-validate-csp.sh /docker-entrypoint.d/15-validate-csp-origins.sh
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080
