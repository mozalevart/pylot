from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from time import monotonic, perf_counter
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
from zoneinfo import ZoneInfo
import re
import secrets
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from booking.models import Flight, User
from booking.services import cabin, occupied, seat_codes


class Command(BaseCommand):
    help = "Проверка скорости на локальном сервере и выделенной демонстрационной БД."

    def add_arguments(self, parser):
        parser.add_argument("--url", default="http://127.0.0.1:8000")
        parser.add_argument("--seconds", type=int, default=300)

    def handle(self, *args, **opts):
        base = opts["url"].rstrip("/")
        url = urlsplit(base)
        if url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1") or url.path or url.query:
            raise CommandError("Укажите локальный HTTP-адрес учебного сервера.")
        if opts["seconds"] < 1:
            raise CommandError("Длительность должна быть положительной.")
        call_command("seed_demo", flights=1000)
        flight = Flight.objects.filter(departure_at__gt=timezone.now()).select_related("race__departure").first()
        local = flight.departure_at.astimezone(ZoneInfo(flight.race.departure.timezone))
        seats = sorted(set(seat_codes(cabin(flight))) - occupied(flight, timezone.now()))[:10]
        if len(seats) < 10:
            raise CommandError("На тестовом полёте нужно 10 свободных мест.")
        query = urlencode(dict(departure=flight.race.departure_id,arrival=flight.race.arrival_id,date=local.date()))
        password = secrets.token_urlsafe(20)
        prefix = "load_" + secrets.token_hex(4)
        users = [User.objects.create_user(f"{prefix}_{i}",f"{prefix}_{i}@example.test",password) for i in range(10)]

        def session(pair):
            user, seat = pair
            jar = CookieJar()
            client = build_opener(HTTPCookieProcessor(jar))

            def get(path, data=None):
                if data is not None:
                    csrf = next(c.value for c in jar if c.name == "csrftoken")
                    data = urlencode({**data,"csrfmiddlewaretoken":csrf}).encode()
                with client.open(Request(base+path,data=data),timeout=10) as response:
                    return response.read().decode("utf-8"), urlsplit(response.geturl()).path

            get("/login/")
            _, path = get("/login/",dict(username=user.username,password=password))
            if path == "/login/":
                raise CommandError("Сервер не вошёл тестовым пользователем. Проверьте, что используется та же БД.")
            counts = [[0,0,0] for _ in range(3)]
            until = monotonic()+opts["seconds"]
            while monotonic()<until:
                for i,(path,data) in enumerate([("/?"+query,None),
                        (f"/flights/{flight.pk}/",None),(f"/flights/{flight.pk}/reserve/",{"seats":seat})]):
                    counts[i][0]+=1
                    started=perf_counter()
                    try:
                        body, final = get(path,data)
                        elapsed=perf_counter()-started
                        if i==0 and f'/flights/{flight.pk}/' not in body or i==1 and f'value="{seat}"' not in body:
                            raise ValueError("Ожидаемый полёт или место отсутствует.")
                        if i==2 and not re.fullmatch(r"/orders/\d+/",final):
                            raise ValueError("Бронь не создана.")
                        counts[i][1]+=elapsed<=2
                        if i==2:
                            get(final+"cancel/",{})
                    except (OSError,ValueError,StopIteration):
                        counts[i][2]+=1
                # A user pauses between actions while the other sessions keep sending requests.
                from time import sleep
                sleep(.25)
            return counts

        with ThreadPoolExecutor(max_workers=10) as pool:
            batches=list(pool.map(session,zip(users,seats)))
        attempts=fast=errors=0
        for i,label in enumerate(["Поиск","Салон","Бронь"]):
            a,f,e=[sum(batch[i][j] for batch in batches) for j in range(3)]
            attempts+=a
            fast+=f
            errors+=e
            self.stdout.write(f"{label}: попыток {a}, корректных ≤2 с {f}, ошибок {e}")
        self.stdout.write(f"Итого: {fast}/{attempts} ({fast/attempts:.1%}), ошибок: {errors}")
        if fast/attempts<.95:
            raise CommandError("Критерий 95% не достигнут.")

