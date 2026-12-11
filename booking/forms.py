import re
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.utils import timezone
from .models import Airport, CLASSES, Passenger, User


class RegisterForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean_password2(self):
        password = self.cleaned_data.get("password2", "")
        if not 8 <= len(password) <= 128:
            raise forms.ValidationError("Пароль должен содержать от 8 до 128 символов.")
        return password


class InviteForm(RegisterForm):
    code = forms.CharField(label="Временный код", max_length=32)


class PassengerForm(forms.ModelForm):
    class Meta:
        model = Passenger
        fields = ("last_name","first_name","middle_name","birth_date","document_type","document_number")
        widgets = {"birth_date": forms.DateInput(format="%Y-%m-%d", attrs={"type":"date"})}

    def clean_birth_date(self):
        date = self.cleaned_data["birth_date"]
        if date > timezone.localdate():
            raise forms.ValidationError("Дата рождения не может быть в будущем.")
        return date

    def clean(self):
        values = super().clean()
        kind, number = values.get("document_type"), values.get("document_number")
        if kind and number:
            number = re.sub(r"\s+", "", number).upper()
            patterns = {"RF_PASSPORT": r"[0-9]{10}", "RF_FOREIGN_PASSPORT": r"[0-9]{9}",
                        "BIRTH_CERTIFICATE": r"[IVXLCDM]{1,8}-[А-ЯЁ]{2}[0-9]{6}"}
            if not re.fullmatch(patterns[kind], number):
                self.add_error("document_number", "Проверьте формат серии и номера для выбранного документа.")
            elif Passenger.objects.filter(user=self.instance.user, document_type=kind,
                    document_number=number).exclude(pk=self.instance.pk).exists():
                self.add_error("document_number", "Такая карточка уже есть в вашем аккаунте.")
            else:
                values["document_number"] = number
        return values


class SearchForm(forms.Form):
    departure = forms.ModelChoiceField(Airport.objects.order_by("city"), label="Откуда")
    arrival = forms.ModelChoiceField(Airport.objects.order_by("city"), label="Куда")
    date = forms.DateField(label="Дата вылета", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type":"date"}))
    service_class = forms.ChoiceField(label="Класс", choices=[("", "Все")] + CLASSES, required=False)
    min_price = forms.DecimalField(label="Цена от", required=False, min_value=0)
    max_price = forms.DecimalField(label="Цена до", required=False, min_value=0)
    from_time = forms.TimeField(label="Вылет с", required=False, widget=forms.TimeInput(attrs={"type":"time"}))
    to_time = forms.TimeField(label="Вылет до", required=False, widget=forms.TimeInput(attrs={"type":"time"}))
    sort = forms.ChoiceField(label="Сортировка", required=False, choices=[
        ("", "Раньше вылет"), ("-time", "Позже вылет"), ("price", "Дешевле"), ("-price","Дороже")])

    def clean(self):
        data = super().clean()
        if data.get("departure") and data.get("departure") == data.get("arrival"):
            self.add_error("arrival", "Выберите другой аэропорт.")
        for low, high in [("min_price", "max_price"), ("from_time", "to_time")]:
            if data.get(low) is not None and data.get(high) is not None and data[low] > data[high]:
                self.add_error(high, "Верхняя граница должна быть не меньше нижней.")
        return data


class OrderForm(forms.Form):
    email = forms.EmailField(label="Контактный email")

    def __init__(self, *args, order, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].initial = order.contact_email
        for pos in order.positions.order_by("pk"):
            self.fields[f"p_{pos.pk}"] = forms.ModelChoiceField(
                Passenger.objects.filter(user=order.user_id), label=f"Пассажир · {pos.seat_name}",
                initial=pos.passenger_id)
            self.fields[f"i_{pos.pk}"] = forms.BooleanField(label=f"Страховка · {pos.seat_name}",
                                                          required=False, initial=pos.is_insurance)

    def assignments(self):
        return {int(k[2:]): (v.pk, self.cleaned_data["i_" + k[2:]])
                for k,v in self.cleaned_data.items() if k.startswith("p_")}

