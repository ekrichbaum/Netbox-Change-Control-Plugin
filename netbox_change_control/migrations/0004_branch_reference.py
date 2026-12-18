import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_branching', '0001_initial'),
        ('netbox_change_control', '0003_branchmergeblock'),
    ]

    operations = [
        migrations.CreateModel(
            name='BranchReference',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name_snapshot', models.CharField(max_length=100)),
                ('branch', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='change_control_reference', to='netbox_branching.branch')),
                ('change_request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='branch_references', to='netbox_change_control.changerequest')),
            ],
        ),
        migrations.AddField(
            model_name='changerequest',
            name='branch_link',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='netbox_change_control.branchreference'),
        ),
    ]
