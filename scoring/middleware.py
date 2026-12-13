from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


class AdminAccess:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith("/admin/"):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not request.user.is_superuser:
                raise PermissionDenied
        return self.get_response(request)
