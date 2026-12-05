from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('esevai', '0003_esevaiservice_steps_media_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='esevaiservice',
            name='service_image',
            field=models.ImageField(
                blank=True,
                help_text='Service image stored in media/esevai/service_images/',
                null=True,
                upload_to='esevai/service_images/',
            ),
        ),
    ]