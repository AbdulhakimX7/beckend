import os

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Ixtiyoriy: .env da ADMIN_PASSWORD berilgan bo'lsa, birinchi adminni yaratadi"

    def handle(self, *args, **options):
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not password or User.objects.exists():
            self.stdout.write("Tayyor. Birinchi bo'lib Telegram orqali ro'yxatdan o'tgan odam admin bo'ladi.")
            return
        username = os.environ.get("ADMIN_USERNAME", "admin")
        User.objects.create_superuser(username=username, password=password, first_name="Admin")
        self.stdout.write(f"Admin yaratildi: {username}")
