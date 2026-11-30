"""Naming a new document's maintainer asks whether the caller may write it first - `SR#5548`.

Found building `SR#5536`, which is the same defect on a task's assignee: on a credential that may
only read tasks, a document created with ``owner_id`` naming a member was refused 403 for want of
``task:write``, and naming any other id 422 *There is nobody with the id ...*, because the id was
resolved first. So such a credential could sort ids into a workspace's members and the rest, which
is what ``workspace:read`` keeps (`SR#5110`). **The verb is asked first**; changing a document
already did.
"""

import dataclasses
import typing
import uuid

import pytest
import sqlalchemy.orm

import api_support
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.documents
import subroutine.domain.projects
import subroutine.domain.users
import subroutine.domain.workspaces
import test_api_tasks
import test_naming_an_assignee_asks_the_verb_first

World = test_api_tasks.World
_secret = test_naming_an_assignee_asks_the_verb_first._secret


def _ids (world: World) -> dict[str, uuid.UUID]:
	"""Seat keanu in the workspace, make hugo outside it, and return each id with nobody's."""

	keanu = subroutine.domain.users.create(world.session, username=f"keanu-{uuid.uuid4().hex[:6]}")
	hugo = subroutine.domain.users.create(world.session, username=f"hugo-{uuid.uuid4().hex[:6]}")
	subroutine.domain.workspaces.add_member(
		world.session, world.workspace, keanu, role_key="member"
	)
	world.session.flush()

	return {
		"a member": keanu.id,
		"the caller": world.user.id,
		"an outsider": hugo.id,
		"nobody": uuid.uuid4(),
	}


def _filed (world: World, secret: str, owner: uuid.UUID, **more: str) -> typing.Any:
	"""Create a document naming ``owner`` as its maintainer, with ``secret``."""

	return api_support.call(
		world.application,
		"POST",
		"/v1/documents",
		json={"title": "Launch plan", "owner_id": str(owner), **more},
		headers={"authorization": f"Bearer {secret}"},
	)


def test_a_credential_that_only_reads_tasks_gets_one_answer_whoever_it_names (
	session: sqlalchemy.orm.Session,
) -> None:
	"""403 for a member, the caller, an outsider and an id nobody holds alike."""

	world = test_api_tasks._world(session)
	reading = _secret(world, "task:read")
	answers = {who: _filed(world, reading, owner) for who, owner in _ids(world).items()}

	assert {who: answer.status_code for who, answer in answers.items()} == {
		"a member": 403, "the caller": 403, "an outsider": 403, "nobody": 403,
	}, {who: answer.text for who, answer in answers.items()}
	assert len({answer.json()["detail"] for answer in answers.values()}) == 1, [
		answer.text for answer in answers.values()
	]


def test_a_read_only_connection_is_refused_the_write_before_the_name (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The terminal and the agent tools create a document through the same function."""

	world = test_api_tasks._world(session)
	project = subroutine.domain.projects.create(
		session, workspace_id=world.workspace.id, key="web", title="Web"
	)
	session.flush()
	read_only = dataclasses.replace(
		subroutine.domain.authentication.Principal(user=world.user), read_only=True
	)

	for owner in _ids(world).values():
		with pytest.raises(subroutine.domain.authorization.AuthorizationError):
			subroutine.domain.documents.create(
				session, project=project, title="Launch plan", owner_id=owner, actor=read_only
			)


@pytest.mark.parametrize("narrowed", [False, True], ids=["whole", "narrowed to web"])
def test_a_credential_that_may_write_still_names_a_maintainer (
	session: sqlalchemy.orm.Session, narrowed: bool
) -> None:
	"""The control, on a credential reaching the workspace and on one narrowed to the project."""

	world = test_api_tasks._world(session)
	web = subroutine.domain.projects.create(
		session, workspace_id=world.workspace.id, key="web", title="Web"
	)
	session.flush()
	ids = _ids(world)
	writing = _secret(
		world, "task:read", "task:write", project_scope=[str(web.id)] if narrowed else None
	)
	filed = _filed(world, writing, ids["a member"], project="web")

	assert filed.status_code == 201, filed.text
	assert filed.json()["owner_id"] == str(ids["a member"]), filed.json()

	refused = _filed(world, writing, ids["nobody"], project="web")

	assert refused.status_code == 422, refused.text
	assert "There is nobody with the id" in refused.json()["detail"], refused.text
