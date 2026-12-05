import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('qa_hub', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='bugreport',
            name='created_at',
            field=models.DateTimeField(
                auto_now_add=True,
                default=django.utils.timezone.now,
                verbose_name='创建时间',
            ),
            preserve_default=False,
        ),
        migrations.AlterModelOptions(
            name='bugreport',
            options={
                'ordering': ['-created_at'],
                'verbose_name': 'Bug 缺陷',
                'verbose_name_plural': 'Bug 缺陷列表',
            },
        ),
    ]
