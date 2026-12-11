from getpass import getpass
import os
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from booking.models import User


class Command(BaseCommand):
    help = "Создать первого администратора (один раз)."

    def add_arguments(self, parser):
        parser.add_argument("--username", default="admin")
        parser.add_argument("--email", default="admin@example.test")

    def handle(self, *args, **options):
        if User.objects.filter(role="ADM").exists():
            self.stdout.write("Администратор уже создан.")
            return
        password=os.getenv("POLYOT_ADMIN_PASSWORD") or getpass("Пароль администратора: ")
        user=User(username=options["username"],email=options["email"].lower(),role="ADM",is_staff=True,is_superuser=True)
        try:
            validate_email(user.email)
            if not 8<=len(password)<=128:
                raise ValidationError("Пароль должен содержать 8–128 символов.")
            validate_password(password,user)
            user.set_password(password)
            user.full_clean()
            user.save()
        except ValidationError as error:
            raise CommandError("; ".join(error.messages))
        self.stdout.write(self.style.SUCCESS("Администратор создан."))

