import csv
from functools import wraps
from uuid import UUID, uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import OuterRef, Q, Subquery
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import (
    require_http_methods,
    require_POST,
    require_safe,
)

from . import fuzzy, services
from .charts import charts
from .forms import (
    ApplicationForm,
    ClientForm,
    DecisionForm,
    JournalForm,
    Obligations,
    Terms,
    VariableLabels,
    VersionForm,
)
from .models import (
    Assessment,
    Client,
    LoanApplication,
    ModelVersion,
    Recommendation,
    Term,
)

SPECIALIST = "Кредитные специалисты"
EXPERT = "Эксперты-аналитики"


def allowed(user, group):
    return user.is_superuser or user.groups.filter(name=group).exists()


def role(group):
    def decorate(view):
        @login_required
        @wraps(view)
        def authorized(request, *args, **kwargs):
            if not allowed(request.user, group):
                raise PermissionDenied
            request.can_score = allowed(request.user, SPECIALIST)
            request.can_model = allowed(request.user, EXPERT)
            return view(request, *args, **kwargs)

        return authorized

    return decorate


@login_required
@require_safe
def home(request):
    if allowed(request.user, SPECIALIST):
        return redirect("applications")
    if allowed(request.user, EXPERT):
        return redirect("versions")
    raise PermissionDenied


@role(SPECIALIST)
@require_safe
def applications(request):
    latest = Assessment.objects.filter(application_id=OuterRef("pk")).order_by(
        "-created", "-pk"
    )
    rows = (
        LoanApplication.objects.select_related("client")
        .annotate(
            latest_id=Subquery(latest.values("pk")[:1]),
            latest_score=Subquery(latest.values("score")[:1]),
        )
        .order_by("-created", "-pk")
    )
    review = request.GET.get("review") == "1"
    if review:
        rows = rows.filter(status=LoanApplication.Status.REVIEW)
    return render(
        request, "scoring/applications.html", {"rows": rows, "review": review}
    )


@role(SPECIALIST)
@require_safe
def clients(request):
    rows = Client.objects.prefetch_related("obligations").order_by(
        "surname", "name", "pk"
    )
    return render(request, "scoring/clients.html", {"rows": rows})


@role(SPECIALIST)
@require_http_methods(["GET", "POST"])
def questionnaire(request, pk=None, client_id=None):
    app = get_object_or_404(LoanApplication, pk=pk) if pk else None
    if app and app.status != LoanApplication.Status.DRAFT:
        if request.method == "POST":
            prior = app.assessments.filter(
                token=request.POST.get("submission")
                if valid_token(request)
                else None
            ).first()
            if prior:
                return redirect("result", pk=prior.pk)
        return redirect(
            "result", pk=app.assessments.latest("created", "pk").pk
        )
    client = (
        app.client
        if app
        else get_object_or_404(Client, pk=client_id)
        if client_id
        else Client()
    )
    data = request.POST if request.method == "POST" else None
    filing = timezone.localtime(app.created).date() if app else None
    customer = ClientForm(
        data, prefix="client", instance=client, filing_date=filing
    )
    credit = ApplicationForm(
        data, instance=app, initial={"submission": uuid4()}
    )
    obligations = Obligations(data, prefix="debts", instance=client)
    if data is not None and all(
        [customer.is_valid(), credit.is_valid(), obligations.is_valid()]
    ):
        token = credit.cleaned_data["submission"]
        assessment = None
        try:
            with transaction.atomic():
                if app:
                    locked = LoanApplication.objects.select_for_update().get(
                        pk=app.pk
                    )
                    if locked.status != LoanApplication.Status.DRAFT:
                        return redirect(
                            "result",
                            pk=locked.assessments.latest("created", "pk").pk,
                        )
                else:
                    existing = LoanApplication.objects.filter(
                        submission=token
                    ).first()
                    if existing:
                        return redirect("questionnaire", pk=existing.pk)
                if client.pk:
                    Client.objects.select_for_update().get(pk=client.pk)
                saved_client = customer.save()
                obligations.instance = saved_client
                obligations.save()
                saved = credit.save(commit=False)
                saved.client = saved_client
                if not app:
                    saved.author = request.user
                    saved.submission = token
                saved.save()
                if data.get("action") == "assess":
                    try:
                        assessment = services.assess(
                            saved.pk, request.user, token
                        )
                    except fuzzy.ModelError as exc:
                        credit.add_error(
                            "income"
                            if "доход" in str(exc).casefold()
                            else None,
                            str(exc),
                        )
                    except DatabaseError:
                        credit.add_error(
                            None,
                            "Ошибка записи оценки. Черновик сохранён, "
                            "повторите попытку.",
                        )
        except IntegrityError:
            existing = LoanApplication.objects.filter(submission=token).first()
            if existing:
                return redirect("questionnaire", pk=existing.pk)
            raise
        if assessment is not None:
            return redirect("result", pk=assessment.pk)
        if credit.errors:
            return render(
                request,
                "scoring/questionnaire.html",
                {
                    "customer": customer,
                    "credit": credit,
                    "obligations": Obligations(
                        prefix="debts", instance=saved_client
                    ),
                    "app": saved,
                },
            )
        messages.success(request, "Черновик сохранён.")
        return redirect("questionnaire", pk=saved.pk)
    return render(
        request,
        "scoring/questionnaire.html",
        {
            "customer": customer,
            "credit": credit,
            "obligations": obligations,
            "app": app,
        },
    )


