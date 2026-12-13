from decimal import Decimal

from django import forms
from django.forms import inlineformset_factory, modelformset_factory
from django.utils import timezone

from .models import (
    Client,
    CreditObligation,
    LoanApplication,
    ModelVersion,
    Recommendation,
    Term,
)
from .services import adult


class DecimalInput(forms.DecimalField):
    widget = forms.TextInput(attrs={"inputmode": "decimal"})

    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
        return super().to_python(value)


class Form(forms.ModelForm):
    class Meta:
        field_classes = {}
        widgets = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.DateField):
                field.widget = forms.DateInput(
                    attrs={"type": "date"}, format="%Y-%m-%d"
                )


class ClientForm(Form):
    class Meta(Form.Meta):
        model = Client
        fields = ["surname", "name", "patronymic", "birth", "phone"]
        labels = dict(
            surname="Фамилия",
            name="Имя",
            patronymic="Отчество",
            birth="Дата рождения",
            phone="Телефон",
        )

    def __init__(self, *args, filing_date=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.filing_date = filing_date or timezone.localdate()

    def clean_birth(self):
        birth = self.cleaned_data["birth"]
        if birth > timezone.localdate():
            raise forms.ValidationError("Дата рождения не может быть будущей.")
        if not adult(birth, self.filing_date):
            raise forms.ValidationError(
                "На дату подачи клиенту должно исполниться 18 лет."
            )
        return birth


class ApplicationForm(Form):
    submission = forms.UUIDField(widget=forms.HiddenInput)

    class Meta(Form.Meta):
        model = LoanApplication
        fields = ["amount", "months", "payment", "income", "experience"]
        labels = dict(
            amount="Сумма, тыс. руб.",
            months="Срок, мес.",
            payment="Новый платёж, тыс. руб.",
            income="Доход в месяц, тыс. руб.",
            experience="Стаж, лет",
        )
        field_classes = dict.fromkeys(
            ["amount", "payment", "income", "experience"], DecimalInput
        )

    def clean(self):
        values = super().clean()
        for code in ("amount", "months", "payment"):
            if code in values and values[code] <= 0:
                self.add_error(code, "Введите положительное значение.")
        if "income" in values and not 0 <= values["income"] <= 300:
            self.add_error("income", "Допустимый доход от 0 до 300.")
        if "experience" in values:
            experience = values["experience"]
            if not 0 <= experience <= 20 or experience % Decimal("0.5"):
                self.add_error(
                    "experience", "Введите значение от 0 до 20 с шагом 0,5."
                )
        return values


class ObligationForm(Form):
    class Meta(Form.Meta):
        model = CreditObligation
        fields = ["lender", "balance", "payment", "opened", "delays", "closed"]
        labels = dict(
            lender="Кредитор",
            balance="Остаток, тыс. руб.",
            payment="Платёж, тыс. руб.",
            opened="Дата открытия",
            delays="Просрочки за 3 года",
            closed="Закрыт",
        )
        field_classes = dict.fromkeys(["balance", "payment"], DecimalInput)

    def clean(self):
        values = super().clean()
        for code in ("balance", "payment"):
            if code in values and values[code] < 0:
                self.add_error(code, "Значение должно быть неотрицательным.")
        if values.get("opened") and values["opened"] > timezone.localdate():
            self.add_error("opened", "Дата открытия не может быть будущей.")
        return values


Obligations = inlineformset_factory(
    Client,
    CreditObligation,
    form=ObligationForm,
    extra=0,
    max_num=100,
    validate_max=True,
)


class VersionForm(Form):
    class Meta(Form.Meta):
        model = ModelVersion
        fields = ["name", "note", "lower", "upper"]
        labels = dict(
            name="Название",
            note="Примечание",
            lower="Порог отказа",
            upper="Порог одобрения",
        )
        widgets = {"note": forms.Textarea(attrs={"rows": 2})}
        field_classes = dict.fromkeys(["lower", "upper"], DecimalInput)


class VariableLabels(forms.Form):
    def __init__(self, data=None, *, variables, prefix):
        super().__init__(data, prefix=prefix)
        for variable in variables:
            self.fields[variable.code] = forms.CharField(
                label=f"Шкала «{variable.name}»",
                max_length=100,
                initial=variable.name,
            )


class TermForm(Form):
    class Meta(Form.Meta):
        model = Term
        fields = ["name", "shape", "a", "b", "c", "d"]
        labels = {"name": "Название", "shape": "Функция"}
        field_classes = dict.fromkeys(["a", "b", "c", "d"], DecimalInput)

    def clean(self):
        values = super().clean()
        if values.get("shape") == "T":
            values["d"] = None
        return values


Terms = modelformset_factory(
    Term, form=TermForm, extra=0, max_num=15, validate_max=True
)


class DecisionForm(forms.Form):
    decision = forms.ChoiceField(
        label="Решение",
        choices=[
            (v, v.label)
            for v in (Recommendation.APPROVE, Recommendation.REJECT)
        ],
    )
    comment = forms.CharField(
        label="Комментарий",
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class JournalForm(forms.Form):
    q = forms.CharField(label="ФИО или номер", required=False)
    start = forms.DateField(
        label="С даты",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    end = forms.DateField(
        label="По дату",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    version = forms.ModelChoiceField(
        label="Версия",
        queryset=ModelVersion.objects.order_by("-pk"),
        required=False,
    )
    recommendation = forms.ChoiceField(
        label="Рекомендация",
        choices=[("", "Все"), *Recommendation.choices],
        required=False,
    )

    def clean(self):
        values = super().clean()
        if (
            values.get("start")
            and values.get("end")
            and values["start"] > values["end"]
        ):
            self.add_error(
                "end", "Конечная дата должна быть не раньше начальной."
            )
        return values
