from datetime import date
from decimal import Decimal
from itertools import product
from uuid import NAMESPACE_URL, uuid5

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction

from scoring import fuzzy, services
from scoring.models import (
    Client,
    CreditObligation,
    LoanApplication,
    ModelVersion,
    Rule,
    RuleTerm,
    Term,
    Variable,
)
from scoring.views import EXPERT, SPECIALIST

TERMS = {
    "income": [
        ("Низкий", (0, 0, 40, 100)),
        ("Средний", (40, 100, 160)),
        ("Высокий", (100, 160, 300, 300)),
    ],
    "load": [
        ("Низкая", (0, 0, 20, 50)),
        ("Умеренная", (20, 50, 80)),
        ("Высокая", (50, 80, 100, 100)),
    ],
    "experience": [
        ("Малый", (0, 0, 2, 6)),
        ("Средний", (2, 6, 10)),
        ("Большой", (6, 10, 20, 20)),
    ],
    "delays": [
        ("Нет", (0, 0, 0, 1)),
        ("Единичные", (0, 1, 2, 4)),
        ("Частые", (2, 4, 10, 10)),
    ],
    "score": [
        ("Низкий", (0, 0, 25, 50)),
        ("Средний", (25, 50, 75)),
        ("Высокий", (50, 75, 100, 100)),
    ],
}
ACCOUNTS = (
    ("demo_specialist", "Виктория Орлова", SPECIALIST),
    ("demo_expert", "Денис Климов", EXPERT),
    ("demo_admin", "Ирина Сергеева", None),
)
PASSWORD = "Coursework-local-2026"


def create_baseline():
    version = ModelVersion.objects.create(
        name="Базовая модель",
        note=(
            "Исходная конфигурация функций принадлежности "
            "и правил без банковской калибровки."
        ),
    )
    terms = {}
    for code, (name, unit, maximum) in fuzzy.SCALES.items():
        variable = Variable.objects.create(
            version=version,
            code=code,
            name=name,
            unit=unit,
            minimum=0,
            maximum=maximum,
            is_output=code == "score",
        )
        for index, (label, points) in enumerate(TERMS[code]):
            terms[code, index] = Term.objects.create(
                variable=variable,
                index=index,
                name=label,
                shape="T" if len(points) == 3 else "P",
                a=points[0],
                b=points[1],
                c=points[2],
                d=points[3] if len(points) == 4 else None,
            )
    for i, j, k, delay_index in product(range(3), repeat=4):
        number = 1 + 27 * i + 9 * j + 3 * k + delay_index
        rank = i + 2 * (2 - j) + k + 2 * (2 - delay_index)
        output = 0 if rank <= 4 else (1 if rank <= 8 else 2)
        rule = Rule.objects.create(version=version, number=number)
        RuleTerm.objects.bulk_create(
            [
                *[
                    RuleTerm(rule=rule, term=terms[code, index])
                    for code, index in zip(
                        fuzzy.INPUTS, (i, j, k, delay_index)
                    )
                ],
                RuleTerm(
                    rule=rule, term=terms["score", output], conclusion=True
                ),
            ]
        )
    services.activate(version.pk)


class Command(BaseCommand):
    help = (
        "Создать вымышленные локальные данные. "
        "Существующие записи сохраняются."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        for username, name, group in ACCOUNTS:
            if group:
                role, _ = Group.objects.get_or_create(name=group)
            user, created = get_user_model().objects.get_or_create(
                username=username,
                defaults={
                    "first_name": name,
                    "is_superuser": group is None,
                    "is_staff": group is None,
                },
            )
            if created:
                user.set_password(PASSWORD)
                user.save(update_fields=["password"])
                if group:
                    user.groups.add(role)
        employee = get_user_model().objects.get(username=ACCOUNTS[0][0])
        if not ModelVersion.objects.exists():
            create_baseline()
        has_active = ModelVersion.objects.filter(
            state=ModelVersion.State.ACTIVE
        ).exists()
        samples = [
            ("Миронов", "Андрей", 100, 8, 12, 6, 0),
            ("Макетова", "Мария", 100, 18, 32, 6, 2),
            ("Примеров", "Иван", 30, 9, 15, 1, 6),
            ("Соколова", "Анна", 100, 14, 21, 6, 0),
            ("Шаблонов", "Павел", 80, 5, 16, 4, 0),
        ]
        for number, (
            surname,
            name,
            income,
            existing,
            payment,
            exp,
            delays,
        ) in enumerate(samples, 1):
            token = uuid5(
                NAMESPACE_URL, f"scoring-coursework-demo/application/{number}"
            )
            if LoanApplication.objects.filter(submission=token).exists():
                continue
            client = Client.objects.create(
                surname=surname, name=name, birth=date(1990, number, 15)
            )
            CreditObligation.objects.create(
                client=client,
                lender="Финансовая компания «Меридиан»",
                balance=100,
                payment=existing,
                opened=date(2020, 1, 15),
                delays=delays,
            )
            app = LoanApplication.objects.create(
                submission=token,
                client=client,
                author=employee,
                amount=Decimal(payment * 12),
                months=12,
                payment=payment,
                income=income,
                experience=exp,
            )
            if number <= 4 and has_active:
                assessment = services.assess(app.pk, employee, token)
                if number == 4 and assessment.recommendation == "review":
                    services.decide(
                        assessment,
                        employee,
                        "approve",
                        "Решение принято по результатам "
                        "ручного рассмотрения анкеты.",
                    )
        self.stdout.write(
            self.style.SUCCESS(
                "Демоданные готовы. См. учётные записи в README."
            )
        )
