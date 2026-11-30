# PDF 받기 → pdf_handlers.py로 저장 요청 → load_vectorstore.py로 Pinecone 저장 요청

from fastapi import APIRouter, UploadFile, File, Query
from typing import List
from modules.pdf_handlers import save_uploaded_files
from modules.load_vectorstore import load_vectorstore
from modules.pinecone_config import pinecone_namespace
from fastapi.responses import JSONResponse
from logger import logger


router = APIRouter()


@router.post("/upload_pdfs/")
async def upload_pdfs(
    files: List[UploadFile] = File(...),
    namespace: str | None = Query(
        default=None,
        description="Pinecone namespace. Default: production. Use 'eval' for evaluation corpus.",
    ),
):
    try:
        logger.info("Recieved uploaded files")

        file_paths = save_uploaded_files(files)
        ns = namespace if namespace is not None else pinecone_namespace(eval_mode=False)
        load_vectorstore(file_paths, namespace=ns)

        logger.info("Document added to vectorstore namespace=%s", ns)

        return {
            "messages": "Files processed and vectorstore updated",
            "saved_files": file_paths,
            "namespace": ns,
        }

    except Exception as e:
        logger.exception("Error during PDF upload")
        return JSONResponse(status_code=500, content={"error": str(e)})
