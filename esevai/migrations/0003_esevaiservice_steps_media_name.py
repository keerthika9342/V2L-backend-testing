from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('esevai', '0002_esevaiservice_guide_description_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='esevaiservice',
            name='steps_media_name',
            field=models.SlugField(
                blank=True,
                help_text='Basename of the guide file in media/esevai/application_steps/',
                max_length=160,
            ),
        ),
    ]