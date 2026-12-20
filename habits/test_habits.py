import datetime

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework import status

from habits.models import Habit
from habits.serializers import HabitSerializer

LIST = reverse("habit-list")
PUBLIC = reverse("habit-public")


# ---------- helpers ----------


def _habit_model(user, **over):
    data = dict(
        user=user,
        place="Home",
        time=datetime.time(9, 0),
        action="Drink water",
        duration=60,
        periodicity=1,
    )
    data.update(over)
    return Habit(**data)


def _habit_payload(**over):
    data = {
        "place": "Home",
        "time": "09:00",
        "action": "Drink water",
        "duration": 60,
        "periodicity": 1,
    }
    data.update(over)
    return data


def _make_habit(user, **over):
    data = dict(
        user=user,
        place="H",
        time=datetime.time(9, 0),
        action="a",
        duration=60,
        periodicity=1,
    )
    data.update(over)
    return Habit.objects.create(**data)


# ---------- model.clean() ----------


@pytest.mark.django_db
def test_clean_valid(user):
    _habit_model(user).full_clean()


@pytest.mark.django_db
def test_clean_related_and_reward_conflict(user):
    pleasant = _habit_model(user, is_pleasant=True)
    pleasant.save()
    with pytest.raises(ValidationError):
        _habit_model(user, reward="Cake", related_habit=pleasant).full_clean()


@pytest.mark.django_db
def test_clean_pleasant_with_reward(user):
    with pytest.raises(ValidationError):
        _habit_model(user, is_pleasant=True, reward="Cake").full_clean()


@pytest.mark.django_db
def test_clean_pleasant_with_related(user):
    pleasant = _habit_model(user, is_pleasant=True)
    pleasant.save()
    with pytest.raises(ValidationError):
        _habit_model(user, is_pleasant=True, related_habit=pleasant).full_clean()


@pytest.mark.django_db
def test_clean_related_must_be_pleasant(user):
    not_pleasant = _habit_model(user)
    not_pleasant.save()
    with pytest.raises(ValidationError):
        _habit_model(user, related_habit=not_pleasant).full_clean()


@pytest.mark.django_db
def test_ordering_and_str(user):
    h1 = _habit_model(user, action="first")
    h2 = _habit_model(user, action="second")
    h1.save()
    h2.save()
    assert list(Habit.objects.all()) == [h2, h1]
    assert "first" in str(h1)


# ---------- serializer.validate ----------


def test_serializer_valid():
    assert HabitSerializer(data=_habit_payload()).is_valid()


@pytest.mark.parametrize("bad", [121, 200])
def test_duration_over_120(bad):
    assert not HabitSerializer(data=_habit_payload(duration=bad)).is_valid()


@pytest.mark.parametrize("bad", [0, 8, 30])
def test_periodicity_range(bad):
    assert not HabitSerializer(data=_habit_payload(periodicity=bad)).is_valid()


@pytest.mark.parametrize("good", [1, 120])
def test_duration_boundary_ok(good):
    assert HabitSerializer(data=_habit_payload(duration=good)).is_valid()


@pytest.mark.parametrize("good", [1, 7])
def test_periodicity_boundary_ok(good):
    assert HabitSerializer(data=_habit_payload(periodicity=good)).is_valid()


@pytest.mark.django_db
def test_reward_and_related_conflict(other_user):
    pleasant = _make_habit(other_user, is_pleasant=True)
    s = HabitSerializer(
        data=_habit_payload(reward="Cake", related_habit=pleasant.pk)
    )
    assert not s.is_valid()


@pytest.mark.django_db
def test_related_must_be_pleasant(other_user):
    not_pleasant = _make_habit(other_user, is_pleasant=False)
    assert not HabitSerializer(
        data=_habit_payload(related_habit=not_pleasant.pk)
    ).is_valid()


def test_pleasant_cannot_have_reward():
    assert not HabitSerializer(
        data=_habit_payload(is_pleasant=True, reward="Cake")
    ).is_valid()


@pytest.mark.django_db
def test_pleasant_cannot_have_related(other_user):
    pleasant = _make_habit(other_user, is_pleasant=True)
    assert not HabitSerializer(
        data=_habit_payload(is_pleasant=True, related_habit=pleasant.pk)
    ).is_valid()


