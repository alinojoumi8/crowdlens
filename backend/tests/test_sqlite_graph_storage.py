"""Comprehensive tests for SqliteGraphStorage and EMBEDDING_PROVIDER=none."""

import math
from types import SimpleNamespace

import pytest

from app import create_app
from app.config import Config
from app.services.graph_tools import GraphToolsService
from app.services.workspace import WorkspaceDenied, configure as configure_workspace, register, workspace_scope
from app.storage import EmbeddingError, EmbeddingService, SqliteGraphStorage, create_graph_storage


class DeterministicNER:
    def __init__(self, outputs):
        self._outputs = list(outputs)
        self.calls = 0

    def extract(self, text, ontology):
        idx = min(self.calls, len(self._outputs) - 1)
        self.calls += 1
        return dict(self._outputs[idx])

    def extract_batch(self, chunks, ontology):
        return [self.extract(chunk, ontology) for chunk in chunks]


class FakeVectorEmbedding:
    """768-d deterministic embedding provider for hybrid search tests (zero network)."""

    def __init__(self, provider="fake", model="fake-embed", dimensions=768):
        self.provider = provider
        self.model = model
        self.dimensions = dimensions
        self.base_url = "http://127.0.0.1:0"
        self.api_key = None

    @property
    def enabled(self):
        return True

    @property
    def info(self):
        return SimpleNamespace(
            provider=self.provider,
            model=self.model,
            dimensions=self.dimensions,
            base_url=self.base_url,
            provider_id=f"{self.provider}:{self.model}:{self.dimensions}",
            to_dict=lambda: {
                "provider": self.provider,
                "model": self.model,
                "dimensions": self.dimensions,
                "base_url": self.base_url,
                "provider_id": f"{self.provider}:{self.model}:{self.dimensions}",
            },
        )

    def provider_id(self):
        return self.info.provider_id

    def _vec(self, text: str):
        lowered = (text or "").lower()
        vec = [0.0] * self.dimensions
        # Encode three orthogonal semantic axes so cosine similarity separates topics cleanly.
        vec[0] = 1.0 if any(w in lowered for w in ("transit", "fare", "bus", "rail", "commuter")) else 0.05
        vec[1] = 1.0 if any(w in lowered for w in ("merchant", "cafe", "retail", "delivery", "shop")) else 0.05
        vec[2] = 1.0 if any(w in lowered for w in ("budget", "tax", "revenue", "council", "funding")) else 0.05
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed(self, text: str, task_type="RETRIEVAL_QUERY", **_kwargs):
        return self._vec(text)

    def embed_batch(self, texts, batch_size=32, task_type="RETRIEVAL_DOCUMENT"):
        return [self._vec(t) for t in texts]

    def health_status(self):
        return {
            **self.info.to_dict(),
            "healthy": True,
            "ready": True,
            "state": "reachable",
            "message": "Fake vector provider ready.",
            "error": None,
        }


def _sample_extraction():
    return {
        "entities": [
            {"name": "Maya Lin", "type": "Person", "attributes": {"role": "Commuter"}},
            {"name": "Downtown Merchants", "type": "Organization", "attributes": {"sector": "Retail"}},
            {"name": "Congestion Pricing", "type": "Policy", "attributes": {"status": "Proposed"}},
            {"name": "City Council", "type": "Government", "attributes": {}},
            {"name": "Regional Rail", "type": "Infrastructure", "attributes": {}},
        ],
        "relations": [
            {
                "source": "Congestion Pricing",
                "target": "Regional Rail",
                "type": "FUNDS",
                "fact": "Congestion Pricing allocates peak toll revenue to Regional Rail expansion.",
            },
            {
                "source": "Downtown Merchants",
                "target": "Congestion Pricing",
                "type": "OPPOSES",
                "fact": "Downtown Merchants oppose Congestion Pricing unless morning deliveries are exempt.",
            },
            {
                "source": "Maya Lin",
                "target": "Regional Rail",
                "type": "USES",
                "fact": "Maya Lin relies on Regional Rail for daily suburban commuting.",
            },
            {
                "source": "City Council",
                "target": "Congestion Pricing",
                "type": "REVIEWS",
                "fact": "City Council reviews Congestion Pricing before the budget vote.",
            },
        ],
    }


