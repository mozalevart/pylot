from django.contrib.auth.models import AbstractUser
from django.db import models as m
from django.db.models import F, Q

PROTECT = m.PROTECT
CLASSES = [("V", "VIP"), ("B", "Business"), ("C", "Comfort"), ("E", "Econom")]
DOCS = [("RF_PASSPORT", "Паспорт РФ"), ("RF_FOREIGN_PASSPORT", "Загранпаспорт РФ"),
        ("BIRTH_CERTIFICATE", "Свидетельство о рождении")]


def money(default=None):
    options = {} if default is None else {"default": default}
    return m.DecimalField(max_digits=12, decimal_places=2, **options)


class User(AbstractUser):
    email = m.EmailField(unique=True)
    phone = m.CharField(max_length=32, blank=True)
    role = m.CharField(max_length=3, choices=[("USR", "Покупатель"), ("ADM", "Администратор")], default="USR")

    class Meta:
        constraints = [m.CheckConstraint(
            condition=Q(role="ADM", is_staff=True) | Q(role="USR", is_staff=False, is_superuser=False),
            name="valid_user_role")]


class PassengerData(m.Model):
    first_name = m.CharField("Имя", max_length=100)
    last_name = m.CharField("Фамилия", max_length=100)
    middle_name = m.CharField("Отчество", max_length=100, blank=True)
    birth_date = m.DateField("Дата рождения")
    document_type = m.CharField("Тип документа", max_length=24, choices=DOCS)
    document_number = m.CharField("Серия и номер вместе", max_length=24)

    class Meta:
        abstract = True


class Passenger(PassengerData):
    user = m.ForeignKey(User, on_delete=PROTECT)

    class Meta:
        constraints = [m.UniqueConstraint(fields=["user", "document_type", "document_number"], name="unique_passenger_doc")]

    def __str__(self):
        return f"{self.last_name} {self.first_name}"


class ServiceClass(m.Model):
    code = m.CharField(primary_key=True, max_length=1, choices=CLASSES)
    name = m.CharField(max_length=40)
    description = m.TextField(blank=True)
    multiplier = m.DecimalField(max_digits=8, decimal_places=4)

    class Meta:
        constraints = [m.CheckConstraint(condition=Q(multiplier__gt=0, code__in=["V","B","C","E"]), name="valid_class")]

    def __str__(self):
        return self.name


class AircraftType(m.Model):
    name = m.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name


class CabinSection(m.Model):
    layout = m.ForeignKey(AircraftType, on_delete=PROTECT, related_name="sections")
    service_class = m.ForeignKey(ServiceClass, on_delete=PROTECT)
    first_row = m.PositiveSmallIntegerField()
    last_row = m.PositiveSmallIntegerField()
    seat_layout = m.CharField(max_length=51)

    class Meta:
        ordering = ["first_row"]
        constraints = [
            m.UniqueConstraint(fields=["layout", "first_row"], name="unique_section_start"),
            m.CheckConstraint(condition=Q(first_row__gte=1,last_row__lte=99,last_row__gte=F("first_row")), name="valid_rows"),
        ]


class Aircraft(m.Model):
    name = m.CharField(max_length=100)
    registration_number = m.CharField(max_length=30, unique=True)
    layout = m.ForeignKey(AircraftType, on_delete=PROTECT)

    def __str__(self):
        return f"{self.name} ({self.registration_number})"


class Airport(m.Model):
    code = m.CharField(max_length=5, unique=True)
    name = m.CharField(max_length=100)
    city = m.CharField(max_length=100)
    timezone = m.CharField(max_length=64)

    def __str__(self):
        return f"{self.city} · {self.code}"


class Race(m.Model):
    number = m.CharField(max_length=20, unique=True)
    departure = m.ForeignKey(Airport, on_delete=PROTECT, related_name="departures")
    arrival = m.ForeignKey(Airport, on_delete=PROTECT, related_name="arrivals")

    class Meta:
        indexes = [m.Index(fields=["departure", "arrival"])]
        constraints = [m.CheckConstraint(condition=~Q(departure=F("arrival")), name="different_airports")]

    def __str__(self):
        return f"{self.number} · {self.departure.code} → {self.arrival.code}"


class Flight(m.Model):
    race = m.ForeignKey(Race, on_delete=PROTECT)
    aircraft = m.ForeignKey(Aircraft, on_delete=PROTECT)
    layout = m.ForeignKey(AircraftType, on_delete=PROTECT)
    departure_at = m.DateTimeField()
    arrival_at = m.DateTimeField()

    class Meta:
        constraints = [
            m.UniqueConstraint(fields=["race", "departure_at"], name="unique_flight"),
            m.CheckConstraint(condition=Q(arrival_at__gt=F("departure_at")), name="valid_flight_times"),
        ]

    def __str__(self):
        return f"{self.race} · {self.departure_at:%Y-%m-%d %H:%M} UTC"


