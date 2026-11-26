"""Retrieval tests: BM25 correctness and cited playbook classification."""
from retrieval.playbook_store import PlaybookStore
from retrieval.bm25 import BM25Index, Chunk


def test_bm25_ranks_relevant_chunk_first():
    idx = BM25Index()
    idx.add(Chunk("d1", "a", "the uplink interface flapped and the ospf neighbour went down"))
    idx.add(Chunk("d2", "b", "the office coffee machine needs a new filter"))
    idx.add(Chunk("d3", "c", "ospf adjacency dropped after the uplink flap"))
    hits = idx.search("uplink flap ospf", top_k=3)
    doc_ids = [h["chunk"].doc_id for h in hits]
    assert "d2" not in doc_ids, "irrelevant chunk must not be returned"
    assert doc_ids[0] in {"d1", "d3"}


def test_bm25_empty_query_returns_nothing():
    idx = BM25Index()
    idx.add(Chunk("d1", "a", "some words"))
    assert idx.search("", top_k=3) == []


def test_playbook_classification_branch_dc(store):
    best, score = store.best_playbook(
        "BR-EAST lost the data centre, uplink flapping, OSPF neighbour down at 10:02")
    assert best is not None and best.doc_id.startswith("PB-001")
    assert score > 0


def test_playbook_classification_auth(store):
    best, _ = store.best_playbook(
        "VLAN 120 authentication failure, 802.1X EAP fail, RADIUS timeout, port unauthorized")
    assert best is not None and best.doc_id.startswith("PB-003")


def test_playbook_classification_dhcp(store):
    best, _ = store.best_playbook(
        "clients get APIPA addresses, no DHCP lease, scope exhausted")
    assert best is not None and best.doc_id.startswith("PB-004")


def test_search_returns_citations(store):
    hits = store.search("provider NorthLink circuit CIR-4471 escalation contact")
    assert hits, "expected at least one citation for the circuit query"
    top = hits[0]
    assert top["doc_id"] and top["section"]
    assert top["doc_id"].startswith(("PB-", "RB-"))


def test_runbooks_indexed(store):
    hits = store.search("change freeze window business-critical backup")
    doc_ids = {h["doc_id"] for h in hits}
    assert any(d.startswith("RB-") for d in doc_ids)


def test_every_playbook_has_tool_plan(store):
    for pid, pb in store.playbooks.items():
        assert pb.tool_plan, f"{pid} has no tool plan"
        for line in pb.tool_plan:
            assert line.startswith("get_"), f"{pid} plan line not read-only: {line}"