def test_user_is_read_only():
    s = HabitSerializer(data=_habit_payload())
    assert s.is_valid(), s.errors
    assert "user" not in s.validated_data


@pytest.mark.xfail(
    reason="HabitSerializer.validate на PATCH не видит related_habit из БД",
    strict=True,
)
@pytest.mark.django_db
def test_patch_reward_on_habit_with_related_should_fail(user):
    pleasant = _make_habit(user, is_pleasant=True)
    habit = _make_habit(user, related_habit=pleasant)
    s = HabitSerializer(habit, data={"reward": "Cake"}, partial=True)
    assert not s.is_valid()


# ---------- API ----------


@pytest.mark.django_db
def test_list_requires_auth(api_client):
    assert api_client.get(LIST).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_list_only_own_and_pagination(auth_client, user, other_user):
    _make_habit(other_user, action="theirs")
    for i in range(7):
        _make_habit(user, action=f"a{i}")
    resp = auth_client.get(LIST)
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 7
    assert len(resp.data["results"]) == 5
    assert resp.data["next"] is not None
    assert all(r["action"] != "theirs" for r in resp.data["results"])


@pytest.mark.django_db
def test_create_ok_and_user_ignored(auth_client, user, other_user):
    resp = auth_client.post(
        LIST, _habit_payload(user=other_user.pk), format="json"
    )
    assert resp.status_code == status.HTTP_201_CREATED
    habit = Habit.objects.get(pk=resp.data["id"])
    assert habit.user == user


@pytest.mark.django_db
@pytest.mark.parametrize(
    "override",
    [{"duration": 121}, {"periodicity": 0}, {"periodicity": 8}],
)
def test_create_invalid(auth_client, override):
    resp = auth_client.post(LIST, _habit_payload(**override), format="json")
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_create_related_rules_via_api(auth_client, other_user):
    pleasant = _make_habit(other_user, is_pleasant=True)
    not_pleasant = _make_habit(other_user, is_pleasant=False)

    conflict = auth_client.post(
        LIST, _habit_payload(related_habit=pleasant.pk, reward="Cake"),
        format="json",
    )
    assert conflict.status_code == status.HTTP_400_BAD_REQUEST

    bad_related = auth_client.post(
        LIST, _habit_payload(related_habit=not_pleasant.pk), format="json"
    )
    assert bad_related.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_detail_own_vs_other(auth_client, user, other_user):
    own = _make_habit(user)
    own_url = reverse("habit-detail", args=[own.pk])
    assert auth_client.get(own_url).status_code == status.HTTP_200_OK

    other = _make_habit(other_user)
    other_url = reverse("habit-detail", args=[other.pk])
    assert auth_client.get(other_url).status_code == status.HTTP_404_NOT_FOUND

    public_other = _make_habit(other_user, is_public=True)
    public_url = reverse("habit-detail", args=[public_other.pk])
    assert auth_client.get(public_url).status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_patch_and_delete(auth_client, user, other_user):
    own = _make_habit(user)
    own_url = reverse("habit-detail", args=[own.pk])
    resp = auth_client.patch(own_url, {"action": "new"}, format="json")
    assert resp.status_code == status.HTTP_200_OK
    own.refresh_from_db()
    assert own.action == "new"

    other = _make_habit(other_user)
    other_url = reverse("habit-detail", args=[other.pk])
    assert auth_client.patch(
        other_url, {"action": "hack"}, format="json"
    ).status_code == status.HTTP_404_NOT_FOUND

    assert auth_client.delete(own_url).status_code == status.HTTP_204_NO_CONTENT
    assert not Habit.objects.filter(pk=own.pk).exists()
    assert auth_client.delete(other_url).status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_public_requires_auth(api_client):
    assert api_client.get(PUBLIC).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_public_returns_all_public_with_pagination(
    auth_client, user, other_user
):
    for i in range(7):
        _make_habit(other_user, is_public=True, action=f"p{i}")
    _make_habit(user, is_public=True, action="mine-public")
    _make_habit(user, is_public=False, action="mine-private")

    resp = auth_client.get(PUBLIC)
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 8
    assert len(resp.data["results"]) == 5
    assert resp.data["next"] is not None
    assert all(r["action"] != "mine-private" for r in resp.data["results"])
