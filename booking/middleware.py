import logging
import uuid
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import Http404
from .models import Journal

logger = logging.getLogger("polyot.errors")


class RequestLog:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ident = getattr(request, "polyot_request_id", None) or uuid.uuid4().hex
        request.polyot_request_id = ident
        response = self.get_response(request)
        response["X-Request-ID"] = ident
        if response.status_code in (403, 500):
            kind = "ACCESS_DENIED" if response.status_code == 403 else "ERROR"
            logger.warning("%s HTTP %s request %s", kind, response.status_code, ident)
            try:
                Journal.objects.create(interaction_type=kind, session_id=ident,
                    user=request.user if request.user.is_authenticated else None,
                    details=f"HTTP {response.status_code}")
            except DatabaseError:
                logger.error("Journal unavailable for request %s", ident)
        return response

    def process_exception(self, request, exception):
        # Exception messages may contain SQL parameters or personal details.
        if not isinstance(exception, (Http404, PermissionDenied)):
            logger.error("Unhandled %s in request %s", type(exception).__name__,
                         getattr(request, "polyot_request_id", "unknown"))

