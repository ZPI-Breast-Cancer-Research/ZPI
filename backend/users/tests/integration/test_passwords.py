# users/tests/test_passwords.py

import pytest
from django.urls import reverse
from users.views import generate_temporary_password


@pytest.mark.django_db
def test_change_password_successfully(authenticated_client, radiologist):
    response = authenticated_client.post(
        reverse("change-password"),
        {
            "current": "OldPassword123!",
            "next": "NewPassword123!",
        },
        format="json",
    )

    assert response.status_code == 204

    radiologist.refresh_from_db()

    assert radiologist.check_password("NewPassword123!")
    assert not radiologist.is_first_login


@pytest.mark.django_db
def test_change_password_rejects_wrong_current_password(
    authenticated_client,
    radiologist,
):
    response = authenticated_client.post(
        reverse("change-password"),
        {
            "current": "WrongPassword123!",
            "next": "NewPassword123!",
        },
        format="json",
    )

    assert response.status_code == 400
    assert response.data["detail"] == "Stare hasło jest niepoprawne."

    radiologist.refresh_from_db()

    assert radiologist.check_password("OldPassword123!")


@pytest.mark.django_db
def test_change_password_requires_authentication(api_client):
    response = api_client.post(
        reverse("change-password"),
        {
            "current": "OldPassword123!",
            "next": "NewPassword123!",
        },
        format="json",
    )

    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_change_password_clears_first_login_flag(
    api_client,
    first_login_user,
):
    api_client.force_authenticate(user=first_login_user)

    response = api_client.post(
        reverse("change-password"),
        {
            "current": "TemporaryPassword123!",
            "next": "NewPassword123!",
        },
        format="json",
    )

    assert response.status_code == 204

    first_login_user.refresh_from_db()

    assert first_login_user.is_first_login is False


def test_generate_temporary_password_has_default_length():
    password = generate_temporary_password()

    assert len(password) == 14


def test_generate_temporary_password_uses_only_allowed_characters():
    password = generate_temporary_password()

    allowed_characters = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    assert all(character in allowed_characters for character in password)


@pytest.mark.parametrize("length", [1, 8, 14, 20, 32])
def test_generate_temporary_password_respects_requested_length(length):
    password = generate_temporary_password(length)

    assert len(password) == length


def test_generate_temporary_password_returns_string():
    password = generate_temporary_password()

    assert isinstance(password, str)


def test_generate_temporary_password_generates_different_values():
    passwords = {generate_temporary_password() for _ in range(30)}

    assert len(passwords) > 1


# --- first password (set-password) -------------------------------------------------------------

FIRST = {
    "login": "firstlogin",
    "temporary": "TemporaryPassword123!",
    "password": "MyOwnPassword456!",
}


def set_password(client, **changes):
    return client.post(reverse("set-password"), {**FIRST, **changes}, format="json")


@pytest.mark.django_db
def test_set_password_with_the_temporary_password_signs_in(api_client, first_login_user):
    response = set_password(api_client)

    assert response.status_code == 200
    first_login_user.refresh_from_db()
    assert first_login_user.check_password("MyOwnPassword456!")
    assert first_login_user.is_first_login is False
    # the session is open: the form goes straight on to the app
    assert api_client.get(reverse("get-profile")).status_code == 200


@pytest.mark.django_db
def test_set_password_needs_the_temporary_password(api_client, first_login_user):
    assert set_password(api_client, temporary="").status_code == 400
    assert set_password(api_client, temporary="WrongPassword123!").status_code == 401

    first_login_user.refresh_from_db()
    assert first_login_user.check_password("TemporaryPassword123!")
    assert first_login_user.is_first_login is True


@pytest.mark.django_db
def test_set_password_cannot_take_over_an_account_past_its_first_login(api_client, admin_user):
    # even with the right password: an account in use changes it in its settings
    response = set_password(api_client, login="admin", temporary="AdminPassword123!")

    assert response.status_code == 401
    admin_user.refresh_from_db()
    assert admin_user.check_password("AdminPassword123!")


@pytest.mark.django_db
def test_set_password_does_not_tell_which_logins_exist(api_client, first_login_user):
    unknown = set_password(api_client, login="nobody")
    wrong = set_password(api_client, temporary="WrongPassword123!")

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.data == wrong.data


@pytest.mark.django_db
def test_set_password_refuses_a_blocked_account(api_client, first_login_user):
    first_login_user.is_active = False
    first_login_user.save()

    assert set_password(api_client).status_code == 401


@pytest.mark.django_db
@pytest.mark.parametrize("weak", ["short1!", "123456789012345", "TemporaryPassword123!"])
def test_set_password_refuses_a_weak_or_unchanged_password(api_client, first_login_user, weak):
    response = set_password(api_client, password=weak)

    assert response.status_code == 400
    assert response.data["detail"]
    first_login_user.refresh_from_db()
    assert first_login_user.is_first_login is True


@pytest.mark.django_db
def test_set_password_records_a_refused_attempt(api_client, first_login_user):
    from audit.models import AuditLog

    set_password(api_client, temporary="WrongPassword123!")

    assert AuditLog.objects.filter(kind="login_failed", object="firstlogin").exists()


@pytest.mark.django_db
def test_change_password_refuses_a_weak_password(authenticated_client, radiologist):
    response = authenticated_client.post(
        reverse("change-password"), {"current": "OldPassword123!", "next": "short"}, format="json"
    )

    assert response.status_code == 400
    radiologist.refresh_from_db()
    assert radiologist.check_password("OldPassword123!")
