from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Client(models.Model):
    surname = models.CharField(max_length=100)
    name = models.CharField(max_length=100)
    patronymic = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    birth = models.DateField()

    def __str__(self):
        return " ".join(
            filter(None, (self.surname, self.name, self.patronymic))
        )


class CreditObligation(models.Model):
    client = models.ForeignKey(
        Client, on_delete=models.CASCADE, related_name="obligations"
    )
    lender = models.CharField(max_length=120)
    balance = models.DecimalField(max_digits=12, decimal_places=2)
    payment = models.DecimalField(max_digits=12, decimal_places=2)
    opened = models.DateField()
    delays = models.PositiveIntegerField(default=0)
    closed = models.BooleanField(default=False)


class Recommendation(models.TextChoices):
    REJECT = "reject", "Отказать"
    REVIEW = "review", "На ручное рассмотрение"
    APPROVE = "approve", "Одобрить"


class LoanApplication(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        REVIEW = "review", "На рассмотрении"
        DONE = "done", "Завершена"

    client = models.ForeignKey(
        Client, on_delete=models.PROTECT, related_name="applications"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT
    )
    created = models.DateTimeField(auto_now_add=True)
    submission = models.UUIDField(unique=True, default=uuid4, editable=False)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    months = models.PositiveIntegerField()
    payment = models.DecimalField(max_digits=12, decimal_places=2)
    income = models.DecimalField(max_digits=5, decimal_places=2)
    experience = models.DecimalField(max_digits=4, decimal_places=2)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.DRAFT
    )
    decision = models.CharField(
        max_length=10, choices=Recommendation.choices, blank=True
    )
    comment = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    decided_at = models.DateTimeField(null=True, blank=True)


class ModelVersion(models.Model):
    class State(models.TextChoices):
        DRAFT = "draft", "Черновик"
        ACTIVE = "active", "Активна"
        ARCHIVED = "archived", "Архив"

    name = models.CharField(max_length=120, unique=True)
    created = models.DateTimeField(auto_now_add=True)
    note = models.TextField(blank=True)
    state = models.CharField(
        max_length=10, choices=State.choices, default=State.DRAFT
    )
    lower = models.DecimalField(max_digits=4, decimal_places=2, default=40)
    upper = models.DecimalField(max_digits=4, decimal_places=2, default=70)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["state"],
                condition=Q(state="active"),
                name="single_active_version",
            )
        ]

    def __str__(self):
        return self.name


class Variable(models.Model):
    version = models.ForeignKey(
        ModelVersion, on_delete=models.PROTECT, related_name="variables"
    )
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=100)
    is_output = models.BooleanField(default=False)
    unit = models.CharField(max_length=30)
    minimum = models.DecimalField(max_digits=8, decimal_places=4)
    maximum = models.DecimalField(max_digits=8, decimal_places=4)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["version", "code"], name="unique_variable_code"
            )
        ]


class Term(models.Model):
    variable = models.ForeignKey(
        Variable, on_delete=models.PROTECT, related_name="terms"
    )
    index = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=100)
    shape = models.CharField(
        max_length=1, choices=[("T", "Треугольник"), ("P", "Трапеция")]
    )
    a = models.DecimalField(max_digits=8, decimal_places=4)
    b = models.DecimalField(max_digits=8, decimal_places=4)
    c = models.DecimalField(max_digits=8, decimal_places=4)
    d = models.DecimalField(
        max_digits=8, decimal_places=4, null=True, blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["variable", "index"], name="unique_term_index"
            )
        ]


class Rule(models.Model):
    version = models.ForeignKey(
        ModelVersion, on_delete=models.PROTECT, related_name="rules"
    )
    number = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["version", "number"], name="unique_rule_number"
            )
        ]


class RuleTerm(models.Model):
    rule = models.ForeignKey(
        Rule, on_delete=models.PROTECT, related_name="links"
    )
    term = models.ForeignKey(Term, on_delete=models.PROTECT)
    conclusion = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "term"], name="unique_rule_term"
            )
        ]


class Assessment(models.Model):
    application = models.ForeignKey(
        LoanApplication, on_delete=models.PROTECT, related_name="assessments"
    )
    version = models.ForeignKey(ModelVersion, on_delete=models.PROTECT)
    employee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT
    )
    created = models.DateTimeField(auto_now_add=True)
    token = models.UUIDField(unique=True)
    snapshot = models.JSONField()
    inputs = models.JSONField()
    memberships = models.JSONField()
    score = models.DecimalField(max_digits=5, decimal_places=2)
    level = models.CharField(max_length=100)
    recommendation = models.CharField(
        max_length=10, choices=Recommendation.choices
    )
    protocol = models.JSONField()
    decision = models.CharField(
        max_length=10, choices=Recommendation.choices, blank=True
    )
    comment = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    decided_at = models.DateTimeField(null=True, blank=True)


class AssessmentRule(models.Model):
    assessment = models.ForeignKey(
        Assessment, on_delete=models.PROTECT, related_name="activations"
    )
    rule = models.ForeignKey(Rule, on_delete=models.PROTECT)
    alpha = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assessment", "rule"], name="unique_assessment_rule"
            )
        ]
