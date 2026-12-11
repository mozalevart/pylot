import hashlib
import secrets
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from django.contrib.auth.hashers import make_password, check_password
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .models import Flight, Journal, Order, Passenger, Payment, Position, Pricing, StaffInvite

PERSON = ("first_name", "last_name", "middle_name", "birth_date", "document_type", "document_number")


class BookingError(ValueError):
    pass


def audit(action, user=None, obj=None, details=""):
    Journal.objects.create(interaction_type=action, user=user, details=details,
                           entity_type=type(obj).__name__ if obj else "",
                           entity_id=obj.pk if obj and isinstance(obj.pk, int) else None)


def cabin(flight):
    return [(section.service_class, row,
             [[f"{section.service_class_id}{row:02}{letter}" for letter in group]
              for group in section.seat_layout.split("|")])
            for section in flight.layout.sections.select_related("service_class")
            for row in range(section.first_row, section.last_row + 1)]


def seat_codes(rows):
    return {seat: cls for cls, _, groups in rows for group in groups for seat in group}


def price(flight, cls, pricing):
    minutes = (flight.arrival_at - flight.departure_at) // timedelta(minutes=1)
    return (Decimal(minutes) * pricing.hourly_rate * cls.multiplier / 60).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)


def occupied(flight, now):
    return set(Position.objects.filter(order__flight=flight).filter(
        Q(order__status="PAID") | Q(order__status="HOLD", order__payment_deadline__gt=now,
                                    order__flight__departure_at__gt=now)).values_list("seat_name", flat=True))


def local_dates(flight):
    # Format here so Django templates do not convert the values back to UTC.
    return tuple(value.astimezone(ZoneInfo(airport.timezone)).strftime("%d.%m.%Y %H:%M")
                 for value, airport in [(flight.departure_at, flight.race.departure),
                                        (flight.arrival_at, flight.race.arrival)])


@transaction.atomic
def reserve(user, flight_id, seats):
    flight = Flight.objects.select_for_update().get(pk=flight_id)
    now = timezone.now()
    codes = seat_codes(cabin(flight))
    if flight.departure_at <= now or not seats or len(seats) != len(set(seats)) or not set(seats) <= codes.keys():
        raise BookingError("Выберите допустимые места на предстоящем полёте.")
    if set(seats) & occupied(flight, now):
        raise BookingError("Одно из выбранных мест уже занято. Выберите другие места.")
    pricing = Pricing.objects.get(pk=1)
    prices = {seat: price(flight, codes[seat], pricing) for seat in seats}
    order = Order.objects.create(user=user, flight=flight, created_at=now,
                                 payment_deadline=now + timedelta(minutes=10),
                                 contact_email=user.email, total=sum(prices.values()))
    Position.objects.bulk_create([Position(order=order, seat_name=seat, ticket_price=prices[seat]) for seat in seats])
    audit("CREATE_ORDER", user, order)
    return order


def lock_order(order):
    Flight.objects.select_for_update().get(pk=order.flight_id)
    return Order.objects.select_for_update().get(pk=order.pk)


def live(order):
    return order.effective_status == Order.Status.HOLD


@transaction.atomic
def save_details(order, email, assignments):
    order = lock_order(order)
    if not live(order):
        raise BookingError("Бронь больше не действует.")
    positions = list(order.positions.order_by("pk"))
    ids = [passenger_id for passenger_id, _ in assignments.values()]
    if {p.pk for p in positions} != assignments.keys() or len(set(ids)) != len(positions):
        raise BookingError("Выберите отдельного пассажира для каждого места.")
    cards = Passenger.objects.filter(user=order.user_id, pk__in=ids).in_bulk()
    if len(cards) != len(ids):
        raise BookingError("Выбранная карточка недоступна.")
    insurance = Pricing.objects.get(pk=1).insurance_price
    # Clear references first to allow swapping two passengers in one order.
    order.positions.update(passenger=None)
    total = Decimal(0)
    for position in positions:
        card_id, insured = assignments[position.pk]
        card = cards[card_id]
        position.passenger = card
        for field in PERSON:
            setattr(position, field, getattr(card, field))
        position.insurance_price = (position.insurance_price if position.is_insurance else insurance) if insured else 0
        position.is_insurance = insured
        position.save()
        total += position.ticket_price + position.insurance_price
    if order.total != total:
        order.payments.filter(status="PENDING").update(status="FAILED")
    order.total, order.contact_email = total, email
    order.save(update_fields=["total", "contact_email"])
    audit("EDIT_ORDER", order.user, order)
    return order