class Pricing(m.Model):
    id = m.PositiveSmallIntegerField(primary_key=True, default=1)
    hourly_rate = money(3000)
    insurance_price = money(500)

    class Meta:
        constraints = [m.CheckConstraint(condition=Q(id=1,hourly_rate__gt=0,insurance_price__gte=0), name="valid_pricing")]


class Order(m.Model):
    class Status(m.TextChoices):
        HOLD = "HOLD", "Ожидает оплаты"
        PAID = "PAID", "Оплачен"
        EXPIRED = "EXPIRED", "Срок истёк"
        CANCELLED = "CANCELLED", "Отменён"

    user = m.ForeignKey(User, on_delete=PROTECT)
    flight = m.ForeignKey(Flight, on_delete=PROTECT)
    created_at = m.DateTimeField()
    payment_deadline = m.DateTimeField()
    status = m.CharField(max_length=9, choices=Status, default=Status.HOLD)
    contact_email = m.EmailField()
    total = money(0)

    class Meta:
        indexes = [m.Index(fields=["flight","status"]), m.Index(fields=["payment_deadline"], condition=Q(status="HOLD"), name="hold_deadline")]
        constraints = [m.CheckConstraint(condition=Q(total__gte=0,status__in=["HOLD","PAID","EXPIRED","CANCELLED"]), name="valid_order")]

    @property
    def effective_status(self):
        from django.utils import timezone
        if self.status == self.Status.HOLD and timezone.now() >= min(self.payment_deadline, self.flight.departure_at):
            return self.Status.EXPIRED
        return self.Status(self.status)


class Position(PassengerData):
    order = m.ForeignKey(Order, on_delete=PROTECT, related_name="positions")
    passenger = m.ForeignKey(Passenger, on_delete=m.SET_NULL, null=True, blank=True)
    seat_name = m.CharField(max_length=4)
    birth_date = m.DateField(null=True)
    ticket_price = money()
    is_insurance = m.BooleanField(default=False)
    insurance_price = money(0)

    class Meta:
        constraints = [
            m.UniqueConstraint(fields=["order","seat_name"], name="unique_order_seat"),
            m.UniqueConstraint(fields=["order","passenger"], name="unique_order_passenger"),
            m.CheckConstraint(condition=Q(ticket_price__gte=0,insurance_price__gte=0) & (Q(is_insurance=True)|Q(insurance_price=0)), name="valid_position_prices"),
        ]


class Payment(m.Model):
    class Status(m.TextChoices):
        PENDING = "PENDING", "Ожидает результата"
        SUCCEEDED = "SUCCEEDED", "Успешна"
        FAILED = "FAILED", "Отклонена"
        EXPIRED = "EXPIRED", "Срок истёк"

    order = m.ForeignKey(Order, on_delete=PROTECT, related_name="payments")
    amount = money()
    status = m.CharField(max_length=9, choices=Status, default=Status.PENDING)
    created_at = m.DateTimeField(auto_now_add=True)
    paid_at = m.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            m.UniqueConstraint(fields=["order"], condition=Q(status="SUCCEEDED"), name="one_success_per_order"),
            m.CheckConstraint(condition=Q(amount__gte=0,status__in=["PENDING","SUCCEEDED","FAILED","EXPIRED"]) &
                (Q(status="SUCCEEDED",paid_at__isnull=False)|(~Q(status="SUCCEEDED")&Q(paid_at__isnull=True))), name="valid_payment"),
        ]


class StaffInvite(m.Model):
    created_by = m.ForeignKey(User,on_delete=PROTECT,related_name="issued_invites")
    email = m.EmailField()
    token_hash = m.CharField(max_length=64, unique=True)
    code_hash = m.CharField(max_length=128)
    created_at = m.DateTimeField()
    expires_at = m.DateTimeField()
    used_at = m.DateTimeField(null=True, blank=True)
    used_by = m.ForeignKey(User,on_delete=PROTECT,null=True,blank=True,related_name="used_invites")

    class Meta:
        constraints = [m.CheckConstraint(condition=Q(used_at__isnull=True,used_by__isnull=True) |
                       Q(used_at__isnull=False,used_by__isnull=False), name="valid_invite_use")]


class Journal(m.Model):
    event_at = m.DateTimeField(auto_now_add=True, db_index=True)
    user = m.ForeignKey(User, on_delete=PROTECT, null=True, blank=True)
    session_id = m.CharField(max_length=64, blank=True)
    interaction_type = m.CharField(max_length=40)
    entity_type = m.CharField(max_length=40, blank=True)
    entity_id = m.BigIntegerField(null=True, blank=True)
    details = m.TextField(blank=True)

    class Meta:
        indexes = [m.Index(fields=["user","event_at"])]

