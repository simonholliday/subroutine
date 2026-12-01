"""Tests for calendar feeds: the credential, what a feed shows, and the bytes it produces.

`SR#916`, against decision `SR#972`. Three things are worth knowing before adding to this file.

**The renderer is driven directly**, because it is a pure function from data to a string —
the same reason `markdown.js` was written that way. A hostile or awkward value can be fed
straight through the entry point and the exact bytes a calendar application would receive can
be asserted on, with no HTTP and no database in between.

**The window is asserted with dates either side of it**, never with one inside. A fixture
whose every row is in range cannot tell a window from no window at all.

**The clock is injected.** A fixture holding a fixed instant against the wall clock is a test
that passes in the morning and fails in the evening, which this repository shipped and pushed
on 2026-08-09 (`SR#737`).
"""

import datetime
import typing
import uuid
import zoneinfo

import dateutil.rrule
import pytest
import sqlalchemy
import sqlalchemy.orm

import api_support
import subroutine.api.calendars
import subroutine.auth
import subroutine.db.models.identity
import subroutine.db.models.project
import subroutine.db.models.vocabulary
import subroutine.db.models.work
import subroutine.db.types
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.calendars
import subroutine.domain.icalendar
import subroutine.domain.projects
import subroutine.domain.recurrence
import subroutine.domain.tasks
import subroutine.domain.users
import subroutine.domain.workspaces
import subroutine.errors
import subroutine.permissions
import subroutine.views
import test_api_tasks

NOW = datetime.datetime(2026, 8, 17, 9, 0, tzinfo=datetime.UTC)


def _world (
	session: sqlalchemy.orm.Session,
) -> tuple[subroutine.db.models.identity.Workspace, subroutine.db.models.identity.User]:
	"""Create a seeded workspace and return it with its founder."""

	owner = subroutine.domain.users.create(
		session, username=f"owner-{uuid.uuid4().hex[:8]}"
	)
	workspace = subroutine.domain.workspaces.create(
		session, slug=f"ws-{uuid.uuid4().hex[:8]}", title="Test workspace", owner=owner
	)

	return workspace, owner


def _project (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	**kwargs: typing.Any,
) -> subroutine.db.models.project.Project:
	"""Create a project to file tasks in."""

	kwargs.setdefault("key", f"p{uuid.uuid4().hex[:10]}")
	kwargs.setdefault("title", "Test project")

	return subroutine.domain.projects.create(session, workspace_id=workspace.id, **kwargs)


@pytest.fixture
def wall_clock (monkeypatch: pytest.MonkeyPatch) -> datetime.datetime:
	"""Pin the clock the *endpoint* reads, and hand back the instant it will see — `SR#1245`.

	Every other test here calls :func:`subroutine.domain.calendars.occasions` with an explicit
	``now``, so the window is whatever the test says it is. The endpoint cannot work that way:
	a feed a caller polls has no request instant to inherit, so ``api/calendars.py`` reads the
	wall clock deliberately — and the two tests that drive it therefore dated their fixture from
	:data:`NOW` and measured it against *today*.

	**They passed for eight days and then stopped**, at 09:00 on 2026-08-25: ``PAST_DAYS`` is
	seven and the task started ``NOW + 1 day``, so the row sat exactly on the trailing edge of
	the window and fell out of it while nothing changed. The failure says *this task is not in
	the feed*, which is indistinguishable from a broken query, and it arrives in whatever piece
	of work happens to be under way.

	**Pinned rather than moved further out.** A start thirty days on would buy four hundred days
	and be the same defect rescheduled — and it would still be a green gate meaning *when it
	ran* rather than *what the tree does*.
	"""

	monkeypatch.setattr(subroutine.db.types, "utcnow", lambda: NOW)

	return NOW


def _task (
	session: sqlalchemy.orm.Session,
	project: subroutine.db.models.project.Project,
	owner: subroutine.db.models.identity.User,
	**kwargs: typing.Any,
) -> subroutine.db.models.work.Task:
	"""File one task, with whatever dates the caller cares about."""

	kwargs.setdefault("title", "A task")

	return subroutine.domain.tasks.create(
		session,
		project=project,
		actor=subroutine.domain.authentication.Principal(user=owner),
		**kwargs,
	)


def _feed (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	owner: subroutine.db.models.identity.User,
	**kwargs: typing.Any,
) -> tuple[subroutine.db.models.identity.CalendarFeed, subroutine.auth.IssuedToken]:
	"""Mint a feed as somebody at a terminal, who presents no credential to narrow it (§12.1a).

	**The owner is the actor and there is no way to say otherwise**, which is why this takes
	one argument where it used to take two: a feed renders with its owner's sight, so an owner
	a caller could name would be somebody else's work handed to whoever asked.
	"""

	kwargs.setdefault("title", "My calendar")

	return subroutine.domain.calendars.create(
		session,
		subroutine.domain.authentication.Principal(user=owner),
		workspace_id=workspace.id,
		**kwargs,
	)


def test_a_feed_url_resolves_to_its_feed_and_records_the_poll (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The round trip, and `last_polled_at` is what makes a stale feed noticeable (§20.3)."""

	workspace, owner = _world(session)
	feed, minted = _feed(session, workspace, owner)

	assert feed.last_polled_at is None, "nothing has polled it yet"

	found = subroutine.domain.calendars.resolve(
		session, minted.value.get_secret_value(), now=NOW
	)

	assert found.id == feed.id
	assert found.last_polled_at == NOW

	# **That the secret is refused as a bearer token is not asserted here**, deliberately:
	# `tests/test_api_authentication.py` drives *every* kind this program mints through the
	# real refusal, so a copy of it for this one kind would be the weaker half of a check that
	# already exists — and it would put an `api` import into a domain test to say it.
	assert minted.value.get_secret_value().startswith(
		f"{subroutine.auth.TOKEN_SCHEME}_{subroutine.auth.CALENDAR_KIND}_"
	), "the secret does not carry the word that lets it be refused by name"


@pytest.mark.parametrize(
	"spoil",
	[
		pytest.param(lambda secret: secret[:-1] + ("a" if secret[-1] != "a" else "b"),
			id="a wrong secret"),
		pytest.param(lambda secret: secret.replace("sr_cal_", "sr_", 1), id="the wrong kind"),
		pytest.param(lambda secret: "nonsense", id="nonsense"),
	],
)
def test_a_url_that_names_no_live_feed_is_refused_the_same_way (
	session: sqlalchemy.orm.Session, spoil: typing.Callable[[str], str]
) -> None:
	"""**Every refusal is the same refusal**, so nothing says when half a guess was right.

	And it is a 404 rather than a 401: the credential *is* the address, so there is no header
	to correct and no challenge a calendar client could answer.
	"""

	workspace, owner = _world(session)
	_row, minted = _feed(session, workspace, owner)

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(
			session, spoil(minted.value.get_secret_value()), now=NOW
		)


def test_a_revoked_or_expired_feed_stops_working_and_a_reset_moves_the_url (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The three ways a URL stops resolving, and the one that keeps the feed (§20.3)."""

	workspace, owner = _world(session)
	feed, minted = _feed(session, workspace, owner)
	first = minted.value.get_secret_value()

	# **A reset keeps the row and moves the secret**, which is what makes it different from
	# revoking and creating another: the scope, the audience and `last_polled_at` survive.
	again = subroutine.domain.calendars.reset(
		session, feed, actor=subroutine.domain.authentication.Principal(user=owner), enabled=True
	)
	session.flush()

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(session, first, now=NOW)

	assert subroutine.domain.calendars.resolve(
		session, again.value.get_secret_value(), now=NOW
	).id == feed.id

	subroutine.domain.calendars.revoke(
		session, feed, actor=subroutine.domain.authentication.Principal(user=owner), now=NOW
	)
	session.flush()

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(
			session, again.value.get_secret_value(), now=NOW
		)


def test_a_feed_stops_working_when_its_owner_does (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#475`'s rule, checked on every poll rather than at creation.

	A feed borrows one person's sight. When that account is marked as having left there is no
	visibility rule left to apply, and falling back to *something* is exactly how a leaked URL
	survives somebody being offboarded — which nobody would notice, because a feed has no
	login to audit.
	"""

	workspace, owner = _world(session)
	_row, minted = _feed(session, workspace, owner)
	secret = minted.value.get_secret_value()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW)

	owner.is_active = False
	session.flush()

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(session, secret, now=NOW)


def test_a_feed_stops_working_when_its_owner_leaves_the_workspace (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#4380`, decision `#4381`: membership is reach, for a feed as for every other door.

	A member taken out of the workspace kept a URL serving every task they could see, private
	projects shared with them and every public one, to anybody holding it. **And the control**:
	added back, even as somebody with less, the feed answers again, as deactivation treats one.
	"""

	workspace, _owner = _world(session)
	keanu = subroutine.domain.users.create(session, username=f"keanu-{uuid.uuid4().hex[:8]}")
	subroutine.domain.workspaces.add_member(session, workspace, keanu, role_key="member")
	session.flush()
	_row, minted = _feed(session, workspace, keanu)
	secret = minted.value.get_secret_value()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW)

	subroutine.domain.workspaces.remove_member(session, workspace, keanu)
	session.flush()

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(session, secret, now=NOW)

	subroutine.domain.workspaces.add_member(session, workspace, keanu, role_key="contributor")
	session.flush()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW), "added back, it answers"


def test_an_agents_feed_stops_working_when_its_person_is_deactivated (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#4380`, decision `#4381`: an agent acts only while every account it answers to can.

	The agent's own account stayed active, so the owner check passed; the chain behind it was
	never walked, and the feed outlived the deactivation of the person it answered to.
	"""

	workspace, _owner = _world(session)
	person = subroutine.domain.users.create(session, username=f"neo-{uuid.uuid4().hex[:8]}")
	agent = subroutine.domain.users.create(
		session,
		username=f"agent-{uuid.uuid4().hex[:8]}",
		is_service_account=True,
		responsible_user_id=person.id,
	)

	for user in (person, agent):
		subroutine.domain.workspaces.add_member(session, workspace, user, role_key="member")

	session.flush()
	_row, minted = _feed(session, workspace, agent)
	secret = minted.value.get_secret_value()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW)

	person.is_active = False
	session.flush()

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(session, secret, now=NOW)


def test_an_agents_feed_stops_where_its_person_was_taken_out_and_answers_on_their_return (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#4546`, decision `#4518`: the agent's own membership stayed, and so did its feed.

	Its person was taken out of the workspace and the feed went on serving it. Measured on both
	databases in the verification of the cold review of 2026-10-05. **Added back, it answers again,
	with nothing re-issued.**
	"""

	workspace, _owner = _world(session)
	person = subroutine.domain.users.create(session, username=f"neo-{uuid.uuid4().hex[:8]}")
	agent = subroutine.domain.users.create(
		session,
		username=f"agent-{uuid.uuid4().hex[:8]}",
		is_service_account=True,
		responsible_user_id=person.id,
	)

	for user in (person, agent):
		subroutine.domain.workspaces.add_member(session, workspace, user, role_key="member")

	session.flush()
	_row, minted = _feed(session, workspace, agent)
	secret = minted.value.get_secret_value()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW)

	subroutine.domain.workspaces.remove_member(session, workspace, person)
	session.flush()

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(session, secret, now=NOW)

	subroutine.domain.workspaces.add_member(session, workspace, person, role_key="member")
	session.flush()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW)


