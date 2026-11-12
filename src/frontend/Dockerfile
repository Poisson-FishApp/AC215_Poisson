FROM node:20-alpine

RUN set -ex; \
    apk update && \
    apk add --no-cache bash && \
    npm install -g http-server && \
    mkdir -p /app
EXPOSE 8080

# Switch to app
WORKDIR /app

COPY . /app

ENTRYPOINT ["/bin/bash"]
# Cloud Run: serve on PORT, with the API's URL from API_BASE_URL (docker compose replaces this command)
CMD ["/app/serve.sh"]
