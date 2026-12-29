"""
Ollama LLM integration for generation
"""

from ollama import Client

from rag_config import OLLAMA_GENERATION_MODEL, OLLAMA_BASE_URL


class OllamaGenerator:
    """Handles text generation using Ollama models"""
    
    def __init__(self):
        self.client = Client(host=OLLAMA_BASE_URL)
    
    def generate(self, prompt: str) -> str:
        """Generate response using Ollama"""
        try:
            response = self.client.generate(
                model=OLLAMA_GENERATION_MODEL,
                prompt=prompt,
                think=False,
                options={
                    "num_predict": 256,
                },
            )
            return response.response
        except Exception as e:
            print(f"Error generating response: {e}")
            return "Sorry, I encountered an error while generating the response."
    
    def generate_with_context(self, context: str, prompt: str) -> str:
        """Generate response with retrieved context"""
        full_prompt = f"""Context:
{context}

Question: {prompt}

Answer based on the context above:"""
        return self.generate(full_prompt)
