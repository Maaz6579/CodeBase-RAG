from dataclasses import dataclass
import httpx

@dataclass
class LLMConfig:
    api_key: str
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    timeout: float = 45.0

def evidence_context(results: list[dict]) -> str:
    return "\n\n".join(f"SOURCE {index}: {row['path']}:{row['start_line']}-{row['end_line']} ({row['language']})\n{row['content']}" for index, row in enumerate(results, 1))

async def grounded_answer(question: str, results: list[dict], config: LLMConfig) -> str:
    if not results:
        return "Insufficient evidence: no indexed source matched this question."
    system = "You answer questions about a software repository. Use only the supplied SOURCE blocks. Separate verified facts from inferences or recommendations. Cite repository claims with exact SOURCE paths and line ranges. If evidence is insufficient, say so. Never invent citations."
    async with httpx.AsyncClient(timeout=config.timeout) as client:
        response = await client.post(f"{config.base_url.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {config.api_key}"}, json={"model":config.model,"temperature":0,"messages":[{"role":"system","content":system},{"role":"user","content":f"Question: {question}\n\n{evidence_context(results)}"}]})
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

def citation_payload(results: list[dict]) -> list[dict]:
    return [{"path":row["path"],"start_line":row["start_line"],"end_line":row["end_line"],"language":row["language"],"snippet":row["content"],"score":row["rrf_score"],"retrieval_method":row["retrieval_method"]} for row in results]
