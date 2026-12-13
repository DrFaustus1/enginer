from django.contrib import admin

from .models import (
    Assessment,
    AssessmentRule,
    ModelVersion,
    Rule,
    RuleTerm,
    Term,
    Variable,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(
    [Assessment, AssessmentRule, ModelVersion, Rule, RuleTerm, Term, Variable],
    ReadOnlyAdmin,
)
admin.site.site_header = "Кредитный профиль"
admin.site.site_title = "Кредитный профиль"
admin.site.index_title = "Администрирование"
