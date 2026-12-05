"""兼容旧入口，实际执行交给 runner_service。"""
from dataclasses import dataclass

from qa_hub.models import TestCase
from qa_hub.services.runner_service import execute_case_and_report_bug


@dataclass
class RunResult:
    total: int = 0
    passed: int = 0
    failed: int = 0
    bugs: int = 0


def execute_case_ids(case_ids) -> RunResult:
    cases = TestCase.objects.select_related('requirement').filter(pk__in=list(case_ids))
    return execute_cases(cases)


def execute_cases(cases) -> RunResult:
    result = RunResult()
    for case in cases:
        result.total += 1
        outcome = execute_case_and_report_bug(case)
        if outcome.passed:
            result.passed += 1
        else:
            result.failed += 1
            if outcome.bug:
                result.bugs += 1
    return result
