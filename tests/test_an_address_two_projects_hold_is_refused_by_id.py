"""An address a project in the trash shares with another is refused, naming each by its id - `SR#5519`.

M-3 of the cold review of 2026-11-30: a project's key is unique among live rows only, so a private
project in the trash can hold the address of a live one, or of another in the trash. `SR#5313` let
the administrator's rescue reach the trash, and it took the first row whose address matched - the
one in the trash - which it then could not restore, telling him to rename the live project he had
meant to share. A bare name looped, its hint naming the address just refused, and two in the trash
were chosen between silently.

**Refused by name with the ids** (the review's second remedy, measured by its verification): the
first, preferring the live row, let an administrator following ``instance projects``' line share
somebody into the live private project instead, a grant of sight nobody asked for.
"""

import typing
import uuid

import pytest
import sqlalchemy.orm

import api_support
import subroutine.db.models.identity
import subroutine.db.models.project
import subroutine.domain.authentication
import subroutine.domain.projects
import subroutine.domain.repair
import subroutine.domain.selection
import subroutine.domain.users
import subroutine.errors
import test_sight_follows_the_chain as chain

User = subroutine.db.models.identity.User
Project = subroutine.db.models.project.Project


class Place(typing.NamedTuple):
	"""jo's public ``outer``; pat's private ``inner`` in the trash, pat gone; jo's live ``inner``."""

	workspace: subroutine.db.models.identity.Workspace
	jo: User
	pat: User
	bob: User
	laurence: User
	outer: Project
	trashed: Project
	live: Project | None


def _place (
	session: sqlalchemy.orm.Session, *, live: bool = True, live_shared: bool = True
) -> Place:
	"""The review's setup, in which laurence is a superuser administering the workspace."""

	jo = chain._person(session, "jo")
	pat = chain._person(session, "pat")
	bob = chain._person(session, "bob")
	laurence = subroutine.domain.users.create(
		session, username=f"laurence-{uuid.uuid4().hex[:6]}", is_superuser=True
	)
	workspace = chain._metacortex(
		session, jo, pat=(pat, "member"), bob=(bob, "member"), laurence=(laurence, "admin")
	)
	outer = chain._project(session, workspace, "outer", jo, visibility="public")
	trashed = chain._project(session, workspace, "inner", pat, parent=outer)
	session.flush()
	subroutine.domain.projects.delete(session, trashed)
	subroutine.domain.users.set_active(session, pat, active=False)
	session.flush()
	jos = None

	if live:
		jos = chain._project(session, workspace, "inner", jo, parent=outer)
		session.flush()

		if live_shared:
			subroutine.domain.projects.share(session, jos, laurence, actor=chain._as(jo))
			session.flush()

	return Place(workspace, jo, pat, bob, laurence, outer, trashed, jos)


def _refused_by_id (session: sqlalchemy.orm.Session, place: Place, wanted: str) -> str:
	"""Ask the rescue's lookup for ``wanted`` as laurence, and return the refusal it must give."""

	with pytest.raises(subroutine.errors.ValidationError) as refused:
		subroutine.domain.selection.project_to_share(
			session, chain._as(place.laurence), place.workspace, wanted
		)

	return str(refused.value) + " " + " ".join(
		f"{error.message} {error.hint}" for error in refused.value.errors
	)


def _nothing_written (session: sqlalchemy.orm.Session, place: Place) -> None:
	"""Assert pat's project is still in the trash and bob was let into nothing."""

	session.refresh(place.trashed)

	assert place.trashed.deleted_at is not None, "the one in the trash was restored"

	if place.live is not None:
		assert place.bob.id not in subroutine.domain.repair.repairers(session, place.live)


@pytest.mark.parametrize("wanted", ["outer/inner", "inner"], ids=["address", "bare name"])
def test_an_address_a_live_project_shares_is_refused_naming_both_ids (
	session: sqlalchemy.orm.Session, wanted: str
) -> None:
	"""The review's case, by address and by the bare name, which looped on that address."""

	place = _place(session)
	said = _refused_by_id(session, place, wanted)

	assert place.live is not None
	assert str(place.live.id) in said and str(place.trashed.id) in said, said
	assert f"{place.trashed.id} (outer/inner, in the trash)" in said, said
	assert "say which by its whole address" not in said.lower(), "the hint names the address again"
	_nothing_written(session, place)


