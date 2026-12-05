import time

import pytest
from django.urls import reverse
from users.session_timeout import REFRESH_SECONDS, SEEN, STARTED


@pytest.fixture
def signed_in(client, radiologist):
    client.force_login(radiologist)
    return client


def _set(client, **values):
    session = client.session
    session.update(values)
    session.save()


def test_session_idle_and_max_follow_settings(settings):
    assert settings.SESSION_COOKIE_AGE == settings.SESSION_IDLE_MINUTES * 60
    assert settings.SESSION_MAX_HOURS == 12


def test_first_request_marks_the_start(signed_in):
    before = time.time()
    assert signed_in.get(reverse("get-profile")).status_code == 200
    assert signed_in.session[STARTED] >= before
    assert signed_in.session[SEEN] >= before


def test_activity_keeps_the_session_but_saves_at_most_once_a_minute(signed_in):
    signed_in.get(reverse("get-profile"))
    seen = time.time() - REFRESH_SECONDS / 2
    _set(signed_in, **{SEEN: seen})

    signed_in.get(reverse("get-profile"))
    assert signed_in.session[SEEN] == seen

    _set(signed_in, **{SEEN: time.time() - REFRESH_SECONDS - 1})
    signed_in.get(reverse("get-profile"))
    assert signed_in.session[SEEN] > seen


def test_session_ends_after_the_maximum_even_when_active(signed_in, settings):
    signed_in.get(reverse("get-profile"))
    _set(signed_in, **{STARTED: time.time() - settings.SESSION_MAX_HOURS * 3600 - 1})

    assert signed_in.get(reverse("get-profile")).status_code in (401, 403)
    assert STARTED not in signed_in.session


@pytest.mark.django_db
def test_anonymous_requests_are_left_alone(client):
    client.get(reverse("get-profile"))
    assert STARTED not in client.session
