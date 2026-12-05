"""Celery 入口。未安装 Celery 时管理命令仍可同步调用执行器。"""
from qa_hub.models import TestCase
from qa_hub.services.runner_service import execute_case_and_report_bug


def run_cases(case_ids):
    cases = TestCase.objects.select_related('requirement').filter(pk__in=list(case_ids))
    return [execute_case_and_report_bug(case) for case in cases]


try:
    from celery import shared_task
except ImportError:
    shared_task = None

if shared_task is not None:
    run_cases_task = shared_task(name='qa_hub.run_cases')(run_cases)
else:
    def run_cases_task(case_ids):
        return run_cases(case_ids)

    def _run_now(case_ids):
        return run_cases(case_ids)

    run_cases_task.delay = _run_now