def valid_token(request):
    try:
        return UUID(request.POST.get("submission", ""))
    except ValueError:
        return None


@role(SPECIALIST)
@require_POST
def repeat_assessment(request, pk):
    app = get_object_or_404(LoanApplication, pk=pk)
    token = valid_token(request)
    if token is None:
        raise PermissionDenied
    try:
        assessment = services.assess(pk, request.user, token, repeat=True)
    except fuzzy.ModelError as exc:
        messages.error(request, str(exc))
    except DatabaseError:
        messages.error(request, "Ошибка записи оценки. Повторите попытку.")
    else:
        return redirect("result", pk=assessment.pk)
    return redirect("questionnaire", pk=app.pk)


def result_page(request, assessment, form=None):
    app = assessment.application
    latest = app.assessments.order_by("-created", "-pk").first()
    can_decide = (
        latest.pk == assessment.pk
        and assessment.recommendation == Recommendation.REVIEW
        and not assessment.decision
    )
    variables = assessment.snapshot["model"]
    details = []
    for code in fuzzy.SCALES:
        variable = variables[code]
        degrees = assessment.memberships[code]
        details.append(
            {
                "name": variable["name"],
                "unit": variable["unit"],
                "value": assessment.inputs.get(code, assessment.score),
                "terms": [
                    (variable["terms"][str(i)]["name"], f"{degrees[i]:.12g}")
                    for i in range(3)
                ],
            }
        )
    return render(
        request,
        "scoring/result.html",
        {
            "assessment": assessment,
            "details": details,
            "charts": charts(
                variables, assessment.inputs, assessment.snapshot
            ),
            "can_decide": can_decide,
            "latest": latest.pk == assessment.pk,
            "decision_form": form if form is not None else DecisionForm(),
            "token": uuid4(),
        },
    )


@role(SPECIALIST)
@require_safe
def result(request, pk):
    return result_page(
        request,
        get_object_or_404(
            Assessment.objects.select_related("application", "decided_by"),
            pk=pk,
        ),
    )


@role(SPECIALIST)
@require_POST
def manual_decision(request, pk):
    assessment = get_object_or_404(Assessment, pk=pk)
    form = DecisionForm(request.POST)
    if form.is_valid():
        try:
            services.decide(assessment, request.user, **form.cleaned_data)
        except fuzzy.ModelError as exc:
            messages.error(request, str(exc))
        return redirect("result", pk=pk)
    return result_page(request, assessment, form)


def filtered(query):
    form = JournalForm(query)
    rows = Assessment.objects.order_by("-created", "-pk")
    if not form.is_valid():
        return form, rows.none()
    values = form.cleaned_data
    if values["q"]:
        name = Q()
        search = values["q"].lstrip("№#").strip()
        for word in values["q"].split():
            name &= Q(snapshot__client_search__icontains=word.casefold()) | Q(
                snapshot__client__icontains=word
            )
        if search.isascii() and search.isdecimal() and len(search) <= 18:
            name |= Q(application_id=int(search))
        rows = rows.filter(name)
    if values["start"]:
        rows = rows.filter(created__date__gte=values["start"])
    if values["end"]:
        rows = rows.filter(created__date__lte=values["end"])
    if values["version"]:
        rows = rows.filter(version=values["version"])
    if values["recommendation"]:
        rows = rows.filter(recommendation=values["recommendation"])
    return form, rows


@role(SPECIALIST)
@require_safe
def journal(request):
    form, rows = filtered(request.GET)
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "scoring/journal.html",
        {"form": form, "page": page, "filters": query.urlencode()},
    )


def safe_csv(value):
    value = str(value)
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(
        ("\r", "\t", "\n")
    ):
        return "'" + value
    return value


