"""
RAG System Configuration
"""

import os

# Ollama model settings
OLLAMA_GENERATION_MODEL = os.getenv(
    "OLLAMA_GENERATION_MODEL",
    "qwen35-work:latest",
)
OLLAMA_EMBEDDING_MODEL = os.getenv(
    "OLLAMA_EMBEDDING_MODEL",
    "qwen3-embedding:0.6b",
)
OLLAMA_BASE_URL = os.getenv(
    "OLLAMA_BASE_URL",
    os.getenv("OLLAMA_HOST", "http://localhost:11434"),
)

# Vector database settings
VECTOR_DB_TYPE = "chroma"
CHROMA_PERSIST_DIR = os.getenv(
    "CHROMA_DB_PATH",
    "./rag_data/chroma_db",
)

# Chunking settings
CHUNK_SIZE = 500
CHUNK_OVERLAP = 50

# API settings
API_HOST = "0.0.0.0"
API_PORT = 8000
