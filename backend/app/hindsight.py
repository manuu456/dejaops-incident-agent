import httpx
from urllib.parse import quote

from .config import get_settings


class HindsightClient:
    async def recall(self, service: str, symptoms: str) -> list[dict]:
        settings = get_settings()
        if not settings.hindsight_enabled or not settings.hindsight_url or not settings.hindsight_api_key:
            return []
        bank_id = quote(settings.hindsight_bank_id, safe="")
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{settings.hindsight_url.rstrip('/')}/v1/default/banks/{bank_id}/memories/recall",
                headers={"Authorization": f"Bearer {settings.hindsight_api_key}", "Content-Type": "application/json"},
                json={
                    "query": f"Past incidents for service {service} matching symptoms: {symptoms}",
                    "types": ["experience", "observation"],
                    "budget": "low",
                    "max_tokens": 1200,
                    "tags": [f"service:{service}"],
                    "tags_match": "any",
                },
            )
            response.raise_for_status()
            memories = []
            for item in response.json().get("results", [])[:5]:
                metadata = item.get("metadata") or {}
                memories.append({
                    "id": metadata.get("incident_id") or item.get("document_id") or item.get("id"),
                    "content": item.get("text", "Related incident memory"),
                    "source": "hindsight",
                    "type": item.get("type", "experience"),
                })
            return memories

    async def retain(self, incident_id: str, service: str, narrative: str, document_id: str | None = None) -> None:
        settings = get_settings()
        if not settings.hindsight_enabled or not settings.hindsight_url or not settings.hindsight_api_key:
            raise RuntimeError("Hindsight delivery is disabled or not configured")
        bank_id = quote(settings.hindsight_bank_id, safe="")
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{settings.hindsight_url.rstrip('/')}/v1/default/banks/{bank_id}/memories",
                headers={"Authorization": f"Bearer {settings.hindsight_api_key}", "Content-Type": "application/json"},
                json={
                    "async": False,
                    "items": [{
                        "content": narrative,
                        "context": "confirmed incident resolution",
                        "document_id": document_id or incident_id,
                        "tags": ["domain:incident-response", f"incident:{incident_id}", f"service:{service}"],
                        "metadata": {"incident_id": incident_id, "service": service},
                    }],
                },
            )
            response.raise_for_status()


hindsight = HindsightClient()
