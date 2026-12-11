from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from django.core.management import call_command
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from .models import Flight, Order, Passenger, Payment, User
from . import services as s


class PurchaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", flights=8, verbosity=0)
        cls.user=User.objects.create_user("buyer","buyer@example.test","Test-password-123")
        cls.other=User.objects.create_user("other","other@example.test","Test-password-123")
        cls.f=Flight.objects.order_by("departure_at").first()
        cls.seat=next(iter(s.seat_codes(s.cabin(cls.f))))

    def test_purchase_and_snapshot(self):
        self.client.force_login(self.user)
        from zoneinfo import ZoneInfo
        local_date=self.f.departure_at.astimezone(ZoneInfo(self.f.race.departure.timezone)).date()
        search=self.client.get(reverse("search"),{"departure":self.f.race.departure_id,
            "arrival":self.f.race.arrival_id,"date":local_date})
        self.assertContains(search, reverse("flight",args=[self.f.pk]))
        self.assertContains(self.client.get(reverse("flight",args=[self.f.pk])),s.local_dates(self.f)[0])
        response=self.client.post(reverse("reserve",args=[self.f.pk]),{"seats":[self.seat]})
        order=Order.objects.get()
        self.assertRedirects(response,reverse("order",args=[order.pk]))
        response=self.client.post(reverse("passenger_new"),dict(first_name="Иван",last_name="Тестов",
            birth_date="1990-01-01",document_type="RF_PASSPORT",document_number="0012 123456"))
        self.assertEqual(response.status_code,302)
        card=Passenger.objects.get()
        self.assertEqual(card.document_number,"0012123456")
        form_path=reverse("order",args=[order.pk])
        pos=order.positions.get()
        self.assertEqual(self.client.post(form_path,{"email":self.user.email,f"p_{pos.pk}":card.pk,f"i_{pos.pk}":"on"}).status_code,302)
        order.refresh_from_db()
        self.assertEqual(order.total,pos.ticket_price+500)
        response=self.client.post(reverse("pay",args=[order.pk]))
        self.assertEqual(response.status_code,302)
        self.assertContains(self.client.get(response.url),"Имитатор оплаты")
        for _ in range(2):
            self.assertRedirects(self.client.post(response.url,{"result":"success"}),form_path)
        card.delete()
        pos.refresh_from_db()
        self.assertIsNone(pos.passenger_id)
        self.assertEqual(pos.last_name,"Тестов")
        Order.objects.filter(pk=order.pk).update(payment_deadline=timezone.now()-timedelta(seconds=1))
        order.refresh_from_db()
        self.assertEqual(order.effective_status,"PAID")
        self.assertIn(self.seat,s.occupied(self.f,timezone.now()))
        self.assertEqual(Payment.objects.filter(status="SUCCEEDED").count(),1)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(form_path).status_code,404)

    def test_expired_booking_is_reusable(self):
        order=s.reserve(self.user,self.f.pk,[self.seat])
        Order.objects.filter(pk=order.pk).update(payment_deadline=timezone.now()-timedelta(seconds=1))
        new=s.reserve(self.other,self.f.pk,[self.seat])
        self.assertNotEqual(order.pk,new.pk)
        call_command("expire_orders")
        order.refresh_from_db()
        self.assertEqual(order.status,"EXPIRED")

    def test_invite_is_one_use_and_grants_catalog_access(self):
        adm=User.objects.create_user("initial","initial@example.test","Test-password-123",role="ADM",is_staff=True,is_superuser=True)
        token, code=s.issue_invite(adm,"new@example.test")
        path=reverse("join",args=[token])
        data=dict(username="new-admin",email="new@example.test",password1="Local-test-Password99",
                  password2="Local-test-Password99",code=code)
        response=self.client.post(path,data)
        self.assertRedirects(response,reverse("login"))
        self.assertEqual(self.client.post(path,data).status_code,404)
        self.client.force_login(User.objects.get(username="new-admin"))
        self.assertEqual(self.client.get(reverse("admin:booking_flight_changelist")).status_code,200)
        self.assertEqual(self.client.get(reverse("admin:booking_payment_add")).status_code,403)

    def test_admin_can_create_flight_from_local_times(self):
        admin=User.objects.create_user("admin","admin@example.test","Test-password-123",
                                       role="ADM",is_staff=True,is_superuser=True)
        self.client.force_login(admin)
        race=self.f.race
        response=self.client.post(reverse("admin:booking_flight_add"),{
            "race":race.pk,"aircraft":self.f.aircraft_id,
            "local_departure":"2030-07-12 10:00","local_arrival":"2030-07-12 11:30",
            "departure_offset":"","arrival_offset":"","_save":"1",
        })
        self.assertEqual(response.status_code,302)
        added=Flight.objects.get(departure_at__year=2030)
        self.assertEqual(added.departure_at.hour,7)
        self.assertEqual(added.aircraft.layout_id,added.layout_id)


class ConcurrentBooking(TransactionTestCase):
    def test_two_connections_compete_for_one_seat(self):
        if connection.vendor!="postgresql":
            self.skipTest("Проверка блокировок требует PostgreSQL.")
        call_command("seed_demo",flights=1)
        f=Flight.objects.get()
        codes=list(s.seat_codes(s.cabin(f)))
        users=[User.objects.create_user(f"u{i}",f"u{i}@example.test") for i in range(2)]
        barrier=Barrier(2)

        def reserve(user):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return s.reserve(user,f.pk,[codes[0]]).pk
            except s.BookingError:
                return None
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(reserve,users))
        self.assertEqual(sum(x is not None for x in outcomes),1)
        with self.assertRaises(s.BookingError):
            s.reserve(users[0],f.pk,codes[:2])
        self.assertEqual(Order.objects.count(),1)