def test_embedding_service_none_mode_requires_zero_local_models(monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EMBEDDING_CACHE_ENABLED", False)
    service = EmbeddingService(provider="none")
    assert service.enabled is False
    assert service.dimensions == 0
    assert service.embed("any query") == []
    assert service.embed_batch(["one", "two"]) == [[], []]
    service.ensure_ready(check_only=False)
    health = service.health_status()
    assert health["healthy"] is True
    assert health["ready"] is True
    assert health["state"] == "disabled"
    assert health["mode"] == "keyword_only"


def test_sqlite_graph_lifecycle_persistence_and_keyword_only_search(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    db_file = tmp_path / "graph.db"
    ner = DeterministicNER([_sample_extraction()])
    storage = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=EmbeddingService(provider="none"),
        ner_extractor=ner,
    )

    health = storage.health_status()
    assert health["healthy"] is True
    assert health["backend"] == "sqlite"
    assert health["fts5_enabled"] is True
    assert health["vector_search_usable"] is False
    assert health["embedding"]["state"] == "disabled"

    graph_id = storage.create_graph("Transit Study", "Local zero-Neo4j test")
    ontology = {"entity_types": [{"name": "Person"}], "edge_types": [{"name": "FUNDS"}]}
    storage.set_ontology(graph_id, ontology)
    assert storage.get_ontology(graph_id) == ontology

    chunk_text = "Congestion Pricing funds Regional Rail while Downtown Merchants ask for delivery exemptions."
    ep_ids = storage.add_text_batch(
        graph_id,
        [chunk_text],
        chunk_metadata=[{
            "document_id": "doc_1",
            "filename": "transit_brief.md",
            "document_type": "brief",
            "chunk_index": 0,
            "page": 1,
            "paragraph": 1,
        }],
    )
    assert len(ep_ids) == 1

    # Reopen from disk to prove WAL persistence across restarts.
    storage.close()
    reopened = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=EmbeddingService(provider="none"),
        ner_extractor=ner,
    )

    info = reopened.get_graph_info(graph_id)
    assert info["node_count"] == 5
    assert info["edge_count"] == 4
    assert {"Person", "Organization", "Policy", "Government", "Infrastructure"} == set(info["entity_types"])

    emb_status = reopened.get_embedding_status(graph_id)
    assert emb_status["mode"] == "keyword_only"
    assert emb_status["compatible"] is True
    assert emb_status["safe_to_report"] is True
    assert emb_status["issues"] == []

    quality = reopened.get_graph_quality(graph_id)
    assert quality["score"] == 100
    assert quality["status"] == "pass"
    assert quality["safe_to_report"] is True
    assert quality["uncited_facts"] == 0

    # FTS5 keyword search resolves source_evidence with SHA-256 hash & locator.
    res = reopened.search(graph_id, "deliveries exempt merchants", limit=5, scope="both")
    assert res["edges"]
    assert "Downtown Merchants" in res["edges"][0]["fact"]
    assert res["edges"][0]["source_evidence"][0]["filename"] == "transit_brief.md"
    assert res["edges"][0]["source_evidence"][0]["excerpt"] == chunk_text
    assert res["edges"][0]["source_evidence"][0]["locator"]["page"] == 1
    assert res["nodes"]

    # Special punctuation / FTS operators must never crash search.
    weird = reopened.search(graph_id, 'C++ "unclosed NOT OR (rail:1)', limit=5, scope="both")
    assert isinstance(weird["edges"], list)
    assert isinstance(weird["nodes"], list)

    # Full graph dump includes enriched frontend fields.
    dump = reopened.get_graph_data(graph_id)
    assert dump["node_count"] == 5
    assert dump["edge_count"] == 4
    first_edge = dump["edges"][0]
    assert first_edge["fact_type"] == first_edge["name"]
    assert first_edge["source_node_name"]
    assert first_edge["target_node_name"]
    assert first_edge["episodes"] == first_edge["episode_ids"]

    # Node lookup, label filter, and O(1) incident edges.
    policies = reopened.get_nodes_by_label(graph_id, "Policy")
    assert len(policies) == 1
    policy_uuid = policies[0]["uuid"]
    assert reopened.get_node(policy_uuid)["name"] == "Congestion Pricing"
    assert len(reopened.get_node_edges(policy_uuid)) == 3

    # GraphToolsService works identically against SqliteGraphStorage.
    tools = GraphToolsService(storage=reopened)
    tool_res = tools.search_graph(graph_id, "Regional Rail expansion", limit=5, scope="edges")
    assert tool_res.total_count >= 1
    assert any("Regional Rail" in fact for fact in tool_res.facts)

    # Delete cascades cleanly (including FTS5 virtual tables).
    reopened.delete_graph(graph_id)
    with pytest.raises(ValueError, match="Graph does not exist"):
        reopened.get_graph_embedding_info(graph_id)


