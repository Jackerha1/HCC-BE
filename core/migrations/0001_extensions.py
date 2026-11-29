"""Database extensions the schema relies on (uuid_generate_v4() column defaults)."""

from django.contrib.postgres.operations import CreateExtension
from django.db import migrations


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    run_before = [
        ("system", "0001_initial"), ("accounts", "0001_initial"), ("workspaces", "0001_initial"),
        ("files", "0001_initial"), ("applications", "0001_initial"), ("datasets", "0001_initial"),
    ]
    operations = [CreateExtension("uuid-ossp")]
