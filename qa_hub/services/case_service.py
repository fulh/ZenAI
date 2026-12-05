"""把产品说明书交给 OpenAI 兼容模型，生成并落库测试用例。"""
import json
import logging
import re

from django.conf import settings

from qa_hub.models import ProductRequirement, TestCase

logger = logging.getLogger(__name__)

_FLOW_ALIASES = {
    'positive': 'positive',
    '正向': 'positive',
    '正向流': 'positive',
    'boundary': 'boundary',
    '边界': 'boundary',
    '边界值': 'boundary',
    'exception': 'exception',
    '异常': 'exception',
    '异常流': 'exception',
}
_FLOW_LABELS = {
    'positive': '正向流',
    'boundary': '边界值',
    'exception': '异常流',
}
_FLOW_PRIORITY = {
    'positive': 'P0',
    'boundary': 'P1',
    'exception': 'P2',
}
_REQUIRED_FLOWS = ('positive', 'boundary', 'exception')


class CaseGenerationError(Exception):
    """说明书无法交给模型，或模型没有返回可写入的用例。"""


def get_llm_client():
    api_key = getattr(settings, 'LLM_API_KEY', '') or ''
    if not api_key:
        raise CaseGenerationError(
            '未配置大模型密钥。请设置 OPENAI_API_KEY，或 DeepSeek / Qwen 的 API Key 与 Base URL。'
        )
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise CaseGenerationError('未安装 openai，无法调用兼容接口。') from exc

    kwargs = {'api_key': api_key}
    base_url = getattr(settings, 'LLM_BASE_URL', None)
    if base_url:
        kwargs['base_url'] = base_url
    return OpenAI(**kwargs)


def generate_testcases_from_prd(requirement_obj):
    """把说明书和目标地址发给模型，并批量写入 TestCase。"""
    content = (requirement_obj.prd_content or '').strip()
    if not content:
        raise CaseGenerationError(f'「{requirement_obj}」没有产品说明书内容。')

    payload = _request_cases(requirement_obj, missing_flows=())
    specs = _normalize_cases(payload, requirement_obj)
    missing = [flow for flow in _REQUIRED_FLOWS if flow not in {item['flow'] for item in specs}]
    if missing:
        payload = _request_cases(requirement_obj, missing_flows=missing)
        specs = _normalize_cases(payload, requirement_obj)
        missing = [flow for flow in _REQUIRED_FLOWS if flow not in {item['flow'] for item in specs}]
        if missing:
            names = '、'.join(_FLOW_LABELS[flow] for flow in missing)
            raise CaseGenerationError(f'模型返回的用例缺少：{names}。')

    created = TestCase.objects.bulk_create([
        TestCase(
            requirement=requirement_obj,
            title=spec['title'],
            priority=spec['priority'],
            precondition=spec['precondition'],
            steps=spec['steps'],
            latest_result=TestCase.Result.NOT_RUN,
        )
        for spec in specs
    ])
    if requirement_obj.status != ProductRequirement.Status.CASES_GENERATED:
        requirement_obj.status = ProductRequirement.Status.CASES_GENERATED
        requirement_obj.save(update_fields=['status'])
    return created


def _request_cases(requirement_obj, missing_flows):
    client = get_llm_client()
    reminder = ''
    if missing_flows:
        names = '、'.join(_FLOW_LABELS[flow] for flow in missing_flows)
        reminder = f'上次结果缺少{names}。这次必须同时包含正向流、边界值和异常流。'
    prompt = (
        '根据产品说明书设计测试用例，只返回 JSON，对象格式为 '
        '{"cases":[{"title":"","flow":"positive|boundary|exception","priority":"P0|P1|P2|P3",'
        '"precondition":"","steps":[{"step":1,"action":"","expected":""}]}]}.\n'
        'flow 必须覆盖三类：positive 正向流、boundary 边界值、exception 异常流。'
        '每类至少一条，步骤要能在目标网站上执行。\n'
        f'{reminder}\n'
        f'目标测试环境 URL：{requirement_obj.base_url}\n'
        f'需求标题：{requirement_obj.title}\n'
        f'产品说明书：\n{requirement_obj.prd_content}'
    )
    try:
        response = client.chat.completions.create(
            model=getattr(settings, 'LLM_MODEL', 'gpt-4o-mini'),
            temperature=0.2,
            response_format={'type': 'json_object'},
            messages=[
                {'role': 'system', 'content': '你是测试设计助手。只输出 JSON，不要解释。'},
                {'role': 'user', 'content': prompt},
            ],
        )
        raw = response.choices[0].message.content or '{}'
        payload = _load_json(raw)
    except CaseGenerationError:
        raise
    except Exception as exc:
        logger.exception('调用大模型生成用例失败')
        raise CaseGenerationError(f'调用大模型失败：{exc}') from exc
    if not isinstance(payload, dict):
        raise CaseGenerationError('模型没有返回 JSON 对象。')
    return payload


def _load_json(raw):
    text = (raw or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?', '', text, flags=re.IGNORECASE).strip()
        text = text.removesuffix('```').strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CaseGenerationError('模型返回的内容不是合法 JSON。') from exc


def _normalize_cases(payload, requirement_obj):
    raw_cases = payload.get('cases') or payload.get('test_cases') or []
    if not isinstance(raw_cases, list):
        raise CaseGenerationError('模型返回的 cases 不是列表。')
    specs = []
    for index, raw in enumerate(raw_cases, start=1):
        spec = _normalize_case(raw, requirement_obj, index)
        if spec:
            specs.append(spec)
    if not specs:
        raise CaseGenerationError('模型没有返回可写入的测试用例。')
    return specs


def _normalize_case(raw, requirement_obj, index):
    if not isinstance(raw, dict):
        return None
    flow = _FLOW_ALIASES.get(str(raw.get('flow') or raw.get('type') or '').strip().lower())
    if flow is None:
        flow = _FLOW_ALIASES.get(str(raw.get('flow') or raw.get('type') or '').strip())
    if flow is None:
        flow = _REQUIRED_FLOWS[(index - 1) % len(_REQUIRED_FLOWS)]
    priority = str(raw.get('priority') or _FLOW_PRIORITY[flow]).upper()
    if priority not in {'P0', 'P1', 'P2', 'P3'}:
        priority = _FLOW_PRIORITY[flow]
    steps = []
    raw_steps = raw.get('steps') if isinstance(raw.get('steps'), list) else []
    for step_index, step in enumerate(raw_steps, start=1):
        if not isinstance(step, dict):
            step = {'action': str(step)}
        action = str(step.get('action') or '').strip()
        expected = str(step.get('expected') or '').strip()
        if not action and not expected:
            continue
        steps.append({
            'step': _as_int(step.get('step'), step_index),
            'action': action or f'打开 {requirement_obj.base_url}',
            'expected': expected or '页面表现与说明书一致',
        })
    if not steps:
        steps = [{
            'step': 1,
            'action': f'打开 {requirement_obj.base_url}',
            'expected': '页面可访问',
        }]
    label = _FLOW_LABELS[flow]
    title = str(raw.get('title') or f'{requirement_obj.title} {label} {index}').strip()
    if label not in title:
        title = f'【{label}】{title}'
    return {
        'flow': flow,
        'title': title[:200],
        'priority': priority,
        'precondition': str(raw.get('precondition') or f'可访问 {requirement_obj.base_url}').strip(),
        'steps': steps,
    }


def _as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
