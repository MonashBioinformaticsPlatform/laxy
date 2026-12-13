import pytest
from django.core.management import call_command


@pytest.mark.django_db
def test_no_missing_migrations():
    # Prod refuses to start if this fails, so catch it before deploy
    call_command("makemigrations", "--check", "--dry-run", verbosity=1)
