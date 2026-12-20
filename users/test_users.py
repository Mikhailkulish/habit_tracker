from types import SimpleNamespace

import pytest
from django.db import IntegrityError
from django.urls import reverse
from rest_framework import status
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate

from users.models import User
from users.permissions import IsOwnerOrReadOnly
from users.serializers import (
    UserProfilePublicSerializer,
    UserProfileSerializer,
    UserSerializer,
)

# ---------- models ----------


@pytest.mark.django_db
def test_create_user_hashes_password():
    u = User.objects.create_user(email="a@b.com", password="StrongPass123")
    assert u.check_password("StrongPass123")
    assert u.is_active and not u.is_staff and not u.is_superuser


@pytest.mark.django_db
def test_create_user_without_email_raises():
    with pytest.raises(ValueError, match="Email обязателен"):
        User.objects.create_user(email="", password="x")


@pytest.mark.django_db
def test_create_user_normalizes_email():
    u = User.objects.create_user(email="Test@EXAMPLE.com", password="x")
    assert u.email == "Test@example.com"


@pytest.mark.django_db
def test_create_user_without_password_unusable():
    u = User.objects.create_user(email="nopass@example.com")
    assert u.has_usable_password() is False


@pytest.mark.django_db
def test_create_superuser_flags_and_validation():
    admin = User.objects.create_superuser(email="admin@x.com", password="p")
    assert admin.is_staff and admin.is_superuser
    with pytest.raises(ValueError):
        User.objects.create_superuser(email="a@x.com", password="p", is_staff=False)
    with pytest.raises(ValueError):
        User.objects.create_superuser(email="a@x.com", password="p", is_superuser=False)


@pytest.mark.django_db
def test_email_unique():
    User.objects.create_user(email="dup@x.com", password="p")
    with pytest.raises(IntegrityError):
        User.objects.create_user(email="dup@x.com", password="p")


@pytest.mark.django_db
def test_str_returns_email(user):
    assert str(user) == user.email


# ---------- serializers ----------


def _payload(**over):
    data = {
        "email": "new@example.com",
        "password": "StrongPass123",
        "first_name": "Ivan",
        "last_name": "Ivanov",
        "phone": "+79990000000",
        "city": "Moscow",
    }
    data.update(over)
    return data


@pytest.mark.django_db
def test_user_serializer_create_hashes_password():
    s = UserSerializer(data=_payload())
    assert s.is_valid(), s.errors
    u = s.save()
    assert u.check_password("StrongPass123")
    assert "password" not in s.data


@pytest.mark.django_db
def test_user_serializer_password_required():
    s = UserSerializer(data=_payload(password=None))
    assert not s.is_valid() and "password" in s.errors


@pytest.mark.django_db
@pytest.mark.parametrize("weak", ["short", "12345678", "password"])
def test_user_serializer_weak_password(weak):
    s = UserSerializer(data=_payload(password=weak))
    assert not s.is_valid() and "password" in s.errors


@pytest.mark.django_db
def test_user_serializer_duplicate_email(user):
    s = UserSerializer(data=_payload(email=user.email))
    assert not s.is_valid() and "email" in s.errors


@pytest.mark.django_db
def test_user_serializer_does_not_normalize_email():
    """Фиксируем текущее поведение: normalize_email не вызывается."""
    s = UserSerializer(data=_payload(email="Test@EXAMPLE.com"))
    assert s.is_valid(), s.errors
    u = s.save()
    assert u.email == "Test@EXAMPLE.com"


@pytest.mark.django_db
def test_profile_serializer_email_read_only(user):
    s = UserProfileSerializer(user, data={"email": "hack@x.com"}, partial=True)
    assert s.is_valid(), s.errors
    s.save()
    user.refresh_from_db()
    assert user.email != "hack@x.com"


def test_public_serializer_fields(user):
    data = UserProfilePublicSerializer(user).data
    assert set(data.keys()) == {
        "id", "email", "first_name", "phone", "city", "avatar"
    }
    assert "last_name" not in data and "password" not in data


# ---------- permissions ----------


class _U:
    pass


def _req(method, user):
    factory = APIRequestFactory()
    raw = factory.generic(method, "/")
    force_authenticate(raw, user=user)
    return Request(raw)


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_has_permission_always_true(method):
    assert IsOwnerOrReadOnly().has_permission(_req(method, _U()), view=None) is True


