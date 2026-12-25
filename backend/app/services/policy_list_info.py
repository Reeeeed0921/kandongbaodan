"""Read-only list metadata projected from an existing, validated summary cache."""

from app.schemas.summary import (
    SUMMARY_SCHEMA_VERSION,
    InsuranceType,
    SummaryFact,
    SummaryFactStatus,
    validate_fact,
)
from app.services.summary_pipeline import SummaryCacheStore


def _field(fact: SummaryFact, *, insurance_type: bool = False) -> dict:
    if validate_fact(fact):
        return {"status": "check_failed", "value": None}
    value = fact.value.strip() if fact.value and fact.status == SummaryFactStatus.FOUND else None
    if insurance_type and value is not None and value not in {item.value for item in InsuranceType}:
        return {"status": "unclear", "value": None}
    return {"status": fact.status.value, "value": value}


def policy_list_summary_info(policy_id: str, status: str, cache: SummaryCacheStore) -> dict:
    """Never generates summaries, retrieves documents, or loads AI models.

    Call only after the list has been filtered to the current policy owner.
    Missing, incompatible and corrupt caches remain distinct from not_found.
    """
    if status != "ready":
        return {"status": "unavailable" if status == "failed" else "pending"}
    entry = cache.read(policy_id)
    if entry is None:
        return {"status": "unavailable" if cache.path(policy_id).exists() else "not_generated"}
    if entry.schema_version != SUMMARY_SCHEMA_VERSION or entry.summary.policy_id != policy_id:
        return {"status": "unavailable"}
    return {
        "status": "available",
        "insurer": _field(entry.summary.basic_info.insurer),
        "insurance_type": _field(entry.summary.basic_info.insurance_type, insurance_type=True),
    }