def test_sqlite_graph_dedup_labels_source_chunks_and_agent_memories(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    db_file = tmp_path / "graph_dedupe.db"
    ner = DeterministicNER([
        {"entities": [{"name": "Acme Corp", "type": "Organization"}], "relations": []},
        {
            "entities": [
                {"name": "acme corp", "type": "Vendor"},
                {"name": "Nova City", "type": "Government"},
            ],
            "relations": [
                {"source": "acme corp", "target": "Nova City", "type": "SUPPLIES", "fact": "Acme supplies buses to Nova City."}
            ],
        },
    ])
    storage = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=EmbeddingService(provider="none"),
        ner_extractor=ner,
    )
    graph_id = storage.create_graph("Dedupe Test")
    register("case", "case_1")
    register("version", "ver_1")

    storage.add_text_batch(
        graph_id,
        ["Page one intro about Acme Corp.", "Page two details about Nova City contract."],
        chunk_metadata=[
            {"case_id": "case_1", "version_id": "ver_1", "document_id": "d1", "filename": "a.pdf", "chunk_index": 0, "page": 1},
            {"case_id": "case_1", "version_id": "ver_1", "document_id": "d1", "filename": "a.pdf", "chunk_index": 1, "page": 2},
        ],
    )

    nodes = storage.get_all_nodes(graph_id)
    assert len(nodes) == 2
    acme = next(n for n in nodes if n["name"].lower() == "acme corp")
    assert set(acme["labels"]) == {"Organization", "Vendor"}

    chunks = storage.get_source_chunks(graph_id, "case_1", "ver_1")
    assert len(chunks) == 2
    covers = storage.get_document_covers(graph_id, "case_1", "ver_1")
    assert len(covers) == 1 and covers[0]["page"] == 1

    # Agent memories insert cleanly and are searchable without breaking entity uniqueness.
    mem_ids = storage.add_agent_memories(graph_id, [
        {"memory_id": "mem_1", "agent_id": 1, "agent_name": "Maya", "action_type": "CREATE_POST", "text": "Maya praised off-peak bus discounts."},
        {"memory_id": "mem_1", "agent_id": 1, "agent_name": "Maya", "action_type": "CREATE_POST", "text": "Duplicate ignored"},
    ])
    assert mem_ids == ["mem_1", "mem_1"]
    mem_nodes = storage.get_nodes_by_label(graph_id, "AgentMemory")
    assert len(mem_nodes) == 1
    found = storage.search(graph_id, "off-peak bus discounts", limit=5, scope="nodes")
    assert any(n["uuid"] == "mem_1" for n in found["nodes"])


