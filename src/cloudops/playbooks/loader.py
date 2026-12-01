"""Playbooks: version-controlled troubleshooting know-how, loaded by the agent on demand."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

LIBRARY = Path(__file__).parent / "library"


@lru_cache(maxsize=1)
def all_playbooks() -> tuple[dict, ...]:
    books = []
    for path in sorted(LIBRARY.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        _, front, body = text.split("---", 2)
        meta = yaml.safe_load(front)
        books.append({**meta, "body": body.strip()})
    return tuple(books)


def playbook_index() -> list[dict]:
    return [{k: p[k] for k in ("id", "title", "services", "symptoms")} for p in all_playbooks()]


def read_playbook(playbook_id: str) -> dict:
    for p in all_playbooks():
        if p["id"] == playbook_id:
            return {"id": p["id"], "title": p["title"], "actions": p.get("actions", []), "body": p["body"]}
    return {"error": "unknown playbook"}
