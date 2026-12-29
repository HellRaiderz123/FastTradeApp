"""
RAG System - Main Application Logic
"""

from typing import List, Dict
import uuid
from rag_parsers import FileParser
from rag_vector_store import VectorStoreManager
from rag_llm import OllamaGenerator
from rag_config import CHUNK_SIZE, CHUNK_OVERLAP

class RAGSystem:
    """Main RAG system that orchestrates all components"""
    
    def __init__(self):
        self.parser = FileParser()
        self.vector_store = VectorStoreManager()
        self.llm = OllamaGenerator()
    
    def process_file(self, file_path: str) -> List[str]:
        """Process a single file and add to vector store"""
        try:
            texts = self.parser.parse_file(file_path)
            
            # Add metadata with file info
            metadatas = [{
                'source': file_path,
                'chunk_id': str(uuid.uuid4())[:8]
            } for _ in texts]
            
            # Add to vector store
            self.vector_store.add_documents(texts, metadatas)
            
            return {
                'status': 'success',
                'chunks_added': len(texts),
                'file_path': file_path
            }
        except Exception as e:
            return {
                'status': 'error',
                'message': str(e),
                'file_path': file_path
            }
    
    def process_files(self, file_paths: List[str]) -> Dict:
        """Process multiple files"""
        results = []
        for file_path in file_paths:
            result = self.process_file(file_path)
            results.append(result)
        
        return {
            'status': 'success' if all(r['status'] == 'success' for r in results) else 'partial',
            'results': results,
            'total_files': len(file_paths)
        }
    
    def query(self, question: str, k: int = 5) -> Dict:
        """Query the RAG system"""
        # Retrieve relevant context
        context = self.vector_store.get_relevant_chunks(question, k)
        
        if not context:
            return {
                'answer': "I couldn't find relevant information in the uploaded documents.",
                'context': [],
                'sources': []
            }
        
        # Generate answer with context
        answer = self.llm.generate_with_context(
            context='\n\n'.join([c['text'] for c in context]),
            prompt=question
        )
        
        return {
            'answer': answer,
            'context': [c['text'] for c in context],
            'sources': [c['metadata']['source'] for c in context]
        }
