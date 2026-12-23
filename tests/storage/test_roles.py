import pytest

from vigil.storage.people import PeopleStore
from vigil.storage.roles import RoleStore


def test_role_store_lists_builtin_roles(engine):
    roles = RoleStore(engine).list()
    by_slug = {role["slug"]: role for role in roles}

    assert [role["slug"] for role in roles] == [
        "resident",
        "visitor",
        "staff",
        "blocked",
    ]
    assert by_slug["resident"]["label"] == "Resident"
    assert by_slug["blocked"]["alert"] is True
    assert all(role["builtin"] for role in roles)


def test_custom_roles_round_trip_with_generated_slug(engine):
    store = RoleStore(engine)

    role = store.add("  Night Escort  ", alert=True)

    assert role == {
        "slug": "night-escort",
        "label": "Night Escort",
        "alert": True,
        "builtin": False,
    }
    assert store.get("night-escort") == role
    assert store.exists("night-escort") is True
    assert store.list()[-1] == role


@pytest.mark.parametrize(
    "label, slug",
    [
        ("", None),
        ("   ", None),
        ("x" * 65, None),
        ("Escort", "resident"),
        ("Escort", "bad slug"),
        ("Escort", "../escape"),
    ],
)
def test_invalid_or_builtin_role_slugs_are_rejected(engine, label, slug):
    with pytest.raises(ValueError):
        RoleStore(engine).add(label, slug=slug)


def test_unicode_role_labels_get_a_deterministic_safe_slug(engine):
    store = RoleStore(engine)

    role = store.add("Охрана", alert=True)
    visitor = store.add("访客")

    assert role["label"] == "Охрана"
    assert role["slug"].startswith("role-")
    assert len(role["slug"]) <= 32
    assert visitor["slug"].startswith("role-")
    assert visitor["slug"] != role["slug"]
    assert store.add("Café")["slug"] == "cafe"
    with pytest.raises(ValueError):
        store.add("Охрана")


def test_duplicate_custom_role_is_rejected_case_insensitively(engine):
    store = RoleStore(engine)
    store.add("Escort", slug="escort")

    with pytest.raises(ValueError):
        store.add("Another Escort", slug="Escort")


def test_custom_role_can_be_updated_but_builtins_cannot(engine):
    store = RoleStore(engine)
    store.add("Escort", alert=False)

    updated = store.update("escort", label="Visitor Escort", alert=True)

    assert updated["label"] == "Visitor Escort"
    assert updated["alert"] is True
    assert store.get("escort")["label"] == "Visitor Escort"

    with pytest.raises(ValueError):
        store.update("blocked", label="Nope")
    with pytest.raises(ValueError):
        store.update("missing", label="Nope")


def test_deleting_a_custom_role_reassigns_people_and_builtins_are_protected(engine):
    roles = RoleStore(engine)
    people = PeopleStore(engine)
    roles.add("Escort", alert=True)
    first = people.add("Ann", role="escort")
    second = people.add("Bob", role="escort")
    resident = people.add("Cat")

    result = roles.delete("escort")

    assert result == {"slug": "escort", "reassigned": 2}
    assert people.role_for(first) == "resident"
    assert people.role_for(second) == "resident"
    assert people.role_for(resident) == "resident"
    with pytest.raises(ValueError):
        roles.delete("blocked")
    with pytest.raises(ValueError):
        roles.delete("escort")


def test_people_store_rejects_unknown_roles_and_accepts_custom_ones(engine):
    roles = RoleStore(engine)
    people = PeopleStore(engine)
    roles.add("Escort", alert=True)

    person_id = people.add("Ann", role="escort")

    assert people.role_for(person_id) == "escort"
    with pytest.raises(ValueError):
        people.add("Bob", role="missing")
    with pytest.raises(ValueError):
        people.update(person_id, "Ann", role="missing")
