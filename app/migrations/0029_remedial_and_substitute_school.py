from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def backfill_school(apps, schema_editor):
    database = schema_editor.connection.alias
    classes = apps.get_model("app", "Class").objects.using(database)
    school_id = classes.filter(pk=OuterRef("class_ref_id")).values("school_id")
    for name in ("Remedial", "TeacherSubstitute"):
        model = apps.get_model("app", name)
        model.objects.using(database).filter(school_id__isnull=True).update(
            school_id=Subquery(school_id)
        )


class Migration(migrations.Migration):
    dependencies = [("app", "0028_homework_status_and_remedial")]

    operations = [
        migrations.AddField(
            model_name="remedial",
            name="school",
            field=models.ForeignKey(
                null=True, on_delete=models.CASCADE, to="app.school"
            ),
        ),
        migrations.AddField(
            model_name="teachersubstitute",
            name="school",
            field=models.ForeignKey(
                null=True, on_delete=models.CASCADE, to="app.school"
            ),
        ),
        migrations.RunPython(backfill_school, migrations.RunPython.noop),
    ]
