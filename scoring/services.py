from decimal import Decimal
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.utils import timezone

from . import fuzzy
from .models import (
    Assessment,
    AssessmentRule,
    Client,
    LoanApplication,
    ModelVersion,
    Recommendation,
    Rule,
    RuleTerm,
    Term,
    Variable,
)


def load_model(version):
    variables = {}
    for variable in version.variables.prefetch_related("terms"):
        terms = {}
        for term in variable.terms.all():
            points = (
                (term.a, term.b, term.c)
                if term.shape == "T"
                else (term.a, term.b, term.c, term.d)
            )
            terms[term.index] = {
                "name": term.name,
                "shape": term.shape,
                "points": tuple(
                    float(p) if p is not None else None for p in points
                ),
            }
        variables[variable.code] = {
            "name": variable.name,
            "unit": variable.unit,
            "min": float(variable.minimum),
            "max": float(variable.maximum),
            "output": variable.is_output,
            "terms": terms,
        }
    rules = []
    rows = version.rules.order_by("number").prefetch_related(
        Prefetch(
            "links", queryset=RuleTerm.objects.select_related("term__variable")
        )
    )
    for rule in rows:
        conditions = {}
        output = None
        valid = True
        for link in rule.links.all():
            variable = link.term.variable
            code = variable.code
            if variable.version_id != version.pk:
                valid = False
            elif link.conclusion:
                if code != "score" or output is not None:
                    valid = False
                output = link.term.index
            elif code not in fuzzy.INPUTS or code in conditions:
                valid = False
            else:
                conditions[code] = link.term.index
        key = (
            tuple(conditions[code] for code in fuzzy.INPUTS)
            if valid and set(conditions) == set(fuzzy.INPUTS)
            else None
        )
        rules.append((rule.number, key, output))
    return {
        "variables": variables,
        "rules": rules,
        "thresholds": (version.lower, version.upper),
    }


@transaction.atomic
def copy_version(source):
    source = ModelVersion.objects.select_for_update().get(pk=source.pk)
    draft = ModelVersion.objects.create(
        name=f"Копия {source.pk} · {uuid4().hex[:12]}",
        note=source.note,
        lower=source.lower,
        upper=source.upper,
    )
    terms = {}
    for variable in source.variables.prefetch_related("terms"):
        target = Variable.objects.create(
            version=draft,
            code=variable.code,
            name=variable.name,
            unit=variable.unit,
            minimum=variable.minimum,
            maximum=variable.maximum,
            is_output=variable.is_output,
        )
        for term in variable.terms.all():
            terms[term.pk] = Term.objects.create(
                variable=target,
                index=term.index,
                name=term.name,
                shape=term.shape,
                a=term.a,
                b=term.b,
                c=term.c,
                d=term.d,
            )
    for rule in source.rules.prefetch_related("links"):
        target = Rule.objects.create(version=draft, number=rule.number)
        RuleTerm.objects.bulk_create(
            [
                RuleTerm(
                    rule=target,
                    term=terms[link.term_id],
                    conclusion=link.conclusion,
                )
                for link in rule.links.all()
                if link.term_id in terms
            ]
        )
    return draft


def activate(version_id):
    try:
        with transaction.atomic():
            versions = {
                v.pk: v
                for v in ModelVersion.objects.select_for_update().order_by(
                    "pk"
                )
            }
            version = versions[version_id]
            if version.state != ModelVersion.State.DRAFT:
                raise fuzzy.ModelError("Активировать можно только черновик.")
            errors = fuzzy.validate(load_model(version))
            if errors:
                raise fuzzy.ModelError(" ".join(errors))
            ModelVersion.objects.filter(
                state=ModelVersion.State.ACTIVE
            ).update(state=ModelVersion.State.ARCHIVED)
            version.state = ModelVersion.State.ACTIVE
            version.save(update_fields=["state"])
    except IntegrityError as exc:
        raise fuzzy.ModelError(
            "Конфликт активации. Повторите проверку версии."
        ) from exc


def adult(birth, date):
    return (
        date.year
        - birth.year
        - ((date.month, date.day) < (birth.month, birth.day))
        >= 18
    )


