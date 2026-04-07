#!/bin/bash
# Script to build and run the Docker container locally

echo "🐳 Building Docker image..."
docker build -t mars-v2-local .

if [ $? -ne 0 ]; then
    echo "❌ Docker build failed!"
    exit 1
fi

echo ""
echo "✅ Build successful!"
echo ""
echo "🚀 Starting Docker container..."
echo "   The API will be available at: http://localhost:8000"
echo "   Press Ctrl+C to stop"
echo ""

# Check if .env file exists and create env vars string
ENV_VARS=""
if [ -f .env ]; then
    echo "📋 Loading environment variables from .env file..."
    ENV_VARS="--env-file .env"
fi

# Run the container with:
# - Port mapping: 8000 on host -> 8000 in container
# - Environment variables from .env if it exists
# - Volume mount for output directory (so you can see generated reports)
# - Remove container when stopped (--rm)
# - Name the container for easy reference
docker run --rm \
    --name mars-v2-container \
    -p 8000:8000 \
    $ENV_VARS \
    -v "$(pwd)/output:/app/output" \
    -v "$(pwd)/charts:/app/charts" \
    -v "$(pwd)/reports:/app/reports" \
    mars-v2-local

echo ""
echo "🛑 Container stopped"
