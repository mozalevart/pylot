from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from django import forms as django_forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST
from . import forms, services as s
from .models import Flight, Order, Passenger, Payment, Pricing, StaffInvite


class Login(LoginView):
    def form_valid(self, form):
        response = super().form_valid(form)
        self.request.session.set_expiry(timezone.now() + timedelta(hours=12))
        return response

    def form_invalid(self, form):
        s.audit("LOGIN_FAILED")
        return super().form_invalid(form)


def buyer(user):
    if user.role != "USR":
        raise PermissionDenied


def owned(request, pk):
    buyer(request.user)
    return get_object_or_404(Order.objects.select_related("flight__race__departure", "flight__race__arrival"),
                             pk=pk, user=request.user)


@require_http_methods(["GET","POST"])
def register(request, token=None):
    if token and not StaffInvite.objects.filter(token_hash=s.token_digest(token),
            used_at__isnull=True, expires_at__gt=timezone.now()).exists():
        raise Http404("Приглашение недействительно.")
    form = (forms.InviteForm if token else forms.RegisterForm)(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            if token:
                s.redeem_invite(token, form.cleaned_data["code"].upper(), form)
            else:
                user = form.save()
                s.audit("REGISTER", user, user)
            messages.success(request, "Аккаунт создан. Войдите со своим паролем.")
            return redirect("login")
        except (s.BookingError, IntegrityError) as error:
            form.add_error(None, str(error) if isinstance(error,s.BookingError) else "Логин или email уже используется.")
    return render(request,"form.html",{"form":form,"title":"Приглашение администратора" if token else "Регистрация"})


@login_required
@require_http_methods(["GET","POST"])
def invite(request):
    if request.user.role != "ADM":
        raise PermissionDenied
    form = django_forms.Form(request.POST or None)
    form.fields["email"] = django_forms.EmailField(label="Email нового администратора")
    context = {"form":form,"title":"Пригласить администратора"}
    if request.method == "POST" and form.is_valid():
        token, code = s.issue_invite(request.user, form.cleaned_data["email"])
        context["invite_url"] = request.build_absolute_uri(reverse("join", args=[token]))
        context["invite_code"] = code
    response = render(request,"form.html",context)
    response["Cache-Control"] = "no-store"
    return response


def search(request):
    initial = {}
    if not request.GET:
        upcoming = Flight.objects.filter(departure_at__gt=timezone.now()).select_related(
            "race__departure").order_by("departure_at").first()
        if upcoming:
            initial = {"departure": upcoming.race.departure_id, "arrival": upcoming.race.arrival_id,
                       "date": upcoming.departure_at.astimezone(
                           ZoneInfo(upcoming.race.departure.timezone)).date()}
    form = forms.SearchForm(request.GET or None, initial=initial)
    results = []
    if form.is_valid():
        d = form.cleaned_data
        zone = ZoneInfo(d["departure"].timezone)
        start = datetime.combine(d["date"],time.min, zone)
        stop = datetime.combine(d["date"] + timedelta(days=1), time.min, zone)
        flights = Flight.objects.filter(race__departure=d["departure"], race__arrival=d["arrival"],
            departure_at__gte=start, departure_at__lt=stop, departure_at__gt=timezone.now()).select_related(
            "race__departure","race__arrival","aircraft","layout")
        pricing = Pricing.objects.get(pk=1)
        for f in flights:
            start_local, end_local = s.local_dates(f)
            clock = f.departure_at.astimezone(zone).time()
            if d["from_time"] and clock < d["from_time"] or d["to_time"] and clock > d["to_time"]:
                continue
            busy = s.occupied(f, timezone.now())
            availability = {}
            for seat, cls in s.seat_codes(s.cabin(f)).items():
                if cls.code not in availability:
                    availability[cls.code] = {"name":cls.name,"count":0,"price":s.price(f,cls,pricing)}
                if seat not in busy:
                    availability[cls.code]["count"] += 1
            available = {k:v for k,v in availability.items() if v["count"]}
            if not available or d["service_class"] and d["service_class"] not in available:
                continue
            cost = available[d["service_class"]]["price"] if d["service_class"] else min(x["price"] for x in available.values())
            if d["min_price"] is not None and cost < d["min_price"] or d["max_price"] is not None and cost > d["max_price"]:
                continue
            results.append(dict(flight=f, start=start_local, end=end_local, fares=availability.values(), cost=cost))
        sort = d["sort"]
        results.sort(key=lambda r:r["cost"] if sort.endswith("price") else r["flight"].departure_at, reverse=sort.startswith("-"))
    return render(request,"search.html",{"form":form,"results":results})


def flight(request, pk):
    f = get_object_or_404(Flight.objects.select_related("race__departure","race__arrival","aircraft"), pk=pk)
    now = timezone.now()
    start, end = s.local_dates(f)
    rows = s.cabin(f)
    pricing = Pricing.objects.get(pk=1)
    fares = [(cls,s.price(f,cls,pricing)) for cls in
             {cls.pk:cls for cls,_,_ in rows}.values()]
    return render(request,"flight.html",dict(flight=f,start=start,end=end,rows=rows,
        busy=s.occupied(f,now),closed=f.departure_at<=now,fares=fares))


@login_required
@require_POST
def reserve(request, pk):
    buyer(request.user)
    try:
        order = s.reserve(request.user,pk,request.POST.getlist("seats"))
    except Flight.DoesNotExist:
        raise Http404
    except s.BookingError as error:
        messages.error(request,str(error))
        return redirect("flight",pk=pk)
    return redirect("order",pk=order.pk)


@login_required
def passengers(request):
    buyer(request.user)
    return render(request,"passengers.html",{"cards":Passenger.objects.filter(user=request.user).order_by("last_name")})


@login_required
@require_http_methods(["GET","POST"])
def passenger(request, pk=None):
    buyer(request.user)
    card = get_object_or_404(Passenger,pk=pk,user=request.user) if pk else Passenger(user=request.user)
    form = forms.PassengerForm(request.POST or None, instance=card)
    if request.method == "POST" and form.is_valid():
        try:
            card=form.save()
            s.audit("EDIT_PASSENGER", request.user, card)
            target=request.POST.get("next","")
            if target and target.startswith("/orders/") and url_has_allowed_host_and_scheme(target,{request.get_host()}):
                return redirect(target)
            return redirect("passengers")
        except IntegrityError:
            form.add_error(None,"Такая карточка уже существует.")
    return render(request,"form.html",{"form":form,"title":"Карточка пассажира","next":request.GET.get("next","")})


@login_required
@require_POST
def delete_passenger(request,pk):
    buyer(request.user)
    card=get_object_or_404(Passenger,pk=pk,user=request.user)
    s.audit("DELETE_PASSENGER",request.user,card)
    card.delete()
    return redirect("passengers")


@login_required
def orders(request):
    buyer(request.user)
    data=Order.objects.filter(user=request.user).select_related("flight__race__departure","flight__race__arrival").order_by("-created_at")
    return render(request,"orders.html",{"orders":data})


@login_required
@require_http_methods(["GET","POST"])
def order(request,pk):
    obj=owned(request,pk)
    form=forms.OrderForm(request.POST or None,order=obj)
    if request.method=="POST" and form.is_valid():
        try:
            s.save_details(obj,form.cleaned_data["email"],form.assignments())
            messages.success(request,"Данные сохранены.")
            return redirect("order",pk=pk)
        except s.BookingError as error:
            form.add_error(None,str(error))
    return render(request,"order.html",{"order":obj,"form":form,"ready":s.complete(obj),
        "deadline":min(obj.payment_deadline,obj.flight.departure_at),"local_times":s.local_dates(obj.flight)})


@login_required
@require_POST
def cancel(request,pk):
    try:
        s.cancel(owned(request,pk))
    except s.BookingError as error:
        messages.error(request,str(error))
    return redirect("order",pk=pk)


@login_required
@require_POST
def pay(request,pk):
    try:
        item=s.start_payment(owned(request,pk))
        return redirect("payment",pk=pk,payment_id=item.pk)
    except s.BookingError as error:
        messages.error(request,str(error))
        return redirect("order",pk=pk)


@login_required
@require_http_methods(["GET","POST"])
def payment(request,pk,payment_id):
    obj=owned(request,pk)
    item=get_object_or_404(Payment,pk=payment_id,order=obj)
    if request.method=="POST":
        result=request.POST.get("result")
        if result not in ("success","failure"):
            raise Http404
        try:
            item=s.finish_payment(obj,payment_id,result=="success")
            messages.info(request,item.get_status_display())
        except s.BookingError as error:
            messages.error(request,str(error))
        return redirect("order",pk=pk)
    return render(request,"payment.html",{"payment":item,"order":obj})

