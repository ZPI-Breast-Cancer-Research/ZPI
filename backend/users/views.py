import secrets

from audit.utils import record_audit
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import translation
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from . import lockout
from .models import User
from .permissions import require_permission

# one answer for a wrong login, a wrong temporary password and an account past its first login,
# so the form does not tell which logins exist
FIRST_LOGIN_REFUSED = "Niepoprawny login lub hasło tymczasowe."


def generate_temporary_password(length=14):
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def password_problems(password, user=None):
    """What AUTH_PASSWORD_VALIDATORS find wrong with a new password, in Polish; empty when none."""
    if not password:
        return ["Hasło nie może być puste."]
    with translation.override("pl"):
        try:
            validate_password(password, user)
        except ValidationError as error:
            return [str(message) for message in error.messages]
    return []


def refused_password(problems):
    return Response({"detail": " ".join(problems)}, status=status.HTTP_400_BAD_REQUEST)


def locked_out():
    return Response({"detail": lockout.LOCKED}, status=status.HTTP_429_TOO_MANY_REQUESTS)


def failed_attempt(request, login_str, detail):
    """Audit a wrong password; one more failure on the login, and a note when it locks it."""
    record_audit(
        request,
        kind="login_failed",
        object=login_str,
        detail=detail,
        fallback_login=login_str,
        fallback_name="—",
    )
    if lockout.record_failure(login_str):
        record_audit(
            request,
            kind="account_blocked",
            object=login_str,
            detail=f"na {lockout.LOCK_MINUTES} min po {lockout.FAILURES_ALLOWED} złych hasłach",
            fallback_login=login_str,
            fallback_name="—",
        )


class PasswordThrottle(SimpleRateThrottle):
    """Attempts with a password from one address, whatever the login (THROTTLE_RATES "password")."""

    scope = "password"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([PasswordThrottle])