def test_sqlite_graph_hybrid_vector_search_reembed_and_provider_mismatch(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    db_file = tmp_path / "graph_vec.db"
    ner = DeterministicNER([_sample_extraction()])
    vec_embed = FakeVectorEmbedding()

    # Build initially in keyword-only mode, then upgrade with vector reembed.
    kw_storage = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=EmbeddingService(provider="none"),
        ner_extractor=ner,
    )
    graph_id = kw_storage.create_graph("Hybrid Upgrade")
    kw_storage.add_text(graph_id, "Transit pricing text")
    with pytest.raises(EmbeddingError, match="EMBEDDING_PROVIDER=none"):
        kw_storage.reembed_graph(graph_id)

    vec_storage = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=vec_embed,
        ner_extractor=ner,
    )
    assert vec_storage.health_status()["vector_search_usable"] is True
    # Searching before re-embedding fails closed because stored provider is 'none'.
    with pytest.raises(EmbeddingError, match="mismatch"):
        vec_storage.search(graph_id, "commuter rail", scope="edges")

    reembed = vec_storage.reembed_graph(graph_id)
    assert reembed["embedded_nodes"] == 5
    assert reembed["embedded_relationships"] == 4
    assert reembed["status"]["safe_to_report"] is True
    assert reembed["status"]["vector_coverage"] == 1.0

    # Pure semantic query (word "bus" is not in the edge text, but maps to transit axis).
    res = vec_storage.search(graph_id, "bus", limit=4, scope="edges")
    assert res["edges"]
    assert any("Regional Rail" in edge["fact"] for edge in res["edges"][:2])

    # Different vector provider fails closed until re-embedded.
    other_storage = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=FakeVectorEmbedding(provider="other", model="other-embed"),
        ner_extractor=ner,
    )
    with pytest.raises(EmbeddingError, match="mismatch"):
        other_storage.search(graph_id, "bus", scope="edges")


def test_sqlite_graph_enforces_workspace_ownership_and_label_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    configure_workspace(tmp_path / "workspace.db")
    try:
        storage = SqliteGraphStorage(
            db_path=tmp_path / "owned.db",
            embedding_service=EmbeddingService(provider="none"),
            ner_extractor=DeterministicNER([{"entities": [{"name": "Bad", "type": "Bad Label; DROP TABLE"}], "relations": []}]),
        )
        with workspace_scope("ws_alpha"):
            graph_id = storage.create_graph("Alpha Graph")
            with pytest.raises(ValueError, match="simple identifier"):
                storage.add_text(graph_id, "Bad label test")

        with workspace_scope("ws_beta"):
            with pytest.raises(WorkspaceDenied):
                storage.get_graph_info(graph_id)
    finally:
        configure_workspace(None)


def test_flask_app_boots_with_sqlite_and_zero_local_models(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "minimax")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "MiniMax-M3")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(
        "app.api.status.model_metadata",
        lambda *a: {"healthy": True, "state": "reachable", "message": "Hosted LLM reachable."},
    )

    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    reports_dir = uploads_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("app.services.report_agent.ReportManager._get_reports_dir", staticmethod(lambda: str(reports_dir)))

    class SqliteOnlyConfig(Config):
        TESTING = True
        GRAPH_BACKEND = "sqlite"
        GRAPH_DB_PATH = str(tmp_path / "app_graph.db")
        EMBEDDING_PROVIDER = "none"
        NEO4J_URI = ""
        NEO4J_PASSWORD = ""
        CONTROL_DB_PATH = str(tmp_path / "control.db")
        UPLOAD_FOLDER = str(uploads_dir)
        AUTH_MODE = "local"

    assert SqliteOnlyConfig.validate() == []

    # Prove create_app succeeds with zero Neo4j server and zero Ollama calls.
    app = create_app(SqliteOnlyConfig)
    assert isinstance(app.extensions["neo4j_storage"], SqliteGraphStorage)
    assert app.extensions["graph_storage"] is app.extensions["neo4j_storage"]

    client = app.test_client()
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["healthy"] is True, data
    assert data["readiness"] == "ready", data
    assert data["graph_backend"] == "sqlite"
    assert data["neo4j"]["healthy"] is True
    assert data["neo4j"]["backend"] == "sqlite"
    assert data["embedding"]["state"] == "disabled"
    assert data["vector_search_usable"] is False
    area_names = {a["name"] for a in data["disk"]["areas"]}
    assert "graph_data" in area_names


def test_factory_rejects_unknown_backend():
    with pytest.raises(ValueError, match="Unsupported GRAPH_BACKEND"):
        create_graph_storage({"GRAPH_BACKEND": "bogus"})
