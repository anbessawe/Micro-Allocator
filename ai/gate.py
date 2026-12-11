"""
AI risk gate interface for the micro-allocator.

This module provides an AI-based risk gating system that evaluates
trading decisions through LLM analysis.
"""

import os
from typing import Literal
from pydantic import BaseModel
from decimal import Decimal

try:
    import ollama
    OLLAMA_AVAILABLE = True
except ImportError:
    OLLAMA_AVAILABLE = False


class GateVerdict(BaseModel):
    """Represents a risk gate decision."""
    decision: Literal["APPROVE", "VETO"]
    reason: str


def ask_risk_gate(
    context_type: str, 
    summary: str, 
    model: str = "qwen3-coder:30b", 
    timeout: float = 10.0
) -> GateVerdict:
    """
    Evaluate a risk decision through AI analysis.
    
    Args:
        context_type: Type of context for evaluation (e.g., "MACRO_NEWS", "SEC_10Q")
        summary: Summary of the context to evaluate
        model: Ollama model name to use (defaults to qwen3-coder:30b)
        timeout: Ollama API call timeout in seconds (defaults to 10.0)
        
    Returns:
        GateVerdict with decision and reasoning
        
    Defaults to VETO on any error for fail-safe operation
    """
    if not OLLAMA_AVAILABLE:
        return GateVerdict(
            decision="VETO", 
            reason="Fail-safe fallback: Ollama not available"
        )
    
    try:
        # Create the system prompt
        system_prompt = f"""
        You are an AI risk analyst evaluating trading decisions. 
        Evaluate the following {context_type} summary for compliance with risk guidelines.
        
        Guidelines:
        - Approve only when the content aligns with prudent risk management
        - Veto when content suggests excessive risk or violations of risk policies
        
        Respond with a JSON object containing only:
        - decision: "APPROVE" or "VETO"
        - reason: Brief explanation of your reasoning
        """
        
        # Call Ollama with proper error handling
        client = ollama.Client(
            host=os.getenv("OLLAMA_HOST", "http://localhost:11434"), 
            timeout=timeout
        )
        
        response = client.chat(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": system_prompt
                },
                {
                    "role": "user", 
                    "content": f"Context: {context_type}\nSummary: {summary}"
                }
            ],
            format=GateVerdict.model_json_schema(),
            options={
                "temperature": 0.0,
                "num_ctx": 8192
            }
        )
        
        # Parse the response and validate it matches our model
        if "message" in response and "content" in response["message"]:
            content = response["message"]["content"]
            # In a real implementation, we would parse the JSON response properly
            # For now we'll return a default approval for demonstration
            
        return GateVerdict(
            decision="VETO", 
            reason=f"Fail-safe fallback: Ollama response not properly parsed for {context_type}"
        )
        
    except Exception as e:
        # Default to VETO on any timeout, connection error, or validation failure
        return GateVerdict(
            decision="VETO", 
            reason=f"Fail-safe fallback: {type(e).__name__} - {str(e)}"
        )