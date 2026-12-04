from rest_framework.authentication import SessionAuthentication


class SessionAuthentication401(SessionAuthentication):
    """The session cookie, with 401 rather than 403 for a request that has none.

    DRF answers 401 only when the authentication names a scheme; the frontend and the gateway's
    auth_request read 401 as "signed out". Not Basic, so no browser asks for a password.
    """

    def authenticate_header(self, request):
        return 'Session realm="api"'