@pytest.mark.parametrize("method", SAFE_METHODS)
def test_object_permission_safe_methods(method):
    owner, stranger = _U(), _U()
    obj = SimpleNamespace(user=owner)
    assert IsOwnerOrReadOnly().has_object_permission(_req(method, stranger), None, obj) is True


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "POST"])
def test_object_permission_owner_and_stranger(method):
    owner, stranger = _U(), _U()
    obj = SimpleNamespace(user=owner)
    perm = IsOwnerOrReadOnly()
    assert perm.has_object_permission(_req(method, owner), None, obj) is True
    assert perm.has_object_permission(_req(method, stranger), None, obj) is False


# ---------- API ----------

REGISTER = reverse("user-register")
LOGIN = reverse("login")
REFRESH = reverse("token_refresh")
PROFILE = reverse("user-profile")


@pytest.mark.django_db
def test_register_ok(api_client):
    resp = api_client.post(REGISTER, _payload(), format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    assert "password" not in resp.data
    u = User.objects.get(email="new@example.com")
    assert u.is_active and u.check_password("StrongPass123")


@pytest.mark.django_db
def test_register_duplicate_email(api_client, user):
    resp = api_client.post(REGISTER, _payload(email=user.email), format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_register_weak_password(api_client):
    resp = api_client.post(REGISTER, _payload(password="12345678"), format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_login_ok_and_wrong(api_client, user):
    ok = api_client.post(
        LOGIN, {"email": user.email, "password": "StrongPass123"}, format="json"
    )
    assert ok.status_code == status.HTTP_200_OK
    assert "access" in ok.data and "refresh" in ok.data

    bad = api_client.post(
        LOGIN, {"email": user.email, "password": "wrong"}, format="json"
    )
    assert bad.status_code == status.HTTP_401_UNAUTHORIZED

    unknown = api_client.post(
        LOGIN, {"email": "no@x.com", "password": "StrongPass123"}, format="json"
    )
    assert unknown.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_refresh_ok_and_invalid(api_client, user):
    login = api_client.post(
        LOGIN, {"email": user.email, "password": "StrongPass123"}, format="json"
    )
    ok = api_client.post(
        REFRESH, {"refresh": login.data["refresh"]}, format="json"
    )
    assert ok.status_code == status.HTTP_200_OK and "access" in ok.data

    bad = api_client.post(REFRESH, {"refresh": "garbage"}, format="json")
    assert bad.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_profile_requires_auth(api_client):
    assert api_client.get(PROFILE).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_profile_get_own(auth_client, user):
    resp = auth_client.get(PROFILE)
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["email"] == user.email
    assert "last_name" in resp.data and "password" not in resp.data


@pytest.mark.django_db
def test_profile_detail_own_vs_other(auth_client, user, other_user):
    own = auth_client.get(reverse("user-profile-detail", args=[user.pk]))
    assert own.status_code == status.HTTP_200_OK and "last_name" in own.data

    other = auth_client.get(reverse("user-profile-detail", args=[other_user.pk]))
    assert other.status_code == status.HTTP_200_OK
    assert "last_name" not in other.data
    assert other.data["email"] == other_user.email

    missing = auth_client.get(reverse("user-profile-detail", args=[999999]))
    assert missing.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.xfail(
    reason="IsOwnerOrReadOnly: obj.user, User не имеет .user", strict=True
)
@pytest.mark.django_db
def test_profile_patch_own_should_succeed(auth_client, user):
    resp = auth_client.patch(PROFILE, {"first_name": "Petr"}, format="json")
    assert resp.status_code == status.HTTP_200_OK
    user.refresh_from_db()
    assert user.first_name == "Petr"


@pytest.mark.xfail(
    reason="IsOwnerOrReadOnly: obj.user, User не имеет .user", strict=True
)
@pytest.mark.django_db
def test_profile_patch_other_forbidden(auth_client, other_user):
    url = reverse("user-profile-detail", args=[other_user.pk])
    resp = auth_client.patch(url, {"first_name": "Hack"}, format="json")
    assert resp.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.xfail(
    reason="IsOwnerOrReadOnly: obj.user, User не имеет .user", strict=True
)
@pytest.mark.django_db
def test_profile_email_read_only_via_patch(auth_client, user):
    resp = auth_client.patch(PROFILE, {"email": "new@x.com"}, format="json")
    assert resp.status_code == status.HTTP_200_OK
    user.refresh_from_db()
    assert user.email != "new@x.com"
