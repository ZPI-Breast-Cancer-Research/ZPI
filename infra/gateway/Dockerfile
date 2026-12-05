# Production gateway (docker-compose.prod.yml): the frontend built into static files, served by
# nginx with HTTPS. Built from the repository root.

FROM node:24-slim AS frontend
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# same origin as the API; VITE_SKIP_LOGIN works only in the dev server, never in a build
ENV VITE_API_URL=
RUN npm run build

FROM nginx:1.27-alpine
RUN apk add --no-cache openssl
COPY infra/gateway/production.conf.template /etc/nginx/templates/default.conf.template
COPY infra/gateway/shared/ /etc/nginx/templates/shared/
COPY infra/gateway/25-tls-certificate.sh /docker-entrypoint.d/25-tls-certificate.sh
RUN chmod +x /docker-entrypoint.d/25-tls-certificate.sh
COPY --from=frontend /app/dist /usr/share/nginx/html
