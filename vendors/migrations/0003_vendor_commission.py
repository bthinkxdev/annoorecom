"""Vendor-level commission: add the fields and carry over the commission each vendor was already paying."""

from decimal import Decimal

from django.db import migrations, models


def copy_existing_commission(apps, schema_editor):
    """Approved vendors keep what they were charged: their own rule, else the global rule, else 10 %."""
    Vendor = apps.get_model("vendors", "Vendor")
    Rule = apps.get_model("finance", "CommissionRule")
    fallback = Rule.objects.filter(scope="global", is_active=True).first()
    own = {r.vendor_id: r for r in Rule.objects.filter(scope="vendor", is_active=True)}
    for vendor in Vendor.objects.exclude(status__in=["pending", "rejected"]):
        rule = own.get(vendor.pk) or fallback
        vendor.commission_type = rule.commission_type if rule else "percent"
        vendor.commission_rate = rule.rate if rule else Decimal("10.0000")
        vendor.save(update_fields=["commission_type", "commission_rate"])


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0001_initial"),
        ("vendors", "0002_vendor_initial_rating_vendor_rating_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="vendor",
            name="commission_rate",
            field=models.DecimalField(
                blank=True, decimal_places=4, max_digits=10, null=True, verbose_name="Commission rate",
                help_text="Percent (e.g. 10 = 10%) or AED per unit, depending on the type. Set by the Super Admin; applies to new orders only.",
            ),
        ),
        migrations.AddField(
            model_name="vendor",
            name="commission_type",
            field=models.CharField(
                choices=[("percent", "Percentage of net sales"), ("fixed_per_unit", "Fixed amount per unit")],
                default="percent", max_length=20, verbose_name="Commission type",
            ),
        ),
        migrations.RunPython(copy_existing_commission, migrations.RunPython.noop),
    ]
