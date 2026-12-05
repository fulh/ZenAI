from django.conf import settings
from django.contrib import admin, messages
from django.db.models import Count
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from simpleui.admin import AjaxAdmin

from qa_hub.models import BugReport, ProductRequirement, TestCase, TestExecution
from qa_hub.services.case_service import generate_testcases_from_prd
from qa_hub.services.runner_service import execute_case_and_report_bug

admin.site.site_header = settings.ZENAI_SITE_NAME
admin.site.site_title = settings.ZENAI_SITE_NAME
admin.site.index_title = settings.ZENAI_SITE_NAME

_TAG_TONES = {
    'draft': 'info',
    'approved': 'success',
    'cases_generated': 'success',
    'not_run': 'info',
    'pending': 'info',
    'running': 'warning',
    'passed': 'success',
    'failed': 'danger',
    'critical': 'danger',
    'major': 'warning',
    'normal': 'info',
    'hint': 'info',
    'active': 'danger',
    'confirmed': 'warning',
    'resolved': 'success',
    'closed': 'info',
}

_PRIORITY_COLORS = {
    'P0': '#f56c6c',
    'P1': '#e6a23c',
    'P2': '#409eff',
    'P3': '#409eff',
}


def el_tag(value, label):
    tone = _TAG_TONES.get(value, 'info')
    return format_html('<span class="el-tag el-tag--{}">{}</span>', tone, label)


class RequirementFilter(admin.SimpleListFilter):
    title = '所属需求'
    parameter_name = 'requirement'

    def lookups(self, request, model_admin):
        return [
            (str(item.pk), str(item))
            for item in ProductRequirement.objects.order_by('-created_at')
        ]

    def queryset(self, request, queryset):
        value = self.value()
        if value:
            return queryset.filter(requirement_id=value)
        return queryset


@admin.register(ProductRequirement)
class ProductRequirementAdmin(AjaxAdmin):
    list_display = ('req_id', 'title', 'target_url', 'status_tag', 'case_count', 'created_at')
    list_filter = ('status',)
    search_fields = ('code', 'title', 'prd_content', 'base_url')
    actions = ('ai_generate_cases',)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_case_count=Count('test_cases'))

    @admin.display(description='ID', ordering='id')
    def req_id(self, obj):
        return obj.pk

    @admin.display(description='目标URL', ordering='base_url')
    def target_url(self, obj):
        return obj.base_url

    @admin.display(description='需求状态', ordering='status')
    def status_tag(self, obj):
        return el_tag(obj.status, obj.get_status_display())

    @admin.display(description='已关联用例数', ordering='_case_count')
    def case_count(self, obj):
        return obj._case_count

    def ai_generate_cases(self, request, queryset):
        created = 0
        skipped = 0
        for requirement in queryset:
            if not (requirement.prd_content or '').strip():
                skipped += 1
                continue
            try:
                created += len(generate_testcases_from_prd(requirement))
            except Exception as exc:
                messages.error(request, f'{requirement}：{exc}')
        if created:
            messages.success(request, f'已生成 {created} 条测试用例。')
        if skipped:
            messages.warning(request, f'{skipped} 条需求没有说明书内容，已跳过。')
        if not created and not skipped:
            messages.warning(request, '未生成测试用例。')

    ai_generate_cases.short_description = '🤖 AI 解析说明书生成用例'
    ai_generate_cases.type = 'primary'
    ai_generate_cases.icon = 'fas fa-magic'


