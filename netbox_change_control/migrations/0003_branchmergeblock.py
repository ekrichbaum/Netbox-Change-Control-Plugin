from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_change_control', '0002_changerequest_method_of_procedure'),
    ]

    operations = [
        migrations.CreateModel(
            name='BranchMergeBlock',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('branch_id', models.PositiveBigIntegerField(unique=True)),
            ],
        ),
    ]
