"""A private project in the trash is counted, named and rescued like a live one - `SR#5313`.

A bullet of L-1 of the cold review of 2026-11-11, decided in `#5285`: jo's public `outer` holds
a private `inner` only pat sees. Making `outer` private was refused, until `inner` went into the
trash; then it was allowed, and nobody could see `inner`, restore it or find it again. **The
last-one checks count it, the listings name it as in the trash, and the rescue restores it before
sharing it.** The hints say how it comes out first (Simon's answer of 2026-11-21): restoring takes
a role that may delete projects, and only pat sees it. **Only to whoever sees it** (`SR#5534`,
decision `#5515`): a caller who cannot is told one sentence, which says neither that it is in the
trash nor what pat's role allows.
"""

import typing

import pytest
import sqlalchemy.orm

import subroutine.db.models.identity
import subroutine.db.models.project
import subroutine.domain.authentication
import subroutine.domain.projects
import subroutine.domain.repair
import subroutine.domain.selection
import subroutine.domain.users
import subroutine.domain.workspaces
import subroutine.errors
import subroutine.permissions
import subroutine.views
import test_sight_follows_the_chain as chain

User = subroutine.db.models.identity.User
Project = subroutine.db.models.project.Project


class Place(typing.NamedTuple):
	"""jo's MetaCortex, pat in it, and pat's private `inner` in the trash."""

	workspace: subroutine.db.models.identity.Workspace
	jo: User
	pat: User
	outer: Project
	inner: Project


def _place (
	session: sqlalchemy.orm.Session, *, role: str = "member", private: bool = False
) -> Place:
	"""Build it: `outer` is jo's, and shared with pat where it is private."""

	jo = chain._person(session, "jo")
	pat = chain._person(session, "pat")
	workspace = chain._metacortex(session, jo, pat=(pat, role))
	outer = chain._project(
		session, workspace, "outer", jo, visibility="private" if private else "public"
	)

	if private:
		subroutine.domain.projects.share(session, outer, pat, actor=chain._as(jo))

	inner = chain._project(session, workspace, "inner", pat, parent=outer)
	session.flush()
	subroutine.domain.projects.delete(session, inner)
	session.flush()

	return Place(workspace, jo, pat, outer, inner)


def _refused (act: typing.Callable[[], object]) -> subroutine.errors.ValidationError:
	"""Return what an act is refused with."""

	with pytest.raises(subroutine.errors.ValidationError) as refused:
		act()

	return refused.value


#: The hint where pat's role may restore it, and where it may not, to pat's agent.
MAY_RESTORE = "Ask {pat} to restore it from the trash and share it with somebody else first."
MAY_NOT = (
	"{pat}'s role cannot restore it from the trash. Give {pat} a role that may delete projects "
	"first, then ask them to restore it and share it with somebody else."
)

#: The one sentence a caller who cannot see it is told, live or in the trash, whatever pat's role.
NEUTRAL = "Ask {pat} to let somebody else see it first."


def test_making_its_parent_private_is_refused (session: sqlalchemy.orm.Session) -> None:
	"""The verifier's case: allowed once `inner` was in the trash, and refused now."""

	place = _place(session)
	refused = _refused(
		lambda: subroutine.domain.projects.update(
			session, place.outer, visibility="private", actor=chain._as(place.jo)
		)
	)

	assert refused.detail == (
		"Making outer private would leave no person able to reach something you cannot see "
		"inside it."
	), refused.detail
	assert place.outer.visibility == "public"


@pytest.mark.parametrize("role", ["member", "admin"])
def test_taking_its_only_viewer_out_is_refused_in_one_neutral_sentence (
	session: sqlalchemy.orm.Session, role: str
) -> None:
	"""The hint offered sharing it or making it public, which nothing in the trash takes, and then
	told jo, who cannot see it, that it was in the trash and what pat's role allows (`SR#5534`)."""

	place = _place(session, role=role)
	refused = _refused(
		lambda: subroutine.domain.workspaces.remove_member(
			session, place.workspace, place.pat, actor=chain._as(place.jo)
		)
	)

	assert "something you cannot see" in refused.detail, refused.detail
	assert refused.hint == NEUTRAL.format(pat=place.pat.username), refused.hint