@admin.register(TestCase)
class TestCaseAdmin(AjaxAdmin):
    list_display = (
        'case_id',
        'title',
        'requirement',
        'priority_tag',
        'steps_preview',
        'result_tag',
    )
    list_filter = ('priority', 'latest_result')
    search_fields = ('title', 'precondition')
    autocomplete_fields = ('requirement',)
    list_select_related = ('requirement',)
    actions = ('ai_run_cases',)

    @admin.display(description='用例ID', ordering='id')
    def case_id(self, obj):
        return obj.pk

    @admin.display(description='优先级', ordering='priority')
    def priority_tag(self, obj):
        color = _PRIORITY_COLORS.get(obj.priority, '#409eff')
        return format_html(
            '<span class="el-tag" style="background-color:{};border-color:{};color:#fff;">{}</span>',
            color,
            color,
            obj.get_priority_display(),
        )

    @admin.display(description='测试步骤')
    def steps_preview(self, obj):
        rows = []
        for index, step in enumerate(obj.steps or [], start=1):
            if not isinstance(step, dict):
                continue
            rows.append((
                step.get('step') or index,
                step.get('action') or '',
                step.get('expected') or '',
            ))
        if not rows:
            return '-'
        return format_html_join(mark_safe('<br>'), '{}. {} → {}', rows)

    @admin.display(description='最新执行结果', ordering='latest_result')
    def result_tag(self, obj):
        return el_tag(obj.latest_result, obj.get_latest_result_display())

    def ai_run_cases(self, request, queryset):
        case_ids = list(queryset.values_list('pk', flat=True))
        if not case_ids:
            messages.warning(request, '请先选择要执行的测试用例。')
            return
        if settings.ZENAI_TEST_ASYNC:
            try:
                from qa_hub.tasks import run_cases_task
                run_cases_task.delay(case_ids)
            except Exception as exc:
                messages.error(request, f'异步队列不可用：{exc}')
                return
            messages.success(request, f'已将 {len(case_ids)} 条用例提交到 Celery 异步执行。')
            return
        passed = failed = bugs = 0
        cases = TestCase.objects.select_related('requirement').filter(pk__in=case_ids)
        for case in cases:
            try:
                outcome = execute_case_and_report_bug(case)
            except Exception as exc:
                failed += 1
                messages.error(request, f'{case}：{exc}')
                continue
            if outcome.passed:
                passed += 1
            else:
                failed += 1
                if outcome.bug:
                    bugs += 1
        if passed or failed:
            messages.success(
                request,
                f'已执行 {passed + failed} 条用例：通过 {passed}，失败 {failed}，自动提交缺陷 {bugs} 条。',
            )

    ai_run_cases.short_description = '🚀 启动 AI 自动测试'
    ai_run_cases.type = 'success'
    ai_run_cases.icon = 'fas fa-play'


@admin.register(TestExecution)
class TestExecutionAdmin(admin.ModelAdmin):
    list_display = ('test_case', 'status_tag', 'duration_seconds', 'executed_at')
    list_filter = ('status',)
    search_fields = ('test_case__title', 'execution_log', 'console_errors')
    autocomplete_fields = ('test_case',)

    @admin.display(description='执行状态')
    def status_tag(self, obj):
        return el_tag(obj.status, obj.get_status_display())


@admin.register(BugReport)
class BugReportAdmin(admin.ModelAdmin):
    list_display = (
        'bug_id',
        'title',
        'severity_tag',
        'status_tag',
        'related_case',
        'assignee_name',
        'screenshot_preview',
        'created_at',
    )
    list_filter = ('severity', 'status', RequirementFilter)
    search_fields = ('title', 'reproduce_steps', 'actual_result', 'expected_result')
    autocomplete_fields = ('requirement', 'test_case', 'execution', 'assignee')
    list_select_related = ('test_case', 'assignee', 'requirement')

    @admin.display(description='Bug ID', ordering='id')
    def bug_id(self, obj):
        return obj.pk

    @admin.display(description='严重程度', ordering='severity')
    def severity_tag(self, obj):
        return el_tag(obj.severity, obj.get_severity_display())

    @admin.display(description='Bug状态', ordering='status')
    def status_tag(self, obj):
        return el_tag(obj.status, obj.get_status_display())

    @admin.display(description='关联用例', ordering='test_case')
    def related_case(self, obj):
        return obj.test_case

    @admin.display(description='指派人', ordering='assignee')
    def assignee_name(self, obj):
        return obj.assignee or '-'

    @admin.display(description='报错截图')
    def screenshot_preview(self, obj):
        if not obj.screenshot:
            return '-'
        url = obj.screenshot.url
        return format_html(
            '<a href="{}" target="_blank" title="点击放大查看">'
            '<img src="{}" alt="报错截图" '
            'style="height:48px;width:48px;object-fit:cover;border-radius:4px;'
            'border:1px solid #ebeef5;" />'
            '</a>',
            url,
            url,
        )