def snapshot_and_inputs(app):
    client = app.client
    obligations = list(
        client.obligations.order_by("pk").values(
            "lender", "balance", "payment", "opened", "delays", "closed"
        )
    )
    existing = sum(
        (o["payment"] for o in obligations if not o["closed"]), Decimal("0")
    )
    total = existing + app.payment
    delays = sum(o["delays"] for o in obligations)
    if not adult(client.birth, timezone.localtime(app.created).date()):
        raise fuzzy.ModelError(
            "На дату подачи клиенту должно исполниться 18 лет."
        )
    if app.income == 0:
        raise fuzzy.ModelError(
            "Для оценки укажите положительный доход: "
            "при нуле нагрузка не определена."
        )
    if total > app.income:
        raise fuzzy.ModelError(
            "Нагрузка свыше 100 % выходит за область модели."
        )
    if delays > 10:
        raise fuzzy.ModelError("Более 10 просрочек: выход за область модели.")
    load = 100 * total / app.income
    snapshot = {
        "client": str(client),
        "client_search": str(client).casefold(),
        "birth": str(client.birth),
        "phone": client.phone,
        "amount": str(app.amount),
        "months": app.months,
        "income": str(app.income),
        "experience": str(app.experience),
        "payment": str(app.payment),
        "existing": str(existing),
        "total": str(total),
        "load": str(load),
        "obligations": [
            {
                k: str(v) if k in {"balance", "payment", "opened"} else v
                for k, v in o.items()
            }
            for o in obligations
        ],
    }
    inputs = dict(
        income=float(app.income),
        load=float(load),
        experience=float(app.experience),
        delays=delays,
    )
    return snapshot, inputs


@transaction.atomic
def assess(app_id, employee, token, *, repeat=False):
    app = LoanApplication.objects.select_for_update().get(pk=app_id)
    previous = Assessment.objects.filter(token=token, application=app).first()
    if previous:
        return previous
    if not repeat and app.status != LoanApplication.Status.DRAFT:
        raise fuzzy.ModelError(
            "Заявка уже оценена. Используйте повторную оценку."
        )
    if repeat and app.status == LoanApplication.Status.DRAFT:
        raise fuzzy.ModelError("Сначала выполните первичную оценку.")
    version = ModelVersion.objects.filter(
        state=ModelVersion.State.ACTIVE
    ).first()
    if version is None:
        raise fuzzy.ModelError(
            "Активная версия отсутствует. Повторите после активации."
        )
    model = load_model(version)
    app.client = Client.objects.select_for_update().get(pk=app.client_id)
    snapshot, inputs = snapshot_and_inputs(app)
    rules = {rule.number: rule for rule in version.rules.all()}
    result = fuzzy.evaluate(model, inputs)
    protocol = result.pop("protocol")
    snapshot.update(
        employee=employee.get_full_name() or employee.username,
        version=version.name,
        model=model["variables"],
        center=result.pop("center"),
        heights=result.pop("heights"),
    )
    automatic = result["recommendation"] != Recommendation.REVIEW
    assessment = Assessment.objects.create(
        application=app,
        version=version,
        employee=employee,
        token=token,
        snapshot=snapshot,
        inputs=inputs,
        protocol=protocol,
        **result,
        decision=result["recommendation"] if automatic else "",
        decided_at=timezone.now() if automatic else None,
    )
    AssessmentRule.objects.bulk_create(
        [
            AssessmentRule(
                assessment=assessment,
                rule=rules[row["number"]],
                alpha=row["alpha"],
            )
            for row in protocol
        ]
    )
    sync_decision(app, assessment)
    return assessment


def sync_decision(app, assessment):
    app.status = (
        LoanApplication.Status.DONE
        if assessment.decision
        else LoanApplication.Status.REVIEW
    )
    for field in ("decision", "comment", "decided_by_id", "decided_at"):
        setattr(app, field, getattr(assessment, field))
    app.save(
        update_fields=[
            "status",
            "decision",
            "comment",
            "decided_by",
            "decided_at",
        ]
    )


@transaction.atomic
def decide(assessment, employee, decision, comment):
    app = LoanApplication.objects.select_for_update().get(
        pk=assessment.application_id
    )
    latest = app.assessments.order_by("-created", "-pk").first()
    if (
        not latest
        or latest.pk != assessment.pk
        or latest.decision
        or latest.recommendation != Recommendation.REVIEW
    ):
        raise fuzzy.ModelError(
            "Решение доступно только для текущей открытой оценки."
        )
    if (
        decision not in (Recommendation.APPROVE, Recommendation.REJECT)
        or not comment.strip()
    ):
        raise fuzzy.ModelError("Выберите решение и укажите комментарий.")
    latest.decision = decision
    latest.comment = comment
    latest.decided_by = employee
    latest.decided_at = timezone.now()
    latest.save(
        update_fields=["decision", "comment", "decided_by", "decided_at"]
    )
    sync_decision(app, latest)
