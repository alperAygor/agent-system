"""Minimal valid agent output fixtures for skip-llm dry-run."""

from __future__ import annotations

from vram_manager import AgentPhase
from schema_validator import validate_phase_output


def _long_text(words: int) -> str:
    base = "Bu bir test rapor paragrafıdır ve akademik ton kullanır. "
    return (base * ((words // 6) + 1))[: words * 6]


def strategy_fixture() -> dict:
    products = []
    for i in range(3):
        products.append({
            "product_name": f"Ürün {i + 1}",
            "value_proposition": "Dijital bankacılık değer önerisi",
            "target_segment": "KOBİ ve bireysel",
            "revenue_model": "Abonelik + işlem komisyonu",
            "regulatory_risk": {
                "level": "medium",
                "details": "BDDK uyum gereksinimleri",
                "mitigations": ["Uyum programı"],
            },
            "mvp_scope": ["Temel onboarding", "6 ay MVP"],
            "competitive_advantage": "Yerel regülasyon uzmanlığı",
        })
    data = {
        "executive_summary": _long_text(40),
        "reasoning_chain": [
            {"step": n, "thought": f"Adım {n} analizi", "evidence": "Test kanıtı", "evidence_gap": False}
            for n in range(1, 9)
        ],
        "product_framework": products,
        "search_references": [{"title": "Test", "url": "https://example.com", "relevance": "high"}],
    }
    return data


def persona_fixture() -> dict:
    personas = []
    for pid, name in [("A", "Emekli"), ("B", "Genç"), ("C", "Esnaf")]:
        personas.append({
            "persona_id": pid,
            "name": name,
            "age": 35,
            "profile_summary": f"{name} profili",
            "product_evaluations": [
                {
                    "product_name": f"Ürün {i + 1}",
                    "desirability_score": 7.5,
                    "usability_score": 7.0,
                    "trust_score": 8.0,
                    "adoption_likelihood": "medium",
                    "friction_points": [
                        "Karmaşık onboarding süreci",
                        "Güven eksikliği ve yavaş müşteri desteği",
                    ],
                }
                for i in range(3)
            ],
            "top_friction_points": ["Güven", "Hız"],
            "design_demands": [
                "Basit ve erişilebilir arayüz",
                "Büyük font ve yüksek kontrast",
                "Sesli geri bildirim desteği",
            ],
        })
    data = {
        "personas": personas,
        "cross_persona_insights": ["Ortak güven ihtiyacı"],
        "prioritized_design_changes": [
            {"priority": "P0", "change": "Mobil-first UX ve sade onboarding", "affected_personas": ["A", "B", "C"]},
        ],
    }
    return data


def coding_fixture(run_id: str) -> dict:
    png_rel = f"outputs/{run_id}/png/slide_01.png"
    data = {
        "analysis_summary": {
            "datasets_analyzed": ["test.csv"],
            "key_findings": ["Test bulgusu"],
            "statistical_metrics": {"mean": 1.0},
        },
        "scripts": [
            {
                "name": "analysis",
                "description": "Test analiz",
                "code": "print('ok')",
                "expected_outputs": ["stdout"],
            },
            {
                "name": "slides",
                "description": "Test sunum",
                "code": "print('slides')",
                "expected_outputs": ["pptx"],
            },
        ],
        "pptx_path": f"outputs/{run_id}/slides/hackathon_presentation.pptx",
        "slide_png_paths": [png_rel],
        "slide_count": 12,
    }
    return data


def report_fixture() -> dict:
    md = "# Test Proje Raporu\n\n" + _long_text(8500)
    data = {
        "title": "Test Proje Teslim Raporu",
        "word_count": len(md.split()),
        "full_report_markdown": md,
        "sections": [{"section_number": 1, "section_title": "Giriş", "word_count": 500}],
        "bibliography": [{"citation": "Test Kaynak", "url": "https://example.com", "access_date": "2026-05-31"}],
        "executive_summary_tr": _long_text(50),
    }
    return data


def jury_fixture() -> dict:
    categories = [
        "hidden_costs", "data_retention", "infra_scale", "regulatory_gap", "competitive_moat",
        "user_acquisition", "operational_risk", "financial_model", "tech_debt", "market_timing",
    ]
    questions = []
    for i, cat in enumerate(categories, 1):
        questions.append({
            "question_number": i,
            "category": cat,
            "question": f"Soru {i}?",
            "jury_persona": "CFO",
            "brutality_score": 8,
            "defense_strategy": {
                "opening_hook": "Hook",
                "core_argument": "Argüman",
                "supporting_data": "Veri",
                "pivot_if_pressed": "Pivot",
                "confidence_level": "high",
            },
        })
    data = {
        "jury_questions": questions,
        "defense_document_markdown": "# Jüri Savunması\n\n" + _long_text(900),
        "overall_readiness_score": 8.5,
    }
    return data


def vision_fixture() -> dict:
    return {
        "overall_pass": True,
        "slides_audited": 1,
        "summary": "Dry-run vision pass",
        "issues": [],
    }


def critic_pass_fixture() -> dict:
    return {"pass": True, "score": 9, "issues": [], "revision_instructions": ""}


def load_fixture(phase: AgentPhase, run_id: str = "") -> dict:
    mapping = {
        AgentPhase.STRATEGY: strategy_fixture,
        AgentPhase.PERSONA: persona_fixture,
        AgentPhase.CODING: lambda: coding_fixture(run_id),
        AgentPhase.COPYWRITING: report_fixture,
        AgentPhase.JURY: jury_fixture,
    }
    fn = mapping.get(phase)
    if not fn:
        raise ValueError(f"No fixture for phase {phase}")
    return fn()
