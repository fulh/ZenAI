from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


def validate_test_steps(value):
    """测试步骤格式：[{"step": 1, "action": "...", "expected": "..."}]。"""
    if not value:
        return
    if not isinstance(value, list):
        raise ValidationError('测试步骤必须是 JSON 列表。')
    required = {'step', 'action', 'expected'}
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise ValidationError(f'第 {index} 步必须是对象。')
        missing = required - item.keys()
        if missing:
            names = '、'.join(sorted(missing))
            raise ValidationError(f'第 {index} 步缺少字段：{names}。')


class ProductRequirement(models.Model):
    """产品说明书（PRD），测试用例的上游输入。"""

    class Status(models.TextChoices):
        DRAFT = 'draft', '草稿'
        APPROVED = 'approved', '评审通过'
        CASES_GENERATED = 'cases_generated', '已生成用例'

    code = models.CharField('需求编号', max_length=32, unique=True)
    title = models.CharField('需求标题', max_length=200)
    base_url = models.URLField('目标测试环境URL', max_length=500)
    prd_content = models.TextField('产品说明书内容', blank=True)
    status = models.CharField(
        '需求状态',
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '产品需求'
        verbose_name_plural = '产品需求/PRD'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.code} {self.title}'


class TestCase(models.Model):
    """由 PRD 派生、可供 AI 执行的测试用例。"""

    class Priority(models.TextChoices):
        P0 = 'P0', 'P0'
        P1 = 'P1', 'P1'
        P2 = 'P2', 'P2'
        P3 = 'P3', 'P3'

    class Result(models.TextChoices):
        NOT_RUN = 'not_run', '未执行'
        PASSED = 'passed', '通过'
        FAILED = 'failed', '失败'
        RUNNING = 'running', '执行中'

    requirement = models.ForeignKey(
        ProductRequirement,
        verbose_name='所属需求',
        on_delete=models.CASCADE,
        related_name='test_cases',
    )
    title = models.CharField('用例标题', max_length=200)
    priority = models.CharField(
        '优先级',
        max_length=2,
        choices=Priority.choices,
        default=Priority.P2,
    )
    precondition = models.TextField('前置条件', blank=True)
    steps = models.JSONField(
        '测试步骤',
        default=list,
        blank=True,
        validators=[validate_test_steps],
        help_text='格式：[{"step": 1, "action": "...", "expected": "..."}]',
    )
    latest_result = models.CharField(
        '最新执行结果',
        max_length=20,
        choices=Result.choices,
        default=Result.NOT_RUN,
    )

    class Meta:
        verbose_name = '测试用例'
        verbose_name_plural = '测试用例库'
        ordering = ['-id']

    def __str__(self):
        return self.title


class TestExecution(models.Model):
    """browser-use / Playwright 对单条用例的一次自动执行。"""

    class Status(models.TextChoices):
        PENDING = 'pending', '待执行'
        RUNNING = 'running', '执行中'
        PASSED = 'passed', '通过'
        FAILED = 'failed', '失败'

    test_case = models.ForeignKey(
        TestCase,
        verbose_name='测试用例',
        on_delete=models.CASCADE,
        related_name='executions',
    )
    status = models.CharField(
        '执行状态',
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    execution_log = models.TextField('AI 执行详细日志', blank=True)
    screenshot = models.ImageField(
        '失败截图',
        upload_to='qa_hub/screenshots/',
        blank=True,
    )
    console_errors = models.TextField('控制台报错信息', blank=True)
    duration_seconds = models.FloatField('执行耗时（秒）', null=True, blank=True)
    executed_at = models.DateTimeField('执行时间', default=timezone.now)

    class Meta:
        verbose_name = 'AI测试执行记录'
        verbose_name_plural = 'AI测试执行记录'
        ordering = ['-executed_at']

    def __str__(self):
        return f'{self.test_case} [{self.get_status_display()}]'


class BugReport(models.Model):
    """测试失败后对标禅道提单的缺陷单。"""

    class Severity(models.TextChoices):
        CRITICAL = 'critical', '致命'
        MAJOR = 'major', '严重'
        NORMAL = 'normal', '一般'
        HINT = 'hint', '提示'

    class Status(models.TextChoices):
        ACTIVE = 'active', '激活'
        CONFIRMED = 'confirmed', '已确认'
        RESOLVED = 'resolved', '已解决'
        CLOSED = 'closed', '已关闭'

    class Creator(models.TextChoices):
        AI = 'ai', 'AI Agent'
        HUMAN = 'human', '人工'

    requirement = models.ForeignKey(
        ProductRequirement,
        verbose_name='关联需求',
        on_delete=models.CASCADE,
        related_name='bug_reports',
    )
    test_case = models.ForeignKey(
        TestCase,
        verbose_name='触发的测试用例',
        on_delete=models.CASCADE,
        related_name='bug_reports',
    )
    execution = models.ForeignKey(
        TestExecution,
        verbose_name='关联执行记录',
        on_delete=models.CASCADE,
        related_name='bug_reports',
    )
    title = models.CharField('Bug标题', max_length=200)
    severity = models.CharField(
        '严重程度',
        max_length=20,
        choices=Severity.choices,
        default=Severity.MAJOR,
    )
    status = models.CharField(
        'Bug状态',
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    reproduce_steps = models.TextField(
        '重现步骤',
        blank=True,
        help_text='支持 Markdown',
    )
    actual_result = models.TextField('实际结果', blank=True)
    expected_result = models.TextField('预期结果', blank=True)
    screenshot = models.ImageField(
        '现场报错截图',
        upload_to='bug_screenshots/',
        blank=True,
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name='指派给',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_bugs',
    )
    creator = models.CharField(
        '创建人',
        max_length=20,
        choices=Creator.choices,
        default=Creator.AI,
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = 'Bug 缺陷'
        verbose_name_plural = 'Bug 缺陷列表'
        ordering = ['-created_at']

    def __str__(self):
        return self.title
