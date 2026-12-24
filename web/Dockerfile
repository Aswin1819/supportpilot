# syntax=docker/dockerfile:1
# Multi-stage build for the SupportPilot web frontend (Next.js standalone output).

# ---- 1. Install dependencies ----
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci

# ---- 2. Build ----
FROM node:22-alpine AS build
WORKDIR /app
# NEXT_PUBLIC_* variables are baked into the client bundle at build time,
# so they are build args, not runtime env.
ARG NEXT_PUBLIC_API_URL=http://localhost:8104
ARG NEXT_PUBLIC_OIDC_ISSUER=http://localhost:8304/realms/supportpilot
ARG NEXT_PUBLIC_OIDC_CLIENT_ID=supportpilot-web
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_PUBLIC_OIDC_ISSUER=$NEXT_PUBLIC_OIDC_ISSUER \
    NEXT_PUBLIC_OIDC_CLIENT_ID=$NEXT_PUBLIC_OIDC_CLIENT_ID \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

# ---- 3. Runtime ----
FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3104 \
    HOSTNAME=0.0.0.0
RUN addgroup -S nodejs && adduser -S nextjs -G nodejs
COPY --from=build --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=build --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=build --chown=nextjs:nodejs /app/public ./public
USER nextjs
EXPOSE 3104
CMD ["node", "server.js"]
