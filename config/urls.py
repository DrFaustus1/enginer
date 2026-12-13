from django.contrib import admin
from django.contrib.auth import views
from django.contrib.auth.decorators import login_required
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "login/",
        views.LoginView.as_view(redirect_authenticated_user=True),
        name="login",
    ),
    path("logout/", login_required(views.LogoutView.as_view()), name="logout"),
    path("", include("scoring.urls")),
]
