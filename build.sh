#!/usr/bin/env bash
set -o errexit

pip install --upgrade pip
pip install -r requirements.txt

cd System
python manage.py collectstatic --no-input
python manage.py migrate
if [ -f "local_dump.json" ]; then
    python manage.py shell -c "from apps.sales.models import Product; import sys; sys.exit(0 if Product.objects.count() == 0 else 1)" && python manage.py loaddata local_dump.json || true
fi
python manage.py shell -c "from apps.accounts.models import User; u, created = User.objects.get_or_create(username='admin', defaults={'role': 'owner', 'is_superuser': True, 'is_staff': True, 'is_active': True}); u.role='owner'; u.is_superuser=True; u.is_staff=True; u.is_active=True; (u.set_password('admin123') if created else None); u.save()"
