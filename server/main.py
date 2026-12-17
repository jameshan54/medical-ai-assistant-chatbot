from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from middlewares.exception_handlers import catch_exception_middleware
from routes.upload_pdfs import router as upload_router
from routes.ask_question import router as ask_router
from routes.health import router as health_router
from routes.upload_csv import router as upload_csv_router
from routes.conversations import router as conversations_router
from modules.db import engine, Base
from modules.tracing import init_langsmith
from models import hrv  # noqa: F401 — register ORM tables including Conversation

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_langsmith()
    Base.metadata.create_all(bind=engine)
    yield

app=FastAPI(title="Medical Assistant API",description="API for AI Medical Assistant Chatbot", lifespan=lifespan)

# CORS Setup
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)



# middleware exception handlers
app.middleware("http")(catch_exception_middleware)

# routers

# 1. upload pdfs documents
app.include_router(upload_router)
# 2. asking query
app.include_router(ask_router)
# 3. db health check
app.include_router(health_router)
# 4. csv upload
app.include_router(upload_csv_router)
# 5. multi-turn conversations (Phase 4)
app.include_router(conversations_router)