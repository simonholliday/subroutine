"""A restore by address means a project in the trash, before a live one there - `SR#5538`.

NEW-C-2 of the verification of the cold review of 2026-11-30: make ``site`` and ``web``, put ``web``
in the trash, rename ``site`` to ``web``, then restore ``web``. Resolving across the trash and the
live rows at once took the first of the two from an unordered query, so it could answer 200 with
the live project and restore nothing, on either backend. **The one in the trash is what a restore
names.**
"""

import uuid

import sqlalchemy.orm

import subroutine.db.models.project
import test_api_tasks


def _in_the_trash (world: test_api_tasks.World, key: str) -> str:
	"""Make a project keyed ``key``, put it in the trash, and return its id."""

	made = world.call("POST", "/v1/projects", json={"key": key, "title": key.title()})

	assert made.status_code == 201, made.text
	assert world.call("DELETE", f"/v1/projects/{key}").status_code == 200

	return str(made.json()["id"])


def _still_in_the_trash (world: test_api_tasks.World, identity: str) -> bool:
	"""Say whether the project with this id is still in the trash."""

	project = world.session.get(subroutine.db.models.project.Project, uuid.UUID(identity))

	assert project is not None, identity

	world.session.refresh(project)

	return project.deleted_at is not None


def test_a_live_project_renamed_to_the_address_is_not_what_a_restore_names (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The verifier's case, refused on both backends, the one in the trash left as it was."""

	world = test_api_tasks._world(session)
	world.call("POST", "/v1/projects", json={"key": "site", "title": "Site"})
	trashed = _in_the_trash(world, "web")

	assert world.call("PATCH", "/v1/projects/site", json={"key": "web"}).status_code == 200

	restored = world.call("POST", "/v1/projects/web/restore")

	assert restored.status_code == 409, restored.text
	assert "another project's key now" in restored.text, restored.text
	assert _still_in_the_trash(world, trashed)


def test_two_in_the_trash_at_one_address_are_refused_naming_each (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Neither is chosen silently: each is named by the id that reaches it."""

	world = test_api_tasks._world(session)
	first = _in_the_trash(world, "web")
	second = _in_the_trash(world, "web")

	refused = world.call("POST", "/v1/projects/web/restore")

	assert refused.status_code == 422, refused.text
	assert first in refused.text and second in refused.text, refused.text
	assert _still_in_the_trash(world, first) and _still_in_the_trash(world, second)


def test_one_in_the_trash_with_no_live_namesake_is_restored (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The ordinary restore, unchanged."""

	world = test_api_tasks._world(session)
	trashed = _in_the_trash(world, "web")

	restored = world.call("POST", "/v1/projects/web/restore")

	assert restored.status_code == 200, restored.text
	assert restored.json()["id"] == trashed and restored.json()["deleted_at"] is None


def test_a_live_project_with_nothing_in_the_trash_is_no_error (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Restoring what is not in the trash changes nothing, as ``projects.restore`` promises."""

	world = test_api_tasks._world(session)
	made = world.call("POST", "/v1/projects", json={"key": "web", "title": "Web"})

	restored = world.call("POST", "/v1/projects/web/restore")

	assert restored.status_code == 200, restored.text
	assert restored.json()["id"] == made.json()["id"]
	assert restored.json()["version"] == made.json()["version"], "a restore of nothing wrote"
