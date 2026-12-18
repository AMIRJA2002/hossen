from ..models import AuditEvent


def log_event(action, description, *, user=None, company=None, insurer=None, submission=None,
              endorsement=None, meta=None):
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    return AuditEvent.objects.create(
        action=action, description=description, actor=user, company=company, insurer=insurer,
        submission=submission, endorsement=endorsement, meta=meta or {},
    )
