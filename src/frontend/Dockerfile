# Poisson frontend: React + Vite.
#
#   dev    (docker compose): the Vite dev server on 8080, with hot reload of the mounted source
#   build: the production bundle in /app/dist (npm run build)
#   final  (Cloud Run, the default target): the bundle served by http-server on PORT, with the
#          API's URL written into config.js at startup (serve.sh)

FROM node:20-alpine AS dev
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
EXPOSE 8080
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "8080"]

FROM dev AS build
RUN npm test && npm run build

FROM node:20-alpine
RUN apk add --no-cache bash && npm install -g http-server@14.1.1
WORKDIR /app
COPY --from=build /app/dist /app
COPY serve.sh /serve.sh
EXPOSE 8080
CMD ["/bin/bash", "/serve.sh"]
