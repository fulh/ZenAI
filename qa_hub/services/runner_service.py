"""用 Playwright 打开目标站，把用例步骤交给 AI Agent，失败时自动提单。"""
import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from qa_hub.models import BugReport, TestCase, TestExecution
from qa_hub.services.case_service import CaseGenerationError, get_llm_client

logger = logging.getLogger(__name__)

_STEP_TIMEOUT_MS = 12000


class RunnerError(Exception):
    """浏览器或 Agent 未能开始执行。"""


class StepFailed(Exception):
    def __init__(self, step_no, observation, expected):
        self.step_no = step_no
        self.observation = observation
        self.expected = expected
        super().__init__(observation)


@dataclass
class ExecutionOutcome:
    execution: TestExecution
    bug: BugReport | None
    passed: bool


def execute_case_and_report_bug(testcase_obj) -> ExecutionOutcome:
    """创建执行记录，驱动浏览器跑完全部步骤；失败则截图并写入缺陷。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RunnerError('execute_case_and_report_bug 需要在同步上下文中调用。')

    # 先把外键和步骤读进内存，避免在异步浏览器流程里做 ORM。
    requirement = testcase_obj.requirement
    steps = _steps(testcase_obj)
    started = timezone.now()
    testcase_obj.latest_result = TestCase.Result.RUNNING
    testcase_obj.save(update_fields=['latest_result'])
    execution = TestExecution.objects.create(
        test_case=testcase_obj,
        status=TestExecution.Status.RUNNING,
        executed_at=started,
    )
    try:
        result = asyncio.run(_browse(
            base_url=requirement.base_url,
            title=testcase_obj.title,
            precondition=testcase_obj.precondition or '',
            steps=steps,
            execution_id=execution.pk,
        ))
    except Exception as exc:
        _finish_execution(
            execution,
            testcase_obj,
            TestExecution.Status.FAILED,
            f'浏览器执行中断：{exc}',
            started=started,
        )
        raise RunnerError(str(exc)) from exc

    if result['passed']:
        _finish_execution(
            execution,
            testcase_obj,
            TestExecution.Status.PASSED,
            result['log'],
            result['console_errors'],
            started,
        )
        return ExecutionOutcome(execution=execution, bug=None, passed=True)

    _finish_execution(
        execution,
        testcase_obj,
        TestExecution.Status.FAILED,
        result['log'],
        result['console_errors'],
        started,
        result.get('screenshot_name') or '',
    )
    bug = _create_bug(
        testcase_obj,
        execution,
        result['failed_step'],
        result['observation'],
        result['console_errors'],
        result.get('screenshot_name') or '',
    )
    return ExecutionOutcome(execution=execution, bug=bug, passed=False)


async def _browse(base_url, title, precondition, steps, execution_id):
    console_errors = []
    log_lines = [f'目标环境：{base_url}']
    try:
        from playwright.async_api import TimeoutError as PlaywrightTimeout
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RunnerError('未安装 playwright，无法启动浏览器。') from exc

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=getattr(settings, 'ZENAI_BROWSER_HEADLESS', True),
        )
        page = await browser.new_page(viewport={'width': 1280, 'height': 720})
        page.on('console', lambda msg: _remember_console(console_errors, msg))
        page.on('pageerror', lambda error: console_errors.append(f'[pageerror] {error}'))
        try:
            await page.goto(base_url, wait_until='domcontentloaded', timeout=30000)
        except PlaywrightTimeout as exc:
            failed_step = steps[0] if steps else {'step': 1, 'action': f'打开 {base_url}', 'expected': '页面成功打开'}
            return await _failure_result(
                page, execution_id, failed_step,
                f'打开 {base_url} 超时：{exc}',
                console_errors, log_lines,
            )

        for step in steps:
            try:
                observation = await _run_step(page, title, precondition, step)
            except (PlaywrightTimeout, StepFailed) as exc:
                if isinstance(exc, StepFailed):
                    failed_step = {**step, 'step': exc.step_no, 'expected': exc.expected}
                    observation = exc.observation
                else:
                    failed_step = step
                    observation = f'第 {step["step"]} 步操作超时：{exc}'
                return await _failure_result(
                    page, execution_id, failed_step, observation, console_errors, log_lines,
                )
            log_lines.append(f"步骤 {step['step']} 通过：{observation}")

        log_lines.append('结论：通过')
        return {
            'passed': True,
            'log': '\n'.join(log_lines),
            'console_errors': list(console_errors),
            'observation': '',
            'failed_step': None,
            'screenshot_name': '',
        }


async def _run_step(page, title, precondition, step):
    """优先把这一步交给 browser-use；否则由模型在当前页面上规划 Playwright 操作。"""
    try:
        return await _run_step_with_browser_use(page, step)
    except ImportError:
        logger.info('未安装 browser-use，改用页面 Agent 执行步骤')
    except StepFailed:
        raise
    except Exception as exc:
        logger.info('browser-use 执行本步失败，改用页面 Agent：%s', exc)
    return await _run_step_with_page_agent(page, title, precondition, step)


async def _run_step_with_browser_use(page, step):
    from browser_use import Agent

    task = (
        f"只执行这一步，不要继续后面的步骤。操作：{step['action']}。"
        f"完成后检查是否满足预期：{step.get('expected') or '页面无报错'}。"
        '如果做不到或预期不成立，最终结果必须包含 FAILED。'
    )
    agent = _build_browser_use_agent(Agent, task, _browser_use_llm(), page)
    history = await agent.run(max_steps=6)
    text = _history_text(history)
    if 'FAILED' in text.upper():
        raise StepFailed(step['step'], text or 'browser-use 判定本步失败', step.get('expected') or '')
    return text or f"browser-use 已执行：{step['action']}"


def _build_browser_use_agent(agent_cls, task, llm, page):
    last_error = None
    for kwargs in (
        {'task': task, 'llm': llm, 'page': page},
        {'task': task, 'llm': llm, 'browser_context': page.context},
    ):
        try:
            return agent_cls(**kwargs)
        except TypeError as exc:
            last_error = exc
    raise TypeError(last_error or 'browser-use 无法挂到当前 Playwright 页面')


def _browser_use_llm():
    model = getattr(settings, 'LLM_MODEL', 'gpt-4o-mini')
    api_key = getattr(settings, 'LLM_API_KEY', '')
    base_url = getattr(settings, 'LLM_BASE_URL', None)
    try:
        from browser_use.llm.openai.chat import ChatOpenAI
    except ImportError:
        from browser_use import ChatOpenAI
    kwargs = {'model': model, 'api_key': api_key}
    if base_url:
        kwargs['base_url'] = base_url
    try:
        return ChatOpenAI(**kwargs)
    except TypeError:
        kwargs.pop('base_url', None)
        if base_url:
            kwargs['openai_api_base'] = base_url
        return ChatOpenAI(**kwargs)


async def _run_step_with_page_agent(page, title, precondition, step):
    context = await _page_excerpt(page)
    try:
        plan = _plan_step(title, precondition, step, context)
    except CaseGenerationError as exc:
        raise StepFailed(step['step'], str(exc), step.get('expected') or '') from exc
    if plan.get('passed') is False and not plan.get('commands'):
        raise StepFailed(
            step['step'],
            plan.get('observation') or '模型判定当前页面不满足预期',
            step.get('expected') or '',
        )
    for command in plan.get('commands') or []:
        await _run_command(page, command, step)
    observation = plan.get('observation') or f"已执行：{step['action']}"
    expected = (step.get('expected') or '').strip()
    if plan.get('passed') is False:
        raise StepFailed(step['step'], observation, expected)
    if expected and not await _expected_visible(page, expected):
        raise StepFailed(step['step'], observation or f'页面上没有出现预期内容：{expected}', expected)
    return observation


def _plan_step(title, precondition, step, page_context):
    from qa_hub.services.case_service import _load_json

    client = get_llm_client()
    prompt = (
        '你在一个已经打开的网页上执行单步测试。只返回 JSON：'
        '{"passed":true,"observation":"","commands":[{"op":"click|fill|press|wait|assert_text|goto",'
        '"selector":"","value":""}]}。\n'
        'commands 是为了完成该步骤还需要的 Playwright 操作，selector 用 CSS 或 text= 前缀。'
        '如果当前页面已经满足预期，commands 可为空且 passed 为 true。'
        '如果无法完成或预期不成立，passed 为 false，并在 observation 写明看到的异常。\n'
        f'用例：{title}\n'
        f'前置条件：{precondition}\n'
        f"本步操作：{step['action']}\n"
        f"本步预期：{step.get('expected') or ''}\n"
        f'当前页面：\n{page_context}'
    )
    response = client.chat.completions.create(
        model=getattr(settings, 'LLM_MODEL', 'gpt-4o-mini'),
        temperature=0,
        response_format={'type': 'json_object'},
        messages=[
            {'role': 'system', 'content': '你是浏览器测试代理。只输出 JSON。'},
            {'role': 'user', 'content': prompt},
        ],
    )
    payload = _load_json(response.choices[0].message.content or '{}')
    if not isinstance(payload, dict):
        raise StepFailed(step['step'], '模型没有返回可执行的步骤计划', step.get('expected') or '')
    payload.setdefault('commands', [])
    return payload


async def _run_command(page, command, step):
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    if not isinstance(command, dict):
        return
    op = str(command.get('op') or '').strip().lower()
    selector = str(command.get('selector') or '').strip()
    value = str(command.get('value') or '')
    try:
        if op == 'click' and selector:
            await page.click(selector, timeout=_STEP_TIMEOUT_MS)
        elif op == 'fill' and selector:
            await page.fill(selector, value, timeout=_STEP_TIMEOUT_MS)
        elif op == 'press' and selector:
            await page.press(selector, value or 'Enter', timeout=_STEP_TIMEOUT_MS)
        elif op == 'wait' and selector:
            await page.wait_for_selector(selector, timeout=_STEP_TIMEOUT_MS)
        elif op == 'goto':
            await page.goto(value or selector, wait_until='domcontentloaded', timeout=30000)
        elif op == 'assert_text':
            visible = await _expected_visible(page, value or selector)
            if not visible:
                raise StepFailed(
                    step['step'],
                    f'页面上没有找到「{value or selector}」',
                    step.get('expected') or '',
                )
    except PlaywrightTimeout as exc:
        raise PlaywrightTimeout(f'{op} {selector} 超时') from exc


async def _expected_visible(page, expected):
    snippet = expected.strip()
    if not snippet:
        return True
    try:
        body = await page.inner_text('body', timeout=_STEP_TIMEOUT_MS)
    except Exception:
        return False
    return snippet[:40] in body


async def _page_excerpt(page):
    try:
        title = await page.title()
    except Exception:
        title = ''
    try:
        body = await page.inner_text('body', timeout=_STEP_TIMEOUT_MS)
    except Exception:
        body = ''
    return f'标题：{title}\n正文摘录：{body[:3000]}'


async def _failure_result(page, execution_id, step, observation, console_errors, log_lines):
    screenshot_name = await _save_screenshot(page, execution_id, step.get('step') or 1)
    log_lines.append(f"步骤 {step.get('step')} 失败：{observation}")
    if console_errors:
        log_lines.append('Console Error：\n' + '\n'.join(console_errors))
    log_lines.append('结论：失败，已自动提交缺陷')
    return {
        'passed': False,
        'log': '\n'.join(log_lines),
        'console_errors': list(console_errors),
        'observation': observation,
        'failed_step': step,
        'screenshot_name': screenshot_name,
    }


async def _save_screenshot(page, execution_id, failed_step):
    directory = Path(settings.MEDIA_ROOT) / 'bug_screenshots'
    directory.mkdir(parents=True, exist_ok=True)
    filename = f'bug_{execution_id}_step_{failed_step}.png'
    await page.screenshot(path=str(directory / filename), full_page=True)
    return f'bug_screenshots/{filename}'


def _create_bug(testcase_obj, execution, step, observation, console_errors, screenshot_name):
    failed_step = step.get('step') or 1
    title = f"【AI自动提单】{testcase_obj.title} - 第 {failed_step} 步验证失败"
    actual_parts = [observation or '本步断言失败或操作超时']
    if console_errors:
        actual_parts.append('浏览器 Console Error：\n' + '\n'.join(console_errors))
    bug = BugReport(
        requirement=testcase_obj.requirement,
        test_case=testcase_obj,
        execution=execution,
        title=title[:200],
        severity=_severity_for(testcase_obj.priority),
        status=BugReport.Status.ACTIVE,
        reproduce_steps=_markdown_steps(testcase_obj),
        actual_result='\n\n'.join(actual_parts),
        expected_result=step.get('expected') or '',
        creator=BugReport.Creator.AI,
    )
    if screenshot_name:
        bug.screenshot.name = screenshot_name
    bug.save()
    return bug


def _finish_execution(execution, testcase_obj, status, log, console_errors=(), started=None, screenshot_name=''):
    execution.status = status
    execution.execution_log = log
    execution.console_errors = '\n'.join(console_errors)
    if started is not None:
        execution.duration_seconds = round((timezone.now() - started).total_seconds(), 3)
    if screenshot_name:
        execution.screenshot.name = screenshot_name
    execution.save()
    testcase_obj.latest_result = (
        TestCase.Result.PASSED if status == TestExecution.Status.PASSED else TestCase.Result.FAILED
    )
    testcase_obj.save(update_fields=['latest_result'])


def _markdown_steps(testcase_obj):
    lines = []
    precondition = (testcase_obj.precondition or '').strip()
    if precondition:
        lines.extend(['**前置条件**', '', f'- {precondition}', ''])
    lines.extend(['**测试步骤**', ''])
    for step in _steps(testcase_obj):
        lines.append(f"{step['step']}. {step['action']}")
        if step.get('expected'):
            lines.append(f"   - 预期：{step['expected']}")
    return '\n'.join(lines)


def _steps(testcase_obj):
    raw_steps = testcase_obj.steps if isinstance(testcase_obj.steps, list) else []
    steps = []
    for index, step in enumerate(raw_steps, start=1):
        if not isinstance(step, dict):
            continue
        steps.append({
            'step': step.get('step') or index,
            'action': step.get('action') or '',
            'expected': step.get('expected') or '',
        })
    return steps


def _severity_for(priority):
    return {
        'P0': BugReport.Severity.CRITICAL,
        'P1': BugReport.Severity.MAJOR,
        'P2': BugReport.Severity.NORMAL,
        'P3': BugReport.Severity.HINT,
    }.get(priority, BugReport.Severity.NORMAL)


def _remember_console(bucket, msg):
    if getattr(msg, 'type', '') in {'error', 'warning'}:
        bucket.append(f"[console.{msg.type}] {msg.text}")


def _history_text(history):
    final = getattr(history, 'final_result', None)
    if callable(final):
        try:
            return str(final() or '')
        except Exception:
            return str(history)
    return str(history or '')
