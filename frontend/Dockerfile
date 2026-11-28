FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
ARG VITE_USE_MOCK=false
ENV VITE_USE_MOCK=$VITE_USE_MOCK
RUN npm run build

FROM nginx:<LA-MISMA-VERSION-QUE-EL-DOCKERFILE-ACTUAL>
COPY --from=build /app/dist /usr/share/nginx/html