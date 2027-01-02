from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("aitdetmaprosapp", "0012_alter_machineaudioanalysis_audio_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="machineaudiomodel",
            name="classifier_revision",
            field=models.PositiveSmallIntegerField(default=1),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="machineaudiomodel",
            name="classifier_revision",
            field=models.PositiveSmallIntegerField(default=2),
        ),
    ]
