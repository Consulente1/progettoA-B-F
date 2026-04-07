from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.api.routes import router
import uvicorn
import os

app = FastAPI(
    title="API Backend MARS",
    description="Sistema di Reportistica Multi-Agente",
    version="2.0"
)

# CORS configuration (env-driven)
# Set ALLOWED_ORIGINS as comma-separated list or "*" to allow all
allowed_origins_env = os.getenv("ALLOWED_ORIGINS")
if allowed_origins_env:
    if allowed_origins_env.strip() == "*":
        _allowed = ["*"]
    else:
        _allowed = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]
else:
    _allowed = [
        "http://localhost:3000",
        "https://yes-fvxpwsrbu-jpalepu-projects.vercel.app",  # Old deployment
        "http://192.168.1.14:3000"
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routes
app.include_router(router, prefix="/api", tags=["chat"])


@app.get("/")
async def root():
    # COMMENTO: Gestisce root.
    return {
        "message": "API Backend MARS v2.0",
        "status": "in esecuzione",
        "endpoints": {
            "api": "/api",
            "docs": "/docs",
            "websocket": "/api/ws/{chat_id}"
        }
    }


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True
    )
