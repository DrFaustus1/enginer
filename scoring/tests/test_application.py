import csv
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client as HttpClient
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from scoring import fuzzy, services
from scoring.forms import ApplicationForm, ClientForm
from scoring.management.commands.seed_demo import PASSWORD
from scoring.models import (
    Assessment,
    AssessmentRule,
    Client,
    LoanApplication,
    ModelVersion,
)


class CourseworkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())
        cls.specialist = get_user_model().objects.get(
            username="demo_specialist"
        )
        cls.expert = get_user_model().objects.get(username="demo_expert")
        cls.version = ModelVersion.objects.get()
        cls.first = LoanApplication.objects.order_by("pk").first()
        cls.draft = LoanApplication.objects.get(status="draft")
        cls.review = Assessment.objects.get(
            recommendation="review", decision=""
        )

    def test_samples_and_base_integrity(self):
        model = services.load_model(self.version)
        self.assertEqual(fuzzy.validate(model), [])
        self.assertEqual(
            Counter(output for _, _, output in model["rules"]),
            {0: 24, 1: 43, 2: 14},
        )
        expected = [
            ("80.56", "approve", [(31, 1)]),
            ("50.00", "review", [(41, 1)]),
            ("19.44", "reject", [(21, 1)]),
            ("65.53", "review", [(31, 0.5), (40, 0.5)]),
        ]
        for assessment, (score, recommendation, rules) in zip(
            Assessment.objects.order_by("pk"), expected, strict=True
        ):
            self.assertEqual(assessment.score, Decimal(score))
            self.assertEqual(assessment.recommendation, recommendation)
            self.assertEqual(
                [(r["number"], r["alpha"]) for r in assessment.protocol], rules
            )
            self.assertEqual(
                list(
                    assessment.activations.order_by(
                        "rule__number"
                    ).values_list("rule__number", "alpha")
                ),
                rules,
            )

    def test_edit_activate_and_historical_snapshot(self):
        self.client.force_login(self.expert)
        copied = self.client.post(reverse("clone", args=[self.version.pk]))
        draft = ModelVersion.objects.get(state="draft")
        self.assertRedirects(copied, reverse("editor", args=[draft.pk]))
        detail = self.client.get(reverse("editor", args=[draft.pk]))
        data = {
            "name": "Проверка копии",
            "note": "",
            "lower": "40",
            "upper": "70",
            "action": "check",
            "form-TOTAL_FORMS": "15",
            "form-INITIAL_FORMS": "15",
        }
        data.update(
            {
                f"rule_{number}": str(output)
                for number, _, output in services.load_model(draft)["rules"]
            }
        )
        data["rule_31"] = "1"
        data.update(
            {f"label-{item.code}": item.name for item in draft.variables.all()}
        )
        for index, term in enumerate(detail.context["terms"]):
            for field in ("name", "shape", "a", "b", "c", "d"):
                value = getattr(term, field)
                data[f"form-{index}-{field}"] = (
                    "" if value is None else str(value)
                )
            data[f"form-{index}-id"] = str(term.pk)
        response = self.client.post(
            reverse("editor", args=[draft.pk]), data, follow=True
        )
        self.assertContains(response, "Проверка пройдена")
        self.assertEqual(
            self.client.post(reverse("activate", args=[draft.pk])).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                reverse("editor", args=[draft.pk]), data
            ).status_code,
            403,
        )
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, "archived")
        token = uuid4()
        newer = services.assess(
            self.first.pk, self.specialist, token, repeat=True
        )
        self.assertEqual(newer.version_id, draft.pk)
        self.assertEqual(newer.score, Decimal("50.00"))
        self.assertEqual(
            services.assess(
                self.first.pk, self.specialist, token, repeat=True
            ).pk,
            newer.pk,
        )
        historical = self.first.assessments.exclude(pk=newer.pk).get()
        self.first.client.obligations.update(payment=99)
        Client.objects.filter(pk=self.first.client_id).update(
            surname="Изменённый"
        )
        self.assertEqual(historical.score, Decimal("80.56"))
        self.assertEqual(historical.protocol[0]["number"], 31)
        self.client.force_login(self.specialist)
        response = self.client.get(reverse("result", args=[historical.pk]))
        self.assertContains(response, "Миронов")
        self.assertContains(response, "80,56")

    def test_model_rejects_incomplete_duplicate_and_foreign_rules(self):
        draft = services.copy_version(self.version)
        first = draft.rules.get(number=1)
        second = draft.rules.get(number=2)
        delay = second.links.get(term__variable__code="delays")
        delay.term = first.links.get(term__variable__code="delays").term
        delay.save()
        self.assertEqual(draft.rules.count(), 81)
        self.assertTrue(
            any(
                "№ 1 и № 2" in e
                for e in fuzzy.validate(services.load_model(draft))
            )
        )
        delay.term = self.version.variables.get(code="delays").terms.get(
            index=1
        )
        delay.save()
        self.assertTrue(
            any("№ 2" in e for e in fuzzy.validate(services.load_model(draft)))
        )
        second.links.all().delete()
        second.delete()
        draft.variables.get(code="income").terms.filter(index=1).update(b=40)
        errors = fuzzy.validate(services.load_model(draft))
        self.assertTrue(any("81" in e for e in errors))
        self.assertTrue(any("параметры" in e for e in errors))
        with self.assertRaises(fuzzy.ModelError):
            services.activate(draft.pk)
        self.assertEqual(
            ModelVersion.objects.get(state="active").pk, self.version.pk
        )

    def test_age_and_decimals(self):
        filing = date(2026, 6, 10)
        values = {"name": "Анна", "surname": "Иванова", "birth": "2008-06-10"}
        self.assertTrue(ClientForm(values, filing_date=filing).is_valid())
        self.assertIn(
            "birth",
            ClientForm(
                {**values, "birth": "2008-06-11"}, filing_date=filing
            ).errors,
        )
        fields = {
            "submission": uuid4(),
            "income": "0,00",
            "amount": "100.25",
            "payment": "10,25",
            "months": 12,
            "experience": "1,5",
        }
        self.assertTrue(ApplicationForm(fields).is_valid())
        self.assertIn(
            "experience",
            ApplicationForm({**fields, "experience": "1.25"}).errors,
        )
        self.assertIn(
            "income", ApplicationForm({**fields, "income": "NaN"}).errors
        )

    def test_payment_boundaries_closed_and_empty(self):
        app = self.draft
        app.client.obligations.all().delete()
        app.income = Decimal("16")
        app.payment = Decimal("16")
        snapshot, inputs = services.snapshot_and_inputs(app)
        self.assertEqual(
            (inputs["load"], inputs["delays"], snapshot["total"]),
            (100, 0, "16"),
        )
        closed = app.client.obligations.create(
            lender="Кредитор",
            balance=0,
            payment=123,
            opened=date(2020, 1, 1),
            closed=True,
            delays=10,
        )
        _, inputs = services.snapshot_and_inputs(app)
        self.assertEqual((inputs["load"], inputs["delays"]), (100, 10))
        closed.delays = 11
        closed.save()
        with self.assertRaisesRegex(fuzzy.ModelError, "просрочек"):
            services.snapshot_and_inputs(app)
        app.payment = Decimal("16.01")
        with self.assertRaisesRegex(fuzzy.ModelError, "100"):
            services.snapshot_and_inputs(app)
        app.income = Decimal(0)
        with self.assertRaisesRegex(fuzzy.ModelError, "доход"):
            services.snapshot_and_inputs(app)

    def test_failed_protocol_rolls_back(self):
        with patch.object(
            AssessmentRule.objects,
            "bulk_create",
            side_effect=IntegrityError("test"),
        ):
            with self.assertRaises(IntegrityError):
                services.assess(self.draft.pk, self.specialist, uuid4())
        self.assertFalse(self.draft.assessments.exists())
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")

    def test_guest_roles_csrf_and_post(self):
        self.assertRedirects(
            self.client.get(reverse("journal")), "/login/?next=/journal/"
        )
        for username, target in [
            ("demo_specialist", "applications"),
            ("demo_expert", "versions"),
            ("demo_admin", "applications"),
        ]:
            self.client.logout()
            response = self.client.post(
                reverse("login"),
                {"username": username, "password": PASSWORD},
                follow=True,
            )
            self.assertEqual(response.redirect_chain[-1][0], reverse(target))
        self.assertEqual(
            self.client.get(reverse("admin:index")).status_code, 200
        )
        self.client.force_login(self.expert)
        self.assertEqual(self.client.get(reverse("export")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("decision", args=[self.review.pk])
            ).status_code,
            403,
        )
        self.client.force_login(self.specialist)
        self.assertEqual(
            self.client.get(
                reverse("editor", args=[self.version.pk])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("activate", args=[self.version.pk])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("admin:index")).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                reverse("repeat", args=[self.first.pk])
            ).status_code,
            405,
        )
        secured = HttpClient(enforce_csrf_checks=True)
        secured.force_login(self.specialist)
        self.assertEqual(
            secured.post(
                reverse("decision", args=[self.review.pk])
            ).status_code,
            403,
        )

    def test_manual_review_then_recalculation(self):
        self.client.force_login(self.specialist)
        url = reverse("decision", args=[self.review.pk])
        self.assertContains(
            self.client.post(url, {"decision": "approve", "comment": ""}),
            "Обязательное поле",
        )
        response = self.client.post(
            url, {"decision": "approve", "comment": "Решение специалиста"}
        )
        self.assertRedirects(
            response, reverse("result", args=[self.review.pk])
        )
        self.review.refresh_from_db()
        self.assertEqual(
            (self.review.decision, self.review.decided_by_id),
            ("approve", self.specialist.pk),
        )
        self.assertIsNotNone(self.review.decided_at)
        updated = services.assess(
            self.review.application_id, self.specialist, uuid4(), repeat=True
        )
        self.assertEqual(updated.decision, "")
        self.assertEqual(self.review.comment, "Решение специалиста")
        self.assertEqual(updated.application.status, "review")

    def test_journal_filters_pagination_and_csv(self):
        self.client.force_login(self.specialist)
        local_day = timezone.localdate().isoformat()
        query = {
            "q": "миронов",
            "start": local_day,
            "end": local_day,
            "version": self.version.pk,
            "recommendation": "approve",
        }
        for _ in range(20):
            services.assess(
                self.first.pk, self.specialist, uuid4(), repeat=True
            )
        journal = self.client.get(reverse("journal"), query)
        self.assertEqual(len(journal.context["page"].object_list), 20)
        self.assertEqual(journal.context["page"].paginator.count, 21)
        response = self.client.get(reverse("export"), {**query, "page": 2})
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))
        rows = list(
            csv.reader(
                StringIO(response.content.decode("utf-8-sig")), delimiter=";"
            )
        )
        self.assertEqual(len(rows), 22)
        self.assertEqual(rows[1][1:3], [str(self.first.pk), "Миронов Андрей"])
        self.assertEqual(rows[1][7:10], ["80,56", "Высокий", "Одобрить"])
        self.assertEqual(
            self.client.get(reverse("journal"), {"q": f"№ {self.first.pk}"})
            .context["page"]
            .paginator.count,
            21,
        )
        wrong_day = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.assertEqual(
            self.client.get(reverse("journal"), {"end": wrong_day})
            .context["page"]
            .paginator.count,
            0,
        )
        self.first.client.surname = "=Миронов"
        self.first.client.save()
        services.assess(self.first.pk, self.specialist, uuid4(), repeat=True)
        self.assertIn(
            "'=Миронов",
            self.client.get(reverse("export")).content.decode("utf-8-sig"),
        )

    def test_http_new_draft_and_duplicate_submission(self):
        self.client.force_login(self.specialist)
        data = {
            "client-surname": "Тестова",
            "client-name": "Анна",
            "client-birth": "1990-01-02",
            "amount": "200,00",
            "months": "12",
            "payment": "20,00",
            "income": "0",
            "experience": "6,0",
            "submission": str(uuid4()),
            "debts-TOTAL_FORMS": "0",
            "debts-INITIAL_FORMS": "0",
            "action": "assess",
        }
        response = self.client.post(reverse("new"), data)
        self.assertContains(response, "положительный доход")
        app = LoanApplication.objects.get(submission=data["submission"])
        self.assertEqual(app.status, "draft")
        self.assertFalse(app.assessments.exists())
        data["income"] = "100"
        url = reverse("questionnaire", args=[app.pk])
        first = self.client.post(url, data)
        second = self.client.post(url, data)
        self.assertEqual(first.url, second.url)
        self.assertEqual(app.assessments.count(), 1)
        self.assertEqual(app.assessments.get().score, Decimal("80.56"))
        self.assertEqual(
            self.client.post(reverse("new"), data).status_code, 302
        )
        self.assertEqual(Client.objects.filter(surname="Тестова").count(), 1)

    def test_seed_does_not_replace_changes(self):
        draft = services.copy_version(self.version)
        services.activate(draft.pk)
        self.specialist.set_password("changed-local-123")
        self.specialist.save()
        self.first.client.surname = "Пользовательская"
        self.first.client.save()
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual(
            (
                Client.objects.count(),
                LoanApplication.objects.count(),
                Assessment.objects.count(),
            ),
            (5, 5, 4),
        )
        self.assertEqual(ModelVersion.objects.get(state="active").pk, draft.pk)
        self.specialist.refresh_from_db()
        self.first.client.refresh_from_db()
        self.assertTrue(self.specialist.check_password("changed-local-123"))
        self.assertEqual(self.first.client.surname, "Пользовательская")
