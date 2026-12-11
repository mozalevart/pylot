import re
from datetime import timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django import forms
from django.contrib import admin
from django.forms.models import BaseInlineFormSet
from django.urls import reverse
from django.utils.html import format_html
from .models import Airport, Aircraft, AircraftType, CabinSection, Flight, Journal, Order, Payment, Position, Pricing, Race, ServiceClass, StaffInvite
from .services import audit

admin.site.site_header = "Polyot · управление"
admin.site.site_title = "Polyot"
admin.site.index_title = "Каталог, бронирования и журнал"


class CatalogAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request,obj,form,change)
        audit("CHANGE_CATALOG",request.user,obj)

class AirportForm(forms.ModelForm):
    def clean_timezone(self):
        value=self.cleaned_data["timezone"]
        try:
            ZoneInfo(value)
        except (ValueError,ZoneInfoNotFoundError):
            raise forms.ValidationError("Укажите зону IANA, например Europe/Moscow.")
        obj=self.instance
        if obj.pk and obj.timezone != value and Flight.objects.filter(
                forms_query_airport(obj)).filter(order__isnull=False).exists():
            raise forms.ValidationError("Зона аэропорта используется в истории бронирований.")
        return value


def forms_query_airport(airport):
    from django.db.models import Q
    return Q(race__departure=airport)|Q(race__arrival=airport)


@admin.register(Airport)
class AirportAdmin(CatalogAdmin):
    form=AirportForm
    list_display=("code","city","name","timezone")
    search_fields=("code","city","name")


class SectionsFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows=set()
        for form in self.forms:
            d=form.cleaned_data
            if not d or d.get("DELETE"):
                continue
            layout=d.get("seat_layout","")
            letters=layout.replace("|","")
            if not re.fullmatch(r"[A-Z]+(?:\|[A-Z]+)*",layout) or len(letters)!=len(set(letters)):
                raise forms.ValidationError("Используйте неповторяющиеся латинские буквы и проходы |.")
            segment=set(range(d["first_row"],d["last_row"]+1))
            if rows & segment:
                raise forms.ValidationError("Диапазоны рядов пересекаются.")
            rows.update(segment)
        if not rows:
            raise forms.ValidationError("Добавьте хотя бы один участок салона.")
        if self.instance.pk and any(f.has_changed() for f in self.forms):
            # Serialize edits against reservations for flights using this layout.
            list(Flight.objects.select_for_update().filter(layout=self.instance).order_by("pk"))
            if Order.objects.filter(flight__layout=self.instance).exists():
                raise forms.ValidationError("Создайте новую компоновку: на эту уже оформляли заказы.")


class SectionInline(admin.TabularInline):
    model=CabinSection
    formset=SectionsFormSet
    extra=1


@admin.register(AircraftType)
class LayoutAdmin(CatalogAdmin):
    inlines=[SectionInline]
    search_fields=("name",)


@admin.register(Aircraft)
class AircraftAdmin(CatalogAdmin):
    list_display=("name","registration_number","layout")


class RaceForm(forms.ModelForm):
    def clean(self):
        d=super().clean()
        if self.instance.pk and {"departure","arrival"} & set(self.changed_data):
            list(Flight.objects.select_for_update().filter(race=self.instance).order_by("pk"))
            if Order.objects.filter(flight__race=self.instance).exists():
                raise forms.ValidationError("Маршрут используется в истории бронирований.")
        return d


@admin.register(Race)
class RaceAdmin(CatalogAdmin):
    form=RaceForm
    list_display=("number","departure","arrival")


def from_local(value, zone, offset):
    valid=[]
    for fold in (0,1):
        instant=value.replace(tzinfo=zone,fold=fold).astimezone(timezone.utc)
        local=instant.astimezone(zone)
        if local.replace(tzinfo=None)==value and instant not in [x[0] for x in valid]:
            valid.append((instant,local.strftime("%z")))
    if offset:
        valid=[x for x in valid if x[1]==offset.replace(":","")]
    if len(valid)!=1:
        raise forms.ValidationError("Местное время отсутствует или неоднозначно. При переводе часов укажите смещение, например +0300.")
    return valid[0][0]


