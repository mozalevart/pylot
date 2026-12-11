from datetime import timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from booking.models import Airport, Aircraft, AircraftType, CabinSection, Flight, Pricing, Race, ServiceClass


class Command(BaseCommand):
    help = "Заполнить справочники и добавить предстоящие демонстрационные полёты."

    def add_arguments(self,parser):
        parser.add_argument("--flights", type=int, default=168,
                            help="Число полётов. По умолчанию 12 в день на 14 дней.")

    @transaction.atomic
    def handle(self,*args,**options):
        for code,name,value in [("V","VIP","3"),("B","Business","2"),("C","Comfort","1.5"),("E","Econom","1")]:
            ServiceClass.objects.get_or_create(code=code,defaults={"name":name,"multiplier":Decimal(value)})
        Pricing.objects.get_or_create(pk=1)
        airports=[]
        for code,name,city,zone in [("SVO","Шереметьево","Москва","Europe/Moscow"),
                ("KZN","Казань","Казань","Europe/Moscow"),("SVX","Кольцово","Екатеринбург","Asia/Yekaterinburg")]:
            airports.append(Airport.objects.get_or_create(code=code,defaults=dict(name=name,city=city,timezone=zone))[0])
        aircraft=[]
        for i,sections in enumerate([
            [("B",1,3,"ABC|DEF"),("E",4,20,"ABC|DEF")],
            [("V",1,1,"AB|CD"),("B",2,4,"AB|CD"),("C",5,7,"AB|CDEF|GH"),("E",8,25,"ABCD|EFGH")]],1):
            layout,created=AircraftType.objects.get_or_create(name=f"Учебная компоновка {i}")
            if created:
                for cls,start,stop,letters in sections:
                    CabinSection.objects.create(layout=layout,service_class_id=cls,first_row=start,last_row=stop,seat_layout=letters)
            aircraft.append(Aircraft.objects.get_or_create(registration_number=f"DEMO-{i}",
                            defaults=dict(name=f"Polyot {i}",layout=layout))[0])
        races=[]
        for i,(a,b) in enumerate([(0,1),(1,0),(0,2),(2,0),(1,2),(2,1)],1):
            races.append(Race.objects.get_or_create(number=f"PL10{i}",defaults=dict(departure=airports[a],arrival=airports[b]))[0])
        tomorrow=(timezone.now()+timedelta(days=1)).replace(hour=8,minute=0,second=0,microsecond=0)
        # Keep the original eight daily slots so previously seeded flights match.
        schedule = [(i % 4, i // 4, i * 2) for i in range(8)]
        schedule += [(4, 0, 1), (5, 0, 4), (4, 1, 7), (5, 1, 10)]
        for i in range(options["flights"]):
            day, slot = divmod(i, len(schedule))
            race_index, plane_index, hours = schedule[slot]
            race = races[race_index]
            plane = aircraft[plane_index]
            start = tomorrow + timedelta(days=day, hours=hours)
            Flight.objects.get_or_create(race=race,departure_at=start,
                defaults=dict(aircraft=plane,layout=plane.layout,arrival_at=start+timedelta(minutes=90+(race_index%4)*15)))
        self.stdout.write(f"Данные готовы. Первый демонстрационный день: {tomorrow:%Y-%m-%d}.")

