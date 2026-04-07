#!/bin/bash
# Rebuild Docker image without cache (useful when debugging)

echo "🐳 Rebuilding Docker image (no cache)..."
echo "   This will take a few minutes..."
echo ""

docker build --no-cache -t mars-v2-local .

if [ $? -ne 0 ]; then
    echo "❌ Docker build failed!"
    exit 1
fi

echo ""
echo "✅ Build successful!"
echo ""
echo "Run './run-docker-local.sh' to start the container"
