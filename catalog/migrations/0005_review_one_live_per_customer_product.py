from django.db import migrations, models


def reject_duplicate_live_reviews(apps, schema_editor):
    """Keep the newest live review per (customer, product); older duplicates are REJECTED, never deleted."""
    Review = apps.get_model("catalog", "Review")
    seen = set()
    for review in Review.objects.exclude(moderation_status="rejected").order_by("-created_at", "-pk"):
        key = (review.customer_id, review.product_id)
        if key in seen:
            review.moderation_status = "rejected"
            review.save(update_fields=["moderation_status"])
        else:
            seen.add(key)


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0004_category_icon_image"),
    ]

    operations = [
        migrations.RunPython(reject_duplicate_live_reviews, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="review",
            constraint=models.UniqueConstraint(
                condition=models.Q(("moderation_status", "rejected"), _negated=True),
                fields=("customer", "product"),
                name="cat_review_one_live_per_customer_product",
            ),
        ),
    ]
