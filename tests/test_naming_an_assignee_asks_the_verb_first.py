"""Naming an assignee asks whether the caller may write a task before the name - `SR#5536`.

A bullet of L-2 of the cold review of 2026-11-30, widened to three doors in its verification: on a
credential that may only read tasks, naming a member as an assignee was refused 403 for want of
``task:write``, and naming anybody else 422 *There is nobody called ...*, because the name was
resolved first. So such a credential could sort a workspace's accounts into members and the rest
by naming them, which is what ``workspace:read`` keeps (`SR#5110`). **The verb is asked first**, at
every door, wherever the refusal holds whatever project is named; a credential narrowed to some
projects still assigns within them.
"""

import dataclasses
import typing
import uuid

import pytest
import sqlalchemy.orm

import api_support
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.projects
import subroutine.domain.tasks
import subroutine.domain.users
import subroutine.domain.workspaces
import test_api_tasks

World = test_api_tasks.World


def _secret (world: World, *scopes: str, project_scope: list[str] | None = None) -> str:
	"""Issue the world's person a credential narrowed to these verbs, and these projects."""

	_row, issued = subroutine.domain.authentication.issue_token(
		world.session,
		user=world.user,
		title=f"Scoped {uuid.uuid4().hex[:4]}",
		scopes=list(scopes),
		project_scope=project_scope,
	)
	world.session.flush()

	return str(issued.value.get_secret_value())


def _named (world: World) -> dict[str, str]:
	"""Seat keanu in the workspace, make hugo outside it, and return each name with nobody's."""

	keanu = subroutine.domain.users.create(world.session, username=f"keanu-{uuid.uuid4().hex[:6]}")
	hugo = subroutine.domain.users.create(world.session, username=f"hugo-{uuid.uuid4().hex[:6]}")
	subroutine.domain.workspaces.add_member(
		world.session, world.workspace, keanu, role_key="member"
	)
	world.session.flush()

	return {"a member": keanu.username, "an outsider": hugo.username, "nobody": "nobody-here"}


def _asked (world: World, secret: str, door: str, name: str, ref: int) -> typing.Any:
	"""Name ``name`` as the assignee at one door, with ``secret``."""

	if door == "update":
		method, path, body = "PATCH", f"/v1/tasks/{ref}", {"assignee": name}

	elif door == "captured":
		method, path, body = "POST", "/v1/tasks", {"text": f"Fix the deploy script @{name}"}

	else:
		body = {"title": "Fix the deploy script", "assignee": name}
		method, path = "POST", "/v1/tasks"

	return api_support.call(
		world.application, method, path, json=body, headers={"authorization": f"Bearer {secret}"}
	)


@pytest.mark.parametrize("door", ["create", "captured", "update"])
def test_a_credential_that_only_reads_tasks_gets_one_answer_whoever_it_names (
	session: sqlalchemy.orm.Session, door: str
) -> None:
	"""403 for a member and a stranger alike, at each of the three doors."""

	world = test_api_tasks._world(session)
	ref = world.call("POST", "/v1/tasks", json={"title": "Water the garden"}).json()["ref"]
	reading = _secret(world, "task:read")
	answers = {
		who: _asked(world, reading, door, name, ref) for who, name in _named(world).items()
	}

	assert {who: answer.status_code for who, answer in answers.items()} == {
		"a member": 403, "an outsider": 403, "nobody": 403,
	}, {who: answer.text for who, answer in answers.items()}
	assert len({answer.json()["detail"] for answer in answers.values()}) == 1, [
		answer.text for answer in answers.values()
	]


def test_a_read_only_connection_and_the_local_client_get_one_answer_too (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The local client resolves an assignee through the same function, which a read-only
	connection reaches as a credential that only reads does."""

	world = test_api_tasks._world(session)
	names = _named(world)
	reading = _secret(world, "task:read")
	read_only = dataclasses.replace(
		subroutine.domain.authentication.Principal(user=world.user), read_only=True
	)
	presented = subroutine.domain.authentication.authenticate(session, reading, record_use=False)

	for actor in (read_only, presented):
		for name in names.values():
			with pytest.raises(subroutine.domain.authorization.AuthorizationError):
				subroutine.domain.tasks.assignee_for(
					session, world.workspace.id, name, reader=actor
				)


def test_a_credential_narrowed_to_a_project_still_assigns_in_it (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Asked with no project named, the check refuses it as beyond its places, so only the
	refusals that hold wherever it acts are asked first."""

	world = test_api_tasks._world(session)
	web = subroutine.domain.projects.create(
		session, workspace_id=world.workspace.id, key="web", title="Web"
	)
	session.flush()
	names = _named(world)
	writing = _secret(world, "task:read", "task:write", project_scope=[str(web.id)])
	filed = api_support.call(
		world.application,
		"POST",
		"/v1/tasks",
		json={"title": "Fix the deploy script", "project": "web", "assignee": names["a member"]},
		headers={"authorization": f"Bearer {writing}"},
	)

	assert filed.status_code == 201, filed.text
	assert filed.json()["assignee"] == names["a member"], filed.json()
