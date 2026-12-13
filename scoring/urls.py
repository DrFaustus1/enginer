from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("applications/", views.applications, name="applications"),
    path("clients/", views.clients, name="clients"),
    path("applications/new/", views.questionnaire, name="new"),
    path(
        "clients/<int:client_id>/new/", views.questionnaire, name="new_client"
    ),
    path("applications/<int:pk>/", views.questionnaire, name="questionnaire"),
    path(
        "applications/<int:pk>/repeat/", views.repeat_assessment, name="repeat"
    ),
    path("results/<int:pk>/", views.result, name="result"),
    path("results/<int:pk>/decision/", views.manual_decision, name="decision"),
    path("journal/", views.journal, name="journal"),
    path("journal/export/", views.export, name="export"),
    path("models/", views.versions, name="versions"),
    path("models/<int:pk>/", views.editor, name="editor"),
    path("models/<int:pk>/copy/", views.clone, name="clone"),
    path("models/<int:pk>/activate/", views.activate, name="activate"),
]
