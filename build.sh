#!/usr/bin/env bash
set -o errexit

pip install --upgrade pip
pip install -r requirements.txt

cd System
python manage.py collectstatic --no-input
python manage.py migrate
python manage.py shell -c "from apps.accounts.models import User; u, created = User.objects.get_or_create(username='admin', defaults={'role': 'owner', 'is_superuser': True, 'is_staff': True, 'is_active': True}); u.role='owner'; u.is_superuser=True; u.is_staff=True; u.is_active=True; (u.set_password('admin123') if created else None); u.save()"