@ensure_csrf_cookie
def log_in(request):
    login_str = request.data.get("login")
    password = request.data.get("password")

    if not login_str or not password:
        return Response({"detail": "Brak loginu lub hasła."}, status=status.HTTP_400_BAD_REQUEST)
    # refused even with the right password, or guessing would go on with the lock just slowing it
    if lockout.is_locked(login_str):
        return locked_out()

    user = authenticate(request, username=login_str, password=password)

    if user is None:
        failed_attempt(request, login_str, "logowanie - niepoprawne dane")
        return Response({"detail": "bad credentials"}, status=status.HTTP_401_UNAUTHORIZED)

    lockout.clear(login_str)

    if getattr(user, "is_first_login", False):
        return Response({"kind": "first-login", "login": user.username})

    login(request, user)

    return Response(
        {
            "kind": "signed-in",
            "user": {
                "login": user.username,
                "name": f"{user.first_name} {user.last_name}".strip() or user.username,
                "role": getattr(user, "role", "radiologist"),
            },
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([PasswordThrottle])
def set_first_password(request):
    """The first password of an account the administrator created or reset.

    Only with the temporary password the administrator handed over, and only while the account
    still waits for its first login; then the person is signed in.
    """
    login_str = request.data.get("login")
    temporary = request.data.get("temporary")
    new_password = request.data.get("password")

    if not login_str or not temporary or not new_password:
        return Response(
            {"detail": "Wymagany login, hasło tymczasowe i nowe hasło."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if lockout.is_locked(login_str):
        return locked_out()

    # authenticate() also refuses a blocked account, and takes as long for a login that does
    # not exist
    user = authenticate(request, username=login_str, password=temporary)
    if user is None or not getattr(user, "is_first_login", False):
        failed_attempt(request, login_str, "pierwsze logowanie - niepoprawne dane")
        return Response({"detail": FIRST_LOGIN_REFUSED}, status=status.HTTP_401_UNAUTHORIZED)

    if new_password == temporary:
        return refused_password(["Nowe hasło musi być inne niż hasło tymczasowe."])
    problems = password_problems(new_password, user)
    if problems:
        return refused_password(problems)

    user.set_password(new_password)
    user.is_first_login = False
    user.save()
    lockout.clear(login_str)
    login(request, user)

    record_audit(
        request, kind="password_reset", object=user.username, detail="ustawiono pierwsze hasło"
    )

    return Response(
        {
            "login": user.username,
            "name": f"{user.first_name} {user.last_name}".strip() or user.username,
            "role": getattr(user, "role", "radiologist"),
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def sign_out(request):
    logout(request)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_profile(request):
    user = request.user
    return Response(
        {
            "name": f"{user.first_name} {user.last_name}".strip() or user.username,
            "login": user.username,
            "email": user.email or f"{user.username}@szpital.pl",
            "role": getattr(user, "role", "radiologist"),
            "pwz": getattr(user, "pwz", None),
        }
    )


@api_view(["GET", "POST"])
@require_permission(["administer"])
def manage_users(request):
    if request.method == "GET":
        users = User.objects.all()
        data = []
        for u in users:
            state = "active"
            if not u.is_active:
                state = "blocked"
            elif getattr(u, "is_first_login", False):
                state = "temporary"

            data.append(
                {
                    "id": str(u.id),
                    "name": f"{u.first_name} {u.last_name}".strip() or u.username,
                    "login": u.username,
                    "email": u.email or f"{u.username}@szpital.pl",
                    "role": getattr(u, "role", "radiologist"),
                    "pwz": getattr(u, "pwz", None),
                    "state": state,
                    "lastLogin": u.last_login.strftime("%Y-%m-%d") if u.last_login else None,
                }
            )
        return Response(data)

    if request.method == "POST":
        draft = request.data
        login_str = draft.get("login")

        if User.objects.filter(username=login_str).exists():
            return Response({"detail": "login-taken"}, status=status.HTTP_400_BAD_REQUEST)

        temp_password = generate_temporary_password()

        full_name = draft.get("name", "")
        parts = full_name.split(" ", 1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ""

        role = draft.get("role", "radiologist")
        user = User.objects.create_user(
            username=login_str,
            password=temp_password,
            email=draft.get("email", f"{login_str}@szpital.pl"),
            first_name=first_name,
            last_name=last_name,
            role=role,
            pwz=draft.get("pwz", None),
            is_first_login=True,
        )

        record_audit(request, kind="account_created", object=user.username, detail=f"rola: {role}")

        return Response({"password": temp_password}, status=status.HTTP_201_CREATED)


@api_view(["PUT", "PATCH"])
@require_permission(["administer"])
def update_user(request, user_id):
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return Response({"detail": "Użytkownik nie znaleziony."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data
    old_role = getattr(user, "role", "radiologist")
    changes = []

    if "name" in data:
        parts = data["name"].split(" ", 1)
        user.first_name = parts[0]
        user.last_name = parts[1] if len(parts) > 1 else ""
        changes.append("dane osobowe")
    if "email" in data:
        user.email = data["email"]
        changes.append("email")
    if "role" in data:
        new_role = data["role"]
        if new_role != old_role:
            changes.append(f"rola: {old_role} → {new_role}")
        user.role = new_role
    if "pwz" in data:
        user.pwz = data["pwz"]
        changes.append("pwz")

    user.save()

    if changes:
        record_audit(
            request, kind="account_changed", object=user.username, detail=", ".join(changes)
        )

    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@require_permission(["administer"])
def set_blocked(request, user_id):
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return Response({"detail": "Użytkownik nie znaleziony."}, status=status.HTTP_404_NOT_FOUND)

    blocked = request.data.get("blocked", False)
    new_active_state = not blocked

    if user.is_active != new_active_state:
        user.is_active = new_active_state
        user.save()

        kind_str = "account_blocked" if blocked else "account_unblocked"
        record_audit(request, kind=kind_str, object=user.username, detail=None)

    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@require_permission(["administer"])
def reset_password(request, user_id):
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return Response({"detail": "Użytkownik nie znaleziony."}, status=status.HTTP_404_NOT_FOUND)

    temp_password = generate_temporary_password()
    user.set_password(temp_password)
    user.is_first_login = True
    user.is_active = True
    user.save()
    # the person was probably locked out by their own attempts: the new password works at once
    lockout.clear(user.username)

    record_audit(
        request,
        kind="password_reset",
        object=user.username,
        detail="reset hasła przez administratora",
    )

    return Response({"password": temp_password})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([PasswordThrottle])
def change_password(request):
    user = request.user
    current_password = request.data.get("current")
    new_password = request.data.get("next")

    if not user.check_password(current_password):
        return Response(
            {"detail": "Stare hasło jest niepoprawne."}, status=status.HTTP_400_BAD_REQUEST
        )
    problems = password_problems(new_password, user)
    if problems:
        return refused_password(problems)

    user.set_password(new_password)
    user.is_first_login = False
    user.save()
    # the session would otherwise end with the old password's hash
    update_session_auth_hash(request, user)

    record_audit(request, kind="password_reset", object=user.username, detail="zmiana hasła")

    return Response(status=status.HTTP_204_NO_CONTENT)