class FlightForm(forms.ModelForm):
    local_departure=forms.CharField(label="Местный вылет (ГГГГ-ММ-ДД ЧЧ:ММ)")
    local_arrival=forms.CharField(label="Местный прилёт (ГГГГ-ММ-ДД ЧЧ:ММ)")
    departure_offset=forms.CharField(label="Смещение вылета (при необходимости)",required=False,max_length=6)
    arrival_offset=forms.CharField(label="Смещение прилёта (при необходимости)",required=False,max_length=6)

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        obj=self.instance
        if obj.pk:
            for name,instant,airport in [("departure",obj.departure_at,obj.race.departure),("arrival",obj.arrival_at,obj.race.arrival)]:
                local=instant.astimezone(ZoneInfo(airport.timezone))
                self.initial["local_"+name]=local.strftime("%Y-%m-%d %H:%M")
                self.initial[name+"_offset"]=local.strftime("%z")

    def clean(self):
        from datetime import datetime
        d=super().clean()
        race,aircraft=d.get("race"),d.get("aircraft")
        if not race or not aircraft or not d.get("local_departure") or not d.get("local_arrival"):
            return d
        try:
            start,end=[from_local(datetime.strptime(d["local_"+name],"%Y-%m-%d %H:%M"),
                       ZoneInfo(airport.timezone),d[name+"_offset"])
                       for name,airport in [("departure",race.departure),("arrival",race.arrival)]]
        except ValueError:
            raise forms.ValidationError("Введите дату и время в формате ГГГГ-ММ-ДД ЧЧ:ММ.")
        if end<=start:
            raise forms.ValidationError("Прилёт должен быть позже вылета по UTC.")
        if Flight.objects.filter(race=race,departure_at=start).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Вылет этого рейса на указанное время уже существует.")
        current=Flight.objects.select_for_update().filter(pk=self.instance.pk).first() if self.instance.pk else None
        if current and Order.objects.filter(flight=current).exists():
            if (race.pk,aircraft.pk,start,end)!=(current.race_id,current.aircraft_id,current.departure_at,current.arrival_at):
                raise forms.ValidationError("Полёт с историей бронирований изменить нельзя.")
            self.instance.layout_id=current.layout_id
        else:
            self.instance.layout=aircraft.layout
        self.instance.departure_at,self.instance.arrival_at=start,end
        return d


@admin.register(Flight)
class FlightAdmin(CatalogAdmin):
    form=FlightForm
    fields=("race","aircraft","local_departure","departure_offset","local_arrival","arrival_offset")
    list_display=("race","aircraft","departure_at","arrival_at")
    list_filter=("race",)


@admin.register(Pricing)
class PricingAdmin(CatalogAdmin):
    fields=("hourly_rate","insurance_price")

    def has_add_permission(self,request):
        return not Pricing.objects.exists()

    def save_model(self,request,obj,form,change):
        super().save_model(request,obj,form,change)
        audit("CHANGE_PRICING",request.user,obj)


@admin.register(ServiceClass)
class ClassAdmin(CatalogAdmin):
    readonly_fields=("code","name")
    list_display=("code","name","multiplier")

    def has_add_permission(self,request):
        return False


class ReadOnly(admin.ModelAdmin):
    def has_add_permission(self,request):
        return False

    def has_change_permission(self,request,obj=None):
        return False

    def has_delete_permission(self,request,obj=None):
        return False


@admin.register(Order)
class OrderAdmin(ReadOnly):
    list_display=("id","user","flight","status","total","created_at")
    list_filter=("status","flight")
    search_fields=("=id","user__username","user__email","flight__race__number")
    readonly_fields=("related_links",)

    @admin.display(description="Состав и платежи")
    def related_links(self,obj):
        return format_html('<a href="{}?order__id__exact={}">Позиции</a> · <a href="{}?order__id__exact={}">Платежи</a>',
            reverse("admin:booking_position_changelist"),obj.pk,
            reverse("admin:booking_payment_changelist"),obj.pk)


@admin.register(Position)
class PositionAdmin(ReadOnly):
    list_display=("id","order","seat_name","last_name","ticket_price")
    list_filter=("order",)


@admin.register(Payment)
class PaymentAdmin(ReadOnly):
    list_display=("id","order","status","amount","paid_at")
    list_filter=("status","order")


@admin.register(Journal)
class JournalAdmin(ReadOnly):
    list_display=("event_at","user","interaction_type","entity_type","entity_id")
    list_filter=("interaction_type","user","event_at")
    date_hierarchy="event_at"
    ordering=("-event_at",)


@admin.register(StaffInvite)
class InviteAdmin(ReadOnly):
    fields=("created_by","email","created_at","expires_at","used_at","used_by")
    list_display=("email","created_at","expires_at","used_at")

