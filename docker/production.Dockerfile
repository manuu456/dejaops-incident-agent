FROM node:22-bookworm-slim AS ui
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.ts tsconfig*.json ./
COPY src ./src
COPY public ./public
ENV VITE_DEJAOPS_API_URL=/api
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.txt backend/requirements-deploy.txt ./backend/
RUN pip install --no-cache-dir -r backend/requirements-deploy.txt \
    && groupadd --system app && useradd --system --gid app app
COPY backend ./backend
COPY --from=ui /build/dist ./dist
USER app
EXPOSE 8000
CMD ["uvicorn", "backend.production:app", "--host", "0.0.0.0", "--port", "8000"]
