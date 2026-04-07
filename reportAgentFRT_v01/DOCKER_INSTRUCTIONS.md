# Running MARS v2 with Docker Locally

## Quick Start (Recommended)

Run the automated script:

```bash
./run-docker-local.sh
```

This will:
1. Build the Docker image
2. Start the container on port 8000
3. Mount output/charts/reports directories so you can see generated files
4. Load environment variables from `.env` file

The API will be available at: http://localhost:8000

Press `Ctrl+C` to stop the container.

---

## Manual Steps (Alternative)

### 1. Build the Docker Image

```bash
docker build -t mars-v2-local .
```

### 2. Run the Container

```bash
docker run --rm \
  --name mars-v2-container \
  -p 8000:8000 \
  --env-file .env \
  -v "$(pwd)/output:/app/output" \
  -v "$(pwd)/charts:/app/charts" \
  -v "$(pwd)/reports:/app/reports" \
  mars-v2-local
```

---

## Debugging Tips

### View Container Logs

If you run the container in detached mode (-d flag), view logs with:

```bash
docker logs -f mars-v2-container
```

### Access Container Shell

To debug inside the container:

```bash
docker exec -it mars-v2-container /bin/bash
```

### Stop the Container

```bash
docker stop mars-v2-container
```

### Remove the Image

```bash
docker rmi mars-v2-local
```

---

## Testing the Deployment

Once the container is running:

1. Open your browser to http://localhost:8000
2. You should see the API welcome message
3. Test with your frontend (update frontend .env.local to point to http://localhost:8000/api)
4. Watch the container logs for any errors

---

## Common Issues

### Port Already in Use

If port 8000 is already in use, change the port mapping:

```bash
docker run --rm -p 8080:8000 ...
```

Then access at http://localhost:8080

### Permission Errors

If you get permission errors with mounted volumes, try:

```bash
chmod -R 777 output charts reports
```

### Environment Variables Not Loading

Make sure your `.env` file is in the project root and contains all required variables.