@role(SPECIALIST)
@require_safe
def export(request):
    form, rows = filtered(request.GET)
    if form.errors:
        return HttpResponse("Некорректные фильтры журнала.", status=400)
    response = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="assessments.csv"'
    writer = csv.writer(response, delimiter=";")
    writer.writerow(
        [
            "Дата",
            "Заявка",
            "ФИО",
            "Доход",
            "Нагрузка",
            "Стаж",
            "Просрочки",
            "Балл",
            "Уровень",
            "Рекомендация",
            "Решение",
            "Сотрудник",
            "Версия",
        ]
    )
    for row in rows.iterator():
        writer.writerow(
            [
                timezone.localtime(row.created).isoformat(timespec="seconds"),
                row.application_id,
                safe_csv(row.snapshot["client"]),
                *[
                    str(row.inputs[code]).replace(".", ",")
                    for code in fuzzy.INPUTS
                ],
                str(row.score).replace(".", ","),
                safe_csv(row.level),
                row.get_recommendation_display(),
                row.get_decision_display(),
                safe_csv(row.snapshot["employee"]),
                safe_csv(f"№ {row.version_id} · {row.snapshot['version']}"),
            ]
        )
    return response


@role(EXPERT)
@require_safe
def versions(request):
    return render(
        request,
        "scoring/versions.html",
        {"versions": ModelVersion.objects.order_by("-pk")},
    )


@role(EXPERT)
@require_http_methods(["GET", "POST"])
def editor(request, pk):
    version = get_object_or_404(ModelVersion, pk=pk)
    data = request.POST if request.method == "POST" else None
    with transaction.atomic():
        if data is not None:
            version = ModelVersion.objects.select_for_update().get(pk=pk)
            if version.state != ModelVersion.State.DRAFT:
                raise PermissionDenied
        model = services.load_model(version)
        terms = (
            Term.objects.filter(variable__version=version)
            .select_related("variable")
            .order_by("variable_id", "index")
        )
        outputs = {
            term.index: term for term in terms if term.variable.is_output
        }
        draft = version.state == ModelVersion.State.DRAFT
        form = VersionForm(data, instance=version)
        scales = list(version.variables.order_by("pk"))
        labels_form = VariableLabels(data, prefix="label", variables=scales)
        term_forms = Terms(data, queryset=terms)
        selections = {}
        errors = []
        if data is not None:
            for number, conditions, output in model["rules"]:
                choice = data.get(f"rule_{number}", str(output))
                if choice not in {str(i) for i in outputs}:
                    errors.append(f"Правило № {number}: выберите заключение.")
                else:
                    selections[number] = int(choice)
            if all(
                [
                    form.is_valid(),
                    labels_form.is_valid(),
                    term_forms.is_valid(),
                    not errors,
                ]
            ):
                submitted = [f.cleaned_data.get("id") for f in term_forms]
                if None in submitted or sorted(
                    t.pk for t in submitted
                ) != sorted(t.pk for t in terms):
                    raise PermissionDenied
                form.save()
                for variable in scales:
                    variable.name = labels_form.cleaned_data[variable.code]
                version.variables.bulk_update(scales, ["name"])
                term_forms.save()
                for rule in version.rules.prefetch_related("links"):
                    links = [
                        link for link in rule.links.all() if link.conclusion
                    ]
                    if (
                        len(links) == 1
                        and links[0].term_id
                        != outputs[selections[rule.number]].pk
                    ):
                        links[0].term = outputs[selections[rule.number]]
                        links[0].save(update_fields=["term"])
                if data.get("action") == "check":
                    errors = fuzzy.validate(services.load_model(version))
                    if not errors:
                        messages.success(
                            request,
                            "Проверка пройдена. Версию можно активировать.",
                        )
                else:
                    messages.success(request, "Черновик модели сохранён.")
                for error in errors:
                    messages.error(request, error)
                return redirect("editor", pk=pk)
    rows = []
    variables = model["variables"]
    for number, conditions, output in model["rules"]:
        labels = [
            variables[code]["terms"].get(i, {}).get("name", "—")
            for code, i in zip(fuzzy.INPUTS, conditions or ())
        ]
        if not labels:
            labels = ["Некорректные условия", "—", "—", "—"]
        rows.append(
            {
                "number": number,
                "labels": labels,
                "choice": selections.get(number, output),
                "output": outputs.get(output),
            }
        )
    return render(
        request,
        "scoring/editor.html",
        {
            "version": version,
            "draft": draft,
            "form": form,
            "labels_form": labels_form,
            "term_forms": term_forms,
            "terms": terms,
            "rows": rows,
            "outputs": outputs,
            "charts": charts(variables),
            "errors": errors,
        },
    )


@role(EXPERT)
@require_POST
def clone(request, pk):
    draft = services.copy_version(get_object_or_404(ModelVersion, pk=pk))
    return redirect("editor", pk=draft.pk)


@role(EXPERT)
@require_POST
def activate(request, pk):
    version = get_object_or_404(ModelVersion, pk=pk)
    if version.state != ModelVersion.State.DRAFT:
        raise PermissionDenied
    try:
        services.activate(pk)
    except fuzzy.ModelError as exc:
        messages.error(request, str(exc))
    except DatabaseError:
        messages.error(request, "Ошибка записи версии. Повторите попытку.")
    else:
        messages.success(request, "Версия активирована.")
    return redirect("editor", pk=pk)