def test_unsharing_its_only_viewer_from_above_it_is_refused (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`outer` is private and shared with pat, who alone sees the trashed `inner` inside it."""

	place = _place(session, private=True)
	refused = _refused(
		lambda: subroutine.domain.projects.unshare(
			session, place.outer, place.pat, actor=chain._as(place.jo)
		)
	)

	assert refused.hint == NEUTRAL.format(pat=place.pat.username), refused.hint


#: What pat, who alone sees it, is told on his own behalf, by whether his role may restore it.
OWN = {
	True: "Restore it from the trash and share it with somebody else first.",
	False: (
		"Your role cannot restore it from the trash. Ask an administrator for one that may delete "
		"projects, then restore it and share it with somebody else."
	),
}

#: The same, said of a live project beside one in the trash.
SEVERAL = {
	True: "Restore what is in the trash and share each project with somebody else first.",
	False: (
		"Your role cannot restore what is in the trash. Ask an administrator for one that may "
		"delete projects, then restore it and share each project with somebody else."
	),
}

#: pat's roles for taking himself out: one that may restore, and one an operator made that may take
#: people out of the workspace and may not delete projects, which no seeded role is.
LEAVING = pytest.mark.parametrize(
	("role", "may"), [("admin", True), ("steward", False)], ids=["admin", "steward"]
)


def _leaving_as (session: sqlalchemy.orm.Session, place: Place, role: str) -> None:
	"""Give pat ``role``, making the steward's - a member's, and taking people out - where asked."""

	if role != "steward":
		return

	member = subroutine.domain.workspaces.find_role(session, place.workspace.id, "member")
	steward = subroutine.db.models.identity.Role(
		workspace_id=place.workspace.id,
		key="steward",
		title="Steward",
		permissions=[*member.permissions, subroutine.permissions.USER_ADMIN],
	)
	session.add(steward)
	session.flush()
	held = session.scalars(
		sqlalchemy.select(subroutine.db.models.identity.WorkspaceMember).where(
			subroutine.db.models.identity.WorkspaceMember.workspace_id == place.workspace.id,
			subroutine.db.models.identity.WorkspaceMember.user_id == place.pat.id,
		)
	).one()
	held.role_id = steward.id
	session.flush()


@pytest.mark.parametrize(("role", "may"), [("member", False), ("admin", True)])
def test_pat_unsharing_himself_is_told_how_it_comes_out_of_the_trash (
	session: sqlalchemy.orm.Session, role: str, may: bool
) -> None:
	"""`SR#5534`: pat sees it, so he keeps the words of 2026-11-21."""

	place = _place(session, role=role, private=True)
	refused = _refused(
		lambda: subroutine.domain.projects.unshare(
			session, place.outer, place.pat, actor=chain._as(place.pat)
		)
	)

	assert refused.hint == OWN[may], refused.hint


@LEAVING
def test_pat_leaving_is_told_how_it_comes_out_of_the_trash (
	session: sqlalchemy.orm.Session, role: str, may: bool
) -> None:
	"""`SR#5534`: and at the workspace's door, as at the project's."""

	place = _place(session, role="admin" if may else "member")
	_leaving_as(session, place, role)
	refused = _refused(
		lambda: subroutine.domain.workspaces.remove_member(
			session, place.workspace, place.pat, actor=chain._as(place.pat)
		)
	)

	assert refused.hint == OWN[may], refused.hint


@LEAVING
def test_leaving_two_with_one_in_the_trash_says_the_trash_once (
	session: sqlalchemy.orm.Session, role: str, may: bool
) -> None:
	"""`SR#5534`, L-6 of the cold review of 2026-11-30: *restore what is in the trash from the
	trash*, in all four of the several form's sentences."""

	place = _place(session, role="admin" if may else "member")
	_leaving_as(session, place, role)
	chain._project(session, place.workspace, "notes", place.pat)
	session.flush()
	refused = _refused(
		lambda: subroutine.domain.workspaces.remove_member(
			session, place.workspace, place.pat, actor=chain._as(place.pat)
		)
	)

	assert refused.hint == SEVERAL[may], refused.hint


@pytest.mark.parametrize("gives", [True, False], ids=["may change roles", "may not"])
def test_pat_s_agent_is_told_to_give_a_role_only_where_it_may (
	session: sqlalchemy.orm.Session, gives: bool
) -> None:
	"""`SR#5534`, NEW-C-1 of the verification of the cold review of 2026-11-30: an agent that may
	not change roles was told to give pat one, against decision `#4521`."""

	place = _place(session)
	agent = chain._agent(session, "trinity", place.pat)
	subroutine.domain.workspaces.add_member(
		session, place.workspace, agent, role_key="admin" if gives else "member"
	)
	session.flush()
	said = subroutine.domain.projects.trash_hint(
		session, place.workspace.id, place.pat, asking=True, actor=chain._as(agent)
	)
	asking = (
		"{pat}'s role cannot restore it from the trash. Ask somebody who administers this "
		"workspace to give {pat} a role that may delete projects, then ask {pat} to restore it and "
		"share it with somebody else."
	)

	assert said == (MAY_NOT if gives else asking).format(pat=place.pat.username), said


def test_pat_on_a_credential_that_cannot_read_it_is_not_told_to_ask_himself (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#5534`: the detail says *something you cannot see*, and the hint uses the same test.

	pat, an administrator, leaves the workspace on a credential that may take people out of it and
	may not read a project, so it cannot read ``inner``: told to ask pat, he would ask himself.
	"""

	place = _place(session, role="admin")
	_row, issued = subroutine.domain.authentication.issue_token(
		session, user=place.pat, title="membership only", scopes=[subroutine.permissions.USER_ADMIN]
	)
	session.flush()
	narrowed = subroutine.domain.authentication.authenticate(
		session, issued.value.get_secret_value(), record_use=False
	)
	refused = _refused(
		lambda: subroutine.domain.workspaces.remove_member(
			session, place.workspace, place.pat, actor=narrowed
		)
	)

	assert "something you cannot see" in refused.detail, refused.detail
	assert refused.hint == "Let somebody else see it first.", refused.hint


def test_once_nobody_can_see_it_it_is_listed_and_named_as_in_the_trash (
	session: sqlalchemy.orm.Session,
) -> None:
	"""A deactivation names it, and the administrator's listing gives its ``deleted_at``."""

	place = _place(session)
	laurence = subroutine.domain.users.create(session, username="laurence-5313", is_superuser=True)
	session.flush()
	named = subroutine.domain.projects.unreachable(session, leaving=place.pat)

	assert [row.project.id for row in named] == [place.inner.id]

	subroutine.domain.users.set_active(session, place.pat, active=False)
	session.flush()
	(listed,) = [
		subroutine.views.unreachable_project(row)
		for row in subroutine.domain.projects.unreachable(session, actor=chain._as(laurence))
		if row.project.id == place.inner.id
	]

	assert listed.deleted_at == place.inner.deleted_at
	assert listed.model_dump(mode="json")["deleted_at"] is not None
	assert listed.label() == f"{listed.address()} (in the trash)"


def test_the_rescue_restores_it_and_then_shares_it (session: sqlalchemy.orm.Session) -> None:
	"""Decided in `#5285`: an item in the trash changes only by restoring it, so the rescue does."""

	place = _place(session)
	laurence = subroutine.domain.users.create(session, username="laurence-5313", is_superuser=True)
	subroutine.domain.users.set_active(session, place.pat, active=False)
	session.flush()
	# **Named by its address, as both transports name it**, through the rescue's own lookup.
	found = subroutine.domain.selection.project_to_share(
		session, chain._as(laurence), place.workspace, "outer/inner"
	)
	subroutine.domain.projects.share(session, found, place.jo, actor=chain._as(laurence))
	session.flush()

	assert found.id == place.inner.id

	assert place.inner.deleted_at is None
	assert subroutine.domain.repair.repairers(session, place.inner) == {place.jo.id}
