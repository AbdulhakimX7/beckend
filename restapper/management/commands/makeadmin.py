from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Berilgan loginni admin qiladi: python manage.py makeadmin LOGIN"

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, username, **options):
        user = User.objects.filter(username__iexact=username).first()
        if not user:
            raise CommandError(f"«{username}» topilmadi. Mavjud loginlar: " + ", ".join(User.objects.values_list("username", flat=True)))
        user.is_superuser = user.is_staff = True
        user.save()
        user.profile.role = "admin"
        user.profile.approved = True
        user.profile.save()
        self.stdout.write(f"{user.username} endi admin.")