def test_a_feed_stops_working_when_its_workspace_is_deleted (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The mirror of the test above, for the container rather than the person — `SR#704`.

	**A feed is the one credential that reaches tasks without going through
	``workspaces.readable``**, which is where every other surface stops at the trash. It holds
	a ``workspace_id`` and hands it to ``readable_tasks``, so the exclusion that covers the
	whole application by construction does not cover this.

	It could not be wrong until a workspace could be deleted, and it was wrong the moment one
	could: the first working version of `SR#704` shipped the delete and left this poll
	answering with the deleted workspace's whole calendar, over a URL nobody has to log in to.
	"""

	workspace, owner = _world(session)
	_row, minted = _feed(session, workspace, owner)
	secret = minted.value.get_secret_value()

	assert subroutine.domain.calendars.resolve(session, secret, now=NOW)

	# A second one, because the last live workspace cannot be deleted — and going through the
	# real service rather than setting the column is what joins the two halves of this.
	_world(session)
	subroutine.domain.workspaces.delete(session, workspace)

	with pytest.raises(subroutine.errors.NotFound):
		subroutine.domain.calendars.resolve(session, secret, now=NOW)


def test_a_credential_mints_only_a_feed_it_dominates (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#829`'s test asked of a fourth credential (`SR#837`), and dominance since `SR#4560`.

	A feed renders with its **owner's** visibility rather than with the narrowing on whatever
	minted it, so a credential narrowed to one project minted a URL reading the whole workspace.
	That was refused bluntly, to every narrowed credential; **a feed is ``task:read`` at its own
	place now** (decision `#4527`), so a credential narrowed to a project mints the feed of that
	project and not the workspace's, one that reads tasks everywhere mints either, and one that
	cannot read tasks mints neither.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	narrowed = _token(session, owner, "0", project_scope=[str(project.id)])

	with pytest.raises(subroutine.errors.Forbidden) as refused:
		subroutine.domain.calendars.create(
			session, narrowed, workspace_id=workspace.id, title="Wider than me",
		)

	assert refused.value.errors[0].field == "project_scope", refused.value.errors

	made, _minted = subroutine.domain.calendars.create(
		session, narrowed, workspace_id=workspace.id, project_id=project.id, title="Its project",
	)

	assert made.project_id == project.id

	reading = _token(session, owner, "1", scopes=["task:read"])
	subroutine.domain.calendars.create(
		session, reading, workspace_id=workspace.id, title="Everything it reads",
	)

	# **One that cannot read tasks is refused before it is weighed**: minting asks ``task:read``
	# of the workspace, as the feed itself will.
	commenting = _token(session, owner, "2", scopes=["comment:read"])

	with pytest.raises(subroutine.domain.authorization.AuthorizationError):
		subroutine.domain.calendars.create(
			session, commenting, workspace_id=workspace.id, project_id=project.id, title="No tasks",
		)


def _token (
	session: sqlalchemy.orm.Session,
	owner: subroutine.db.models.identity.User,
	digit: str,
	**narrowing: typing.Any,
) -> subroutine.domain.authentication.Principal:
	"""Return the owner presenting a credential narrowed as asked."""

	token = subroutine.db.models.identity.ApiToken(
		user_id=owner.id, title=f"Token {digit}", token_prefix=digit * 8, token_hash=digit * 64,
		**{"scopes": [], **narrowing},
	)
	session.add(token)
	session.flush()

	return subroutine.domain.authentication.Principal(user=owner, token=token)


def test_a_credential_resets_and_lists_only_the_feeds_it_dominates (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#3891`, H-1 of the cold review of 2026-09-28, and dominance since `SR#4560`.

	A credential narrowed to one project, or pinned to another workspace, listed its owner's feeds,
	reset one, and read everything the owner can see through the new address. Both were then
	refused to every narrowed credential; **now to one that does not dominate the feed** (decision
	`#4527`), which the listing leaves out rather than refusing the whole of it, while one that
	reads tasks wherever the feed does resets and lists it.
	"""

	workspace, owner = _world(session)
	elsewhere = subroutine.domain.workspaces.create(
		session, slug="elsewhere", title="Elsewhere", owner=owner
	)
	owners = _token(session, owner, "1")
	made, _minted = subroutine.domain.calendars.create(
		session, owners, workspace_id=workspace.id, title="Mine",
	)

	pinned = _token(session, owner, "2", workspace_id=elsewhere.id)

	with pytest.raises(subroutine.errors.Forbidden) as refused:
		subroutine.domain.calendars.reset(session, made, actor=pinned, enabled=True)

	assert refused.value.errors[0].field == "workspace", refused.value.errors
	assert subroutine.domain.calendars.listed(session, pinned) == []

	reading = _token(session, owner, "0", scopes=["task:read"])

	assert [one.id for one in subroutine.domain.calendars.listed(session, reading)] == [made.id]

	before = made.token_hash
	subroutine.domain.calendars.reset(session, made, actor=reading, enabled=True)

	assert made.token_hash != before, "a credential reading tasks everywhere could not reset it"


def test_a_credential_that_expires_gives_no_permanent_feed_a_new_address (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#4560`, S2 of the cold review of 2026-10-05: a reset is minting, and counts the expiry.

	A token expiring tomorrow reset its owner's permanent feed and was handed a permanent address,
	which went on reading the owner's work after the token had stopped. **Refused, with advice a
	reset can take** - minting's, *give the feed an expiry*, cannot be followed here. A feed that
	stops before the token does is reset, and the permanent one is still revoked by it, since
	stopping counts no expiry.
	"""

	workspace, owner = _world(session)
	owners = _token(session, owner, "1")
	permanent, _minted = subroutine.domain.calendars.create(
		session, owners, workspace_id=workspace.id, title="For ever",
	)
	brief, _brief = subroutine.domain.calendars.create(
		session, owners, workspace_id=workspace.id, title="This week",
		expires_at=NOW + datetime.timedelta(hours=12),
	)
	tomorrow = _token(session, owner, "3", expires_at=NOW + datetime.timedelta(days=1))

	with pytest.raises(subroutine.errors.Forbidden) as refused:
		subroutine.domain.calendars.reset(session, permanent, actor=tomorrow, enabled=True)

	assert refused.value.errors[0].field == "expires", refused.value.errors
	assert "Reset it with a credential that does not expire" in str(refused.value.hint)

	subroutine.domain.calendars.reset(session, brief, actor=tomorrow, enabled=True)
	subroutine.domain.calendars.revoke(session, permanent, actor=tomorrow, now=NOW)

	assert permanent.revoked_at is not None


def test_a_credential_revokes_only_a_feed_it_dominates (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#3891`'s revoke half, decided by `#3914` and by dominance since `SR#4560`.

	A credential issued to read stopped its owner's feed. Every narrowed credential was then
	refused; **one that does not dominate the feed is now** (decision `#4527`), its expiry aside, and
	the feed goes on working - while one reading tasks wherever the feed does revokes it.
	"""

	workspace, owner = _world(session)
	elsewhere = subroutine.domain.workspaces.create(
		session, slug="elsewhere", title="Elsewhere", owner=owner
	)
	owners = _token(session, owner, "1")
	made, minted = subroutine.domain.calendars.create(
		session, owners, workspace_id=workspace.id, title="Mine",
	)
	pinned = _token(session, owner, "2", workspace_id=elsewhere.id)

	with pytest.raises(subroutine.errors.Forbidden):
		subroutine.domain.calendars.revoke(session, made, actor=pinned, now=NOW)

	assert made.revoked_at is None, "a refused revoke stopped the feed anyway"
	assert subroutine.domain.calendars.resolve(
		session, minted.value.get_secret_value(), now=NOW
	).id == made.id

	reading = _token(session, owner, "0", scopes=["task:read"])
	subroutine.domain.calendars.revoke(session, made, actor=reading, now=NOW)

	assert made.revoked_at is not None, "a credential reading tasks everywhere could not revoke it"


def test_a_feed_may_not_outlive_the_credential_that_asked_for_it (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#356`'s rule, and only in the amplifying direction.

	A feed's expiry is *optional*, so the common mistake is a permanent URL minted by a token
	that stops working in a month — which is the whole of what this refuses. A credential that
	outlives the feed is not being widened and passes.
	"""

	workspace, owner = _world(session)
	token = subroutine.db.models.identity.ApiToken(
		user_id=owner.id, title="A short token", token_prefix="2" * 8,
		token_hash="2" * 64, scopes=[],
		expires_at=NOW + datetime.timedelta(days=30),
	)
	session.add(token)
	session.flush()

	actor = subroutine.domain.authentication.Principal(user=owner, token=token)

	with pytest.raises(subroutine.errors.Forbidden) as refused:
		subroutine.domain.calendars.create(
			session, actor, workspace_id=workspace.id, title="For ever",
		)

	assert refused.value.errors[0].field == "expires", refused.value.errors
	assert "Give the feed an expiry" in str(refused.value.hint)

	made, _minted = subroutine.domain.calendars.create(
		session, actor, workspace_id=workspace.id, title="Bounded",
		expires_at=NOW + datetime.timedelta(days=7),
	)

	assert made.expires_at is not None


def test_a_feed_shows_the_recent_past_and_stops_at_the_window (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Simon's decision of 2026-08-17, and decision `SR#972` §4.

	**Rows either side of both edges**, because a fixture whose every date is in range cannot
	tell a window from no window — and the past edge is the one he asked for, so a test that
	only proved the future was bounded would say nothing about it.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	inside = subroutine.domain.calendars.PAST_DAYS
	beyond = subroutine.domain.calendars.FUTURE_DAYS

	wanted = {
		"three days ago": NOW - datetime.timedelta(days=3),
		"tomorrow": NOW + datetime.timedelta(days=1),
		"almost a year": NOW + datetime.timedelta(days=beyond - 1),
	}
	unwanted = {
		"a fortnight ago": NOW - datetime.timedelta(days=inside * 2),
		"past the horizon": NOW + datetime.timedelta(days=beyond + 1),
	}

	for label, when in {**wanted, **unwanted}.items():
		_task(session, project, owner, title=label, due=when)

	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	shown = {
		one.task.title for one in subroutine.domain.calendars.occasions(session, feed, now=NOW)
	}

	assert set(wanted) <= shown, f"the window dropped something inside it: {shown}"
	assert not (set(unwanted) & shown), f"the window let something through: {shown}"


def test_a_feed_keeps_work_somebody_has_finished (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The other half of Simon's decision, and the reason the two were one question.

	Most clients drop an event the moment a feed stops sending it, so excluding finished work
	would mean **ticking a meeting off deletes it from your calendar's history** — a to-do
	list's rule producing a result no calendar has.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)
	done = _task(
		session, project, owner, title="A meeting that happened",
		due=NOW - datetime.timedelta(days=2),
	)

	subroutine.domain.tasks.complete(session, done, actor=actor)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	shown = {
		one.task.title for one in subroutine.domain.calendars.occasions(session, feed, now=NOW)
	}

	assert "A meeting that happened" in shown, (
		"finishing something removed it from the calendar it was already on"
	)


def test_a_repeating_series_is_one_event_on_the_calendar (
	session: sqlalchemy.orm.Session,
) -> None:
	"""A grid and a copy of one of its own occurrences is two events (`SR#1067`).

	A `schedule` series exists as a template carrying the rule **and** as one live instance
	(decision `SR#972` §1). Both were emitted: the template as an `RRULE` covering every
	occurrence, and the instance again as a standalone event on a date the grid already
	carries. The changelog says a repeating item arrives "as a repeating event rather than as
	several hundred copies"; it arrived as a repeating event plus a copy.

	**No test put a series through a feed at all**, which is the reason this shipped — every
	other test in this file files a one-off.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Standup",
		starts=NOW + datetime.timedelta(days=1),
		recurrence="every monday",
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	shown = subroutine.domain.calendars.occasions(session, feed, now=NOW)
	standups = [one for one in shown if one.task.title == "Standup"]

	assert len(standups) == 1, (
		f"one weekly series produced {len(standups)} events: "
		f"{[(one.field, getattr(one.task, one.field), one.rule) for one in standups]}"
	)

	assert standups[0].rule, (
		"the one event kept is the standalone occurrence rather than the rule, so a client "
		"sees this Monday and no others"
	)


def _series_block (body: str, summary: str) -> str:
	"""Return the ``DTSTART``/``RRULE``/``EXDATE`` lines of the one event carrying a rule.

	Unfolded first, because a long ``EXDATE`` wraps and a line-oriented read of a folded feed
	silently loses the half after the break — which is a shape this project has met before in
	its own scanners.
	"""

	unfolded = body.replace("\r\n ", "").replace("\n ", "")
	events = [
		one for one in unfolded.split("BEGIN:VEVENT") if f"SUMMARY:{summary}" in one
	]
	ruled = [one for one in events if "RRULE:" in one]

	assert len(ruled) == 1, f"expected one event with a rule, got {len(ruled)}:\n{unfolded}"

	return "\n".join(
		line
		for line in ruled[0].splitlines()
		if line.startswith(("DTSTART", "RRULE", "EXDATE"))
	)


@pytest.mark.parametrize(
	("starts", "until", "written"),
	[
		(datetime.date(2026, 8, 20), "20260825T225959Z", "UNTIL=20260825"),
		(
			datetime.datetime(2026, 8, 20, 9, 0, tzinfo=zoneinfo.ZoneInfo("Europe/London")),
			"20260825",
			"UNTIL=20260825T225959Z",
		),
	],
	ids=["all-day", "timed"],
)
def test_a_series_end_is_written_in_the_form_its_start_takes (
	session: sqlalchemy.orm.Session,
	starts: datetime.date | datetime.datetime,
	until: str,
	written: str,
) -> None:
	"""`SR#3935`, L-4 of the cold review of 2026-09-28: RFC 5545 §3.3.10 makes the two match.

	An all-day series was written with a ``VALUE=DATE`` start and its rule as stored, so a
	date-time ``UNTIL`` stood beside it, which a strict client refuses - dateutil among them. And a
	timed series could not end on a date at all. **Each end is written in its start's form**, and
	expanded by a real parser rather than matched as text: six days, the 20th to the 25th.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)

	subroutine.domain.tasks.create(
		session,
		project=project,
		actor=subroutine.domain.authentication.Principal(user=owner),
		title="Water the plants",
		starts=starts,
		recurrence=f"FREQ=DAILY;UNTIL={until}",
		timezone="Europe/London",
		now=NOW,
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	body = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Mine",
		instance_id=uuid.uuid4(),
		now=NOW,
	)
	block = _series_block(body, "Water the plants")

	assert written in block, block
	assert len(list(dateutil.rrule.rrulestr(block, forceset=True))) == 6, block


@pytest.mark.parametrize("how", ["moved", "deleted"])
def test_a_slot_that_no_longer_holds_an_occurrence_is_excluded_from_the_grid (
	session: sqlalchemy.orm.Session, how: str
) -> None:
	"""`SR#1248`. The rule kept describing a slot with nothing in it, so a client drew a phantom.

	**Measured before the fix**, with the two commands on the item: a weekly series and
	``subroutine plan 2 <another day>`` put the meeting on both days, and the one on the
	original day is the one that looks normal.

	**Two ways a slot empties and they are settled together**, because the second was found by
	looking rather than by being reported: a deleted occurrence leaves the feed entirely, so
	the grid goes on describing its day with nothing beside it at all.

	**Expanded by a real parser rather than matched as text.** ``EXDATE`` has to carry the same
	value type as ``DTSTART`` and land exactly on a slot the rule generates, and a string
	assertion cannot see either — an ``EXDATE`` a minute off, or in the wrong format, reads as
	correct and excludes nothing.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	slot = NOW + datetime.timedelta(days=1)
	made = subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Team meeting",
		starts=slot,
		recurrence="every week",
	)
	session.flush()

	assert made.occurrence_at == slot, "the fixture is not on the grid it is about to leave"

	if how == "moved":
		subroutine.domain.tasks.update(
			session,
			made,
			actor=actor,
			starts=NOW + datetime.timedelta(days=3),
			applies_to=subroutine.domain.tasks.THIS_ONE,
		)

	else:
		subroutine.domain.tasks.delete(session, made, actor=actor)

	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	body = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Mine",
		instance_id=uuid.uuid4(),
		now=NOW,
	)

	drawn = list(
		dateutil.rrule.rrulestr(_series_block(body, "Team meeting"), forceset=True)
	)[:3]

	assert slot not in [one.astimezone(datetime.UTC) for one in drawn], (
		f"the grid still draws the slot nothing is in any more ({how}):\n{body}"
	)
	assert drawn, "the whole series stopped being drawn, which is worse than the phantom"


def test_an_emptied_slot_outside_the_window_is_not_excluded (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1313`. Every deleted occurrence a series ever had was named, whatever the window.

	**Efficiency rather than correctness, and the distinction is why this was never noticed.**
	A client ignores an ``EXDATE`` for a slot it is not expanding, so the feed was right and
	simply grew — without limit, for the life of a series somebody skips by deleting, on an
	endpoint a calendar client polls.

	**Both halves of the assertion matter.** The first alone passes against a feed that has
	stopped emitting exclusions at all, which is `SR#1248`'s defect with the sign reversed and
	the more expensive one — so the same slot is brought back inside the window and has to
	reappear.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	made = subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Team meeting",
		starts=NOW + datetime.timedelta(days=1),
		recurrence="every week",
	)
	session.flush()

	# Well beyond ``PAST_DAYS``, which is what the feed's trailing edge is. Written onto the row
	# rather than reached by materialising a year of occurrences: ``occurrence_at`` is the value
	# the exclusion is emitted from, and it is the whole of what this bound reads.
	long_ago = NOW - datetime.timedelta(days=subroutine.domain.calendars.PAST_DAYS + 90)
	made.occurrence_at = long_ago
	made.starts_at = long_ago
	subroutine.domain.tasks.delete(session, made, actor=actor)
	session.flush()

	def rendered () -> str:
		"""Return the feed as it stands."""

		return subroutine.domain.icalendar.render(
			subroutine.domain.calendars.occasions(session, feed, now=NOW),
			name="Mine",
			instance_id=uuid.uuid4(),
			now=NOW,
		)

	feed, _minted = _feed(session, workspace, owner)

	assert "EXDATE" not in rendered(), (
		"a slot 97 days before the feed's own trailing edge is excluded, and no client is "
		f"expanding it:\n{rendered()}"
	)

	# The same row, inside the window: the exclusion has to come back, or the assertion above
	# is satisfied by a feed that never excludes anything.
	made.occurrence_at = NOW + datetime.timedelta(days=1)
	made.starts_at = NOW + datetime.timedelta(days=1)
	session.flush()

	assert "EXDATE" in rendered(), (
		f"an emptied slot inside the window stopped being excluded:\n{rendered()}"
	)


def test_a_series_nobody_has_touched_carries_no_exclusions (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The other half of `SR#1248`, and without it the fix passes by excluding everything.

	An ``EXDATE`` on a slot that *does* still hold its occurrence takes a real meeting out of
	somebody's calendar — the same defect with the sign reversed, and the more expensive one.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Standup",
		starts=NOW + datetime.timedelta(days=1),
		recurrence="every week",
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	body = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Mine",
		instance_id=uuid.uuid4(),
		now=NOW,
	)

	assert "EXDATE" not in body, f"a series nobody has edited has a hole in it:\n{body}"


def test_an_all_day_exclusion_is_written_as_a_date (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1248`. An ``EXDATE`` whose value type differs from ``DTSTART``'s excludes nothing.

	RFC 5545 §3.8.5.1 requires the two to match, and a client that reads them as different
	types simply does not find the slot — so the phantom stays and the feed looks corrected.
	The all-day branch is the one that can get this wrong, because everything else here is an
	instant.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	# Made and moved at :data:`NOW`, as the feed is read: made today, the series starts today,
	# and the further today is from NOW the further outside the feed's window (`#5549`).
	made = subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Bin day",
		type_key="event",
		recurrence="every tuesday",
		now=NOW,
	)
	session.flush()

	assert made.starts_is_all_day, "the fixture is not the all-day case this is about"
	assert made.starts_at is not None, "an all-day repeat with no day is not this case either"

	subroutine.domain.tasks.update(
		session,
		made,
		actor=actor,
		starts=made.starts_at + datetime.timedelta(days=2),
		applies_to=subroutine.domain.tasks.THIS_ONE,
		now=NOW,
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	body = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Mine",
		instance_id=uuid.uuid4(),
		now=NOW,
	)

	assert "EXDATE;VALUE=DATE:" in body, (
		f"an all-day grid excluded a slot by instant, which its dates are not:\n{body}"
	)


def test_a_repeat_that_names_its_own_day_reaches_the_calendar (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1208`. The rule was right, the slot was computed, and the item had no date at all.

	**Measured on a fresh 0.8.1 instance** before filing: *"Pay the council tax every month on
	the 1st"* stored a template with `FREQ=MONTHLY;BYMONTHDAY=1` and an occurrence whose
	``occurrence_at`` was the first of next month and whose ``due_at`` and ``starts_at`` were
	both null. `SR#94` lets such a rule anchor itself on the moment it was filed rather than
	refusing it for not saying when — which it does say — and nothing then wrote that day onto
	the occurrence, so `_occasions_of` gated both its branches on a column that was never set.

	**The code already assumed this state was unreachable**: `_is_on_its_grid` compares
	``occurrence_at`` against ``due_at or starts_at``, which cannot hold while one side is null.

	**A whole day, not the minute it was typed.** Anchoring on the filing instant gave the slot
	that instant's time of day, so a client would have drawn a one-minute appointment at
	whatever o'clock somebody happened to be at their desk.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Pay the council tax",
		recurrence="every month on the 1st",
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	bills = [
		one
		for one in subroutine.domain.calendars.occasions(session, feed, now=NOW)
		if one.task.title == "Pay the council tax"
	]

	assert bills, (
		"a repeating deadline nobody gave a second date to reaches no calendar at all, which "
		"is every repeat written the way somebody would actually type one"
	)

	# **One, not two.** The rule and its first occurrence are the same day, and the whole of
	# `SR#1067` is that a calendar showing both is showing one thing twice — which is only
	# decidable once the occurrence *has* a date to compare.
	assert len(bills) == 1, (
		f"one monthly series produced {len(bills)} events: "
		f"{[(one.field, getattr(one.task, one.field), one.rule) for one in bills]}"
	)

	[shown] = bills

	assert shown.field == "due_at", (
		f"a bill is a deadline and this is on {shown.field!r} — the calendar prefixes differ, "
		f"so the wrong one writes 'Due:' onto things that are not due"
	)
	assert shown.task.due_is_all_day, (
		"the occurrence is a timed appointment rather than a day, so a client draws a "
		"one-minute event at whatever o'clock it was filed"
	)
	assert shown.rule, "the event kept is the standalone occurrence rather than the series"


def test_a_repeating_birthday_is_not_labelled_as_a_deadline (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1209`, decision `SR#1235`. The observable requirement, in the rendered feed.

	**Measured on a disposable instance before the fix**, from a line somebody would really
	type — ``subroutine add "Anna's birthday every year on 14 March" --type event`` produced
	``SUMMARY:Due: Anna's birthday`` under ``RRULE:FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=14``.
	Yearly, for ever, in somebody's calendar.

	The feed's wording comes from which *field* the date sits in —
	``PREFIXES = {"due_at": "Due: ", "starts_at": ""}`` — and the repeat grammar swallows the
	day, so nothing reached the date grammar and a hardcoded ``due_at`` was invented. `SR#1208`
	made that choice deliberately, on a bill, and named this item in the code as the place to
	answer it for a birthday.

	**Asserted against the rendered text rather than the field**, because the field is the
	mechanism and the summary is the requirement: a later change that kept ``starts_at`` and
	reworded the prefixes would satisfy a field assertion and put the sentence back.

	**The bill is rendered beside it**, so a change that dropped ``Due:`` for everything passes
	the first assertion and fails the second — which is what the earlier version of this defect
	would have looked like fixed the wrong way.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	for title, kind, rule in (
		("Anna's birthday", "event", "every year on 14 March"),
		("Pay the council tax", "task", "every month on the 1st"),
	):
		# Made at :data:`NOW`, as the feed is read: made today, the birthday starts on the
		# next 14 March after today, which is not 2027's from that day on (`#5549`).
		subroutine.domain.tasks.create(
			session,
			project=project,
			actor=actor,
			title=title,
			type_key=kind,
			recurrence=rule,
			now=NOW,
		)

	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	body = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Mine",
		instance_id=uuid.uuid4(),
		now=NOW,
	)

	assert "SUMMARY:Anna's birthday" in body, (
		f"a birthday is not in the calendar under its own name:\n{body}"
	)
	assert "SUMMARY:Due: Anna's birthday" not in body, (
		f"somebody's birthday is a deadline, every year, for ever:\n{body}"
	)
	assert "SUMMARY:Due: Pay the council tax" in body, (
		f"the bill lost its deadline too, so this dropped the prefix for everything rather "
		f"than deciding which items are due:\n{body}"
	)

	# **An all-day yearly repeat**, which is the rest of the done-when: a `VALUE=DATE` start,
	# the exclusive end convention §20.4 uses for a banner, and the rule itself rather than a
	# tail of computed occurrences.
	assert "DTSTART;VALUE=DATE:20270314" in body, body
	assert "RRULE:FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=14" in body, body


def test_a_reminder_rides_on_the_event_so_it_repeats_with_it (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1211`, Simon: *"for a birthday, I might enable a reminder 2 weeks before the event,
	which should happen every year."*

	**A `VALARM` hanging off the `VEVENT` is the whole mechanism**, and it is why this needed
	neither a scheduler nor `SR#577`'s open questions answered. The client expands the alarm
	against the `RRULE` itself, so nothing here computes a date per occurrence or stores one —
	and the reminding happens in the reader's own calendar application, which is already running
	and already knows how they want to be told.

	**Relative rather than absolute**, which `SR#577` had already concluded is right on a
	different argument — *"one hour before" survives the deadline moving* — and which turns out
	to be the same property that makes a reminder follow a repeat.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Anna's birthday",
		starts=NOW + datetime.timedelta(days=30),
		starts_is_all_day=True,
		recurrence="every year",
		reminder="2w",
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	rendered = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Work",
		instance_id=uuid.uuid4(),
		now=NOW,
	)

	assert "BEGIN:VALARM" in rendered, (
		f"a reminder somebody set reaches no calendar: {rendered}"
	)

	# **`P14D`, not `PT20160M`.** Both name the same instant and only one of them reads as *two
	# weeks before* when a client shows it to somebody.
	assert "TRIGGER:-P14D" in rendered, (
		f"the reminder is not two weeks before, or is written in a unit nobody reads: "
		f"{[line for line in rendered.split(chr(13) + chr(10)) if 'TRIGGER' in line]}"
	)

	# **Inside the `VEVENT` that carries the rule**, which is the entire reason this repeats:
	# an alarm outside it, or on an event without the `RRULE`, would fire once.
	body = rendered.split("BEGIN:VEVENT", 1)[1]
	alarm = body.index("BEGIN:VALARM")

	assert body.index("RRULE:") < alarm < body.index("END:VEVENT"), (
		f"the alarm is not inside the repeating event, so it would fire once: {rendered}"
	)

	# **RFC 5545 §3.6.6 requires both for a DISPLAY alarm**, and a client's response to a
	# malformed one is its own business rather than something worth predicting.
	assert "ACTION:DISPLAY" in rendered and "DESCRIPTION:Anna" in rendered, rendered


def test_an_item_with_no_reminder_carries_no_alarm (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The other half, so the test above cannot pass by every event carrying an alarm.

	§6.16's rule read from the rendering end: a feed that attached an alarm to everything would
	be a reminder nobody asked for on every task they have, which is worse than none at all.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	subroutine.domain.tasks.create(
		session, project=project, actor=actor, title="Ordinary thing",
		starts=NOW + datetime.timedelta(days=2),
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	rendered = subroutine.domain.icalendar.render(
		subroutine.domain.calendars.occasions(session, feed, now=NOW),
		name="Work",
		instance_id=uuid.uuid4(),
		now=NOW,
	)

	assert "Ordinary thing" in rendered, "the fixture produced no event to check"
	assert "VALARM" not in rendered, (
		f"an item nobody set a reminder on carries one anyway: {rendered}"
	)


def test_an_occurrence_somebody_moved_is_still_on_the_calendar (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Skipped only when it duplicates, which is not the same as *belongs to a series*.

	The obvious fix for `SR#1067` — drop every instance whose template carries a rule — puts
	the calendar back to showing the date an occurrence *was going to be* on, which is worse
	than the duplicate it removes: a person who moved this week's standup would see the old
	time and nothing else.

	``occurrence_at`` is the slot the series minted the row for, and rescheduling changes the
	date without touching it, so the two parting company is exactly *this has been moved*.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	created = subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Standup",
		starts=NOW + datetime.timedelta(days=1),
		recurrence="every monday",
	)
	session.flush()

	moved = NOW + datetime.timedelta(days=3)
	subroutine.domain.tasks.update(
		session,
		created,
		starts=moved,
		actor=actor,
		applies_to=subroutine.domain.tasks.THIS_ONE,
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	standups = [
		one
		for one in subroutine.domain.calendars.occasions(session, feed, now=NOW)
		if one.task.title == "Standup"
	]

	assert len(standups) == 2, (
		f"a moved occurrence and the rule it left are two things, and this feed shows "
		f"{len(standups)}"
	)

	assert any(
		one.rule is None and getattr(one.task, one.field) == moved for one in standups
	), (
		"the occurrence was moved and the calendar shows only the grid, so a reader is told "
		"the old date"
	)


def test_a_series_lengthened_from_now_on_is_drawn_once (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1302`, and the half a person actually sees.

	Lengthening a repeating meeting *from now on* moves only ``ends_at``. The slot moved with
	it, ``_is_on_its_grid`` read a row nobody had touched as one somebody had rescheduled, and
	the feed emitted the occurrence as a standalone event **beside** the one the rule already
	draws — with an ``EXDATE`` for a time no expansion of the rule produces, so the exclusion
	removed nothing and **every subscribed client showed the meeting twice**.

	This renders the thing under test rather than inspecting a column: a slot that is wrong by
	a quarter of an hour and a slot that is right look identical in the database until somebody
	expands the rule.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)

	start = NOW + datetime.timedelta(days=1)
	created = subroutine.domain.tasks.create(
		session,
		project=project,
		actor=actor,
		title="Standup",
		starts=start,
		ends=start + datetime.timedelta(minutes=15),
		recurrence="every day",
	)
	session.flush()

	assert created.ends_at is not None
	subroutine.domain.tasks.update(
		session,
		created,
		actor=actor,
		ends=created.ends_at + datetime.timedelta(minutes=15),
		applies_to=subroutine.domain.tasks.FROM_NOW_ON,
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	drawn = subroutine.domain.calendars.occasions(session, feed, now=NOW)
	standups = [one for one in drawn if one.task.title == "Standup"]

	assert len(standups) == 1, (
		f"the meeting is drawn {len(standups)} times: the rule, and the occurrence it was "
		f"wrongly read as having left"
	)

	body = subroutine.domain.icalendar.render(
		drawn, name="Mine", instance_id=uuid.uuid4(), now=NOW
	)

	assert "EXDATE" not in body, (
		f"a slot nothing has left is excluded, which takes a real meeting out of a "
		f"calendar:\n{body}"
	)


def test_a_task_with_both_dates_appears_under_both_and_they_are_told_apart (
	session: sqlalchemy.orm.Session,
) -> None:
	"""§20.4, and the correction `SR#916` makes to it.

	*"A task with both appears twice, which is correct: the day you meant to do it and the day
	it is due are different facts"* — and §20.4 then gives the `UID` as `<task-id>@<instance>`,
	so the two would arrive under **one identity** and a client would drop one or read it as an
	override of the other. The field is part of the identity here.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	_task(
		session, project, owner, title="Both",
		starts=NOW + datetime.timedelta(days=1), due=NOW + datetime.timedelta(days=2),
	)
	session.flush()

	feed, _minted = _feed(session, workspace, owner)
	found = subroutine.domain.calendars.occasions(session, feed, now=NOW)

	assert {one.field for one in found} == {"starts_at", "due_at"}

	rendered = subroutine.domain.icalendar.render(
		found, name="c", instance_id=uuid.uuid4(), now=NOW
	)
	identities = [
		line for line in rendered.split("\r\n") if line.startswith("UID:")
	]

	assert len(identities) == 2 and len(set(identities)) == 2, (
		f"two events arrived under one identity, so a client will drop one: {identities}"
	)


@pytest.mark.parametrize(
	("timezone", "written", "field", "all_day_flag"),
	[
		# A deadline is stored as the last microsecond of its day, so west of Greenwich the
		# UTC instant is already tomorrow.
		("America/Los_Angeles", datetime.time(23, 59, 59, 999999), "due_at", "due_is_all_day"),
		("Pacific/Auckland", datetime.time(23, 59, 59, 999999), "due_at", "due_is_all_day"),
		# A plan is stored as the first, so east of it the UTC instant is still yesterday.
		("Europe/London", datetime.time(0, 0), "starts_at", "starts_is_all_day"),
		("Pacific/Auckland", datetime.time(0, 0), "starts_at", "starts_is_all_day"),
		# The zone the defect cannot be seen in, kept so a fix that simply drops the
		# conversion fails here too rather than passing three cases and looking careful.
		("UTC", datetime.time(0, 0), "starts_at", "starts_is_all_day"),
	],
)
def test_an_all_day_event_lands_on_the_day_its_writer_meant (
	timezone: str, written: datetime.time, field: str, all_day_flag: str
) -> None:
	"""An all-day `DATE` is the writer's day, not the UTC instant's (`SR#1063`).

	**A `DATE` value carries no zone**, so whatever is written is what somebody reads: there
	is no conversion left for a client to get right. That is what makes this the one surface
	where the day has to be correct on the way out, and the one where a wrong day is least
	likely to be questioned.

	Driven per zone rather than once, because the defect is invisible in UTC — which is every
	CI job and every other test in this file.
	"""

	zone = zoneinfo.ZoneInfo(timezone)
	meant = datetime.date(2026, 8, 17)
	stored = datetime.datetime.combine(meant, written, tzinfo=zone).astimezone(datetime.UTC)

	class _Row:
		"""The smallest thing the renderer reads, so this needs no database."""

		id = uuid.UUID("11111111-2222-3333-4444-555555555555")
		title = "Something all day"
		starts_at = None
		due_at = None
		starts_is_all_day = False
		due_is_all_day = False
		ends_at = None
		estimate_minutes = None
		reminder_minutes = None

	setattr(_Row, field, stored)
	setattr(_Row, all_day_flag, True)
	_Row.timezone = timezone  # type: ignore[attr-defined]

	rendered = subroutine.domain.icalendar.render(
		[subroutine.domain.calendars.Occasion(task=_Row(), field=field)],  # type: ignore[arg-type]
		name="Work", instance_id=uuid.uuid4(), now=NOW,
	)

	assert f"DTSTART;VALUE=DATE:{meant:%Y%m%d}" in rendered, (
		f"{timezone}: {field} written for {meant} was published as "
		f"{[line for line in rendered.split(chr(13) + chr(10)) if 'DTSTART' in line]}"
	)

	# **The end is a calendar day later, which is not twenty-four hours later.** RFC 5545
	# makes `DTEND` exclusive, so an all-day event ending on its own date is zero days long;
	# and adding a day to the *instant* gets that wrong on the night the clocks go back,
	# where local midnight plus 24 hours is 23:00 the same evening.
	after = meant + datetime.timedelta(days=1)

	assert f"DTEND;VALUE=DATE:{after:%Y%m%d}" in rendered


def test_an_all_day_event_spans_one_day_across_a_clock_change () -> None:
	"""The two nights a day is not twenty-four hours long (`SR#1063`).

	The zero-length event the `DTEND` rule exists to prevent, reachable only by arithmetic on
	the instant. This is the case that decided the fix resolves the day *once* and adds a
	calendar day to it, rather than converting an instant that has already had 24 hours added.
	"""

	london = zoneinfo.ZoneInfo("Europe/London")

	for meant in (datetime.date(2026, 10, 25), datetime.date(2026, 3, 29)):
		stored = datetime.datetime.combine(
			meant, datetime.time(0, 0), tzinfo=london
		).astimezone(datetime.UTC)

		class _Row:
			"""One all-day plan on a night the clocks move."""

			id = uuid.UUID("11111111-2222-3333-4444-555555555555")
			title = "Something all day"
			starts_at = stored
			due_at = None
			starts_is_all_day = True
			due_is_all_day = False
			ends_at = None
			estimate_minutes = None
			reminder_minutes = None
			timezone = "Europe/London"

		rendered = subroutine.domain.icalendar.render(
			[subroutine.domain.calendars.Occasion(task=_Row(), field="starts_at")],  # type: ignore[arg-type]
			name="Work", instance_id=uuid.uuid4(), now=NOW,
		)

		after = meant + datetime.timedelta(days=1)

		assert f"DTSTART;VALUE=DATE:{meant:%Y%m%d}" in rendered, meant
		assert f"DTEND;VALUE=DATE:{after:%Y%m%d}" in rendered, (
			f"{meant}: the event is zero days long, which some clients hide entirely"
		)


#: Each zone's clock changes as its government publishes them, written here from those rules rather
#: than from the code under test (`SR#1078`): which change, the offsets either side, the yearly
#: rule, the hour the clock reads just before, and the name it takes.
PUBLISHED_CHANGES = {
	"Europe/London": {
		("DAYLIGHT", "+0000", "+0100", "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "010000", "BST"),
		("STANDARD", "+0100", "+0000", "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "020000", "GMT"),
	},
	"America/New_York": {
		("DAYLIGHT", "-0500", "-0400", "FREQ=YEARLY;BYMONTH=3;BYDAY=2SU", "020000", "EDT"),
		("STANDARD", "-0400", "-0500", "FREQ=YEARLY;BYMONTH=11;BYDAY=1SU", "020000", "EST"),
	},
	"Australia/Sydney": {
		("DAYLIGHT", "+1000", "+1100", "FREQ=YEARLY;BYMONTH=10;BYDAY=1SU", "020000", "AEDT"),
		("STANDARD", "+1100", "+1000", "FREQ=YEARLY;BYMONTH=4;BYDAY=1SU", "030000", "AEST"),
	},
}


def _weekly (zone: str | None, **fields: typing.Any) -> typing.Any:
	"""Return a weekly series starting on the Monday before London's clocks go back, at 09:00 local."""

	start = datetime.datetime(2026, 10, 19, 9, 0, tzinfo=zoneinfo.ZoneInfo(zone or "UTC"))

	class _Series:
		"""The smallest template the renderer reads, so this needs no database."""

		id = uuid.UUID("11111111-2222-3333-4444-555555555555")
		title = "Standup"
		starts_at = start.astimezone(datetime.UTC)
		due_at = None
		starts_is_all_day = False
		due_is_all_day = False
		ends_at = None
		estimate_minutes = None
		reminder_minutes = None
		timezone = zone

	for name, value in fields.items():
		setattr(_Series, name, value)

	return _Series()


def _rendered (
	series: typing.Any, *, rule: str | None = "FREQ=WEEKLY", **occasion: typing.Any
) -> str:
	"""Render one series as a feed would, weekly unless ``rule`` says otherwise, or one event where
	it is ``None`` - with ``now`` before the clocks go back."""

	return subroutine.domain.icalendar.render(
		[
			subroutine.domain.calendars.Occasion(
				task=series, field="starts_at", rule=rule, **occasion
			)
		],
		name="Work",
		instance_id=uuid.uuid4(),
		now=datetime.datetime(2026, 9, 27, 12, 0, tzinfo=datetime.UTC),
	)


def _observances (rendered: str) -> set[tuple[str, str, str, str, str, str]]:
	"""Return each change a ``VTIMEZONE`` describes, in :data:`PUBLISHED_CHANGES`'s shape."""

	unfolded = rendered.replace("\r\n ", "")
	found: set[tuple[str, str, str, str, str, str]] = set()

	for kind in ("DAYLIGHT", "STANDARD"):
		for block in unfolded.split(f"BEGIN:{kind}\r\n")[1:]:
			said = dict(
				line.split(":", 1) for line in block.split(f"END:{kind}")[0].split("\r\n") if line
			)
			found.add(
				(
					kind,
					said["TZOFFSETFROM"],
					said["TZOFFSETTO"],
					said.get("RRULE", ""),
					said["DTSTART"].partition("T")[2],
					said.get("TZNAME", ""),
				)
			)

	return found


@pytest.mark.parametrize("zone", sorted(PUBLISHED_CHANGES))
def test_a_timed_repeat_keeps_its_hour_on_both_sides_of_a_clock_change (zone: str) -> None:
	"""`SR#1078`: a weekly 09:00 in London was 08:00 on a subscriber's calendar after 25 October.

	Every date went out in UTC, which is right for one instant and wrong for a rule: *every Monday
	at nine where I am* has no spelling in UTC, so the ``RRULE`` repeated at a fixed UTC hour.
	Simon's decision of 2026-08-22 is that a scheduled time is wall-clock time in the setter's
	zone, so the start is written on that zone's clock and the zone's changes are described
	beside it - **held here against the published rules**, not against what the code derived.
	"""

	rendered = _rendered(_weekly(zone))

	assert f"DTSTART;TZID={zone}:20261019T090000" in rendered, rendered
	assert rendered.index("BEGIN:VTIMEZONE") < rendered.index("BEGIN:VEVENT"), (
		"the zone is described after the event that names it"
	)
	assert f"TZID:{zone}\r\n" in rendered, rendered
	assert _observances(rendered) == PUBLISHED_CHANGES[zone], rendered

	block = "\n".join(
		line
		for line in rendered.split("BEGIN:VEVENT")[1].split("\r\n")
		if line.startswith(("DTSTART", "RRULE"))
	)
	drawn = list(dateutil.rrule.rrulestr(block, forceset=True))[:3]

	assert [one.astimezone(zoneinfo.ZoneInfo(zone)).hour for one in drawn] == [9, 9, 9], drawn


def test_the_calendar_and_the_server_put_each_occurrence_at_the_same_moment () -> None:
	"""`SR#1078`: the feed names the zone :func:`subroutine.domain.tasks.materialise` mints in.

	The two are expanded by different code - a subscriber's calendar reads the feed, and the agenda
	is minted by the server - so what keeps them together is that both read the rule on one
	zone's clock. Compared across the change, where a disagreement would be an hour.
	"""

	series = _weekly("Europe/London")
	rendered = _rendered(series)
	block = "\n".join(
		line
		for line in rendered.split("BEGIN:VEVENT")[1].split("\r\n")
		if line.startswith(("DTSTART", "RRULE"))
	)
	calendar = [
		one.astimezone(datetime.UTC) for one in list(dateutil.rrule.rrulestr(block, forceset=True))[:4]
	]
	server = subroutine.domain.recurrence.occurrences(
		"FREQ=WEEKLY", start=series.starts_at, timezone=series.timezone, limit=4
	)

	assert calendar == server


@pytest.mark.parametrize("zone", [None, "UTC", "Africa/Abidjan"])
def test_a_repeat_at_utc_s_own_offset_is_still_written_in_utc (zone: str | None) -> None:
	"""A zone at offset zero has UTC's days as well as its hours, so nothing about it changes.

	**Every series a feed carried before `SR#1078` in the zone the server falls back to reads
	exactly as it did**, and a zone nobody set is that fallback, UTC, as it is for the occurrences
	the server mints. A zone at another offset is on its own clock, whether or not it has summer
	time (`SR#3749`).
	"""

	rendered = _rendered(_weekly(zone))
	hour = datetime.datetime(2026, 10, 19, 9, 0, tzinfo=zoneinfo.ZoneInfo(zone or "UTC"))

	assert f"DTSTART:{hour.astimezone(datetime.UTC):%Y%m%dT%H%M%SZ}" in rendered, rendered
	assert "VTIMEZONE" not in rendered and "TZID" not in rendered, rendered


@pytest.mark.parametrize(
	("zone", "hour", "offset", "rule"),
	[
		("Asia/Tokyo", 8, "+0900", "FREQ=WEEKLY;BYDAY=MO"),
		("Asia/Kolkata", 5, "+0530", "FREQ=WEEKLY;BYDAY=MO"),
		("America/Phoenix", 18, "-0700", "FREQ=WEEKLY;BYDAY=MO"),
		("Asia/Tokyo", 8, "+0900", "FREQ=MONTHLY;BYMONTHDAY=19"),
	],
	ids=["Tokyo weekly", "Kolkata weekly", "Phoenix weekly", "Tokyo monthly"],
)
def test_a_repeat_in_a_zone_without_summer_time_keeps_its_day (
	zone: str, hour: int, offset: str, rule: str
) -> None:
	"""`SR#3749`: every Monday at 08:00 in Tokyo was every Tuesday on a subscriber's calendar.

	It was written in UTC, where 08:00 on a Monday in Tokyo is 23:00 on the Sunday, so a rule
	naming Monday expanded on UTC's Mondays, a day late, and a month's 19th on its 20th. A zone whose
	clock never changes is on its own clock now, described with the one observance RFC 5545 asks of
	every ``VTIMEZONE``, at its only offset - and held against what the server mints.
	"""

	start = datetime.datetime(2026, 10, 19, hour, 0, tzinfo=zoneinfo.ZoneInfo(zone))
	series = _weekly(zone, starts_at=start.astimezone(datetime.UTC))
	rendered = _rendered(series, rule=rule)

	assert f"DTSTART;TZID={zone}:20261019T{hour:02d}0000" in rendered, rendered
	assert {observance[:3] for observance in _observances(rendered)} == {
		("STANDARD", offset, offset)
	}, rendered

	block = "\n".join(
		line
		for line in rendered.split("BEGIN:VEVENT")[1].split("\r\n")
		if line.startswith(("DTSTART", "RRULE"))
	)
	calendar = [
		one.astimezone(datetime.UTC) for one in list(dateutil.rrule.rrulestr(block, forceset=True))[:3]
	]
	server = subroutine.domain.recurrence.occurrences(
		rule, start=series.starts_at, timezone=zone, limit=3
	)

	assert calendar == server, (calendar, server)


@pytest.mark.parametrize("zone", ["Asia/Kolkata", "Asia/Tokyo"])
def test_an_old_repeat_in_a_zone_without_summer_time_is_written_the_same_at_each_poll (
	zone: str,
) -> None:
	"""`SR#3942`, L-10 of the cold review of 2026-09-28: the feed never answered 304.

	A zone whose clock never changes is written as one observance from the start of the years the
	feed reads it over, and for a repeat older than those years that start was *now* less them, to
	the minute: its ``DTSTART`` moved with every poll, and so did the ``ETag``. **From the first of
	January of that year**, so two polls a quarter of an hour apart are one feed.
	"""

	begun = datetime.datetime(2016, 3, 7, 9, 0, tzinfo=zoneinfo.ZoneInfo(zone))
	series = _weekly(zone, starts_at=begun.astimezone(datetime.UTC))
	identity = uuid.uuid4()
	polls = [
		subroutine.domain.icalendar.render(
			[subroutine.domain.calendars.Occasion(task=series, field="starts_at", rule="FREQ=WEEKLY")],
			name="Work",
			instance_id=identity,
			now=datetime.datetime(2026, 9, 27, 12, minute, tzinfo=datetime.UTC),
		)
		for minute in (0, 15)
	]

	assert subroutine.api.calendars._etag(polls[0]) == subroutine.api.calendars._etag(polls[1]), (
		polls
	)


@pytest.mark.parametrize("year", [1, 9995])
def test_a_repeat_at_either_end_of_the_calendar_leaves_the_feed_whole (year: int) -> None:
	"""`SR#3750`: one repeat dated in year 1 or 9995 made the whole feed answer 500.

	Its zone was read from a year before its start to at least eight years after, which runs off
	one end of the calendar or the other, so describing it overflowed and took every other item in
	the feed with it. It is read over the years a reader looks at now, and the date is written
	with four digits (`SR#3788`).
	"""

	london = zoneinfo.ZoneInfo("Europe/London")
	edge = _weekly(
		"Europe/London",
		starts_at=datetime.datetime(year, 3, 1, 9, 0, tzinfo=london).astimezone(datetime.UTC),
	)
	rendered = subroutine.domain.icalendar.render(
		[
			subroutine.domain.calendars.Occasion(task=edge, field="starts_at", rule="FREQ=WEEKLY"),
			subroutine.domain.calendars.Occasion(task=_weekly(None, title="Dentist"), field="starts_at"),
		],
		name="Work",
		instance_id=uuid.uuid4(),
		now=datetime.datetime(2026, 9, 27, 12, 0, tzinfo=datetime.UTC),
	)

	assert f"DTSTART;TZID=Europe/London:{year:04d}0301T090000" in rendered, rendered
	assert rendered.count("BEGIN:VEVENT") == 2 and "Dentist" in rendered, rendered


def test_a_repeat_begun_long_ago_reads_its_zone_only_near_now (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3750`: a repeat begun in year 2 had its zone read every day since - 0.7 s a request.

	A client draws the occurrences near now, so the zone is read over much the same years whenever
	the series began: here no more than twice as often as for one that begins this autumn.
	"""

	read: list[int] = []
	reading = subroutine.domain.icalendar._reading

	def counted (zone: datetime.tzinfo, seconds: int) -> tuple[datetime.timedelta, bool, str]:
		"""Count one reading of a zone's clock, and take it."""

		read.append(seconds)

		return reading(zone, seconds)

	monkeypatch.setattr(subroutine.domain.icalendar, "_reading", counted)
	london = zoneinfo.ZoneInfo("Europe/London")
	begun = datetime.datetime(2, 3, 1, 9, 0, tzinfo=london).astimezone(datetime.UTC)

	_rendered(_weekly("Europe/London", starts_at=begun))
	long_ago = len(read)
	read.clear()
	_rendered(_weekly("Europe/London"))

	assert long_ago <= 2 * len(read), f"year 2 read the zone {long_ago} times, this autumn {len(read)}"


def test_a_date_before_the_year_1000_is_written_with_four_digits () -> None:
	"""`SR#3788`: ``%Y`` is not padded here, so year 206 went out as ``206`` and nobody can read it.

	A mistyped year is enough to put one in a feed, since the API takes it.
	"""

	timed = _weekly(None, starts_at=datetime.datetime(206, 3, 1, 9, 0, tzinfo=datetime.UTC))
	whole = _weekly(
		None,
		starts_at=datetime.datetime(999, 1, 1, 0, 0, tzinfo=datetime.UTC),
		starts_is_all_day=True,
	)

	assert "DTSTART:02060301T090000Z" in _rendered(timed, rule=None)
	assert "DTSTART;VALUE=DATE:09990101" in _rendered(whole, rule=None)


def test_a_repeat_s_end_and_its_exclusions_are_on_the_same_clock_as_its_start () -> None:
	"""RFC 5545 wants an ``EXDATE`` of ``DTSTART``'s own type, or it excludes nothing (`SR#1248`).

	An exclusion left in UTC beside a start on London's clock names 08:00 on a day whose slot is
	09:00 once the clocks have gone back, and matches no occurrence at all.
	"""

	london = zoneinfo.ZoneInfo("Europe/London")
	skipped = datetime.datetime(2026, 11, 2, 9, 0, tzinfo=london).astimezone(datetime.UTC)
	rendered = _rendered(_weekly("Europe/London", estimate_minutes=30), emptied=(skipped,))

	assert "DTEND;TZID=Europe/London:20261019T093000" in rendered, rendered
	assert "EXDATE;TZID=Europe/London:20261102T090000" in rendered, rendered

	block = "\n".join(
		line
		for line in rendered.split("BEGIN:VEVENT")[1].split("\r\n")
		if line.startswith(("DTSTART", "RRULE", "EXDATE"))
	)
	drawn = [one.astimezone(datetime.UTC) for one in list(dateutil.rrule.rrulestr(block, forceset=True))[:3]]

	assert skipped not in drawn and len(drawn) == 3, drawn


def test_a_zone_that_keeps_no_yearly_pattern_is_described_date_by_date () -> None:
	"""Where no one rule names a zone's changes, they are listed, each at the offsets it changes.

	Israel's clocks go forward on the Friday before the last Sunday of March - the fourth Friday
	in some years and the fifth in others - so no rule of the shape calendars write names it, and
	its dates are listed; its autumn change is the last Sunday of October, and has one. Every date
	written is checked against the zone itself, an hour either side of it.
	"""

	zone = zoneinfo.ZoneInfo("Asia/Jerusalem")
	rendered = _rendered(_weekly("Asia/Jerusalem"))
	unfolded = rendered.replace("\r\n ", "")
	listed = 0

	assert "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU" in unfolded, unfolded
	assert "RDATE:" in unfolded and "BYMONTH=3" not in unfolded, unfolded

	for kind in ("DAYLIGHT", "STANDARD"):
		for block in unfolded.split(f"BEGIN:{kind}\r\n")[1:]:
			said = dict(
				line.split(":", 1) for line in block.split(f"END:{kind}")[0].split("\r\n") if line
			)
			before = _parsed_offset(said["TZOFFSETFROM"])
			after = _parsed_offset(said["TZOFFSETTO"])
			hour = datetime.timedelta(hours=1)

			for wall in filter(None, [said["DTSTART"], *said.get("RDATE", "").split(",")]):
				onset = datetime.datetime.strptime(wall, "%Y%m%dT%H%M%S").replace(
					tzinfo=datetime.UTC
				) - before

				assert (onset - hour).astimezone(zone).utcoffset() == before, wall
				assert (onset + hour).astimezone(zone).utcoffset() == after, wall

				listed += 1

	assert listed > 8, f"only {listed} changes described:\n{unfolded}"


def test_a_zone_that_stops_changing_its_clocks_is_given_no_rule_that_goes_on () -> None:
	"""A rule read off the years a zone changed must not outlive them (`SR#1078`).

	Three autumns of London's change are the last Sunday of October at 02:00, and read to the end
	of the last of them that is the rule. Read to 2030 with nothing after 2027, the zone stopped,
	and a rule would tell a calendar it had gone on - so the dates are listed instead.
	"""

	autumns = [
		subroutine.domain.icalendar._Change(
			onset=datetime.datetime(year, 10, day, 1, 0, tzinfo=datetime.UTC),
			before=datetime.timedelta(hours=1),
			after=datetime.timedelta(0),
			daylight=False,
			name="GMT",
		)
		for year, day in ((2025, 26), (2026, 25), (2027, 31))
	]

	assert subroutine.domain.icalendar._yearly(
		autumns, until=datetime.datetime(2027, 12, 31, tzinfo=datetime.UTC)
	) == "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU"
	assert subroutine.domain.icalendar._yearly(
		autumns, until=datetime.datetime(2030, 12, 31, tzinfo=datetime.UTC)
	) is None


def _parsed_offset (said: str) -> datetime.timedelta:
	"""Read an RFC 5545 offset - ``+0100`` - back into a duration."""

	sign = -1 if said.startswith("-") else 1

	return sign * datetime.timedelta(hours=int(said[1:3]), minutes=int(said[3:5]))


def test_the_rendered_document_is_what_a_calendar_will_accept () -> None:
	"""The format's three sharp edges, driven rather than reasoned about.

	Lines end `CRLF`; a line over 75 **octets** is folded rather than truncated; and four
	characters are escaped inside a text value. Getting any of them wrong produces a file most
	clients open and one client rejects, which is the worst way to find out.
	"""

	class _Row:
		"""The smallest thing the renderer reads, so this needs no database."""

		id = uuid.UUID("11111111-2222-3333-4444-555555555555")
		title = "Standup — with a comma, a semicolon; and a title long enough to fold"
		starts_at = datetime.datetime(2026, 8, 21, 14, 0, tzinfo=datetime.UTC)
		due_at = None
		starts_is_all_day = False
		due_is_all_day = False
		ends_at = None
		estimate_minutes = 60
		reminder_minutes = None

	rendered = subroutine.domain.icalendar.render(
		[subroutine.domain.calendars.Occasion(task=_Row(), field="starts_at")],  # type: ignore[arg-type]
		name="Work", instance_id=uuid.uuid4(), now=NOW,
	)

	assert rendered.endswith("\r\n"), "the last line is unterminated, which is malformed"
	assert "\n" not in rendered.replace("\r\n", ""), "a bare LF survived"

	for line in rendered.split("\r\n"):
		assert len(line.encode("utf-8")) <= subroutine.domain.icalendar.FOLD_AT, (
			f"an unfolded line of {len(line.encode('utf-8'))} octets: {line!r}"
		)

	assert "\\," in rendered and "\\;" in rendered, "a text value went out unescaped"
	assert "—" in rendered, "an em dash was mangled, so folding split a character in half"

	# **The span, which is `SR#576` arriving** — `starts_at` plus `estimate_minutes` is an hour
	# of somebody's day rather than an instant, and this feed is the first thing to read the
	# pair as one (decision `SR#972` §2).
	assert "DTSTART:20260821T140000Z" in rendered
	assert "DTEND:20260821T150000Z" in rendered


def test_a_span_of_whole_days_is_one_banner_across_all_of_them () -> None:
	"""A fortnight booked off is fifteen dates, not one — `SR#576`, decision `SR#1235`.

	**The case that made the field necessary.** Until it existed the all-day branch wrote
	``DTEND = DTSTART + 1 day`` unconditionally and consulted no other column, so a holiday from
	the 14th to the 28th rendered as a single day. Nothing was wrong-looking about the file: it
	was a valid all-day event, on the right date, of the wrong length.

	**`VALUE=DATE` is deliberate and is not an implementation detail.** It is what every client
	draws as a banner across the top of those days rather than as a block covering their hours,
	which is what somebody means by *I am away that fortnight* — and it is why an end that is a
	whole day cannot be expressed as a number of minutes.

	**And `DTEND` is exclusive**, so the last day it names is the 29th. An end on its own last
	date would stop a day early, which is the same off-by-one the single-day rule already
	carries a comment about.
	"""

	london = zoneinfo.ZoneInfo("Europe/London")

	def _stored (day: datetime.date, at: datetime.time) -> datetime.datetime:
		"""Return the instant a whole-day edge is kept as, in the writer's zone."""

		return datetime.datetime.combine(day, at, tzinfo=london).astimezone(datetime.UTC)

	class _Row:
		"""A fortnight off, stored the way the service stores one."""

		id = uuid.UUID("77777777-8888-9999-aaaa-bbbbbbbbbbbb")
		title = "Away"
		starts_at = _stored(datetime.date(2026, 8, 14), datetime.time(0, 0))
		# **The last microsecond of its day**, which is the boundary a whole-day end is given —
		# the same one a deadline gets, because a holiday ending on the 28th is over when the
		# 28th is rather than as it begins.
		ends_at = _stored(datetime.date(2026, 8, 28), datetime.time(23, 59, 59, 999999))
		due_at = None
		starts_is_all_day = True
		due_is_all_day = False
		estimate_minutes = None
		reminder_minutes = None
		timezone = "Europe/London"

	rendered = subroutine.domain.icalendar.render(
		[subroutine.domain.calendars.Occasion(task=_Row(), field="starts_at")],  # type: ignore[arg-type]
		name="Work", instance_id=uuid.uuid4(), now=NOW,
	)

	assert "DTSTART;VALUE=DATE:20260814" in rendered
	assert "DTEND;VALUE=DATE:20260829" in rendered, (
		"a fortnight off is not one day, and DTEND is the day after the last one"
	)


def test_an_end_is_read_before_an_estimate_and_an_estimate_is_still_read () -> None:
	"""Both, in one test, because the fallback is the half that is easy to delete — `SR#1235`.

	**The precedence is a decision rather than an accident.** ``ends_at`` is what somebody said
	the span *is*; ``estimate_minutes`` is how long the work takes, which is a different claim —
	a two-hour meeting costs two hours whether or not anybody works during it. So an explicit
	end wins.

	**And the estimate stays**, which is the part worth a guard: quick capture cannot set an end
	(decision `SR#1235` §5), so ``Dentist at 2pm ~1h`` still arrives as a start and an estimate.
	Dropping the fallback while calling it a cleanup would take the length off every appointment
	ever captured, and every one of them would still render — as a valid event of no duration.
	"""

	def _rendered (ends: datetime.datetime | None, minutes: int | None) -> str:
		"""Return the document one timed task produces."""

		class _Row:
			"""An appointment at two o'clock."""

			id = uuid.UUID("cccccccc-dddd-eeee-ffff-000000000000")
			title = "Dentist"
			starts_at = datetime.datetime(2026, 8, 21, 14, 0, tzinfo=datetime.UTC)
			ends_at = ends
			due_at = None
			starts_is_all_day = False
			due_is_all_day = False
			estimate_minutes = minutes
			reminder_minutes = None
			timezone = "UTC"

		return subroutine.domain.icalendar.render(
			[subroutine.domain.calendars.Occasion(task=_Row(), field="starts_at")],  # type: ignore[arg-type]
			name="Work", instance_id=uuid.uuid4(), now=NOW,
		)

	both = _rendered(datetime.datetime(2026, 8, 21, 17, 0, tzinfo=datetime.UTC), 60)

	assert "DTEND:20260821T170000Z" in both, "the end somebody gave lost to a guess at effort"
	assert "DTEND:20260821T150000Z" not in both

	assert "DTEND:20260821T150000Z" in _rendered(None, 60), (
		"an appointment captured as 'at 2pm ~1h' has lost its length"
	)

	# **Neither, which must be no `DTEND` rather than an invented one** — the length of this is
	# genuinely unknown, and RFC 5545 has a way to say so.
	assert "DTEND" not in _rendered(None, None)


def test_the_feed_endpoint_serves_a_calendar_and_revalidates (
	session: sqlalchemy.orm.Session, wall_clock: datetime.datetime,
) -> None:
	"""The whole round trip over HTTP, driven rather than reasoned about — `SR#916`.

	**The conditional half is the one worth having.** A validator that is present and never
	matches is `SR#914` exactly: correct-looking, always a miss, and indistinguishable from one
	that works — which is what a tag over the whole body would be here, because every event
	carries the moment the document was built.
	"""

	world = test_api_tasks._world(session)
	project = _project(session, world.workspace)
	_task(session, project, world.user, title="Dentist", starts=NOW + datetime.timedelta(days=1))
	feed, minted = subroutine.domain.calendars.create(
		session,
		subroutine.domain.authentication.Principal(user=world.user),
		workspace_id=world.workspace.id,
		title="Mine",
	)
	session.flush()

	prefix, secret = typing.cast(
		tuple[str, str],
		subroutine.auth.parse_token(
			minted.value.get_secret_value(), kind=subroutine.auth.CALENDAR_KIND
		),
	)
	address = f"/v1/calendars/{prefix}/{secret}.ics"

	answered = api_support.call(world.application, "GET", address)

	assert answered.status_code == 200, answered.text
	assert answered.headers["content-type"].startswith("text/calendar")
	assert answered.headers["cache-control"] == subroutine.api.calendars.CACHE_CONTROL
	assert "Dentist" in answered.text
	assert "BEGIN:VCALENDAR" in answered.text

	tag = answered.headers["etag"]

	# **Weak, and said to vary** (`SR#2630`): the feed is compressed on the way out for a caller
	# that takes gzip, so one tag names two sets of bytes and may only promise the same calendar.
	assert tag.startswith('W/"'), f"the feed's tag {tag} is strong, and one of its encodings breaks it"
	assert "accept-encoding" in answered.headers.get("vary", "").lower()

	# **The claim that the tag ignores `DTSTAMP` is asserted on `_etag` directly**, and that is
	# not belt-and-braces — it is the only place it *can* be asserted. Two requests in one test
	# land in the same second, so the round trip below succeeds whether or not the timestamp is
	# excluded: the mutation putting `DTSTAMP` back into the hash **survived** the HTTP half
	# and was caught by nothing until this went in. A test that passes because of when it ran
	# is `SR#737`'s shape, arriving from the other side.
	stamped = "BEGIN:VEVENT\r\nDTSTAMP:{}\r\nSUMMARY:x\r\nEND:VEVENT\r\n"

	assert subroutine.api.calendars._etag(
		stamped.format("20260817T090000Z")
	) == subroutine.api.calendars._etag(stamped.format("20260818T113000Z")), (
		"the validator moves when only the generation time did, so every poll is a miss and "
		"the revalidation is correct, useless and indistinguishable from one that works"
	)

	# **Asked twice**, because the tag has to survive a second render — and a `DTSTAMP` inside
	# it would not, which is the whole reason `_etag` is a function rather than a hash.
	again = api_support.call(
		world.application, "GET", address, headers={"if-none-match": tag}
	)

	assert again.status_code == 304, again.text
	assert again.headers["etag"] == tag
	assert "accept-encoding" in again.headers.get("vary", "").lower(), "the 304 does not say it varies"

	# **Every entry is read, weak or not** (`SR#2630`): a client holding two copies names both, and
	# this compared the first and ignored the rest.
	listed = api_support.call(
		world.application, "GET", address,
		headers={"if-none-match": f'"something-older", {tag.removeprefix("W/")}'},
	)

	assert listed.status_code == 304, "the current tag, second in a list, was not recognised"

	# And a change moves it, or the tag is a constant and every poll is a false 304.
	_task(session, project, world.user, title="Standup", starts=NOW + datetime.timedelta(days=2))
	session.flush()

	moved = api_support.call(
		world.application, "GET", address, headers={"if-none-match": tag}
	)

	assert moved.status_code == 200, "a changed calendar answered as unchanged"
	assert moved.headers["etag"] != tag

	# The poll was recorded, which is what makes a stale feed noticeable (§20.3).
	#
	# **Refreshed first**, because the request ran in its own session: `api_support.factory_for`
	# shares the test's *connection* rather than its identity map, so the object here holds
	# what it was loaded with and would report `None` however many polls had landed.
	session.refresh(feed)

	assert feed.last_polled_at is not None


def test_a_feed_title_is_measured_against_its_column (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1555`. These two mint credentials and were the two that skipped `text.fit`.

	``domain.text.fit`` is this project's answer to *SQLite ignores VARCHAR length and
	PostgreSQL enforces it*, and its module docstring says so. Thirteen call sites used it;
	these did not — so a 600-character title was **201 on SQLite and 500 on PostgreSQL**, where
	the six other title-bearing endpoints answered 413 on both.

	**The 500 is the smaller half.** The row SQLite accepted could not be copied to PostgreSQL,
	so a single over-long title stranded ``db copy`` — the upgrade path ``docs/hosting.md``
	recommends — with a refusal naming no table, no column and no row. On the terminal the
	message actively misdirected: *"local could not be read: value too long for type character
	varying(128) — check that the database is reachable, and check 'database_url'."*

	**Both bad values, because they are one defect.** A control character reached the same
	column by the same route, and is refused by the same call now.
	"""

	world = test_api_tasks._world(session, instance={"calendars_enabled": True})

	over_long = "x" * 600
	control = f"a title with {chr(0)} in it"

	for value, why in ((over_long, "600 characters"), (control, "a NUL")):
		refused = world.call("POST", "/v1/calendars", json={"title": value})

		assert refused.status_code in (413, 422), (
			f"a title of {why} was answered {refused.status_code}, which on PostgreSQL is an "
			f"unhandled DataError and on SQLite is a row that cannot be copied to one: "
			f"{refused.text}"
		)
		assert refused.json()["errors"][0]["field"] == "title"

	accepted = world.call("POST", "/v1/calendars", json={"title": "An ordinary one"})

	assert accepted.status_code == 201, (
		f"the refusals above have to be about the title rather than about the request: "
		f"{accepted.text}"
	)


def test_an_address_naming_no_feed_and_a_disabled_instance_look_alike (
	session: sqlalchemy.orm.Session,
) -> None:
	"""§20.6's kill switch, and why it is a 404 rather than a refusal that explains itself.

	An operator who has turned feeds off has said they do not want them served. A refusal
	reading *calendars are disabled here* would confirm to whoever holds a leaked URL that it
	named something real — so the switch and a wrong address are deliberately the same answer.
	"""

	world = test_api_tasks._world(session)
	_feed_row, minted = subroutine.domain.calendars.create(
		session,
		subroutine.domain.authentication.Principal(user=world.user),
		workspace_id=world.workspace.id,
		title="Mine",
	)
	session.flush()

	prefix, secret = typing.cast(
		tuple[str, str],
		subroutine.auth.parse_token(
			minted.value.get_secret_value(), kind=subroutine.auth.CALENDAR_KIND
		),
	)
	address = f"/v1/calendars/{prefix}/{secret}.ics"

	assert api_support.call(world.application, "GET", address).status_code == 200

	off = test_api_tasks._world(session, instance={"calendars_enabled": False})
	refused = api_support.call(off.application, "GET", address)
	nowhere = api_support.call(
		off.application, "GET", "/v1/calendars/00000000/nothing.ics"
	)

	assert refused.status_code == 404
	assert nowhere.status_code == 404

	# **Compared on what the refusal *says*, not on the whole document.** A problem document
	# also carries `request_id` and the address that was asked for, which differ by
	# construction — so comparing bodies would fail whatever the wording, and a test that
	# cannot pass is no better than one that cannot fail.
	told = ("type", "title", "status", "code", "detail")

	assert {key: refused.json().get(key) for key in told} == {
		key: nowhere.json().get(key) for key in told
	}, (
		"a disabled instance answers differently from one where the address names nothing, "
		"which tells whoever holds a leaked URL that it was real"
	)


def test_turning_calendar_feeds_off_refuses_to_mint_one_and_still_lets_one_be_ended (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1068`, cold review `SR#1062`'s M-2 — and Simon's decision of 2026-08-22.

	``calendars_enabled`` was read on the feed route alone, so an operator who had turned feeds
	off could still be handed a URL that answered 404 for ever. `docs/connecting.md` told that
	person *"if the command is refused outright, feeds may be turned off on that instance"* —
	naming a symptom that could not occur.

	**It is a kill switch for the feature, not only for serving**, so minting is refused. And
	the two exceptions are the decision rather than an oversight:

	* **Revoking keeps working**, because turning something off must never be a way to trap a
	  live credential. An operator who disables feeds *because* one leaked would otherwise be
	  unable to end it.
	* **Listing keeps working**, one step back from that: you cannot revoke what you cannot see,
	  and a listing discloses nothing to somebody who already owns the instance.

	**Reset counts as minting**, which is the half easiest to miss: it hands back a new working
	URL exactly as creating does, and it is not how you stop a feed — that is revoking, which is
	why the pair sit on opposite sides here.
	"""

	off = test_api_tasks._world(session, instance={"calendars_enabled": False})
	on = test_api_tasks._world(session, instance={"calendars_enabled": True})

	made = on.call("POST", "/v1/calendars", json={"title": "Mine"})
	assert made.status_code == 201, made.json()

	feed = made.json()["id"]

	refused = off.call("POST", "/v1/calendars", json={"title": "Another"})

	assert refused.status_code == 403, refused.json()
	assert "turned off" in refused.json()["detail"]

	# The half that reads as an ending and is not: a new URL, from the same switch's far side.
	reset = off.call("POST", f"/v1/calendars/{feed}/reset")

	assert reset.status_code == 403, reset.json()

	assert off.call("GET", "/v1/calendars").status_code == 200, (
		"a feed nobody can list is a feed nobody can revoke"
	)
	assert off.call("DELETE", f"/v1/calendars/{feed}").status_code in (200, 204), (
		"turning the feature off must not trap a credential that is already in the world"
	)


def test_a_feed_can_be_made_listed_reset_and_revoked_over_http (
	session: sqlalchemy.orm.Session, wall_clock: datetime.datetime,
) -> None:
	"""§20.3's four verbs, driven end to end against the URL each one produces.

	**Every claim is checked by fetching the address**, never by reading a column. Whether a
	reset really stopped the old URL and whether the new one really works are the two facts
	the whole feature rests on, and both are answerable only by asking.
	"""

	world = test_api_tasks._world(session, instance={"public_url": "https://example.test"})
	project = _project(session, world.workspace)
	_task(session, project, world.user, title="Dentist", starts=NOW + datetime.timedelta(days=1))
	session.flush()

	headers = {"authorization": f"Bearer {world.secret}"}
	made = api_support.call(
		world.application,
		"POST",
		"/v1/calendars",
		json={"title": "My work", "project": project.key},
		headers=headers,
	)

	assert made.status_code == 201, made.text

	first = made.json()["url"]

	assert first.startswith("https://example.test/v1/calendars/"), first
	assert first.endswith(".ics")
	assert made.json()["project_key"] is not None, "the project is reported as an address"

	path = first.removeprefix("https://example.test")

	assert "Dentist" in api_support.call(world.application, "GET", path).text

	# **The listing never carries the secret**, and that is asserted against the whole body
	# rather than against a field: a URL leaking through some *other* key is exactly the
	# mistake a field-by-field check cannot see.
	listed = api_support.call(world.application, "GET", "/v1/calendars", headers=headers)

	assert listed.status_code == 200, listed.text
	assert [row["prefix"] for row in listed.json()["items"]] == [made.json()["prefix"]]
	assert first not in listed.text, "a listing gave back the address"

	again = api_support.call(
		world.application,
		"POST",
		f"/v1/calendars/{made.json()['prefix']}/reset",
		headers=headers,
	)

	assert again.status_code == 200, again.text

	second = again.json()["url"]

	assert second != first
	assert api_support.call(world.application, "GET", path).status_code == 404
	assert api_support.call(
		world.application, "GET", second.removeprefix("https://example.test")
	).status_code == 200

	# **A reset replaces the whole credential, so the reference moves with it.** That is worth
	# asserting rather than discovering: it is one minting path rather than two, and the `id`
	# is what stays stable — which is why both address a feed.
	assert again.json()["prefix"] != made.json()["prefix"]
	assert again.json()["id"] == made.json()["id"]

	stopped = api_support.call(
		world.application, "DELETE", f"/v1/calendars/{again.json()['prefix']}", headers=headers
	)

	assert stopped.status_code == 200, stopped.text
	assert stopped.json()["revoked_at"] is not None
	assert stopped.json()["usable"] is False
	assert api_support.call(
		world.application, "GET", second.removeprefix("https://example.test")
	).status_code == 404

	# **Revoked feeds leave the listing and can still be named**, which is what makes revoking
	# twice say *already stopped* rather than *no such thing*.
	assert api_support.call(
		world.application, "GET", "/v1/calendars", headers=headers
	).json()["items"] == []
	assert api_support.call(
		world.application,
		"GET",
		"/v1/calendars?include_revoked=true",
		headers=headers,
	).json()["items"] != []


def test_a_feed_cannot_be_made_for_somebody_else (
	session: sqlalchemy.orm.Session,
) -> None:
	"""There is no owner field, so the escalation `SR#829` found cannot be expressed.

	A feed renders with its **owner's** sight, so one minted for another person would be their
	work handed to whoever asked — and unlike a sign-in link there is no session to end and
	nothing to audit afterwards.

	**Driven rather than asserted about the model**, because a request model with no such field
	and a handler that quietly ignored one look identical from the outside. What proves it is
	the request being refused by name.
	"""

	world = test_api_tasks._world(session)
	headers = {"authorization": f"Bearer {world.secret}"}
	refused = api_support.call(
		world.application,
		"POST",
		"/v1/calendars",
		json={"title": "Theirs", "owner": "someone-else"},
		headers=headers,
	)

	assert refused.status_code == 422, refused.text
	assert refused.json()["code"] == "unknown_field"
	assert "owner" in refused.text

	made = api_support.call(
		world.application, "POST", "/v1/calendars", json={"title": "Mine"}, headers=headers
	)

	assert made.status_code == 201, made.text

	feed = session.get(
		subroutine.db.models.identity.CalendarFeed, uuid.UUID(made.json()["id"])
	)

	assert feed is not None
	assert feed.owner_id == world.user.id


def test_feeds_follow_tokens_for_everybody_else (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#4566`, decision `#4524` as revised on 2026-10-09: an administrator lists and revokes.

	§20.6 called an inventory of somebody's feeds the map that makes one worth stealing, and offered
	nobody another person's - a superuser included, where ``GET /v1/tokens`` showed them everything.
	That never held against somebody who can sign in as anybody, so feeds follow tokens: **a
	superuser sees whose each is and may revoke it**, and never gives it a new address, which would
	hand back a secret reading with its owner's sight. **Anybody else sees none of them**, and acting
	on one is absent rather than forbidden, which is ``tokens.mine``'s rule.
	"""

	world = test_api_tasks._world(session)
	headers = {"authorization": f"Bearer {world.secret}"}
	made = api_support.call(
		world.application, "POST", "/v1/calendars", json={"title": "Mine"}, headers=headers
	)

	assert made.status_code == 201, made.text

	def _holding (**kwargs: typing.Any) -> dict[str, str]:
		"""Make a member of the workspace, and return its credential as a header."""

		someone = subroutine.domain.users.create(
			session, username=f"other-{uuid.uuid4().hex[:8]}", **kwargs
		)
		subroutine.domain.workspaces.add_member(
			session, workspace=world.workspace, user=someone, role_key="owner"
		)
		_row, issued = subroutine.domain.authentication.issue_token(
			session, user=someone, title="Theirs"
		)
		session.flush()

		return {"authorization": f"Bearer {issued.value.get_secret_value()}"}

	stranger = _holding()
	administrator = _holding(is_superuser=True)
	reset = f"/v1/calendars/{made.json()['prefix']}/reset"
	revoke = f"/v1/calendars/{made.json()['prefix']}"

	listed = api_support.call(world.application, "GET", "/v1/calendars", headers=stranger)

	assert listed.status_code == 200, listed.text
	assert listed.json()["items"] == [], "somebody else's feeds appeared in this listing"

	for method, address in (("POST", reset), ("DELETE", revoke)):
		refused = api_support.call(world.application, method, address, headers=stranger)

		assert refused.status_code == 404, f"{method} {address}: {refused.text}"

	listed = api_support.call(world.application, "GET", "/v1/calendars", headers=administrator)

	assert [(one["prefix"], one["owner"]) for one in listed.json()["items"]] == [
		(made.json()["prefix"], world.user.username)
	]

	refused = api_support.call(world.application, "POST", reset, headers=administrator)

	assert refused.status_code == 404, refused.text

	revoked = api_support.call(world.application, "DELETE", revoke, headers=administrator)

	assert revoked.status_code == 200, revoked.text
	assert revoked.json()["revoked_at"] is not None


def test_a_page_of_feeds_costs_what_one_costs (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#1080`. Bounded by how many feeds one person has, and the wrong shape all the same.

	``views.calendar`` resolved the project address and the item-type keys **per row**, one
	query each, on ``calendar list``. Small, because nobody has hundreds of feeds — and the
	opposite of the batch-loading rule every other listing here follows. A small N is why it
	had not bitten, not why it was right, and the shape is what the next reader copies.

	**Counted rather than timed**, this project's rule for `SR#39`-shaped claims: on a fixture
	this size a per-row walk is too fast to measure, so what is asserted is that five feeds cost
	what one does.
	"""

	workspace, owner = _world(session)
	project = _project(session, workspace)
	actor = subroutine.domain.authentication.Principal(user=owner)
	kinds = session.scalars(
		sqlalchemy.select(subroutine.db.models.vocabulary.ItemType).where(
			subroutine.db.models.vocabulary.ItemType.workspace_id == workspace.id
		)
	).all()

	made = [
		_feed(
			session,
			workspace,
			owner,
			title=f"Feed {index}",
			project_id=project.id,
			item_type_ids=[kinds[0].id],
		)[0]
		for index in range(5)
	]
	session.flush()

	counted: list[int] = []

	def watch (*_args: object, **_kwargs: object) -> None:
		"""Count one statement."""

		counted.append(1)

	sqlalchemy.event.listen(session.get_bind(), "before_cursor_execute", watch)

	try:
		counted.clear()
		subroutine.views.calendars(made[:1], session=session, principal=actor)
		one = len(counted)

		counted.clear()
		subroutine.views.calendars(made, session=session, principal=actor)
		five = len(counted)

	finally:
		sqlalchemy.event.remove(session.get_bind(), "before_cursor_execute", watch)

	assert one > 0, "the fixture is not reaching the query path at all"
	assert five == one, (
		f"rendering five feeds cost {five} queries where one cost {one} — this resolves per row"
	)


def test_a_type_filter_that_matches_nothing_is_refused_rather_than_read_as_all (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`[]` means *no types* and `None` means *every type*, so they must not collapse.

	Reading an empty filter as no filter answers *show me nothing* with *show me everything* —
	a plausible, complete, wrong answer on a feed nobody reads closely enough to notice, which
	is `SR#818`'s shape.
	"""

	world = test_api_tasks._world(session)
	headers = {"authorization": f"Bearer {world.secret}"}
	refused = api_support.call(
		world.application,
		"POST",
		"/v1/calendars",
		json={"title": "Nothing at all", "item_types": []},
		headers=headers,
	)

	assert refused.status_code == 422, refused.text
	assert "item_types" in refused.text

	# **A type that does not exist is refused naming the field the caller sent**, which is
	# `SR#547`: being told to correct `type` sends somebody looking for a field this request
	# has not got.
	unknown = api_support.call(
		world.application,
		"POST",
		"/v1/calendars",
		json={"title": "Nonsense", "item_types": ["nosuchtype"]},
		headers=headers,
	)

	assert unknown.status_code == 422, unknown.text
	assert unknown.json()["errors"][0]["field"] == "item_types"

	kept = api_support.call(
		world.application,
		"POST",
		"/v1/calendars",
		json={"title": "Bugs", "item_types": ["bug"]},
		headers=headers,
	)

	assert kept.status_code == 201, kept.text
	assert kept.json()["item_types"] == ["bug"], "the filter reads back as what was typed"


def test_an_instance_that_cannot_address_itself_says_so_rather_than_guessing (
	session: sqlalchemy.orm.Session,
) -> None:
	"""§20.2, and `SR#832`'s reasoning about what an instance may infer about itself.

	The whole URL is the credential, so a host assembled from a request header would send the
	secret wherever a proxy pointed, on every poll, for as long as somebody stays subscribed.
	The feed is still made — it works, once the operator sets `public_url` and resets it.
	"""

	world = test_api_tasks._world(session)
	made = api_support.call(
		world.application,
		"POST",
		"/v1/calendars",
		json={"title": "Mine"},
		headers={"authorization": f"Bearer {world.secret}"},
	)

	assert made.status_code == 201, made.text
	assert made.json()["url"] is None
	assert made.json()["prefix"], "the feed exists and can be reset once there is an address"


def test_somebody_who_may_not_read_the_work_cannot_mint_a_feed_of_it (
	session: sqlalchemy.orm.Session,
) -> None:
	"""A feed does exactly one thing, and this is the permission that decides it.

	**No seeded role can reach this**, which is the fact worth writing down rather than
	discovering: `viewer` is the narrowest and it carries every read, and somebody who is not a
	member cannot name the workspace at all. So the trigger is a role an installation made
	itself — which §5.5 says it may, since permissions are a JSON list precisely so that a
	custom role is a data change.

	**Not deleted for being hard to reach**, which is the pull `SR#303` records. Without it the
	feed is minted and renders through `scoping.readable_tasks`, which narrows by *membership*
	and project visibility and asks nothing about verbs — so the URL would show work its owner
	is not allowed to read, to a program that polls it every quarter of an hour.
	"""

	workspace, _founder = _world(session)
	quiet = subroutine.domain.users.create(
		session, username=f"quiet-{uuid.uuid4().hex[:8]}"
	)
	blind = subroutine.db.models.identity.Role(
		workspace_id=workspace.id,
		key="no-reading",
		title="No reading",
		permissions=[subroutine.permissions.COMMENT_WRITE],
	)
	session.add(blind)
	session.flush()
	membership = subroutine.db.models.identity.WorkspaceMember(
		workspace_id=workspace.id, user_id=quiet.id, role_id=blind.id
	)
	session.add(membership)
	session.flush()

	actor = subroutine.domain.authentication.Principal(user=quiet)

	with pytest.raises(subroutine.domain.authorization.AuthorizationError):
		subroutine.domain.calendars.create(
			session, actor, workspace_id=workspace.id, title="Not mine to see"
		)

	# **And the same person with the ordinary role can**, or this is a rule that refuses
	# everybody and the test above says nothing about which half fired. The membership is
	# moved rather than a second one added: one person holds one role in one workspace.
	membership.role_id = subroutine.domain.workspaces.find_role(
		session, workspace.id, "viewer"
	).id
	session.flush()

	made, _minted = subroutine.domain.calendars.create(
		session, actor, workspace_id=workspace.id, title="Mine to see"
	)

	assert made.owner_id == quiet.id
