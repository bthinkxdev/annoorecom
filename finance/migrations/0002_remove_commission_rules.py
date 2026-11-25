"""Commission now lives on the vendor, so the rules table (and the per-entry link to it) goes."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0001_initial"),
        ("vendors", "0003_vendor_commission"),  # rates are copied onto vendors before the rules are dropped
    ]

    operations = [
        migrations.RemoveField(model_name="commissionentry", name="rule"),
        migrations.DeleteModel(name="CommissionRule"),
    ]
