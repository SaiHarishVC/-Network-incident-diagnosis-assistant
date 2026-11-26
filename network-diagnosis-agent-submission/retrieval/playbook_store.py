"""Playbook / runbook knowledge store over BM25.

Ingests every markdown file in knowledge/, splits it into cited sections,
and offers two retrieval modes:
  - search(): free-text retrieval with citations (AI-Search replacement)
  - best_playbook(): incident classification -> playbook id + evidence
"""
from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field

from retrieval.bm25 import BM25Index, Chunk


@dataclass
class Playbook:
    doc_id: str
    title: str
    symptoms: list[str]
    fault_domains: list[str]
    tool_plan: list[str]          # e.g. "get_interface_stats(device=$branch_router, interface=$uplink)"
    chunks: list[dict] = field(default_factory=list)


_FRONTMATTER_KEY = re.compile(r"^([a-z_]+):\s*(.*)$")


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()[1:]
    meta: dict = {}
    i = 0
    for i, line in enumerate(lines):
        if line.strip() == "---":
            body = "\n".join(lines[i + 1:])
            return meta, body
        m = _FRONTMATTER_KEY.match(line.strip())
        if m:
            meta[m.group(1)] = m.group(2).strip()
    return meta, text


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Split markdown into (heading, body) pairs."""
    sections: list[tuple[str, str]] = []
    current_head, buf = "overview", []
    for line in text.splitlines():
        if line.startswith("#"):
            if buf:
                sections.append((current_head, "\n".join(buf).strip()))
            current_head, buf = line.lstrip("#").strip(), [line]
        else:
            buf.append(line)
    if buf:
        sections.append((current_head, "\n".join(buf).strip()))
    return [(h, b) for h, b in sections if b]


class PlaybookStore:
    def __init__(self, knowledge_dir: str | None = None):
        base = os.path.join(os.path.dirname(__file__), "..", "knowledge")
        self.knowledge_dir = knowledge_dir or base
        self.index = BM25Index()
        self.playbooks: dict[str, Playbook] = {}

    # ---------- ingestion ----------
    def load(self) -> "PlaybookStore":
        paths = sorted(glob.glob(os.path.join(self.knowledge_dir, "**", "*.md"),
                                 recursive=True))
        for path in paths:
            doc_id = os.path.splitext(os.path.basename(path))[0].upper()
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
            meta, body = _parse_frontmatter(raw)
            is_playbook = "playbooks" in path
            if is_playbook:
                plan_section = _split_sections(body)
                plan = []
                for head, chunk_text in plan_section:
                    if head.lower().startswith("tool plan"):
                        plan = [l.strip("- ").strip() for l in chunk_text.splitlines()
                                if l.strip().startswith("- get_")]
                self.playbooks[doc_id] = Playbook(
                    doc_id=doc_id,
                    title=meta.get("title", doc_id),
                    symptoms=[s.strip() for s in meta.get("symptoms", "").split(";") if s.strip()],
                    fault_domains=[s.strip() for s in meta.get("fault_domains", "").split(",") if s.strip()],
                    tool_plan=plan,
                )
            for head, chunk_text in _split_sections(body):
                self.index.add(Chunk(
                    doc_id=doc_id,
                    section=head,
                    text=chunk_text,
                    metadata={"kind": "playbook" if is_playbook else "runbook",
                              "title": meta.get("title", doc_id)},
                ))
        return self

    # ---------- retrieval ----------
    def search(self, query: str, top_k: int = 5) -> list[dict]:
        """Cited retrieval: every hit carries doc_id + section for grounding."""
        hits = self.index.search(query, top_k=top_k)
        return [{"doc_id": h["chunk"].doc_id, "section": h["chunk"].section,
                 "snippet": h["chunk"].text[:400], "score": h["score"],
                 "title": h["chunk"].metadata.get("title", "")}
                for h in hits]

    def best_playbook(self, query: str) -> tuple[Playbook | None, float]:
        """Classify the incident: BM25 over playbook symptom-heavy sections."""
        best_id, best_score = None, 0.0
        for pid, pb in self.playbooks.items():
            symptom_text = " ".join(pb.symptoms) + " " + pb.title
            hits = self.index.search(query + " " + query, top_k=len(self.index.chunks))
            score = 0.0
            for h in hits:
                if h["chunk"].doc_id == pid:
                    weight = 1.0
                    if h["chunk"].metadata.get("kind") == "playbook":
                        weight = 1.0
                    if h["chunk"].section.lower().startswith(("symptom", "detect", "step")):
                        weight = 1.5
                    score += h["score"] * weight
            if symptom_text.lower() in query.lower():
                score += 2.0
            if score > best_score:
                best_id, best_score = pid, score
        return (self.playbooks.get(best_id) if best_id else None), best_score
