from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import init_db
from app.routers import documents, invoices, system
from app.security import SecurityHeadersAndRateLimit
from app.services.queue import job_queue


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if settings.AUTO_START_WORKERS:
        job_queue.start()
    yield


app = FastAPI(
    title="AI Document Intelligence System",
    description="Upload invoices / receipts (PDF, images, Excel, CSV) -> OCR -> AI extraction -> validation -> search",
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(SecurityHeadersAndRateLimit)
app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])

app.include_router(documents.router)
app.include_router(invoices.router)
app.include_router(system.router)


@app.get("/", include_in_schema=False)
def home():
    return {"message": "AI Document Intelligence System is running", "docs": "/docs", "status": "success"}
