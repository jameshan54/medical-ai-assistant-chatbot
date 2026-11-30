from dotenv import load_dotenv
from langchain_core.documents import Document

from modules.embed_client import get_embed_model, get_pinecone_index
from modules.llm import format_docs
from modules.pinecone_config import pinecone_namespace
from modules.rag_config import rag_score_threshold, rag_top_k

load_dotenv()


def _query_pinecone(
    query: str,
    top_k: int | None = None,
    *,
    namespace: str | None = None,
    score_threshold: float | None = None,
) -> list[Document]:
    k = rag_top_k() if top_k is None else top_k
    threshold = (
        rag_score_threshold() if score_threshold is None else score_threshold
    )
    index = get_pinecone_index()
    embed_model = get_embed_model()
    embedded_query = embed_model.embed_query(query)
    ns = namespace if namespace is not None else pinecone_namespace()
    res = index.query(
        vector=embedded_query,
        top_k=k,
        include_metadata=True,
        namespace=ns,
    )

    docs: list[Document] = []
    for match in res["matches"]:
        score = float(match.get("score") or 0.0)
        if threshold > 0.0 and score < threshold:
            continue
        meta = dict(match.get("metadata") or {})
        meta["score"] = score
        docs.append(
            Document(
                page_content=meta.get("text", ""),
                metadata=meta,
            )
        )
    return docs


def search_research_docs(
    query: str,
    top_k: int | None = None,
    *,
    namespace: str | None = None,
    score_threshold: float | None = None,
) -> tuple[str, list[str], list[dict]]:
    docs = _query_pinecone(
        query,
        top_k=top_k,
        namespace=namespace,
        score_threshold=score_threshold,
    )
    context = format_docs(docs)
    sources = sorted(set(d.metadata.get("source", "unknown") for d in docs))
    chunks = [
        {
            "text": d.page_content,
            "source": d.metadata.get("source", "unknown"),
            "score": d.metadata.get("score"),
        }
        for d in docs
    ]
    return context, sources, chunks
