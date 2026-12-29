"""FastAPI entry point for the RAG system."""

import os
import shutil
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from pydantic import BaseModel

from rag_app import RAGSystem


app = FastAPI(title="RAG Ollama System", version="1.0.0")
rag_system = RAGSystem()

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/app/data/uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


class QueryRequest(BaseModel):
    question: str
    k: int = 5


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/documents")
async def upload_document(file: UploadFile) -> dict:
    if not file.filename:
        raise HTTPException(status_code=400, detail="A filename is required")

    suffix = Path(file.filename).suffix.lower()
    destination = UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"

    try:
        with destination.open("wb") as output:
            shutil.copyfileobj(file.file, output)
        result = rag_system.process_file(str(destination))
        if result["status"] == "error":
            raise HTTPException(
                status_code=500,
                detail=result["message"],
            )
        return result
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to process document: {exc}",
        ) from exc
    finally:
        file.file.close()


@app.post("/query")
def query(request: QueryRequest) -> dict:
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")
    if request.k < 1 or request.k > 20:
        raise HTTPException(status_code=400, detail="k must be between 1 and 20")

    return rag_system.query(request.question, request.k)
