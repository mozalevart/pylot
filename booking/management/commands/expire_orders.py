from time import sleep
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone
from booking.models import Order
from booking.services import expire


class Command(BaseCommand):
    help = "Обновить статус истёкших броней и их незавершённых платежей."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true", help="Проверять сроки раз в минуту.")

    def expire_batch(self):
        now=timezone.now()
        candidates=Order.objects.filter(status="HOLD").filter(Q(payment_deadline__lte=now)|Q(flight__departure_at__lte=now))
        count=sum(expire(order) for order in candidates.iterator())
        self.stdout.write(f"Просрочено заказов: {count}")

    def handle(self,*args,**options):
        while True:
            self.expire_batch()
            if not options["watch"]:
                return
            close_old_connections()
            sleep(60)

