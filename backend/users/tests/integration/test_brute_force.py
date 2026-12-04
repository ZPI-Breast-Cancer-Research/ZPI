# Guessing passwords: a login that keeps failing is locked for a while (users.lockout), and one
# address can try only so many passwords a minute (users.views.PasswordThrottle).
import base64

import pytest
from audit.models import AuditLog
from django.urls import reverse
from users import lockout


def sign_in(client, login="radiologist", password="WrongPassword123!", **headers):
    return client.post(
        reverse("sign-in"), {"login": login, "password": password}, format="json", **headers
    )


def fail(client, times, login="radiologist"):
    for _ in range(times):
        assert sign_in(client, login).status_code == 401


@pytest.mark.django_db
def test_a_login_that_keeps_failing_is_locked_even_for_the_right_password(api_client, radiologist):
    fail(api_client, lockout.FAILURES_ALLOWED)

    response = sign_in(api_client, password="OldPassword123!")

    assert response.status_code == 429
    assert response.data["detail"] == lockout.LOCKED
    assert AuditLog.objects.filter(kind="account_blocked", object="radiologist").count() == 1


@pytest.mark.django_db
def test_a_login_that_does_not_exist_is_locked_the_same_way(api_client):
    fail(api_client, lockout.FAILURES_ALLOWED, login="nobody")

    assert sign_in(api_client, "nobody").data["detail"] == lockout.LOCKED


@pytest.mark.django_db
def test_signing_in_clears_the_failures(api_client, radiologist):
    fail(api_client, lockout.FAILURES_ALLOWED - 1)
    assert sign_in(api_client, password="OldPassword123!").status_code == 200
    api_client.logout()

    fail(api_client, lockout.FAILURES_ALLOWED - 1)
    assert sign_in(api_client, password="OldPassword123!").status_code == 200


@pytest.mark.django_db
def test_the_lock_covers_the_first_password_form(api_client, first_login_user):
    fail(api_client, lockout.FAILURES_ALLOWED, login="firstlogin")

    response = api_client.post(
        reverse("set-password"),
        {
            "login": "firstlogin",
            "temporary": "TemporaryPassword123!",
            "password": "MyOwnPassword456!",
        },
        format="json",
    )

    assert response.status_code == 429


@pytest.mark.django_db
def test_a_password_reset_by_the_administrator_lifts_the_lock(api_client, admin_user, radiologist):
    fail(api_client, lockout.FAILURES_ALLOWED)
    api_client.force_authenticate(user=admin_user)
    temporary = api_client.post(reverse("reset-password", args=[radiologist.id])).data["password"]
    api_client.force_authenticate(user=None)

    assert sign_in(api_client, password=temporary).data["kind"] == "first-login"


@pytest.mark.django_db
def test_one_address_can_try_only_so_many_passwords(api_client):
    # different logins each time, so no lock: only the throttle stops them
    for n in range(10):
        assert sign_in(api_client, f"guess{n}").status_code == 401

    response = sign_in(api_client, "guess10")

    assert response.status_code == 429
    assert response.data["detail"] == "Zbyt wiele prób. Spróbuj ponownie za chwilę."
    assert "Retry-After" in response


@pytest.mark.django_db
def test_addresses_behind_the_gateway_are_counted_apart(api_client):
    for n in range(10):
        sign_in(api_client, f"guess{n}", HTTP_X_FORWARDED_FOR="203.0.113.1")

    assert sign_in(api_client, "guess", HTTP_X_FORWARDED_FOR="203.0.113.1").status_code == 429
    assert sign_in(api_client, "guess", HTTP_X_FORWARDED_FOR="203.0.113.2").status_code == 401
    # and the audit log has the client's address, not the gateway's
    assert AuditLog.objects.filter(ip_address="203.0.113.2").exists()


@pytest.mark.django_db
def test_basic_auth_is_not_accepted(api_client, radiologist):
    credentials = base64.b64encode(b"radiologist:OldPassword123!").decode()

    response = api_client.get(reverse("get-profile"), HTTP_AUTHORIZATION=f"Basic {credentials}")

    assert response.status_code == 401