def complete(order):
    positions = list(order.positions.all())
    return bool(positions) and all(p.passenger_id and all(getattr(p, f) for f in PERSON if f != "middle_name") for p in positions)


@transaction.atomic
def start_payment(order):
    order = lock_order(order)
    if not live(order) or not complete(order):
        raise BookingError("Проверьте данные пассажиров и срок брони.")
    return Payment.objects.create(order=order, amount=order.total)


@transaction.atomic
def finish_payment(order, payment_id, success):
    order = lock_order(order)
    payment = order.payments.select_for_update().get(pk=payment_id)
    if payment.status != "PENDING":
        return payment
    if order.effective_status == Order.Status.EXPIRED:
        expire_locked(order)
        payment.refresh_from_db()
        return payment
    if not live(order) or payment.amount != order.total or not complete(order):
        raise BookingError("Попытка больше не доступна. Проверьте заказ.")
    payment.status = "SUCCEEDED" if success else "FAILED"
    if success:
        payment.paid_at = timezone.now()
        order.status = "PAID"
        order.save(update_fields=["status"])
        order.payments.filter(status="PENDING").exclude(pk=payment.pk).update(status="FAILED")
    payment.save(update_fields=["status", "paid_at"])
    audit("PAYMENT_CONFIRMED" if success else "PAYMENT_FAILED", order.user, payment)
    return payment


def expire_locked(order):
    if order.status == "HOLD" and order.effective_status == Order.Status.EXPIRED:
        order.status = "EXPIRED"
        order.save(update_fields=["status"])
        order.payments.filter(status="PENDING").update(status="EXPIRED")
        audit("EXPIRE_ORDER", obj=order)
        return True
    return False


@transaction.atomic
def expire(order):
    return expire_locked(lock_order(order))


@transaction.atomic
def cancel(order):
    order = lock_order(order)
    if not live(order):
        raise BookingError("Отменить можно только действующую неоплаченную бронь.")
    order.status = "CANCELLED"
    order.save(update_fields=["status"])
    order.payments.filter(status="PENDING").update(status="FAILED")
    audit("CANCEL_ORDER", order.user, order)


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_invite(user, email):
    token = secrets.token_urlsafe(32)
    code = secrets.token_hex(4).upper()
    now = timezone.now()
    invite = StaffInvite.objects.create(created_by=user, email=email.lower(),
                                      token_hash=token_digest(token), code_hash=make_password(code),
                                      created_at=now, expires_at=now + timedelta(hours=24))
    audit("ISSUE_INVITE", user, invite)
    return token, code


@transaction.atomic
def redeem_invite(token, code, form):
    invite = StaffInvite.objects.select_for_update().filter(token_hash=token_digest(token)).first()
    now = timezone.now()
    if not invite or invite.used_at or invite.expires_at <= now or not check_password(code, invite.code_hash):
        raise BookingError("Приглашение или код недействительны.")
    user = form.save(commit=False)
    if user.email.lower() != invite.email:
        raise BookingError("Введите адрес, указанный в приглашении.")
    user.role, user.is_staff = "ADM", True
    user.save()
    from django.contrib.auth.models import Permission
    edit = ("airport", "aircraft", "aircrafttype", "cabinsection", "flight", "race", "pricing", "serviceclass")
    permissions = ["view_" + name for name in (*edit, "order", "position", "payment", "journal", "staffinvite")]
    permissions += [f"{action}_{name}" for action in ("add", "change") for name in edit]
    permissions.append("delete_cabinsection")
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="booking", codename__in=permissions))
    invite.used_at, invite.used_by = now, user
    invite.save(update_fields=["used_at", "used_by"])
    audit("USE_INVITE", user, invite)

