from django.db import migrations
from django.db.models import OuterRef, Subquery


def backfill_fileset_owner(apps, schema_editor):
    # Job input/output FileSets were sometimes created before the Job owner was
    # set, leaving owner NULL. FileSet access is now owner-based, so copy it from the Job.
    FileSet = apps.get_model("laxy_backend", "FileSet")
    Job = apps.get_model("laxy_backend", "Job")
    for field in ("input_files", "output_files"):
        owner = Job.objects.filter(**{field: OuterRef("pk")}, owner__isnull=False)
        FileSet.objects.filter(owner__isnull=True).update(
            owner=Subquery(owner.values("owner")[:1])
        )


class Migration(migrations.Migration):
    dependencies = [
        ("laxy_backend", "0029_userapikey"),
    ]

    operations = [
        migrations.RunPython(backfill_fileset_owner, migrations.RunPython.noop),
    ]
