"""Process-wide cached Gemini embeddings + Pinecone index.

Creating a new GoogleGenerativeAIEmbeddings per query opens httpx async
clients that later fail with ``Event loop is closed`` on aclose. Reuse one
client for the eval/process lifetime.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from dotenv import load_dotenv
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pinecone import Pinecone

from modules.pinecone_config import pinecone_index_name

load_dotenv()

_lock = threading.Lock()
_embed_model: GoogleGenerativeAIEmbeddings | None = None
_pinecone_index: Any = None
_pinecone_index_name: str | None = None

EMBED_MODEL_NAME = "models/gemini-embedding-001"


def get_embed_model() -> GoogleGenerativeAIEmbeddings:
    global _embed_model
    with _lock:
        if _embed_model is None:
            _embed_model = GoogleGenerativeAIEmbeddings(model=EMBED_MODEL_NAME)
        return _embed_model


def get_pinecone_index() -> Any:
    global _pinecone_index, _pinecone_index_name
    name = pinecone_index_name()
    with _lock:
        if _pinecone_index is None or _pinecone_index_name != name:
            pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
            _pinecone_index = pc.Index(name)
            _pinecone_index_name = name
        return _pinecone_index
