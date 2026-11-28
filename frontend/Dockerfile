# PLACEHOLDER para que el compose levante completo.
# Persona B lo reemplaza mas adelante por el multi-stage (node: npm run build → nginx).
# La config de nginx (SPA + proxy /api → api:8000) vive en infra/nginx.conf y se monta desde el compose.
FROM nginx:1.31-alpine
COPY placeholder.html /usr/share/nginx/html/index.html
