FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
# Optional proxy CA for sites behind TLS inspection: --secret id=proxy_ca,src=ca.crt
RUN --mount=type=secret,id=proxy_ca,required=false,mode=0444 \
    if [ -s /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi && \
    (npm ci || npm install)
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
