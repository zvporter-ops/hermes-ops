#!/usr/bin/env python3
"""LLM transport + task/validation layer for model_bench.

Holds the benchmark task definitions, the output check functions, token
counting, and the OpenAI-compatible streaming call.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from typing import Optional


# ── Benchmark tasks ──────────────────────────────────────────────
# Each task has: prompt, expected structure, and a check function
# to validate the output is good.

TASKS = [
    {
        "name": "code_generation",
        "prompt": (
            "Write a Python function called `deduplicate` that takes a list of "
            "dictionaries and removes duplicates based on a specific key. "
            "Include type hints, docstring, and a 2-line example usage at the bottom "
            "under `if __name__ == '__main__':`. Return only the code."
        ),
        "checks": ["deduplicate", "def ", "if __name__", "docstring or """],
        "quality_fn": "code_checks",
    },
    {
        "name": "reasoning",
        "prompt": (
            "A farmer has 17 sheep. All but 9 run away. How many sheep does the farmer "
            "have left? Explain your reasoning step by step, then give the final answer "
            "on its own line as: ANSWER: <number>"
        ),
        "checks": ["ANSWER: 9"],
        "quality_fn": "reasoning_checks",
    },
    {
        "name": "json_output",
        "prompt": (
            "Return ONLY valid JSON describing these three books:\n"
            "- 'Dune' by Frank Herbert (science fiction, 1965)\n"
            "- '1984' by George Orwell (dystopian, 1949)\n"
            "- 'Neuromancer' by William Gibson (cyberpunk, 1984)\n"
            "Schema: { 'books': [ { 'title': str, 'author': str, 'genre': str, 'year': int } ] }\n"
            "No markdown, no explanation. Just the JSON object."
        ),
        "checks": ['"books"', '"title"', '"author"', '"genre"', '"year"'],
        "quality_fn": "json_checks",
    },
    {
        "name": "summarization",
        "prompt": (
            "Summarize the following text into exactly 3 bullet points. "
            "Each bullet must be one sentence. Return ONLY the 3 bullets.\n\n"
            "The Transformer architecture, introduced in 'Attention Is All You Need' "
            "(Vaswani et al., 2017), revolutionized natural language processing by "
            "replacing recurrent and convolutional layers with self-attention mechanisms. "
            "This allowed parallel computation across sequence positions and enabled "
            "training on much larger datasets. The model achieved state-of-the-art results "
            "on machine translation tasks while reducing training time significantly. "
            "Since then, the Transformer has become the foundational architecture for "
            "nearly all modern large language models including BERT, GPT, T5, and their successors."
        ),
        "checks": ["Attention", "parallel", "Transform"],
        "quality_fn": "summary_checks",
    },
]


# ── Quality check functions ──────────────────────────────────────

def code_checks(text: str) -> bool:
    """Check if code output contains expected structure."""
    lines = text.strip().split('\n')
    has_func = any('def deduplicate' in l for l in lines)
    has_main = any("__name__" in l for l in lines)
    has_doc = any('"""' in l or "'''" in l or '"""' in text for l in lines)
    return has_func and has_main and has_doc


def reasoning_checks(text: str) -> bool:
    """Check if reasoning output has correct answer format."""
    return "ANSWER: 9" in text


def json_checks(text: str) -> bool:
    """Check if JSON output is valid and has required keys."""
    # Try to parse JSON, ignoring potential markdown wrappers
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split('\n')
        cleaned = '\n'.join(lines[1:-1]) if lines[-1].strip().startswith('```') else cleaned
    try:
        data = json.loads(cleaned)
        if "books" not in data:
            return False
        for book in data["books"]:
            if not all(k in book for k in ("title", "author", "genre", "year")):
                return False
        return True
    except (json.JSONDecodeError, TypeError):
        return False


def summary_checks(text: str) -> bool:
    """Check if summary has ~3 bullet points covering key concepts."""
    bullets = [l for l in text.split('\n') if l.strip().startswith(('•', '-', '*'))]
    if len(bullets) < 2 or len(bullets) > 5:
        return False
    covers_keys = any(k.lower() in text.lower() for k in ["attention", "transformer", "parallel"])
    return covers_keys


CHECK_FNS = {
    "code_checks": code_checks,
    "reasoning_checks": reasoning_checks,
    "json_checks": json_checks,
    "summary_checks": summary_checks,
}


# ── API caller ───────────────────────────────────────────────────

def count_tokens(text: str, model_name: str = "gpt-4") -> int:
    """Estimate token count using tiktoken if available."""
    if not text:
        return 0
    try:
        import tiktoken
        enc = tiktoken.encoding_for_model(model_name)
        return len(enc.encode(text))
    except (ImportError, KeyError):
        # Fall back to common encodings that might work
        for enc_name in ["cl100k_base", "p50k_base", "r50k_base"]:
            try:
                enc = tiktoken.get_encoding(enc_name)
                return len(enc.encode(text))
            except:
                pass
        # Rough estimate: 4 chars per token for English
        return max(1, len(text) // 4)


def call_openai_compatible(
    endpoint: str,
    model: str,
    api_key: str,
    prompt: str,
    max_tokens: int = 4096,
    stream: bool = False,
) -> dict:
    """Call an OpenAI-compatible API. Returns {text, ttft, total_time, token_count}."""
    url = f"{endpoint}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.3,
    }
    if stream:
        body["stream"] = True

    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")

    start_time = time.time()
    ttft = None
    response_text = []

    if not stream:
        # Non-streaming: wait for full response
        with urllib.request.urlopen(req, timeout=600) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            msg = result["choices"][0]["message"]
            # Qwen3/vLLM may put text in 'reasoning' field instead of 'content'
            text = msg.get("content") or msg.get("reasoning") or ""
            total_time = time.time() - start_time
            token_count = count_tokens(text, model)
            return {
                "text": text,
                "ttft": total_time,  # TTFT = total for non-streaming
                "total_time": total_time,
                "token_count": token_count,
            }
    else:
        # Streaming: measure TTFT precisely
        # Collect BOTH content and reasoning chunks (Qwen3 puts output in reasoning)
        with urllib.request.urlopen(req, timeout=600) as resp:
            raw = resp.read()
            text_body = raw.decode("utf-8", errors="replace")
            first_chunk = True
            first_chunk_has_content_or_reasoning = True
            for line in text_body.split("\n"):
                line = line.strip()
                if line and line.startswith("data: "):
                    chunk_data = line[6:]
                    if chunk_data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(chunk_data)
                        delta = chunk["choices"][0].get("delta", {})
                        content = delta.get("content", "") or ""
                        reasoning = delta.get("reasoning", "") or ""
                        # Qwen3 uses 'reasoning' for actual output
                        text_chunk = content or reasoning
                        if text_chunk:
                            if first_chunk and first_chunk_has_content_or_reasoning:
                                ttft = time.time() - start_time
                                first_chunk_has_content_or_reasoning = False
                            response_text.append(text_chunk)
                    except (json.JSONDecodeError, KeyError):
                        continue

            total_time = time.time() - start_time
            text = "".join(response_text)
            token_count = count_tokens(text, model) if text else 0

            return {
                "text": text,
                "ttft": ttft if ttft is not None else total_time,
                "total_time": total_time,
                "token_count": token_count,
            }

