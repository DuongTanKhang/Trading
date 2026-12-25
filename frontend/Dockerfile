FROM node:22-slim
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ENV BACKEND_URL=http://api:8000
RUN npm run build
EXPOSE 3000
CMD ["npx","next","start","--hostname","0.0.0.0","--port","3000"]
