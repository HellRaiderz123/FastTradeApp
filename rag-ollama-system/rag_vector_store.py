"""
Vector database management using ChromaDB
"""

import uuid

import chromadb
from ollama import Client
from rag_config import OLLAMA_EMBEDDING_MODEL, OLLAMA_BASE_URL, CHROMA_PERSIST_DIR

class VectorStoreManager:
    """Manages vector database operations"""
    
    def __init__(self):
        # Initialize embeddings with Ollama
        self.ollama_client = Client(host=OLLAMA_BASE_URL)
        
        # Initialize ChromaDB
        self.client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        self.collection = self.client.get_or_create_collection(
            name="rag_documents",
            metadata={"hnsw:space": "cosine"}
        )
    
    def add_documents(self, texts: list, metadatas: list = None):
        """Add documents to vector store"""
        if not texts:
            return
        
        response = self.ollama_client.embed(
            model=OLLAMA_EMBEDDING_MODEL,
            input=texts,
        )
        embeddings = response.embeddings
        
        # Prepare metadata (default to empty dict if not provided)
        if metadatas is None:
            metadatas = [{}] * len(texts)
        
        self.collection.add(
            documents=texts,
            embeddings=embeddings,
            metadatas=metadatas,
            ids=[str(uuid.uuid4()) for _ in texts],
        )
    
    def search(self, query: str, k: int = 5) -> list:
        """Search for relevant documents"""
        response = self.ollama_client.embed(
            model=OLLAMA_EMBEDDING_MODEL,
            input=query,
        )
        query_embedding = response.embeddings[0]
        
        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=k
        )
        
        return results
    
    def get_relevant_chunks(self, query: str, k: int = 5) -> list:
        """Get relevant text chunks for a query"""
        search_results = self.search(query, k)
        
        if not search_results or not search_results['documents']:
            return []
        
        # Flatten the results
        docs = search_results['documents'][0]
        metadatas = search_results['metadatas'][0]
        
        combined = []
        for i in range(len(docs)):
            if i < len(metadatas):
                combined.append({
                    'text': docs[i],
                    'metadata': metadatas[i]
                })
        
        return combined
