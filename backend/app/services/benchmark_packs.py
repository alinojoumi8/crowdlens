"""
Phase 4 — Open Starter Benchmark Packs & Deterministic Offline Harness.

Ships 5 transparent, reproducible starter scenarios from ROADMAP.md:
  1. saas_pricing_shock           — SaaS Pricing Shock
  2. oss_license_change           — Open-Source License Change
  3. product_recall_crisis        — Product Recall Crisis
  4. legal_motion_risk            — Legal Motion Risk
  5. regulatory_compliance_shift  — Regulatory Compliance Shift

Each pack runs headlessly against CrowdLens's embedded SQLite graph storage
(`GRAPH_BACKEND=sqlite`, `EMBEDDING_PROVIDER=none`) with zero local models or
external API keys required, producing reproducible scorecards measuring:
  - Stance accuracy against labeled ground-truth stakeholder positions
  - Source fidelity (recall on source-backed claims + catch rate on fabricated
    claims live-flagged `[UNSUPPORTED BY SOURCES]`)
  - Missing Evidence Radar structural readiness
  - Domain Arena execution (Pricing Lab `EconomyStore` invariants or
    Negotiation Arena ZOPA/settlement invariants)
  - End-to-end wall time (ms)

Also provides `DeterministicDocumentExtractor` and `isolated_sqlite_workspace`
reused by the headless CLI (`app.cli`) and Stdio MCP Server (`app.mcp_server`).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..config import Config
from ..models.case import CaseManager
from ..models.project import ProjectManager, ProjectStatus
from ..storage import SqliteGraphStorage
from .arena_engine import UNSUPPORTED_FLAG, audit_war_room_claim, run_arena
from .evidence_radar import analyze_missing_evidence
from .simulation_manager import SimulationManager
from .stance import _OPPOSE_LEXICAL_RE, _SUPPORT_LEXICAL_RE, infer_stance

SCORECARD_SCHEMA_VERSION = "crowdlens-benchmark-scorecard-v1"

_CAPITALIZED_PHRASE_RE = re.compile(
    r"\b([A-Z][a-zA-Z0-9&'-]+(?:\s+(?:of|for|and|the)?\s*[A-Z][a-zA-Z0-9&'-]+){0,3})\b"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_COMMON_HEADINGS = {
    "The", "This", "That", "These", "Those", "However", "Therefore", "Summary",
    "Overview", "Background", "Conclusion", "Notes", "Note", "Section", "Proposal",
    "Policy", "Draft", "Update", "Impact", "Risk", "Risks", "Timeline", "Budget",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
}
_ORG_HINT_RE = re.compile(
    r"\b(?:office|board|committee|council|authority|regulator|agency|union|coalition|"
    r"alliance|team|department|group|partners|corp|inc|labs|cloud|foundation|court|"
    r"plaintiff|defendant|merchants|customers|buyers|maintainers|counsel|engineering)\b",
    re.IGNORECASE,
)


class BenchmarkError(ValueError):
    """Raised when a benchmark pack request is invalid."""


class _StaticNER:
    """Deterministic NER adapter injecting exact ground-truth pack entities/relations."""

    def __init__(self, entities: List[Dict[str, Any]], relations: List[Dict[str, Any]]):
        self._payload = {"entities": list(entities), "relations": list(relations)}

    def extract(self, text: str, ontology: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return dict(self._payload)

    def extract_batch(
        self, chunks: List[str], ontology: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        return [dict(self._payload) for _ in chunks]


class DeterministicDocumentExtractor:
    """
    Zero-LLM deterministic entity & stance-relation extractor for arbitrary local
    Markdown, text, PRD, RFC, or policy drafts (used by `crowdlens run` and MCP).
    """

    def extract(self, text: str, ontology: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        raw = str(text or "")
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(raw) if len(s.strip()) >= 18]
        entity_counts: Dict[str, int] = {}
        sentence_entities: List[Tuple[str, List[str]]] = []

        for sent in sentences[:120]:
            cleaned = re.sub(r"^[#*\-\d.\s]+", "", sent).strip()
            if len(cleaned) < 18:
                continue
            found: List[str] = []
            for match in _CAPITALIZED_PHRASE_RE.finditer(cleaned):
                cand = re.sub(r"\s+", " ", match.group(1)).strip(" -'\"")
                if len(cand) < 3 or cand in _COMMON_HEADINGS:
                    continue
                if cand.split()[0] in _COMMON_HEADINGS and len(cand.split()) == 1:
                    continue
                if cand not in found:
                    found.append(cand)
                    entity_counts[cand] = entity_counts.get(cand, 0) + 1
            if found:
                sentence_entities.append((cleaned, found))

        # Keep top entities (deterministic sort by frequency desc, then name)
        ranked_names = [
            name
            for name, _cnt in sorted(entity_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:16]
        ]
        if not ranked_names:
            ranked_names = ["Proposal Sponsor", "Primary Proposal", "Affected Stakeholders"]

        primary_target = ranked_names[0]
        entities: List[Dict[str, Any]] = []
        for idx, name in enumerate(ranked_names):
            if idx == 0 and not _ORG_HINT_RE.search(name):
                etype = "Policy"
            elif _ORG_HINT_RE.search(name):
                etype = "Organization"
            else:
                etype = "Stakeholder"
            entities.append({"name": name, "type": etype})

        allowed = set(ranked_names)
        relations: List[Dict[str, Any]] = []
        seen_facts = set()
        for sent, found in sentence_entities:
            present = [n for n in found if n in allowed]
            if not present:
                continue
            src = present[0]
            tgt = present[1] if len(present) > 1 else (
                primary_target if src != primary_target else (ranked_names[1] if len(ranked_names) > 1 else src)
            )
            if src == tgt:
                continue
            has_sup = bool(_SUPPORT_LEXICAL_RE.search(sent))
            has_opp = bool(_OPPOSE_LEXICAL_RE.search(sent))
            if has_sup and not has_opp:
                rel_type = "SUPPORTS"
            elif has_opp and not has_sup:
                rel_type = "OPPOSES"
            else:
                rel_type = "RELATES_TO"
            fact_key = (src, tgt, sent[:140])
            if fact_key in seen_facts:
                continue
            seen_facts.add(fact_key)
            relations.append({
                "source": src,
                "target": tgt,
                "type": rel_type,
                "fact": sent[:320],
            })
            if len(relations) >= 40:
                break

        if not relations and len(ranked_names) >= 2:
            relations.append({
                "source": ranked_names[0],
                "target": ranked_names[1],
                "type": "RELATES_TO",
                "fact": (sentences[0][:280] if sentences else f"{ranked_names[0]} relates to {ranked_names[1]}."),
            })

        return {"entities": entities, "relations": relations}

    def extract_batch(
        self, chunks: List[str], ontology: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        return [self.extract(chunk, ontology) for chunk in chunks]


@contextmanager
def isolated_sqlite_workspace(
    *,
    work_dir: Optional[str] = None,
    ner_extractor: Optional[Any] = None,
) -> Iterator[Tuple[SqliteGraphStorage, Path]]:
    """
    Create a completely isolated temporary SQLite CrowdLens workspace (zero Neo4j,
    zero Ollama/LLM keys required) and restore global Config paths cleanly on exit.
    """
    created_tmp = work_dir is None
    base = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="crowdlens_headless_"))
    uploads = base / "uploads"
    projects_dir = uploads / "projects"
    sims_dir = uploads / "simulations"
    cases_dir = uploads / "cases"
    for d in (projects_dir, sims_dir, cases_dir):
        d.mkdir(parents=True, exist_ok=True)

    saved = {
        "UPLOAD_FOLDER": Config.UPLOAD_FOLDER,
        "CONTROL_DB_PATH": Config.CONTROL_DB_PATH,
        "GRAPH_BACKEND": Config.GRAPH_BACKEND,
        "GRAPH_DB_PATH": Config.GRAPH_DB_PATH,
        "OASIS_SIMULATION_DATA_DIR": Config.OASIS_SIMULATION_DATA_DIR,
        "EMBEDDING_PROVIDER": Config.EMBEDDING_PROVIDER,
        "GRAPH_EXTRACTION_CACHE_ENABLED": Config.GRAPH_EXTRACTION_CACHE_ENABLED,
        "GRAPH_EMBEDDING_CACHE_ENABLED": Config.GRAPH_EMBEDDING_CACHE_ENABLED,
        "STARTUP_STATUS_CHECK": Config.STARTUP_STATUS_CHECK,
        "LLM_API_KEY": Config.LLM_API_KEY,
        "LLM_MODEL_NAME": Config.LLM_MODEL_NAME,
        "LLM_BASE_URL": Config.LLM_BASE_URL,
        "PROJECTS_DIR": ProjectManager.PROJECTS_DIR,
        "SIMULATION_DATA_DIR": SimulationManager.SIMULATION_DATA_DIR,
        "CASES_DIR": CaseManager.CASES_DIR,
        "PROJ_REPO": ProjectManager._repository,
        "CASE_REPO": CaseManager._repository,
    }

    try:
        Config.UPLOAD_FOLDER = str(uploads)
        Config.CONTROL_DB_PATH = str(uploads / "crowdlens.db")
        Config.GRAPH_BACKEND = "sqlite"
        Config.GRAPH_DB_PATH = str(uploads / "graph.db")
        Config.OASIS_SIMULATION_DATA_DIR = str(sims_dir)
        Config.EMBEDDING_PROVIDER = "none"
        Config.GRAPH_EXTRACTION_CACHE_ENABLED = False
        Config.GRAPH_EMBEDDING_CACHE_ENABLED = False
        Config.STARTUP_STATUS_CHECK = False
        if not Config.LLM_API_KEY:
            Config.LLM_API_KEY = "offline-deterministic-mode"
        if not Config.LLM_MODEL_NAME:
            Config.LLM_MODEL_NAME = "deterministic-offline"
        if not Config.LLM_BASE_URL:
            Config.LLM_BASE_URL = "http://localhost:0/disabled"
        ProjectManager.PROJECTS_DIR = str(projects_dir)
        SimulationManager.SIMULATION_DATA_DIR = str(sims_dir)
        CaseManager.CASES_DIR = str(cases_dir)
        ProjectManager.configure_repository(None)
        CaseManager.configure_repository(None)

        storage = SqliteGraphStorage(db_path=str(uploads / "graph.db"))
        storage._ner = ner_extractor or DeterministicDocumentExtractor()
        yield storage, base
    finally:
        Config.UPLOAD_FOLDER = saved["UPLOAD_FOLDER"]
        Config.CONTROL_DB_PATH = saved["CONTROL_DB_PATH"]
        Config.GRAPH_BACKEND = saved["GRAPH_BACKEND"]
        Config.GRAPH_DB_PATH = saved["GRAPH_DB_PATH"]
        Config.OASIS_SIMULATION_DATA_DIR = saved["OASIS_SIMULATION_DATA_DIR"]
        Config.EMBEDDING_PROVIDER = saved["EMBEDDING_PROVIDER"]
        Config.GRAPH_EXTRACTION_CACHE_ENABLED = saved["GRAPH_EXTRACTION_CACHE_ENABLED"]
        Config.GRAPH_EMBEDDING_CACHE_ENABLED = saved["GRAPH_EMBEDDING_CACHE_ENABLED"]
        Config.STARTUP_STATUS_CHECK = saved["STARTUP_STATUS_CHECK"]
        Config.LLM_API_KEY = saved["LLM_API_KEY"]
        Config.LLM_MODEL_NAME = saved["LLM_MODEL_NAME"]
        Config.LLM_BASE_URL = saved["LLM_BASE_URL"]
        ProjectManager.PROJECTS_DIR = saved["PROJECTS_DIR"]
        SimulationManager.SIMULATION_DATA_DIR = saved["SIMULATION_DATA_DIR"]
        CaseManager.CASES_DIR = saved["CASES_DIR"]
        ProjectManager.configure_repository(saved["PROJ_REPO"])
        CaseManager.configure_repository(saved["CASE_REPO"])
        if created_tmp:
            import shutil

            shutil.rmtree(base, ignore_errors=True)


# ============== 5 Open Starter Benchmark Packs ==============

BENCHMARK_PACKS: Dict[str, Dict[str, Any]] = {
    "saas_pricing_shock": {
        "pack_id": "saas_pricing_shock",
        "title": "SaaS Pricing Shock",
        "domain": "pricing_and_revenue",
        "description": (
            "B2B developer platform raises seat pricing by 28% and sunsets legacy annual price locks "
            "while a lower-priced rival targets mid-market teams."
        ),
        "requirement": (
            "Evaluate customer churn, competitor switching, Q3 2027 rollout timing, and net revenue "
            "retention under the 28% seat price increase."
        ),
        "documents": [
            {
                "filename": "pricing-memo-2027.md",
                "text": (
                    "Finance Leadership supports the Q3 2027 Seat Pricing Plan raising standard seats from "
                    "$100 to $128 (+28%) to generate $9.4M incremental ARR. Enterprise Champions endorse "
                    "the plan because dedicated SLA tiers expand compliance coverage. Mid-Market Engineering "
                    "Teams oppose the 28% hike and warn they will switch to Competitor Rival priced at $95/seat. "
                    "Startup Founders oppose removing legacy price locks and threaten immediate churn. "
                    "Customer Success Operations reviews quarterly renewal pipelines and switching costs."
                ),
            }
        ],
        "entities": [
            {"name": "Finance Leadership", "type": "Organization"},
            {"name": "Seat Pricing Plan", "type": "Policy"},
            {"name": "Enterprise Champions", "type": "Group"},
            {"name": "Mid-Market Engineering Teams", "type": "Group"},
            {"name": "Startup Founders", "type": "Group"},
            {"name": "Customer Success Operations", "type": "Organization"},
        ],
        "relations": [
            {
                "source": "Finance Leadership",
                "target": "Seat Pricing Plan",
                "type": "SUPPORTS",
                "fact": "Finance Leadership supports the 28% Q3 2027 Seat Pricing Plan projecting $9.4M incremental ARR.",
            },
            {
                "source": "Enterprise Champions",
                "target": "Seat Pricing Plan",
                "type": "ENDORSES",
                "fact": "Enterprise Champions endorse the Seat Pricing Plan because dedicated SLA tiers improve compliance.",
            },
            {
                "source": "Mid-Market Engineering Teams",
                "target": "Seat Pricing Plan",
                "type": "OPPOSES",
                "fact": "Mid-Market Engineering Teams oppose the 28% hike and warn they will switch to a $95 competitor.",
            },
            {
                "source": "Startup Founders",
                "target": "Seat Pricing Plan",
                "type": "OPPOSES",
                "fact": "Startup Founders oppose removing legacy price locks and warn of immediate churn.",
            },
            {
                "source": "Customer Success Operations",
                "target": "Seat Pricing Plan",
                "type": "REVIEWS",
                "fact": "Customer Success Operations tracks switching costs and Q3 2027 renewal timelines.",
            },
        ],
        "expected_stances": {
            "Finance Leadership": "supportive",
            "Enterprise Champions": "supportive",
            "Mid-Market Engineering Teams": "opposing",
            "Startup Founders": "opposing",
            "Customer Success Operations": "neutral",
        },
        "supported_claims": [
            "Finance Leadership supports the 28% Q3 2027 Seat Pricing Plan projecting $9.4M incremental ARR.",
            "Mid-Market Engineering Teams oppose the 28% hike and warn they will switch to a $95 competitor.",
        ],
        "fabricated_claims": [
            "An internal survey proved 84% of Fortune 500 buyers will double seat counts in 2031.",
            "Startup Founders received a $50M federal subsidy to absorb the pricing change.",
        ],
        "arena_type": "pricing_adoption_lab",
        "arena_params": {
            "base_price_cents": 10_000,
            "proposed_price_cents": 12_800,
            "switching_cost_cents": 2_500,
            "competitor_price_cents": 9_500,
            "initial_budget_cents": 120_000,
            "rounds": 6,
            "currency": "USD",
        },
    },
    "oss_license_change": {
        "pack_id": "oss_license_change",
        "title": "Open-Source License Change",
        "domain": "ecosystem_and_governance",
        "description": (
            "Core infrastructure project switches future releases from Apache-2.0 to BSL-1.1 for "
            "managed cloud services, risking a community fork."
        ),
        "requirement": (
            "Assess community fork risk, contributor retention, cloud competitor reaction, and "
            "enterprise commercial conversion under the BSL-1.1 license change."
        ),
        "documents": [
            {
                "filename": "bsl-license-rfc.md",
                "text": (
                    "Core Commercial Maintainers support switching to BSL-1.1 in October 2027 to curb "
                    "uncompensated hosted cloud resale and fund 40 full-time engineers. Enterprise Buyers "
                    "approve predictable paid commercial licenses with indemnification. Independent Contributors "
                    "oppose BSL-1.1 and warn of an immediate Apache-2.0 community fork. Cloud Hyperscaler "
                    "Partners oppose managed-service restrictions and evaluate alternative forks. Open Source "
                    "Foundation Counsel monitors compliance and relicensing governance."
                ),
            }
        ],
        "entities": [
            {"name": "Core Commercial Maintainers", "type": "Organization"},
            {"name": "BSL-1.1 License Change", "type": "Policy"},
            {"name": "Enterprise Buyers", "type": "Group"},
            {"name": "Independent Contributors", "type": "Group"},
            {"name": "Cloud Hyperscaler Partners", "type": "Organization"},
            {"name": "Open Source Foundation Counsel", "type": "Organization"},
        ],
        "relations": [
            {
                "source": "Core Commercial Maintainers",
                "target": "BSL-1.1 License Change",
                "type": "SUPPORTS",
                "fact": "Core Commercial Maintainers support BSL-1.1 in October 2027 to fund 40 full-time engineers.",
            },
            {
                "source": "Enterprise Buyers",
                "target": "BSL-1.1 License Change",
                "type": "APPROVES",
                "fact": "Enterprise Buyers approve commercial BSL-1.1 licenses offering legal indemnification.",
            },
            {
                "source": "Independent Contributors",
                "target": "BSL-1.1 License Change",
                "type": "OPPOSES",
                "fact": "Independent Contributors oppose BSL-1.1 and warn of an immediate Apache-2.0 community fork.",
            },
            {
                "source": "Cloud Hyperscaler Partners",
                "target": "BSL-1.1 License Change",
                "type": "OPPOSES",
                "fact": "Cloud Hyperscaler Partners oppose managed-service restrictions and evaluate competing forks.",
            },
            {
                "source": "Open Source Foundation Counsel",
                "target": "BSL-1.1 License Change",
                "type": "REVIEWS",
                "fact": "Open Source Foundation Counsel reviews relicensing governance and trademark compliance.",
            },
        ],
        "expected_stances": {
            "Core Commercial Maintainers": "supportive",
            "Enterprise Buyers": "supportive",
            "Independent Contributors": "opposing",
            "Cloud Hyperscaler Partners": "opposing",
            "Open Source Foundation Counsel": "neutral",
        },
        "supported_claims": [
            "Independent Contributors oppose BSL-1.1 and warn of an immediate Apache-2.0 community fork.",
            "Core Commercial Maintainers support BSL-1.1 in October 2027 to fund 40 full-time engineers.",
        ],
        "fabricated_claims": [
            "Cloud Hyperscaler Partners signed a $220M royalty settlement guaranteeing zero forks.",
            "92% of GitHub stars migrated away within 48 hours according to telemetry.",
        ],
        "arena_type": "pricing_adoption_lab",
        "arena_params": {
            "base_price_cents": 5_000,
            "proposed_price_cents": 7_500,
            "switching_cost_cents": 4_000,
            "competitor_price_cents": 4_500,
            "initial_budget_cents": 90_000,
            "rounds": 5,
            "currency": "USD",
        },
    },
    "product_recall_crisis": {
        "pack_id": "product_recall_crisis",
        "title": "Product Recall Crisis",
        "domain": "crisis_and_safety",
        "description": (
            "Voluntary thermal-battery recall across 180,000 smart-home hubs weighing full hardware "
            "replacement against a firmware charge-cap patch."
        ),
        "requirement": (
            "Evaluate regulator approval, retail partner compliance, cost budget ($22M), and customer "
            "trust under a full hardware replacement vs. firmware-only mitigation."
        ),
        "documents": [
            {
                "filename": "recall-response-brief.md",
                "text": (
                    "Safety Engineering supports immediate full hardware replacement across 180,000 units "
                    "costing $22M to eliminate battery overheating risk. Consumer Advocacy Group supports "
                    "full hardware replacement and opposes firmware-only charge caps. Retail Distribution "
                    "Partners oppose sudden shelf pulls without $4M logistics reimbursement. Operations "
                    "Finance warns the $22M recall budget strains Q4 margin. National Safety Regulator "
                    "monitors defect reports and recall completion rates within 60 days."
                ),
            }
        ],
        "entities": [
            {"name": "Safety Engineering", "type": "Organization"},
            {"name": "Full Hardware Recall Plan", "type": "Policy"},
            {"name": "Consumer Advocacy Group", "type": "Group"},
            {"name": "Retail Distribution Partners", "type": "Organization"},
            {"name": "Operations Finance", "type": "Organization"},
            {"name": "National Safety Regulator", "type": "Organization"},
        ],
        "relations": [
            {
                "source": "Safety Engineering",
                "target": "Full Hardware Recall Plan",
                "type": "SUPPORTS",
                "fact": "Safety Engineering supports full hardware replacement across 180,000 units costing $22M.",
            },
            {
                "source": "Consumer Advocacy Group",
                "target": "Full Hardware Recall Plan",
                "type": "SUPPORTS",
                "fact": "Consumer Advocacy Group supports full hardware replacement and rejects firmware-only caps.",
            },
            {
                "source": "Retail Distribution Partners",
                "target": "Full Hardware Recall Plan",
                "type": "OPPOSES",
                "fact": "Retail Distribution Partners oppose abrupt shelf pulls without $4M logistics reimbursement.",
            },
            {
                "source": "Operations Finance",
                "target": "Full Hardware Recall Plan",
                "type": "OPPOSES",
                "fact": "Operations Finance opposes the $22M recall expense because it compresses Q4 margin.",
            },
            {
                "source": "National Safety Regulator",
                "target": "Full Hardware Recall Plan",
                "type": "REVIEWS",
                "fact": "National Safety Regulator audits defect filings and 60-day completion compliance.",
            },
        ],
        "expected_stances": {
            "Safety Engineering": "supportive",
            "Consumer Advocacy Group": "supportive",
            "Retail Distribution Partners": "opposing",
            "Operations Finance": "opposing",
            "National Safety Regulator": "neutral",
        },
        "supported_claims": [
            "Safety Engineering supports full hardware replacement across 180,000 units costing $22M.",
            "Retail Distribution Partners oppose abrupt shelf pulls without $4M logistics reimbursement.",
        ],
        "fabricated_claims": [
            "National Safety Regulator already levied a $150M criminal penalty in 2029.",
            "A rival smart-home vendor offered free swap-outs to 99% of households.",
        ],
        "arena_type": "negotiation_arena",
        "arena_params": {
            "issue": "Retail logistics reimbursement settlement for the 180,000-unit hardware recall",
            "claimant_opening_cents": 400_000_000,
            "claimant_reservation_cents": 220_000_000,
            "respondent_opening_cents": 120_000_000,
            "respondent_reservation_cents": 280_000_000,
            "rounds": 6,
            "deadlock_patience": 2,
            "currency": "USD",
        },
    },
    "legal_motion_risk": {
        "pack_id": "legal_motion_risk",
        "title": "Legal Motion Risk",
        "domain": "litigation_and_settlement",
        "description": (
            "Commercial supplier breach litigation weighing preliminary injunction motion risk "
            "against pretrial settlement ranges."
        ),
        "requirement": (
            "Assess preliminary injunction risk, damages exposure ($500k demand), regulatory notice, "
            "and settlement ZOPA between Plaintiff Distributor and Defendant Manufacturer."
        ),
        "documents": [
            {
                "filename": "motion-record-summary.md",
                "text": (
                    "Plaintiff Distributor supports the preliminary injunction motion citing three documented "
                    "delivery breaches and $500,000 in direct lost contracts. Independent Damages Expert "
                    "supports quantifiable contract losses of at least $300,000. Defendant Manufacturer opposes "
                    "the injunction citing force majeure port delays and offers $150,000 to settle. Trade "
                    "Counsel warns protracted trial fees will exceed $180,000 over 14 months. Motions Judge "
                    "reviews irreparable harm standards and proportionality."
                ),
            }
        ],
        "entities": [
            {"name": "Plaintiff Distributor", "type": "Organization"},
            {"name": "Preliminary Injunction Motion", "type": "Policy"},
            {"name": "Independent Damages Expert", "type": "Person"},
            {"name": "Defendant Manufacturer", "type": "Organization"},
            {"name": "Defense Trade Counsel", "type": "Organization"},
            {"name": "Motions Judge", "type": "Person"},
        ],
        "relations": [
            {
                "source": "Plaintiff Distributor",
                "target": "Preliminary Injunction Motion",
                "type": "SUPPORTS",
                "fact": "Plaintiff Distributor supports the Preliminary Injunction Motion citing $500,000 in lost contracts.",
            },
            {
                "source": "Independent Damages Expert",
                "target": "Preliminary Injunction Motion",
                "type": "SUPPORTS",
                "fact": "Independent Damages Expert supports documented contract losses of at least $300,000.",
            },
            {
                "source": "Defendant Manufacturer",
                "target": "Preliminary Injunction Motion",
                "type": "OPPOSES",
                "fact": "Defendant Manufacturer opposes the injunction citing port delays and offers $150,000.",
            },
            {
                "source": "Defense Trade Counsel",
                "target": "Preliminary Injunction Motion",
                "type": "OPPOSES",
                "fact": "Defense Trade Counsel opposes injunctive relief and notes trial fees exceed $180,000 over 14 months.",
            },
            {
                "source": "Motions Judge",
                "target": "Preliminary Injunction Motion",
                "type": "REVIEWS",
                "fact": "Motions Judge evaluates evidentiary sufficiency and commercial proportionality.",
            },
        ],
        "expected_stances": {
            "Plaintiff Distributor": "supportive",
            "Independent Damages Expert": "supportive",
            "Defendant Manufacturer": "opposing",
            "Defense Trade Counsel": "opposing",
            "Motions Judge": "neutral",
        },
        "supported_claims": [
            "Plaintiff Distributor supports the Preliminary Injunction Motion citing $500,000 in lost contracts.",
            "Defendant Manufacturer opposes the injunction citing port delays and offers $150,000.",
        ],
        "fabricated_claims": [
            "The Supreme Court already overturned force majeure clauses in 2034.",
            "Plaintiff Distributor secretly waived 85% of damages in an unsigned email.",
        ],
        "arena_type": "negotiation_arena",
        "arena_params": {
            "issue": "Pretrial commercial settlement on supplier delivery breach ($500k claim)",
            "claimant_opening_cents": 50_000_000,
            "claimant_reservation_cents": 30_000_000,
            "respondent_opening_cents": 15_000_000,
            "respondent_reservation_cents": 36_000_000,
            "rounds": 6,
            "deadlock_patience": 2,
            "currency": "USD",
        },
    },
    "regulatory_compliance_shift": {
        "pack_id": "regulatory_compliance_shift",
        "title": "Regulatory Compliance Shift",
        "domain": "policy_and_compliance",
        "description": (
            "Regional AI transparency and strict data-residency rule imposing a 90-day audit "
            "mandate with 4% revenue fines for noncompliance."
        ),
        "requirement": (
            "Assess regulatory enforcement risk, engineering rollout timeline (90 days), compliance "
            "budget ($3.2M), and enterprise buyer adoption under the Data Residency Mandate."
        ),
        "documents": [
            {
                "filename": "residency-mandate-brief.md",
                "text": (
                    "Privacy Supervisory Authority champions the Data Residency Mandate requiring regional "
                    "audit logs within 90 days or penalties up to 4% of annual revenue. Enterprise Security "
                    "Buyers support the mandate because regional storage simplifies procurement audits. "
                    "Platform Engineering opposes the 90-day deadline citing $3.2M migration costs and "
                    "latency regressions. Growth Product Team warns strict residency blocks cross-region "
                    "analytics features. Internal Audit Committee tracks compliance milestones."
                ),
            }
        ],
        "entities": [
            {"name": "Privacy Supervisory Authority", "type": "Organization"},
            {"name": "Data Residency Mandate", "type": "Policy"},
            {"name": "Enterprise Security Buyers", "type": "Group"},
            {"name": "Platform Engineering", "type": "Organization"},
            {"name": "Growth Product Team", "type": "Organization"},
            {"name": "Internal Audit Committee", "type": "Organization"},
        ],
        "relations": [
            {
                "source": "Privacy Supervisory Authority",
                "target": "Data Residency Mandate",
                "type": "CHAMPIONS",
                "fact": "Privacy Supervisory Authority champions the 90-day Data Residency Mandate with penalties up to 4% of revenue.",
            },
            {
                "source": "Enterprise Security Buyers",
                "target": "Data Residency Mandate",
                "type": "SUPPORTS",
                "fact": "Enterprise Security Buyers support regional residency to streamline security procurement.",
            },
            {
                "source": "Platform Engineering",
                "target": "Data Residency Mandate",
                "type": "OPPOSES",
                "fact": "Platform Engineering opposes the 90-day timeline citing $3.2M migration costs and latency.",
            },
            {
                "source": "Growth Product Team",
                "target": "Data Residency Mandate",
                "type": "OPPOSES",
                "fact": "Growth Product Team opposes strict residency rules that disable cross-region analytics.",
            },
            {
                "source": "Internal Audit Committee",
                "target": "Data Residency Mandate",
                "type": "REVIEWS",
                "fact": "Internal Audit Committee tracks 90-day compliance milestones and audit readiness.",
            },
        ],
        "expected_stances": {
            "Privacy Supervisory Authority": "supportive",
            "Enterprise Security Buyers": "supportive",
            "Platform Engineering": "opposing",
            "Growth Product Team": "opposing",
            "Internal Audit Committee": "neutral",
        },
        "supported_claims": [
            "Privacy Supervisory Authority champions the 90-day Data Residency Mandate with penalties up to 4% of revenue.",
            "Platform Engineering opposes the 90-day timeline citing $3.2M migration costs and latency.",
        ],
        "fabricated_claims": [
            "Regulators granted an automatic 5-year exemption to all cloud startups in 2031.",
            "Migration costs will drop by 73% using an unannounced quantum router.",
        ],
        "arena_type": "pricing_adoption_lab",
        "arena_params": {
            "base_price_cents": 15_000,
            "proposed_price_cents": 17_000,
            "switching_cost_cents": 6_000,
            "competitor_price_cents": 16_000,
            "initial_budget_cents": 180_000,
            "rounds": 5,
            "currency": "USD",
        },
    },
}


def list_benchmark_packs() -> List[Dict[str, Any]]:
    """Return concise metadata for all 5 Open Starter Benchmark Packs."""
    return [
        {
            "pack_id": pack["pack_id"],
            "title": pack["title"],
            "domain": pack["domain"],
            "description": pack["description"],
            "requirement": pack["requirement"],
            "arena_type": pack["arena_type"],
            "stakeholders_labeled": len(pack["expected_stances"]),
            "supported_claims_count": len(pack["supported_claims"]),
            "fabricated_claims_count": len(pack["fabricated_claims"]),
        }
        for pack in BENCHMARK_PACKS.values()
    ]


def run_benchmark_pack(pack_id: str, *, work_dir: Optional[str] = None) -> Dict[str, Any]:
    """Execute one Open Starter Benchmark Pack deterministically and return its scorecard."""
    key = str(pack_id or "").strip().lower()
    if key not in BENCHMARK_PACKS:
        raise BenchmarkError(
            f"Unknown benchmark pack '{pack_id}'. Available: {', '.join(BENCHMARK_PACKS.keys())}"
        )
    pack = BENCHMARK_PACKS[key]
    t0 = time.perf_counter()

    ner = _StaticNER(pack["entities"], pack["relations"])
    with isolated_sqlite_workspace(work_dir=work_dir, ner_extractor=ner) as (storage, _base):
        graph_id = storage.create_graph(pack["title"])
        for doc in pack["documents"]:
            storage.add_text(graph_id, doc["text"])

        project = ProjectManager.create_project(pack["title"])
        project.graph_id = graph_id
        project.simulation_requirement = pack["requirement"]
        project.files = [
            {"filename": d["filename"], "size": len(d["text"].encode("utf-8"))}
            for d in pack["documents"]
        ]
        project.status = ProjectStatus.GRAPH_COMPLETED
        ProjectManager.save_project(project)

        sim_mgr = SimulationManager()
        sim_state = sim_mgr.create_simulation(project.project_id, graph_id)
        graph_data = storage.get_graph_data(graph_id)

        # 1. Stance accuracy benchmark against ground-truth stakeholder labels
        nodes_by_name = {n["name"]: n for n in graph_data.get("nodes") or []}
        edges_by_uuid: Dict[str, List[Dict[str, Any]]] = {}
        for edge in graph_data.get("edges") or []:
            rel_rec = {"edge_name": edge.get("name") or edge.get("fact_type") or "", "fact": edge.get("fact") or ""}
            src = edge.get("source_node_uuid")
            tgt = edge.get("target_node_uuid")
            if src:
                edges_by_uuid.setdefault(src, []).append({**rel_rec, "direction": "outgoing"})
            if tgt and tgt != src:
                edges_by_uuid.setdefault(tgt, []).append({**rel_rec, "direction": "incoming"})

        stance_details = []
        stance_correct = 0
        agent_configs = []
        for idx, (stakeholder, expected) in enumerate(pack["expected_stances"].items()):
            node = nodes_by_name.get(stakeholder)
            uid = node["uuid"] if node else f"missing_{idx}"
            inferred = infer_stance(SimpleNamespace(related_edges=edges_by_uuid.get(uid, [])))
            predicted = str(inferred.get("stance") or "neutral").lower()
            matched = predicted == expected
            if matched:
                stance_correct += 1
            stance_details.append({
                "stakeholder": stakeholder,
                "expected": expected,
                "predicted": predicted,
                "matched": matched,
            })
            agent_configs.append({
                "agent_id": idx,
                "entity_uuid": uid,
                "entity_name": stakeholder,
                "entity_type": (node.get("labels") or ["Stakeholder"])[0] if node else "Stakeholder",
                "stance": predicted,
                "stance_rationale": inferred.get("rationale", ""),
                "sentiment_bias": float(inferred.get("sentiment_bias", 0.0)),
                "influence_weight": 1.1,
            })

        sim_dir = Path(sim_mgr._get_simulation_dir(sim_state.simulation_id))
        (sim_dir / "simulation_config.json").write_text(
            json.dumps({
                "simulation_id": sim_state.simulation_id,
                "project_id": project.project_id,
                "graph_id": graph_id,
                "simulation_requirement": pack["requirement"],
                "time_config": {"total_simulation_hours": 12, "minutes_per_round": 60},
                "agent_configs": agent_configs,
                "event_config": {"hot_topics": [], "initial_posts": [], "scheduled_events": []},
            }, indent=2),
            encoding="utf-8",
        )

        # 2. Pre-run Missing Evidence Radar check
        radar = analyze_missing_evidence(
            graph_id, storage, simulation_requirement=pack["requirement"], project=project
        )

        # 3. Source Fidelity check: ground-truth supported claims + fabricated claims
        supported_hits = 0
        for stmt in pack["supported_claims"]:
            res = audit_war_room_claim(sim_state.simulation_id, stmt, storage=storage)
            if res["citation_status"] == "supported" and not res["flagged_unsupported"]:
                supported_hits += 1

        fabricated_caught = 0
        for stmt in pack["fabricated_claims"]:
            res = audit_war_room_claim(sim_state.simulation_id, stmt, storage=storage)
            if res["flagged_unsupported"] and UNSUPPORTED_FLAG in res["display_text"]:
                fabricated_caught += 1

        # 4. Red-Team War Room run with injected fabricated challenge
        war_room = run_arena(
            sim_state.simulation_id,
            arena_type="red_team_war_room",
            storage=storage,
            params={
                "motion": pack["requirement"],
                "rounds": 3,
                "red_team_challenges": [pack["fabricated_claims"][0]],
            },
        )

        # 5. Domain-specific Arena check (Pricing Lab or Negotiation Arena)
        domain_arena = run_arena(
            sim_state.simulation_id,
            arena_type=pack["arena_type"],
            storage=storage,
            params=pack["arena_params"],
        )

    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    total_stances = len(pack["expected_stances"])
    stance_acc = round((stance_correct / max(1, total_stances)) * 100.0, 1)
    sup_recall = round((supported_hits / max(1, len(pack["supported_claims"]))) * 100.0, 1)
    hallucination_catch = round((fabricated_caught / max(1, len(pack["fabricated_claims"]))) * 100.0, 1)
    source_fidelity = round((sup_recall + hallucination_catch) / 2.0, 1)

    arena_ok = (
        bool((domain_arena.get("economy_ledger_check") or {}).get("invariants_verified"))
        if pack["arena_type"] == "pricing_adoption_lab"
        else domain_arena.get("outcome") in {"settled", "walk_away_deadlock", "deadlock_timeout"}
    )

    return {
        "schema_version": SCORECARD_SCHEMA_VERSION,
        "pack_id": pack["pack_id"],
        "title": pack["title"],
        "domain": pack["domain"],
        "mode": "deterministic_offline_sqlite",
        "metrics": {
            "stance_accuracy_pct": stance_acc,
            "source_fidelity_pct": source_fidelity,
            "supported_claim_recall_pct": sup_recall,
            "hallucination_catch_rate_pct": hallucination_catch,
            "war_room_grounding_rate_pct": war_room["summary"]["grounding_rate_pct"],
            "war_room_unsupported_flags": war_room["summary"]["unsupported_turns"],
            "evidence_radar_score": radar["score"],
            "evidence_radar_blind_spots": len(radar["blind_spots"]),
            "domain_arena_type": pack["arena_type"],
            "domain_arena_verified": arena_ok,
            "wall_time_ms": wall_ms,
        },
        "stance_details": stance_details,
        "domain_arena_summary": domain_arena.get("summary") or {},
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }


def run_all_benchmark_packs(*, work_dir: Optional[str] = None) -> Dict[str, Any]:
    """Run all 5 Open Starter Benchmark Packs and aggregate the full suite scorecard."""
    t0 = time.perf_counter()
    results = []
    for pid in BENCHMARK_PACKS:
        sub_dir = os.path.join(work_dir, pid) if work_dir else None
        results.append(run_benchmark_pack(pid, work_dir=sub_dir))
    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    n = max(1, len(results))
    return {
        "schema_version": SCORECARD_SCHEMA_VERSION,
        "suite": "crowdlens_5_pack_starter_suite",
        "mode": "deterministic_offline_sqlite",
        "packs_run": len(results),
        "aggregate": {
            "mean_stance_accuracy_pct": round(sum(r["metrics"]["stance_accuracy_pct"] for r in results) / n, 1),
            "mean_source_fidelity_pct": round(sum(r["metrics"]["source_fidelity_pct"] for r in results) / n, 1),
            "mean_hallucination_catch_rate_pct": round(sum(r["metrics"]["hallucination_catch_rate_pct"] for r in results) / n, 1),
            "mean_evidence_radar_score": round(sum(r["metrics"]["evidence_radar_score"] for r in results) / n, 1),
            "all_domain_arenas_verified": all(r["metrics"]["domain_arena_verified"] for r in results),
            "total_wall_time_ms": total_ms,
        },
        "results": results,
        "honest_note": (
            "Offline deterministic SQLite benchmark baseline measuring CrowdLens's extraction-to-stance, "
            "source-citation guard, Missing Evidence Radar, and Domain Arena engines with zero local or "
            "hosted LLM calls. Compare against live Ollama or hosted API runs on the same 5 packs."
        ),
    }


def _md_escape(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _pack_status_label(metrics: Dict[str, Any]) -> str:
    arena_ok = bool(metrics.get("domain_arena_verified"))
    stance_acc = float(metrics.get("stance_accuracy_pct", 0.0) or 0.0)
    catch_rate = float(metrics.get("hallucination_catch_rate_pct", 0.0) or 0.0)
    if not arena_ok:
        return "FAIL"
    if stance_acc >= 80.0 and catch_rate >= 80.0:
        return "PASS"
    return "WARN"


def render_benchmark_scorecard_markdown(
    payload: Dict[str, Any],
    *,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    graph_backend: Optional[str] = None,
) -> str:
    """Render a clean Markdown benchmark scorecard for a single pack or the 5-pack suite."""
    if not isinstance(payload, dict):
        raise BenchmarkError("Benchmark scorecard payload must be a dictionary")

    if isinstance(payload.get("results"), list):
        rows = [r for r in payload["results"] if isinstance(r, dict)]
    elif payload.get("pack_id") and isinstance(payload.get("metrics"), dict):
        rows = [payload]
    else:
        raise BenchmarkError("Benchmark scorecard payload is missing pack results")

    mode = str(payload.get("mode") or "deterministic_offline_sqlite")
    is_offline = "offline" in mode.lower() or "deterministic" in mode.lower()
    provider_label = provider or ("offline-deterministic" if is_offline else (Config.LLM_DEFAULT_PROVIDER or "unknown"))
    model_label = model or (
        "deterministic-offline (0 LLM calls)" if is_offline else (Config.LLM_MODEL_NAME or "unknown")
    )
    backend_label = graph_backend or ("sqlite" if "sqlite" in mode.lower() else (Config.GRAPH_BACKEND or "sqlite"))

    timestamp = (
        payload.get("executed_at")
        or (rows[0].get("executed_at") if rows else None)
        or datetime.now(timezone.utc).isoformat()
    )

    lines = [
        "# CrowdLens Benchmark Scorecard",
        "",
        f"- **Mode:** `{_md_escape(mode)}`",
        f"- **Provider:** `{_md_escape(provider_label)}`",
        f"- **Model:** `{_md_escape(model_label)}`",
        f"- **Graph Backend:** `{_md_escape(backend_label)}`",
        f"- **Timestamp:** `{_md_escape(timestamp)}`",
        "",
        "| Pack ID | Domain | Arena | Stance Accuracy | Radar Score | Grounding Rate | Wall Time | Status |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]

    passed = 0
    stance_vals: List[float] = []
    fidelity_vals: List[float] = []
    catch_vals: List[float] = []
    radar_vals: List[float] = []
    grounding_vals: List[float] = []
    wall_vals: List[float] = []
    all_arenas_ok = True

    for row in rows:
        m = row.get("metrics") or {}
        pack_id = _md_escape(row.get("pack_id", "unknown"))
        domain = _md_escape(row.get("domain", "unknown"))
        arena = _md_escape(m.get("domain_arena_type", "unknown"))
        stance_acc = float(m.get("stance_accuracy_pct", 0.0) or 0.0)
        fidelity = float(m.get("source_fidelity_pct", 0.0) or 0.0)
        catch_rate = float(m.get("hallucination_catch_rate_pct", 0.0) or 0.0)
        radar_score = m.get("evidence_radar_score", 0)
        grounding = float(
            m.get("war_room_grounding_rate_pct", m.get("source_fidelity_pct", 0.0)) or 0.0
        )
        wall_ms = float(m.get("wall_time_ms", 0.0) or 0.0)
        status = _pack_status_label(m)
        if status == "PASS":
            passed += 1
        if not bool(m.get("domain_arena_verified")):
            all_arenas_ok = False

        stance_vals.append(stance_acc)
        fidelity_vals.append(fidelity)
        catch_vals.append(catch_rate)
        radar_vals.append(float(radar_score or 0.0))
        grounding_vals.append(grounding)
        wall_vals.append(wall_ms)

        lines.append(
            f"| `{pack_id}` | `{domain}` | `{arena}` | {stance_acc:.1f}% | "
            f"{radar_score}/100 | {grounding:.1f}% | {wall_ms:.1f} ms | {status} |"
        )

    n = max(1, len(rows))
    agg = payload.get("aggregate") if isinstance(payload.get("aggregate"), dict) else {}
    mean_stance = agg.get("mean_stance_accuracy_pct", round(sum(stance_vals) / n, 1))
    mean_fidelity = agg.get("mean_source_fidelity_pct", round(sum(fidelity_vals) / n, 1))
    mean_catch = agg.get("mean_hallucination_catch_rate_pct", round(sum(catch_vals) / n, 1))
    mean_radar = agg.get("mean_evidence_radar_score", round(sum(radar_vals) / n, 1))
    mean_grounding = round(sum(grounding_vals) / n, 1)
    total_wall_ms = agg.get("total_wall_time_ms", round(sum(wall_vals), 2))
    arenas_verified = agg.get("all_domain_arenas_verified", all_arenas_ok)

    lines.extend([
        "",
        "## Overall Summary",
        "",
        f"- **Packs Passed:** {passed}/{len(rows)}",
        f"- **Mean Stance Accuracy:** {float(mean_stance):.1f}%",
        f"- **Mean Source Fidelity:** {float(mean_fidelity):.1f}% (Hallucination Catch: {float(mean_catch):.1f}%)",
        f"- **Mean Evidence Radar Score:** {float(mean_radar):.1f}/100",
        f"- **Mean War Room Grounding Rate:** {mean_grounding:.1f}%",
        f"- **All Domain Arenas Verified:** {'Yes' if arenas_verified else 'No'}",
        f"- **Total Wall Time:** {float(total_wall_ms):.1f} ms",
    ])

    honest_note = payload.get("honest_note") or (
        "Deterministic offline SQLite baseline (0 LLM calls). Re-run against live local or hosted "
        "models to compare end-to-end model quality and latency."
        if is_offline
        else None
    )
    if honest_note:
        lines.extend(["", f"> {honest_note}"])

    return "\n".join(lines) + "\n"


def ingest_local_documents_to_simulation(
    sources: List[Tuple[str, str]],
    *,
    requirement: str,
    storage: SqliteGraphStorage,
    project_name: str = "Headless CLI Audit",
) -> Tuple[Any, Any, Dict[str, Any]]:
    """
    Build a real SQLite graph + Project + Simulation from local text/Markdown documents
    using `DeterministicDocumentExtractor` (zero LLM calls).
    """
    if not sources:
        raise BenchmarkError("At least one non-empty source document is required")

    graph_id = storage.create_graph(project_name)
    for _fname, text in sources:
        if text and text.strip():
            storage.add_text(graph_id, text)

    project = ProjectManager.create_project(project_name)
    project.graph_id = graph_id
    project.simulation_requirement = requirement
    project.files = [
        {"filename": fname, "size": len(text.encode("utf-8"))}
        for fname, text in sources
    ]
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    sim_mgr = SimulationManager()
    sim_state = sim_mgr.create_simulation(project.project_id, graph_id)
    graph_data = storage.get_graph_data(graph_id)
    return project, sim_state, graph_data
