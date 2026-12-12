from django.conf import settings

from .models import Conflict, Submission


def sidebar(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {}
    return {
        "nav_open_conflicts": Conflict.objects.filter(status=Conflict.Status.OPEN).count(),
        "nav_ready": Submission.objects.filter(status=Submission.Status.VALID).count(),
        "eitaa_live": bool(settings.EITAA["TOKEN"]),
    }
