FROM python:3.11-slim-bookworm

# Prevent interactive prompts and accept MS EULA
# Set matplotlib to use non-interactive backend for Docker
ENV DEBIAN_FRONTEND=noninteractive \
    ACCEPT_EULA=Y \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg

# System packages and Microsoft repo for ODBC Driver 18
# Also install matplotlib dependencies for chart generation
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl gnupg ca-certificates apt-transport-https \
    unixodbc unixodbc-dev \
    build-essential gcc g++ \
    libfreetype6-dev libpng-dev pkg-config \
  && rm -rf /var/lib/apt/lists/*

# Add Microsoft repository and install ODBC driver
RUN curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
  && curl https://packages.microsoft.com/config/debian/12/prod.list | tee /etc/apt/sources.list.d/mssql-release.list \
  && apt-get update \
  && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies first (better layer caching)
# Copy requirements into distinct paths to avoid overwrite
RUN mkdir -p backend
COPY backend/requirements.txt ./backend/requirements.txt
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt -r requirements.txt

# Copy project
COPY . .

# Default port (overridden by Railway's PORT)
ENV PORT=8000

# Start FastAPI via Uvicorn with extended timeouts for long-running report generation
CMD ["sh", "-c", "python -m uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --timeout-keep-alive 300 --timeout-graceful-shutdown 300"]
