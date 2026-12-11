from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import path
from booking import views as v

urlpatterns = [
    path("admin/", admin.site.urls), path("", v.search, name="search"),
    path("login/", v.Login.as_view(template_name="form.html", extra_context={"title":"Вход"}), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("register/", v.register, name="register"),
    path("invite/", v.invite, name="invite"),
    path("join/<str:token>/", v.register, name="join"),
    path("flights/<int:pk>/", v.flight, name="flight"),
    path("flights/<int:pk>/reserve/", v.reserve, name="reserve"),
    path("passengers/", v.passengers, name="passengers"),
    path("passengers/new/", v.passenger, name="passenger_new"),
    path("passengers/<int:pk>/", v.passenger, name="passenger_edit"),
    path("passengers/<int:pk>/delete/", v.delete_passenger, name="passenger_delete"),
    path("orders/", v.orders, name="orders"),
    path("orders/<int:pk>/", v.order, name="order"),
    path("orders/<int:pk>/cancel/", v.cancel, name="cancel"),
    path("orders/<int:pk>/pay/", v.pay, name="pay"),
    path("orders/<int:pk>/payments/<int:payment_id>/", v.payment, name="payment"),
]

