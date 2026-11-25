from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("vendors", "0003_vendor_commission"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="vendor",
            constraint=models.CheckConstraint(
                condition=models.Q(("commission_rate__isnull", True), ("commission_rate__gte", 0), _connector="OR"),
                name="vendor_commission_rate_non_negative",
            ),
        ),
        migrations.AddConstraint(
            model_name="vendor",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("commission_type", "percent"), _negated=True),
                    ("commission_rate__isnull", True),
                    ("commission_rate__lte", 100),
                    _connector="OR",
                ),
                name="vendor_commission_percent_max_100",
            ),
        ),
        migrations.AddConstraint(
            model_name="vendor",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["pending", "rejected"]), ("commission_rate__isnull", False), _connector="OR"),
                name="vendor_commission_set_when_approved",
            ),
        ),
    ]
