import uuid

from django.db import migrations, models


def fill_tokens(apps, schema_editor):
    BusinessStaff = apps.get_model('business', 'BusinessStaff')
    for member in BusinessStaff.objects.all().only('pk'):
        BusinessStaff.objects.filter(pk=member.pk).update(schedule_token=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ('business', '0008_business_creation_request_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='businessstaff',
            name='whatsapp_alerts',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='businessstaff',
            name='schedule_token',
            field=models.UUIDField(null=True, editable=False),
        ),
        migrations.RunPython(fill_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='businessstaff',
            name='schedule_token',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
