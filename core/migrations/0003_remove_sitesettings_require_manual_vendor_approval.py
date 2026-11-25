from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_alter_auditlog_category"),
    ]

    operations = [
        migrations.RemoveField(model_name="sitesettings", name="require_manual_vendor_approval"),
    ]