def test_following_the_instance_listing_is_refused_rather_than_sharing_the_live_one (
	session: sqlalchemy.orm.Session,
) -> None:
	"""``instance projects`` lists the one in the trash by its address alone; following that line
	must not let bob into jo's live private project, which preferring the live row did."""

	place = _place(session)
	(listed,) = [
		row.address
		for row in subroutine.domain.projects.unreachable(session, actor=chain._as(place.laurence))
		if row.project.id == place.trashed.id
	]

	assert str(place.trashed.id) in _refused_by_id(session, place, listed)
	_nothing_written(session, place)


def test_two_in_the_trash_at_one_address_are_refused_rather_than_one_chosen (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The first row found was restored and shared, and the other left in the trash, silently."""

	place = _place(session, live=False)
	second = chain._project(session, place.workspace, "inner", place.pat, parent=place.outer)
	session.flush()
	subroutine.domain.projects.delete(session, second)
	session.flush()
	said = _refused_by_id(session, place, "outer/inner")

	assert str(place.trashed.id) in said and str(second.id) in said, said
	_nothing_written(session, place)


def test_the_one_in_the_trash_is_reached_by_its_id_and_told_to_share_again (
	session: sqlalchemy.orm.Session,
) -> None:
	"""By its id it is reached, which is what the rescue is for; while the live one holds its key
	it cannot come back, and the hint's next step is the share, not a restore."""

	place = _place(session)
	found = subroutine.domain.selection.project_to_share(
		session, chain._as(place.laurence), place.workspace, str(place.trashed.id)
	)

	assert found.id == place.trashed.id

	with pytest.raises(subroutine.errors.Conflict) as refused:
		subroutine.domain.projects.share(session, found, place.bob, actor=chain._as(place.laurence))

	assert refused.value.hint == (
		"Rename that one with 'subroutine project rename inner <new-key>', then share this again."
	), refused.value.hint


def test_a_live_namesake_the_administrator_cannot_see_is_not_offered_for_a_rename (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Decision `#4521`: a hint offers only what its caller can do, and laurence cannot rename a
	private project he cannot see. Only the one in the trash is his to name, as before."""

	place = _place(session, live_shared=False)
	found = subroutine.domain.selection.project_to_share(
		session, chain._as(place.laurence), place.workspace, "outer/inner"
	)

	assert found.id == place.trashed.id

	with pytest.raises(subroutine.errors.Conflict) as refused:
		subroutine.domain.projects.share(session, found, place.bob, actor=chain._as(place.laurence))

	assert refused.value.hint == (
		"Ask whoever owns the live 'inner' to rename it, then share this again."
	), refused.value.hint


def test_an_ordinary_share_is_unchanged (session: sqlalchemy.orm.Session) -> None:
	"""jo, who may not rescue, shares her own live project by its address as she always could."""

	place = _place(session)
	found = subroutine.domain.selection.project_to_share(
		session, chain._as(place.jo), place.workspace, "outer/inner"
	)

	assert place.live is not None and found.id == place.live.id


def test_the_refusal_reaches_a_caller_over_http (session: sqlalchemy.orm.Session) -> None:
	"""``POST /v1/projects/outer/inner/members`` answered 409, the rename hint; it answers 422."""

	place = _place(session)
	_row, issued = subroutine.domain.authentication.issue_token(
		session, user=place.laurence, title="laurence's desktop"
	)
	session.flush()
	application = api_support.build_app(api_support.factory_for(session))
	answer = api_support.call(
		application,
		"POST",
		f"/v1/projects/outer/inner/members?workspace_id={place.workspace.slug}",
		json={"username": place.bob.username},
		headers={"authorization": f"Bearer {issued.value.get_secret_value()}"},
	)

	assert answer.status_code == 422, answer.text
	assert str(place.trashed.id) in answer.text, answer.text
