"""Session lifetime: ended after SESSION_IDLE_MINUTES without a request, and at the latest
SESSION_MAX_HOURS after sign-in, however active.

Idle: the session cookie and the stored session expire SESSION_COOKIE_AGE after their last save;
this middleware saves the session again at most once a minute, so an active person stays signed
in without a database write on every request (the viewer asks /api/auth/orthanc for every frame).
"""

import time

from django.conf import settings
from django.contrib.auth import logout

STARTED = "_session_started"
SEEN = "_session_seen"
# how often an active session is pushed forward
REFRESH_SECONDS = 60


class SessionTimeoutMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            now = time.time()
            started = request.session.setdefault(STARTED, now)
            if now - started > settings.SESSION_MAX_HOURS * 3600:
                # the view then answers 401 like for any signed-out request
                logout(request)
            elif now - request.session.get(SEEN, 0) > REFRESH_SECONDS:
                request.session[SEEN] = now
        return self.get_response(request)
