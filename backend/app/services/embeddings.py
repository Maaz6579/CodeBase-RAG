"""Configurable embeddings with a practical OpenAI-compatible HTTP provider."""
import hashlib
import json
import math
import struct
from dataclasses import dataclass
from typing import Protocol

import httpx


class EmbeddingProvider(Protocol):
    name: str
    model: str
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass
class OpenAIEmbeddingProvider:
    api_key: str
    base_url: str = "https://api.openai.com/v1"
    model: str = "text-embedding-3-small"
    name: str = "openai"
    timeout: float = 30.0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(f"{self.base_url.rstrip('/')}/embeddings", headers={"Authorization": f"Bearer {self.api_key}"}, json={"model": self.model, "input": texts})
            response.raise_for_status()
            payload = response.json()
        return [item["embedding"] for item in sorted(payload["data"], key=lambda item: item["index"])]


@dataclass
class HashEmbeddingProvider:
    """Small deterministic fallback for development and tests; not a semantic model."""
    dimensions: int = 128
    name: str = "hash"
    model: str = "hash-v1"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = text.lower().split()
        for token in tokens:
            digest = hashlib.sha256(token.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            vector[index] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]


def pack_vector(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(blob: bytes, dimensions: int) -> list[float]:
    return list(struct.unpack(f"<{dimensions}f", blob))

