"""Phase 1 & Phase 2 Self-Learning Engine for Agent Hub."""

from .bandit_router import (
    classify_task_cluster,
    find_negative_lift_candidates,
    is_local_brain,
    recommend_brains,
    record_routing_outcome,
    retire_negative_lift_memories,
    score_routing_stat,
)
from .context_pack import build_context_pack
from .evaluator import evaluate_case, run_eval_suite
from .event_bridge import evaluate_graph_triggers
from .evolver import (
    approve_proposal,
    compute_pareto_frontier,
    evolve_asset,
    reject_proposal,
    rollback_proposal,
)
from .memory_engine import (
    export_scope_playbook_md,
    record_human_verdict,
    record_memory,
    score_relevance,
    tokenize,
)
from .poison_guard import check_text_safety
from .security_hardener import (
    classify_security_incident,
    list_synthesized_gauntlet_probes,
    record_security_hardening,
)
from .skill_synthesizer import mine_recurring_patterns, synthesize_skill_candidate

__all__ = [
    "approve_proposal",
    "build_context_pack",
    "check_text_safety",
    "classify_security_incident",
    "classify_task_cluster",
    "compute_pareto_frontier",
    "evaluate_case",
    "evaluate_graph_triggers",
    "evolve_asset",
    "export_scope_playbook_md",
    "find_negative_lift_candidates",
    "is_local_brain",
    "list_synthesized_gauntlet_probes",
    "mine_recurring_patterns",
    "recommend_brains",
    "record_human_verdict",
    "record_memory",
    "record_routing_outcome",
    "record_security_hardening",
    "reject_proposal",
    "retire_negative_lift_memories",
    "rollback_proposal",
    "run_eval_suite",
    "score_relevance",
    "score_routing_stat",
    "synthesize_skill_candidate",
    "tokenize",
]
