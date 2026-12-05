"""兼容旧入口，实际生成交给 case_service。"""
from dataclasses import dataclass

from qa_hub.services.case_service import generate_testcases_from_prd


@dataclass
class GenerationBatch:
    created: int = 0
    skipped: int = 0
    by_llm: int = 0
    by_document: int = 0


def generate_cases_for_requirements(requirements) -> GenerationBatch:
    batch = GenerationBatch()
    for requirement in requirements:
        if not (requirement.prd_content or '').strip():
            batch.skipped += 1
            continue
        created = generate_testcases_from_prd(requirement)
        batch.created += len(created)
        batch.by_llm += len(created)
    return batch
