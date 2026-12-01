"""Adding a second person to an instance — docs/design.md §7.1 and §7.3a, item ``#174``.

**`README.md` sent a reader to a page headed "Running it for a team", and there was no way to
create the second member of one.** ``init`` made exactly one account; the only other identity
anybody could make was a service account, which the CLI itself calls a machine identity. So a
five-person team shared one login, or every colleague was modelled as a robot.

That is worse than a missing feature, because it made several things the product already
advertises unreachable. Private projects grant sight through a membership row; roles are seeded
per workspace; every write is attributed. None of it can be exercised on an instance that holds
one person, so none of it was ever exercised by a user.

These tests run against the real CLI, because the gap was in what somebody could *do* rather
than in what the domain could express — every service these commands call already existed.
"""

import json
import os
import pathlib
import types
import typing

import pytest
import sqlalchemy
import sqlalchemy.orm
import typer.testing

import subroutine.cli.main
import subroutine.cli.personal
import subroutine.clients.base
import subroutine.clients.local
import subroutine.config
import subroutine.db.models.activity
import subroutine.db.models.identity
import subroutine.db.session
import subroutine.domain.authentication
import subroutine.domain.projects
import subroutine.domain.users
import subroutine.domain.workspaces
import subroutine.errors
import subroutine.permissions


@pytest.fixture
def home (tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
	"""Point every XDG directory at a fresh temporary home, with nothing inherited."""

	root = tmp_path / "home"

	for variable in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
		monkeypatch.setenv(variable, str(root / variable.lower()))

	for name in list(os.environ):
		if name.startswith("SUBROUTINE_"):
			monkeypatch.delenv(name, raising=False)

	monkeypatch.setenv("SUBROUTINE_DEFAULT_TIMEZONE", "Europe/London")

	return root


@pytest.fixture
def run (home: pathlib.Path) -> typing.Callable[..., typer.testing.Result]:
	"""Return a runner for the real CLI, failing loudly on an unexpected exit code."""

	runner = typer.testing.CliRunner()

	def invoke (
		*arguments: str, expect: int = 0, input: str | None = None
	) -> typer.testing.Result:
		"""Run one command, answering any question it asks with ``input``, and check how it ended."""

		os.environ.pop(subroutine.config.PROFILE_VARIABLE, None)
		subroutine.cli.main._said_unknown_settings = False

		result = runner.invoke(subroutine.cli.main.app, list(arguments), input=input)

		assert result.exit_code == expect, (
			f"'subroutine {' '.join(arguments)}' exited {result.exit_code}\n"
			f"{result.output}\n{result.exception!r}"
		)

		return result

	return invoke


def test_a_second_person_can_be_added_and_given_a_role (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The whole of `#174`, through the surface a reader of the README would use."""

	run("init", "--workspace", "Acme")

	run("user", "create", "thomas", "--name", "Thomas Anderson")

	assert "thomas" in run("user", "list").output

	# **No second command, since `#587`.** `user create` puts them in the only workspace with
	# the ordinary role, so what a reader of the README does is one line — and this test says
	# so by asserting the membership without ever having asked for it.
	members = run("user", "list", "--workspace", "acme").output

	assert "thomas" in members
	assert "member" in members


def test_joining_a_workspace_says_its_inbox_is_everybodys (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#4160`, decision `#4161`: the Inbox is shared, and a person joining is told so.

	The README said *your own to-do list fits in the same install*, and what anybody files with no
	project goes to the one Inbox every member reads. Both ways in say it: ``user create``, which
	joins the account as it makes it, and ``user add``, which joins somebody already here.
	"""

	run("init", "--workspace", "Acme")

	shared = "What is filed in {} without naming a project goes to its Inbox, which everybody in {} can see."

	created = run("user", "create", "thomas").output

	assert "thomas is now a member of acme" in created, created
	assert shared.format("acme", "acme") in created, created

	# A second workspace only now, since with two `user create` asks which one rather than choosing.
	run("workspace", "create", "dojo", "The Dojo")
	added = run("user", "add", "thomas", "--role", "member", "--workspace", "dojo").output

	assert "thomas is now a member of dojo" in added, added
	assert shared.format("dojo", "dojo") in added, added


def test_the_roster_of_one_workspace_marks_somebody_who_has_left (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#3944`, NEW-L12-2 of the verification of 2026-09-28: a leaver read as a member.

	``user list`` says *inactive* beside somebody who has left, and ``user list --workspace`` said
	nothing, so the roster of one workspace showed a leaver as an ordinary member. **The same cell
	on both.**
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("user", "deactivate", "thomas", "--yes")

	line = next(
		one
		for one in run("user", "list", "--workspace", "acme").output.splitlines()
		if "thomas" in one
	)

	assert "inactive" in line, line


def test_the_roster_of_one_workspace_marks_an_agent_stopped_there (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5062`: an agent whose person left the workspace read as an ordinary contributor.

	It stops working there (`SR#4546`), and the roster is where the operator looks first. **The
	cell beside a leaver's**, naming whose membership would start it again.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "hugo", "--name", "Hugo Weaving")
	run("user", "create", "zion-bot", "--agent")
	run("user", "transfer", "zion-bot", "--to", "hugo")

	def line () -> str:
		"""Return the roster's line for the agent."""

		return next(
			one
			for one in run("user", "list", "--workspace", "acme").output.splitlines()
			if "zion-bot" in one
		)

	assert "stopped" not in line(), line()

	run("user", "remove", "hugo")

	assert "stopped: hugo is not a member here" in line(), line()


def test_adding_a_colleague_does_not_cost_you_your_own_list (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""**The footgun this had to avoid**, and it is the same one service accounts had.

	Local mode picks an account by there being exactly one (§12.1a). The moment a second
	exists it refuses — correctly — with "there is more than one account, so there is no way
	to tell whose to-do list to show". So on an instance somebody actually uses, adding a
	colleague broke `subroutine add` for them, at the moment they were being helpful.

	Service accounts stopped counting towards that total on 2026-07-30 for the same reason:
	setting somebody up must not take something away.
	"""

	run("init", "--workspace", "Acme")
	run("add", "Buy milk")

	created = run("user", "create", "thomas")

	assert "go on acting as" in created.output

	# The operator's own commands still work, and still show their own item.
	assert "Buy milk" in run("list").output
	run("add", "Another thing")


def test_a_directory_too_big_to_read_whole_still_keeps_the_operators_list (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#2646`: past one whole read of the directory, the account was made and then refused.

	Measured with that read shrunk to two, on one person and two agents: `user create` made the
	account, left the operator unpinned because the read had stopped, and the next call - joining
	it to the workspace - found two people and refused. **The operator answers it instead**:
	local mode with no credential resolved them as the only person there is.

	The agents are made by ``agent create``, which pins nobody, so the operator is still unpinned
	when the directory outgrows the read; ``user create --agent`` would pin them first.
	"""

	run("init", "--workspace", "Acme")
	run("agent", "create", "first")
	run("agent", "create", "second")
	monkeypatch.setattr(subroutine.clients.base, "EVERY_ROW", 2)

	created = run("user", "create", "thomas").output

	assert "is now a member of acme" in created, created
	assert "go on acting as" in created, created

	run("add", "Buy milk")

	assert "Buy milk" in run("list").output


def test_a_role_is_named_rather_than_assumed (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""What somebody may do is the decision being taken, so the command will not take it."""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas")

	refused = run("user", "add", "thomas", expect=1)

	assert "--role" in refused.output


def test_somebody_added_by_mistake_can_be_removed (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#140`'s argument, one level up: a membership that can only be granted is permanent.

	The mistake here is not a tidy backlog — it is somebody seeing a private project they
	should not.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas")

	run("user", "remove", "thomas")

	assert "thomas" not in run("user", "list", "--workspace", "acme").output

	# And the account itself survives, because what somebody wrote stays theirs.
	assert "thomas" in run("user", "list").output


@pytest.mark.parametrize(
	"command",
	[("add", "Order a new phone for reception"), ("user", "role", "keanu", "member")],
	ids=["add", "user role"],
)
def test_an_account_in_no_workspace_is_told_so_rather_than_handed_a_crash_report (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path, command: tuple[str, ...]
) -> None:
	"""`SR#2953`: the refusal that was to say *no workspace* indexed an empty list and crashed.

	Two ordinary routes lead here - taking a server's own account out of the team's workspace once
	somebody else owns it, and removing yourself - and both ended in *Something went wrong
	that should not have*, with a crash file to attach. **A crash exits 1 as well**, so what is
	held is the sentence, and that no crash file was written. Somebody else *owns* it first, since
	the only owner who can act no longer leaves (`SR#4569`, decision `#4526`).
	"""

	run("init", "--workspace", "Metacortex", "--username", "laurence")
	run("user", "create", "keanu", "--role", "owner")
	run("user", "remove", "laurence")

	refused = run(*command, expect=1)

	assert "You are not a member of any workspace." in refused.output, refused.output
	assert "subroutine user add" in refused.output, "and says how to be added to one"
	assert "Something went wrong" not in refused.output, refused.output
	assert not list(home.rglob("crash-*.txt")), "a crash report was written"


def test_the_last_administrator_cannot_be_removed (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""A workspace nobody can administer has thrown away the remedy for every later mistake.

	Including this one: there is no way to grant a role in a workspace with no administrator,
	so it cannot be repaired from inside.
	"""

	# `--username`, because without it `init` names the account after whoever is running the
	# suite (`getpass.getuser()`). This test used to ask for `si` back, which is the developer's
	# login — so everywhere else it refused with "there is no account called 'si'", passing
	# expect=1 for a reason that has nothing to do with administrators (`#227`).
	run("init", "--workspace", "Acme", "--username", "owner")

	refused = run("user", "remove", "owner", expect=1)

	assert "administer" in refused.output


def test_a_role_the_workspace_has_not_got_says_the_account_was_made (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#3936`, L-5 of the cold review of 2026-09-28: only the refusal was printed.

	``user create alice --role admn`` made the account and then refused the role, in two requests,
	and said only the second, so running it again answered that the name was taken. **The answer
	says what stood, the roles there are, and the command that finishes.**
	"""

	run("init", "--workspace", "Acme", "--username", "owner")

	refused = run("user", "create", "alice", "--role", "admn", expect=1)

	assert "Created alice" in refused.output, refused.output
	assert "subroutine user add alice --role <role> --workspace acme" in refused.output, (
		refused.output
	)
	assert "admin" in refused.output, "the roles there are were not named"


def test_somebody_already_in_a_workspace_can_be_moved_to_another_role (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#1440`. Until this shipped the only route was to remove somebody and add them back.

	Driven through the CLI because the gap was in what somebody could *do*: every service the
	route calls existed, and no command, endpoint or tool reached the act.
	"""

	run("init", "--workspace", "Acme", "--username", "owner")
	run("user", "create", "thomas")

	assert "member" in run("user", "list", "--workspace", "acme").output

	moved = run("user", "role", "thomas", "admin")

	assert "thomas is now an admin of acme" in moved.output
	assert "admin" in run("user", "list", "--workspace", "acme").output


def test_moving_somebody_to_the_role_they_hold_writes_no_event (
	session: sqlalchemy.orm.Session,
) -> None:
	"""It succeeds rather than refusing, and records nothing — `#1440`.

	**Both halves matter and only one is visible.** A caller asking for the role somebody
	already holds has had their intent satisfied, so refusing would be unhelpful — but an event
	saying a role moved when it did not is a false line in the record somebody reads to find
	out who granted what.

	**Asserted against the event register rather than against what ``changes`` prints.** The
	first version of this test read the rendered listing for the word ``role`` and **passed
	with the short circuit removed** — the renderer does not put the field name in a line a
	grep can find, so it could not tell one event from none. Measured, not assumed: the
	mutation was applied and the test stayed green.
	"""

	founder = subroutine.domain.users.create(session, username="founder")
	workspace = subroutine.domain.workspaces.create(
		session, slug="acme", title="Acme", owner=founder, timezone="UTC"
	)
	thomas = subroutine.domain.users.create(session, username="thomas")
	joined = subroutine.domain.workspaces.add_member(
		session, workspace, thomas, role_key="member"
	)

	def recorded () -> int:
		"""Return how many events name this membership."""

		event = subroutine.db.models.activity.Event

		return len(
			session.scalars(
				sqlalchemy.select(event.id).where(
					event.entity_type == "workspace_member", event.entity_id == joined.id
				)
			).all()
		)

	before = recorded()
	held = subroutine.domain.workspaces.set_member_role(
		session, workspace, thomas, role_key="member"
	)

	assert held.id == joined.id
	assert recorded() == before

	# And the same call with a role that differs does write one, so the assertion above is
	# about *this* case rather than about the register never moving.
	subroutine.domain.workspaces.set_member_role(
		session, workspace, thomas, role_key="admin"
	)

	assert recorded() == before + 1


def test_somebody_who_is_not_a_member_is_turned_down_by_name_rather_than_added (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The pair with ``user add``: each turns down the other's case and says which to run.

	Adding somebody already there names this command (`#1439`); this one names ``add``. A
	version that quietly created the membership would make ``role`` a second spelling of
	``add``, which is the collapse splitting the verbs exists to prevent.
	"""

	run("init", "--workspace", "Acme", "--username", "owner")
	run("user", "create", "thomas")
	run("user", "remove", "thomas")

	refused = run("user", "role", "thomas", "admin", expect=1)

	assert "not a member" in refused.output
	assert "user add thomas" in refused.output
	assert "thomas" not in run("user", "list", "--workspace", "acme").output


def test_the_last_administrator_cannot_be_demoted_either (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The guard was written for removals and a demotion reaches the same state — `#1440`.

	**Falsified against the code before the guard was called from here**: without that call the
	move succeeds, the workspace is left with nobody holding ``workspace:admin``, and it cannot
	be repaired from inside because granting a role needs somebody who may grant one.

	The refusal that already exists is reused rather than copied. Two sentences saying the same
	thing about the same state is how they come to disagree.
	"""

	run("init", "--workspace", "Acme", "--username", "owner")

	refused = run("user", "role", "owner", "member", expect=1)

	assert "administer" in refused.output

	# ``init`` makes its account the workspace's *owner*, which is the other role carrying
	# ``workspace:admin`` — so this asserts the demotion did not happen rather than that some
	# administering role is present.
	assert "owner" in run("user", "list", "--workspace", "acme").output


def test_an_administrator_may_move_between_roles_that_still_administer (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The guard is consulted only where authority is actually lost.

	**The counterpart to the test above, and it is what stops that guard being over-broad.**
	Asking the question on every move would refuse a lone administrator changing to any other
	administering role, which takes nothing away from anybody. **Another owner first**, since the
	only owner who can act no longer steps down (`SR#4569`, decision `#4526`) - which is the other
	guard, and is not what this holds.
	"""

	founder = subroutine.domain.users.create(session, username="founder")
	workspace = subroutine.domain.workspaces.create(
		session, slug="acme", title="Acme", owner=founder, timezone="UTC"
	)
	successor = subroutine.domain.users.create(session, username="successor")
	subroutine.domain.workspaces.add_member(session, workspace, successor, role_key="owner")

	held = subroutine.domain.workspaces.set_member_role(
		session, workspace, founder, role_key="admin"
	)
	role = session.get(subroutine.db.models.identity.Role, held.role_id)

	assert role is not None
	assert role.key == "admin"
	assert subroutine.permissions.WORKSPACE_ADMIN in (role.permissions or [])


def test_a_new_account_belongs_to_nothing_until_somebody_says_so (
	session: sqlalchemy.orm.Session,
) -> None:
	"""Two decisions, deliberately separate — and often two different people.

	Creating an account is an instance-tier act; deciding where somebody may work is a
	workspace one. Collapsing them would mean anybody who can add a colleague can also put
	them wherever they like.
	"""

	created = subroutine.domain.users.create(session, username="thomas")

	assert subroutine.domain.workspaces.readable(
		session, subroutine.domain.authentication.Principal(user=created)
	) == []


def test_joining_somebody_to_a_workspace_is_a_permission_check (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`#188`, found while building this and fixed in the same sitting.

	``add_member`` took an actor, recorded an event attributed to it, and asked it nothing —
	while `CLAUDE.md`'s list of the services that check permissions named it explicitly. A
	rule written down, believed, and implemented by nothing.

	``tests/test_actor_discipline.py`` could not see it: that checks every *call site* passes
	``actor=``, which is what makes the ``None`` default safe, and not that the service given
	one then does anything with it. A guard checks the shape it was written from.
	"""

	owner = subroutine.domain.users.create(session, username="owner")
	workspace = subroutine.domain.workspaces.create(
		session, slug="acme", title="Acme", owner=owner, timezone="UTC"
	)

	outsider = subroutine.domain.users.create(session, username="mallory")
	joining = subroutine.domain.users.create(session, username="thomas")

	with pytest.raises(subroutine.errors.SubroutineError):
		subroutine.domain.workspaces.add_member(
			session,
			workspace,
			joining,
			role_key="member",
			actor=subroutine.domain.authentication.Principal(user=outsider),
		)


def test_an_instance_administrator_is_not_called_by_a_workspace_role_name (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""``#204``, from the release-candidate review. Two commands, one column, two vocabularies.

	``user list`` rendered ``is_superuser`` as the bare word ``admin``, which is also the key
	of a workspace role — and ``user list --workspace acme`` prints its answer in the same
	column position. So the same person read as ``admin`` in one and ``owner`` in the other,
	where the first named a role she does not hold and the second could legitimately have
	printed it.

	Both listings are asserted together, because the collision only exists between them.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	instance = run("user", "list").output
	workspace = run("user", "list", "--workspace", "acme").output

	assert "instance admin" in instance, instance
	# The bare word belongs to the workspace listing alone, and only where a role holds it.
	assert "owner" in workspace
	assert "member" in workspace


def test_a_person_can_say_which_timezone_they_are_in_and_read_it_back (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#994`. §6.5's user level was settable at creation and by no surface afterwards.

	**Both halves in one test, deliberately.** A setting that can be written and not read back
	is half a control: the value decides which day the agenda is about (`#989`) and shows
	nowhere else, so somebody who mistypes it has no way to find out.
	"""

	run("init", "--workspace", "Acme")

	# **`init` records the machine's zone on the account**, which `#994` did not expect — it
	# measured the served instance, where the founder's is null, and read that as what a fresh
	# install produces. So the account this reports on is already correct, and what the item
	# describes is somebody made by `user create`, or somebody who has since moved.
	said = run("user", "timezone").output

	assert "Europe/London" in said
	assert "Tip:" not in said, (
		"`#1002`: a reader who has already said where they are is not invited to say it again"
	)

	said = run("user", "timezone", "Australia/Sydney").output

	assert "Australia/Sydney" in said
	assert "agenda" in said, "the one thing it changes is said, because it is not obvious"

	assert "Australia/Sydney" in run("user", "timezone").output

	cleared = run("user", "timezone", "--clear").output

	assert "Australia/Sydney" not in cleared

	# **Cleared is a state that reports itself**, and it is the only way to reach that branch
	# here: local mode acts as the founder, whose zone `init` has already filled in.
	unset = run("user", "timezone").output

	assert "not said" in unset, (
		"a person who has cleared it is told the workspace's zone is showing through"
	)
	assert "Tip:" in unset, "and told how to say it, which is the case the tip was written for"


def test_an_agent_that_has_said_no_timezone_is_told_whose_it_follows (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#2974`: an agent that has said none is counted in its account parent's zone.

	So *"counted in this workspace's zone"* stopped being true for an agent, and the account
	is named rather than called *you*, for `SR#1297`'s reason: at a terminal holding an agent's
	credential, *you* is read by the person as being about them. Both branches that said the
	workspace are driven, the reading and the clearing.
	"""

	run("init", "--username", "laurence", "--workspace", "Acme")
	run("user", "create", "bot", "--agent")
	monkeypatch.setenv("SUBROUTINE_LOCAL_USER", "bot")

	unset = run("user", "timezone").output

	assert "bot has not said which timezone it is in" in unset, unset
	assert "counted in laurence's zone" in unset, unset
	assert "workspace" not in unset, unset
	assert "Tip:" not in unset, "following its parent is the state decided for it, not a gap"

	run("user", "timezone", "Asia/Tokyo")
	cleared = run("user", "timezone", "--clear").output

	assert "bot's days are counted in laurence's zone again" in cleared, cleared


def test_an_agent_whose_parent_has_said_no_timezone_is_not_told_it_follows_them (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#3154`: the terminal named the account parent whether or not it had set a zone.

	laurence clears theirs here, so nobody on bot's chain has said, and the days fall to the
	workspace or the instance - which is what the sentence must say, rather than *laurence's*.
	"""

	run("init", "--username", "laurence", "--workspace", "Acme")
	run("user", "timezone", "--clear")
	run("user", "create", "bot", "--agent")
	monkeypatch.setenv("SUBROUTINE_LOCAL_USER", "bot")

	unset = run("user", "timezone").output

	assert "laurence's zone" not in unset, unset
	assert "nobody it answers to has set one" in unset, unset


def test_nobody_is_offered_a_way_to_set_somebody_else_s_timezone (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""Simon's decision of 2026-08-18, checked where a person would look for the loophole.

	The command takes a zone and no username, so there is nothing to name — which is the
	decision expressed as an absence rather than as a refusal. Asserted on the *help*, because
	an argument that does not exist cannot be tested by passing it: a second positional would
	be read as part of the zone and refused as an unknown one, which is the right answer for
	the wrong reason.
	"""

	run("init", "--workspace", "Acme")

	offered = run("user", "timezone", "--help").output

	assert "username" not in offered.lower(), (
		"a username argument would be a way to set somebody else's, which no permission grants"
	)


def test_a_new_account_joins_the_only_workspace_without_being_asked (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587` decision 2: do not ask a question with exactly one answer.

	The rule this stands for is that it **self-adjusts**: silent here, insistent in
	:func:`test_a_new_account_needs_a_named_workspace_when_there_are_several`, with no setting
	and nothing to revisit. A fresh instance has one workspace because nobody chose it; an
	instance with several has them because somebody did.
	"""

	run("init", "--workspace", "Acme")

	created = run("user", "create", "thomas").output

	assert "thomas is now a member of acme" in created


def test_a_new_account_takes_the_ordinary_role_unless_one_is_named (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587` decision 1, both halves — the default and that it is still overridable."""

	run("init", "--workspace", "Acme")

	assert "is now a member of acme" in run("user", "create", "thomas").output
	assert "is now a viewer of acme" in run("user", "create", "kim", "--role", "viewer").output


def test_a_new_account_needs_a_named_workspace_when_there_are_several (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587` decision 2's other half, and the refusal names what the caller can see."""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "clients", "Clients")

	refused = run("user", "create", "thomas", expect=1).output

	assert "say which one they work in" in refused
	assert "acme" in refused and "clients" in refused


def test_an_ambiguous_workspace_is_refused_before_the_account_is_made (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""**Found by driving `#587`, and it is the worst failure this command can have.**

	The refusal used to arrive *after* ``create_user``, leaving a person with an account and no
	membership — and the same command re-run then refused again, because the username was
	taken. There was no way forward from either.

	It is ``token create``'s own rule one command along: *checked before anything is issued, so
	a credential is never minted and then stranded.* Asserted on the roster rather than on the
	refusal, because the message was always right; what was wrong was what had already happened
	when it printed.
	"""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "clients", "Clients")
	run("user", "create", "thomas", expect=1)

	assert "thomas" not in run("user", "list").output


def test_a_second_thing_in_one_command_still_knows_who_is_asking (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""**The other ordering bug driving `#587` found, and it could not exist before.**

	Local mode identifies the operator by there being exactly one account (§12.1a). Creating a
	colleague makes that ambiguous *within the running command*, so everything after it — the
	membership, a credential, a link — resolves an operator and finds two.

	``_keep_the_operators_own_list`` already cured it in the configuration file and not in the
	settings this process is holding, which was invisible while ``user create`` did one thing
	and nothing afterwards. The membership below is what proves the second call went through;
	the assertion after it is that the operator's own list still works.
	"""

	run("init", "--workspace", "Acme")

	assert "is now a member of acme" in run("user", "create", "thomas").output
	assert "acme" in run("whoami").output


def test_a_superuser_joins_no_workspace_and_says_so_rather_than_guessing (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587` decision 1's special case, and the refusal beside it.

	An instance owner needs no workspace role, and granting one quietly would be a permission
	taken by default. A role or a workspace named beside ``--superuser`` is therefore not a
	narrower superuser — it is two different accounts asked for in one command, which
	``agent create`` refuses in the same words about a profile.
	"""

	run("init", "--workspace", "Acme")

	made = run("user", "create", "sam", "--superuser").output

	assert "Created sam" in made
	assert "is now" not in made

	refused = run("user", "create", "kim", "--superuser", "--role", "admin", expect=1).output

	assert "joins no workspace and takes no role" in refused


def test_naming_no_way_in_succeeds_and_names_both (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587` decisions 3 and 4, which are one sentence apart and are one idea.

	The account and the role are real work that succeeded, so this is ``init``'s shape rather
	than ``db restore``'s refusal — and **both** commands are named, never one, because the
	paths are additive: somebody may need a link for the browser and a credential for whoever
	is configuring their machine.
	"""

	run("init", "--workspace", "Acme")

	said = run("user", "create", "thomas").output

	assert "login link --username thomas" in said
	assert "token create --username thomas" in said


@pytest.mark.parametrize(
	("holder", "said"),
	[
		pytest.param(
			None,
			("the workspace's zone or the instance's", "since nobody it answers to has set one"),
			id="nobody",
		),
		pytest.param("alpha", ("alpha's zone", "since alpha is its account parent"), id="parent"),
		pytest.param(
			"si", ("si's zone", "the nearest account above it to have set one"), id="further-up"
		),
	],
)
def test_an_agent_is_told_whose_zone_its_days_follow (
	holder: str | None, said: tuple[str, str]
) -> None:
	"""`SR#3599`: all three answers, where the instance names who set the zone.

	An agent follows the nearest account above it to have said a zone (`SR#2974`), which may be
	its parent, somebody further up, or nobody. The third of those was reached by no test: said as
	though it were the parent, nothing failed.
	"""

	where = typing.cast(
		subroutine.cli.personal.Reached,
		types.SimpleNamespace(
			client=types.SimpleNamespace(
				me=lambda: types.SimpleNamespace(reader_timezone_set_by=holder)
			)
		),
	)

	assert subroutine.cli.personal._whose_zone(where, "alpha") == said


def test_a_way_in_is_produced_in_the_same_command (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587` decision 4: both may be asked for, and both arrive.

	Driven by Tim, who needs a sign-in link *and* a credential — the link for the web
	interface, the credential for the colleague setting his machine up. A command framed as
	either/or refuses the one person who needs both.
	"""

	run("init", "--workspace", "Acme")

	said = run("user", "create", "tim", "--browser", "--terminal").output

	assert "A sign-in link for tim" in said
	assert "/signin?link=" in said
	assert said.count("That is the only time it is shown") == 2


def test_a_way_in_refused_after_the_account_still_shows_what_was_made (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#3592`: the account, then a sign-in link, then a credential - three requests.

	A refusal of the credential was raised past the link already minted, which was then never
	shown, and read as the whole command having done nothing while the account was there.
	"""

	run("init", "--workspace", "Acme")

	def busy (*_arguments: typing.Any, **_keywords: typing.Any) -> typing.NoReturn:
		"""Refuse as a busy database does, whatever was asked."""

		raise subroutine.errors.DatabaseBusy(
			"The database was busy: another connection was writing to it."
		)

	monkeypatch.setattr(subroutine.clients.local.Client, "issue_token", busy)

	said = " ".join(run("user", "create", "tim", "--browser", "--terminal", expect=1).output.split())

	assert "Created tim" in said, said
	assert "/signin?link=" in said, "the link minted before the refusal was never shown"
	assert "The credential for the terminal could not be made" in said, said
	assert "subroutine token create --username tim --workspace acme" in said, said

	monkeypatch.setattr(subroutine.clients.local.Client, "create_login_link", busy)

	linkless = " ".join(run("user", "create", "tom", "--browser", expect=1).output.split())

	assert "Created tom" in linkless, linkless
	assert "subroutine login link --username tom" in linkless, linkless


@pytest.mark.parametrize("asked", ["--browser", "--terminal"])
def test_json_is_refused_beside_a_secret_before_anything_is_made (
	run: typing.Callable[..., typer.testing.Result], asked: str
) -> None:
	"""`SR#3639`: ``user create --json`` printed the account and nothing else.

	So the credential ``--terminal`` minted was live - ``token list`` showed it - and had been
	shown to nobody, and ``--browser``'s link the same. **Checked by what exists afterwards**,
	not by the wording: nothing was made, so the name is still free.
	"""

	run("init", "--workspace", "Acme")

	refused = run("user", "create", "tim", asked, "--json", expect=1).output

	assert "--json cannot go with --browser or --terminal" in " ".join(refused.split()), refused
	assert "tim" not in run("user", "list").output, "the account was made before the refusal"
	assert "tim" not in run("token", "list").output, "a credential was minted before the refusal"
	assert "Created tim" in run("user", "create", "tim", asked).output, "and the name is free"


def test_a_machine_identity_is_refused_a_browser_before_anything_is_written (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""**The third ordering fault driving found**, and the rule behind it was never wrong.

	``domain/sessions`` has always refused a browser session for a service account, because a
	credential carries a scope and a reach and a session carries neither. It fired *after* the
	account was created and joined, so a correct rule left a half-made identity behind.

	Refused from the flags now, which is a different question — *these two arguments mean two
	things* — asked before anything is written.
	"""

	run("init", "--workspace", "Acme")

	refused = run("user", "create", "bot", "--agent", "--browser", expect=1).output

	assert "--agent and --browser mean two different things" in refused
	assert "bot" not in run("user", "list").output


def test_adding_somebody_to_a_workspace_they_are_in_says_who_they_already_are (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#1439`: a unique index is not a sentence, and it used to be the whole answer.

	The insert let the database decide, which reached the reader as *"the database could not be
	read"* with a hint to check ``database_url`` — a message about our internals, a false claim
	about what failed, and a remedy pointing at a setting that was correct.

	**Rare until `#587`**, because the documented flow ran ``user create`` and then ``user add``
	exactly once. Now the second step is a duplicate, so every habit and every older transcript
	lands here.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas")

	refused = run("user", "add", "thomas", "--role", "member", expect=1).output

	assert "thomas is already member in acme" in refused
	assert "UNIQUE" not in refused and "database_url" not in refused


def test_user_add_still_puts_somebody_in_a_second_workspace (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""What ``user add`` is *for* once `#587` folded the first membership into ``user create``.

	Here rather than assumed, because the two changes above delete every existing exercise of
	this command and a verb nothing drives is a verb nobody notices breaking.
	"""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "clients", "Clients")
	run("user", "create", "thomas", "--workspace", "acme")

	joined = run("user", "add", "thomas", "--role", "viewer", "--workspace", "clients").output

	assert "thomas is now a viewer of clients" in joined


def test_both_secrets_say_which_they_are (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#1442`, found by driving next week's setup rather than by reading.

	A sign-in link and a credential in one stream are **not** interchangeable — one goes in a
	browser, one goes in a configuration file — and both are shown once, so there is no reading
	back later to check. The link has always said what it is; the credential arrived as a bare
	string after a blank line, and a reader handing both over had to tell them apart from
	context.

	It could not appear before `#587`, because ``login link`` and ``token create`` are separate
	commands and nobody ever saw the two outputs together.
	"""

	run("init", "--workspace", "Acme")

	said = run("user", "create", "tim", "--browser", "--terminal").output

	assert "A sign-in link for tim" in said
	assert "A credential for tim, for the command line." in said


def test_a_credential_is_pinned_to_the_workspace_they_were_put_in (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#587`, and it is the piece the specification did not name.

	**Not a narrowing on the day it is issued**: this command puts them in exactly one
	workspace, so the pin reaches everything the account reaches. What it buys is `#571` — on a
	credential reaching more than one workspace with no pin, ``subroutine://meta`` and
	``subroutine://conventions`` answer with an explanation instead of content, so an agent told
	that a document binds it cannot read it.

	`#1386`'s pre-flight list asks an operator to pin every issued connection **by hand**, and a
	step somebody has to remember is one they will not.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "oli", "--terminal")

	listed = run("token", "list").output

	assert "oli" in listed
	assert "in acme only" in listed, listed


def test_a_superuser_credential_is_pinned_to_nothing (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The other half, and it falls out rather than being special-cased.

	``--superuser`` joins no workspace, so there is no workspace to pin to and the credential
	correctly reaches all of them. Here because *the pin follows the membership* is the rule,
	and a later reader tempted to pin unconditionally would break the one account that
	administers the instance.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "sam", "--superuser", "--terminal")

	listed = run("token", "list").output

	assert "sam" in listed
	assert "in acme only" not in listed, listed


def test_deactivating_somebody_names_the_agents_it_will_stop (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch, piped: None
) -> None:
	"""The confirmation that decided `SR#2387`, and nothing covered it until now.

	``user deactivate`` says what is about to stop **before** it stops it — `project rename`'s
	rule, and the comment beside it gives the reason: *"a deactivation that silently stops a
	shared agent is how somebody learns to stop deactivating leavers."*

	**It used to derive that list by walking every row the client held.** Paging the directory
	(`SR#2384`) would have made it quietly under-report — the one failure worse than the
	truncation being fixed — which is why the server answers it now. This test is here so that
	stays true: it is the property, not the mechanism, and it survives either.

	**More agents than a page holds, and the question answered** (`SR#2624`). The server's answer
	is paged too, and this planted one agent and passed ``--yes``, which skips the warning: three
	agents and a page of two named two, stopped three, and passed.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	agents = ["deploy-bot", "review-bot", "triage-bot"]

	for agent in agents:
		run("agent", "create", agent, "--workspace", "acme")
		run("user", "transfer", agent, "--to", "thomas")

	monkeypatch.setenv("SUBROUTINE_DEFAULT_PAGE_SIZE", "2")

	warned = run("user", "deactivate", "thomas", input="y\n").output

	assert f"This also stops 3 agent(s): {', '.join(agents)}" in warned, (
		f"the agents that stop have to be named, every one, before somebody agrees: {warned}"
	)

	# **Exactly which, not merely that one appears.** Asserting only the name passes just as
	# happily against a list naming *every* account — which is what a dropped filter produces,
	# and it reads as a working confirmation. `--yes` skips the question itself, but the lines
	# below are built from the same list, so the property is the same one.
	stopped = [line.strip() for line in warned.splitlines() if "has stopped" in line]

	assert stopped == [f"{agent} has stopped" for agent in agents], (
		"only the agents answerable to the leaver stop, and they are named one by one"
	)


def test_taking_somebody_out_of_a_workspace_names_the_agents_it_stops_there (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#4546`, decision `#4518`: their agents stop there too, and are named as deactivation names them.

	An agent works in a workspace only while the person at the top of its chain is a member of it.
	**Exactly which**: an agent answering to somebody else is not named, and nor is one of theirs that
	works in another workspace, where it carries on.
	"""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "dojo", "The Dojo")
	run("user", "create", "thomas", "--name", "Thomas Anderson", "--workspace", "acme")
	run("user", "add", "thomas", "--workspace", "dojo", "--role", "member")
	run("agent", "create", "deploy-bot", "--workspace", "acme")
	run("user", "transfer", "deploy-bot", "--to", "thomas")
	run("agent", "create", "spar-bot", "--workspace", "dojo")
	run("user", "transfer", "spar-bot", "--to", "thomas")
	run("agent", "create", "review-bot", "--workspace", "acme")

	removed = run("user", "remove", "thomas", "--workspace", "acme").output

	assert "This also stops 1 agent(s) here: deploy-bot\n" in removed, removed


def test_handing_an_agent_to_somebody_outside_its_workspace_says_where_it_stops (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#4546`, decision `#4518`: handed to somebody who is not a member, it does nothing there.

	Said when it is handed over, rather than found out at its next request; and nothing is said when
	the new holder is a member.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("user", "remove", "thomas", "--workspace", "acme")
	run("agent", "create", "deploy-bot", "--workspace", "acme")

	handed = run("user", "transfer", "deploy-bot", "--to", "thomas").output

	assert (
		"deploy-bot stops working in acme, where the person it now answers to is not a member."
		in handed
	), handed

	run("user", "add", "thomas", "--workspace", "acme", "--role", "member")
	run("agent", "create", "review-bot", "--workspace", "acme")

	quiet = run("user", "transfer", "review-bot", "--to", "thomas").output

	assert "stops working" not in quiet, quiet


def test_handing_an_agent_over_names_every_agent_beneath_it_past_a_page (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5314`, L-2 of the cold review of 2026-11-11: the agents beneath it were read as one page.

	Three agents answer to deploy-bot and a page holds two, so the third, which stops with it, went
	unnamed. **Exactly which**: the lines are compared whole, so a list naming every account fails
	too.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("user", "remove", "thomas", "--workspace", "acme")
	run("agent", "create", "deploy-bot", "--workspace", "acme")

	beneath = ["build-bot", "lint-bot", "test-bot"]

	for agent in beneath:
		run("agent", "create", agent, "--workspace", "acme")
		run("user", "transfer", agent, "--to", "deploy-bot")

	monkeypatch.setenv("SUBROUTINE_DEFAULT_PAGE_SIZE", "2")

	handed = run("user", "transfer", "deploy-bot", "--to", "thomas").output
	stopping = [line for line in handed.splitlines() if "stops working" in line]

	assert stopping == [
		"deploy-bot stops working in acme, where the person it now answers to is not a member.",
		*(f"{agent}, one of deploy-bot's agents, stops working in acme." for agent in beneath),
	], handed


def test_a_departure_that_strands_a_project_and_a_workspace_joins_the_two_with_and (
	run: typing.Callable[..., typer.testing.Result], piped: None
) -> None:
	"""`SR#5314`: the line after a stranded project opens *And nobody*, as `SR#4314` wrote it.

	Thomas is the last member of a private project in acme and the only owner of zion, which the
	operator has left. The two commands share what they say of a stranded project now, and the
	opening of the line after it is handed back by that shared step, which nothing asked.
	"""

	run("init", "--workspace", "Acme", "--username", "morpheus")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("workspace", "create", "zion", "Zion")
	run("user", "add", "thomas", "--workspace", "zion", "--role", "owner")
	run("user", "remove", "morpheus", "--workspace", "zion")

	engine = subroutine.db.session.create_engine(subroutine.config.load_settings().database_url)

	try:
		with sqlalchemy.orm.Session(engine) as session:
			acme = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.Workspace).where(
					subroutine.db.models.identity.Workspace.slug == "acme"
				)
			).one()
			subroutine.domain.projects.create(
				session,
				workspace_id=acme.id,
				key="secret",
				title="Redundancies",
				visibility="private",
				owner_id=subroutine.domain.users.by_username(session, "thomas").id,
			)
			session.commit()

	finally:
		engine.dispose()

	warned = run("user", "deactivate", "thomas", input="y\n").output

	assert "Nobody will be able to see 1 private project(s): acme/secret\n" in warned, warned
	assert "And nobody will be able to administer 1 workspace(s): zion\n" in warned, warned


def test_a_departure_that_cannot_be_checked_for_stranded_projects_says_so (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch, piped: None
) -> None:
	"""`SR#2636`: a refusal to say what a departure strands, and a *no*, were driven by nothing.

	Asking what a departure would strand needs ``instance:admin``, which a credential allowed to
	deactivate somebody need not hold. A refusal is said rather than read as *nothing stranded*,
	and the question is still put - answered no, nobody is marked as having left. The client is
	made to refuse, because this is about what the command does with the refusal; who is refused
	is `test_unreachable_projects.py`'s question.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	def refused (_client: typing.Any, *, leaving: str | None = None) -> typing.NoReturn:
		"""Refuse as an instance does a credential without ``instance:admin``."""

		raise subroutine.errors.Forbidden("Only an administrator of this installation may ask.")

	monkeypatch.setattr(subroutine.clients.local.Client, "unreachable_projects", refused)

	answered = run("user", "deactivate", "thomas", input="n\n").output

	assert "Whether this strands a private project was not checked: Only an administrator" in (
		answered
	), answered
	assert "Left as they were." in answered, answered

	accounts = json.loads(run("user", "list", "--json").output)

	assert [one["is_active"] for one in accounts if one["username"] == "thomas"] == [True], (
		"answering no still marked them as having left"
	)


def test_deactivating_a_workspace_s_last_administrator_names_it_before_and_after (
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""`SR#4154` and `SR#4144`, decided on `#3950`: allowed, and never silent.

	Thomas is the only administrator of two workspaces the operator is not in. Deactivating him
	names both before anybody agrees and again afterwards, each with the command that makes
	somebody its administrator; `instance workspaces` marks them; and the command it gives works
	from this terminal, which a local connection refused while telling its reader to run it.
	"""

	run("init", "--workspace", "Acme", "--username", "morpheus")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	for slug, title in (("zion", "Zion"), ("hammer", "Mjolnir")):
		run("workspace", "create", slug, title)
		run("user", "add", "thomas", "--workspace", slug, "--role", "owner")

	operator = "morpheus"

	for slug in ("zion", "hammer"):
		run("user", "remove", operator, "--workspace", slug)

	warned = run("user", "deactivate", "thomas", input="y\n").output

	# **No "And" when nothing came before it** (`SR#4314`).
	assert "Nobody will be able to administer 2 workspace(s): zion, hammer" in warned, warned
	assert "And nobody" not in warned, warned

	for slug in ("hammer", "zion"):
		assert (
			f"  {slug} has nobody who can administer it - 'subroutine user add {operator} --role "
			f"admin -w {slug}' makes one"
		) in warned, warned

	# **And its ownership, the other scope it leaves with nobody** (`SR#4569`, decision `#4526`).
	assert "No owner who can act will be left in 2 workspace(s): zion, hammer" in warned, warned

	for slug in ("hammer", "zion"):
		assert (
			f"  {slug} has no owner who can act - 'subroutine user role <somebody> owner -w "
			f"{slug}', by somebody who administers it, makes one"
		) in warned, warned

	listed = run("instance", "workspaces").output

	assert [line for line in listed.splitlines() if "nobody can administer it" in line] == [
		line for line in listed.splitlines() if line.strip().startswith(("zion ", "hammer "))
	], listed
	assert "2 of these nobody can administer." in listed, listed

	# **And in the rows a script reads** (`SR#4314`).
	rows = json.loads(run("instance", "workspaces", "--json").output)

	assert {row["slug"]: row["unadministered"] for row in rows} == {
		"acme": False,
		"zion": True,
		"hammer": True,
	}, rows
	assert {row["slug"]: row["unowned"] for row in rows} == {
		"acme": False,
		"zion": True,
		"hammer": True,
	}, rows
	assert "2 of these have no owner who can act." in listed, listed

	run("user", "add", operator, "--role", "admin", "-w", "zion")
	repaired = run("instance", "workspaces").output

	assert [line for line in repaired.splitlines() if "nobody can administer it" in line] == [
		line for line in repaired.splitlines() if line.strip().startswith("hammer ")
	], repaired

	# **The printed repair, run as printed**: an administrator there makes an owner, which is allowed
	# only because none can act.
	run("user", "role", operator, "owner", "-w", "zion")
	owned = run("instance", "workspaces").output

	assert [line for line in owned.splitlines() if "no owner can act" in line] == [
		line for line in owned.splitlines() if line.strip().startswith("hammer ")
	], owned


def test_deactivating_with_yes_still_names_what_it_left (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#4154`: ``--yes`` skips the question and not the account of what happened."""

	run("init", "--workspace", "Acme", "--username", "morpheus")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("workspace", "create", "zion", "Zion")
	run("user", "add", "thomas", "--workspace", "zion", "--role", "owner")
	run("user", "remove", "morpheus", "--workspace", "zion")

	answered = run("user", "deactivate", "thomas", "--yes").output

	assert "will be able to administer" not in answered, "--yes asked anyway"
	assert "  zion has nobody who can administer it" in answered, answered


def test_a_line_after_the_agents_says_and (
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""`SR#4314`: *And nobody* follows a line, and only a line."""

	run("init", "--workspace", "Acme", "--username", "morpheus")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("agent", "create", "deploy-bot", "--workspace", "acme")
	run("user", "transfer", "deploy-bot", "--to", "thomas")
	run("workspace", "create", "zion", "Zion")
	run("user", "add", "thomas", "--workspace", "zion", "--role", "owner")
	run("user", "remove", "morpheus", "--workspace", "zion")

	warned = run("user", "deactivate", "thomas", input="n\n").output
	lines = [line for line in warned.splitlines() if "deploy-bot" in line or "administer" in line]

	assert lines[:2] == [
		"This also stops 1 agent(s): deploy-bot",
		"And nobody will be able to administer 1 workspace(s): zion",
	], warned


def test_instance_workspaces_says_what_you_may_do_where_you_are_not_a_member (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5341`, decided in `#5285`: the line said only *you are not a member*.

	The installation lets whoever administers it list a workspace's members, join it and delete it
	without being in it, and nothing said so until one was tried. **Said on the line of each
	workspace they are not in**, and on a read-only connection only what it lets them do.
	"""

	run("init", "--workspace", "Metacortex", "--username", "morpheus")
	run("user", "create", "trinity", "--name", "Trinity")
	run("workspace", "create", "zion", "Zion")
	run("user", "add", "trinity", "--workspace", "zion", "--role", "owner")
	run("user", "remove", "morpheus", "--workspace", "zion")

	offered = "not a member - you may list its members, join it or delete it"
	listed = run("instance", "workspaces").output.splitlines()

	assert [line for line in listed if offered in line] == [
		line for line in listed if line.strip().startswith("zion ")
	], listed

	with subroutine.config.config_file_path().open("a", encoding="utf-8") as handle:
		handle.write("\n[connections.local]\nread_only = true\n")

	read_only = run("instance", "workspaces").output.splitlines()
	[zion] = [line for line in read_only if line.strip().startswith("zion ")]

	assert zion.endswith("not a member - you may list its members"), read_only
	assert not [line for line in read_only if "join it" in line], read_only


def test_instance_workspaces_lists_against_a_server_that_cannot_mark_them (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4314`: a server older than the question ended the list on a 404.

	The list goes on without the mark and says the check was not made, and a script's rows say
	null rather than claiming every workspace is administered.
	"""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "zion", "Zion")

	def missing (*_arguments: typing.Any, **_keywords: typing.Any) -> typing.NoReturn:
		"""Answer as a server without the route does."""

		raise subroutine.errors.NotFound("There is nothing at /v1/instance/unadministered-workspaces.")

	monkeypatch.setattr(subroutine.clients.local.Client, "unadministered_workspaces", missing)

	listed = run("instance", "workspaces").output

	assert "zion" in listed and "acme" in listed, listed
	assert "Whether any of these has nobody to administer it was not checked: There is nothing" in (
		listed
	), listed

	rows = json.loads(run("instance", "workspaces", "--json").output)

	assert [row["unadministered"] for row in rows] == [None, None], rows


def test_adding_somebody_where_agents_fill_a_page_keeps_your_own_list (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#2624`: whether one person is here is a question about the whole directory.

	``user create`` pins local commands to the one person already here, so that adding a second
	does not leave ``subroutine list`` unable to say whose list to show. It read one page of
	accounts and gave up when that page was full - but a page counts accounts, agents included,
	and the question counts people. An installation of one person and more agents than a page
	holds pinned nothing, and ``list`` refused from then on.
	"""

	run("init", "--workspace", "Acme")

	for agent in ("deploy-bot", "review-bot", "triage-bot"):
		run("agent", "create", agent, "--workspace", "acme")

	monkeypatch.setenv("SUBROUTINE_DEFAULT_PAGE_SIZE", "2")
	run("user", "create", "thomas")

	assert run("list").exit_code == 0, "adding a second person cost the first their own list"


def test_deactivating_the_last_member_of_a_private_project_names_it_and_the_way_back (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#1453`, both halves at a terminal: say what nobody will see, then let somebody back in.

	**The project is made in the database**, because no terminal command hands a project to
	somebody else: ownership moves only through the API, and a project the operator makes is
	theirs and cannot lose them.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	engine = subroutine.db.session.create_engine(subroutine.config.load_settings().database_url)

	try:
		with sqlalchemy.orm.Session(engine) as session:
			# The one superuser `init` made, which is who the terminal acts as here.
			operator = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.User.username).where(
					subroutine.db.models.identity.User.is_superuser.is_(True)
				)
			).one()
			acme = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.Workspace).where(
					subroutine.db.models.identity.Workspace.slug == "acme"
				)
			).one()
			subroutine.domain.projects.create(
				session,
				workspace_id=acme.id,
				key="secret",
				title="Redundancies",
				visibility="private",
				owner_id=subroutine.domain.users.by_username(session, "thomas").id,
			)
			session.commit()

	finally:
		engine.dispose()

	assert "can be seen by somebody" in run("instance", "projects").output

	warned = run("user", "deactivate", "thomas", "--yes").output

	assert "acme/secret can be seen by nobody" in warned, warned
	assert "project share" in warned, "and it says how to let somebody back in"

	listed = run("instance", "projects").output

	assert "acme/secret  Redundancies  (1 member, who cannot see it)" in listed, listed

	# **And as JSON for a script** (`SR#2636`), the flag no test had passed.
	scripted = json.loads(run("instance", "projects", "--json").output)

	assert [(one["workspace"], one["project"], one["members"]) for one in scripted] == [
		("acme", "secret", 1)
	], scripted
	assert "do not belong" not in listed, "the operator was told they are outside their own workspace"

	run("-w", "acme", "project", "share", "secret", operator)

	assert "can be seen by somebody" in run("instance", "projects").output, (
		"letting the operator in did not make it reachable again"
	)


def test_the_way_back_into_a_workspace_the_operator_is_not_in_starts_by_joining_it (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#2626`: every stranded project is listed, and somebody is let in only from inside its workspace.

	**Decision `SR#1860`**: an administrator discovers a workspace and joins it, as a recorded act.
	The advice named only the share, which then answered that there was no such workspace, so a
	row outside the operator's workspaces says so and the advice names the join first.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	engine = subroutine.db.session.create_engine(subroutine.config.load_settings().database_url)

	try:
		with sqlalchemy.orm.Session(engine) as session:
			thomas = subroutine.domain.users.by_username(session, "thomas")
			people = subroutine.domain.workspaces.create(
				session, slug="hr", title="People", owner=thomas
			)
			subroutine.domain.projects.create(
				session,
				workspace_id=people.id,
				key="secret",
				title="Redundancies",
				visibility="private",
				owner_id=thomas.id,
			)
			session.commit()

	finally:
		engine.dispose()

	warned = run("user", "deactivate", "thomas", "--yes").output

	assert "hr/secret can be seen by nobody" in warned, warned
	assert "user add" in warned, "the way back did not start by joining the workspace"

	listed = run("instance", "projects").output

	assert "hr/secret  Redundancies  (1 member, who cannot see it)" in listed, listed
	assert "you do not belong to hr" in listed, listed
	assert "user add" in listed, listed


def test_the_account_list_says_when_it_stopped (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""§12.2a: a listing that had to stop says so, and names the flag that widens it.

	The directory is paged since `SR#2384`, so a short answer that said nothing would read
	exactly like a complete one.
	"""

	run("init", "--workspace", "Acme")

	for each in range(3):
		run("user", "create", f"person{each}")

	short = run("user", "list", "--limit", "2").output

	assert "…and more" in short
	assert "--limit 4" in short, "the line has to name what would show more"

	whole = run("user", "list", "--limit", "50").output

	assert "…and more" not in whole
	assert "person2" in whole

	# **And a script is told too** (`SR#2624`), on standard error, so standard output is still a
	# list it parses - `journal`'s rule (`SR#2492`).
	scripted = run("user", "list", "--limit", "2", "--json")

	assert len(json.loads(scripted.stdout)) == 2
	assert "…and more" in scripted.stderr, "a script got a page and nothing saying there was more"
	assert "…and more" not in run("user", "list", "--limit", "50", "--json").stderr


def _metacortex (
	session: sqlalchemy.orm.Session,
) -> tuple[
	subroutine.db.models.identity.Workspace,
	subroutine.db.models.identity.User,
	subroutine.db.models.identity.User,
	subroutine.db.models.identity.User,
]:
	"""Return a workspace with its founding owner, an administrator and a member."""

	keanu = subroutine.domain.users.create(session, username="keanu")
	workspace = subroutine.domain.workspaces.create(
		session, slug="metacortex", title="Metacortex", owner=keanu, timezone="UTC"
	)
	carrie_anne = subroutine.domain.users.create(session, username="carrie-anne")
	hugo = subroutine.domain.users.create(session, username="hugo")
	subroutine.domain.workspaces.add_member(session, workspace, carrie_anne, role_key="admin")
	subroutine.domain.workspaces.add_member(session, workspace, hugo, role_key="member")

	return workspace, keanu, carrie_anne, hugo


def test_only_an_owner_makes_demotes_or_removes_an_owner (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`#3813`, decision `#3808`: what an administrator may not do stays an owner's.

	Granting a role asked only ``user:admin``, which an administrator holds as an owner does, so
	an administrator could make any member owner - themselves included - and then delete the
	workspace, or remove the owner who founded it. Every call refused here succeeded before.
	An administrator still grants roles up to administrator and removes anyone but an owner.
	"""

	workspace, keanu, carrie_anne, hugo = _metacortex(session)
	gloria = subroutine.domain.users.create(session, username="gloria")
	administering = subroutine.domain.authentication.Principal(user=carrie_anne)
	workspaces = subroutine.domain.workspaces

	refused: dict[str, typing.Callable[[], object]] = {
		"a newcomer made owner": lambda: workspaces.add_member(
			session, workspace, gloria, role_key="owner", actor=administering
		),
		"a member made owner": lambda: workspaces.set_member_role(
			session, workspace, hugo, role_key="owner", actor=administering
		),
		"themselves made owner": lambda: workspaces.set_member_role(
			session, workspace, carrie_anne, role_key="owner", actor=administering
		),
		"the owner demoted": lambda: workspaces.set_member_role(
			session, workspace, keanu, role_key="admin", actor=administering
		),
		"the owner removed": lambda: workspaces.remove_member(
			session, workspace, keanu, actor=administering
		),
	}

	for case, attempt in refused.items():
		with pytest.raises(subroutine.errors.Forbidden) as raised:
			attempt()

		assert raised.value.detail == (
			"Only an owner of metacortex makes, demotes or removes an owner."
		), case

	roles = {
		holder.username: held.key
		for _found, holder, held in workspaces.members(session, workspace)
	}

	assert roles == {"keanu": "owner", "carrie-anne": "admin", "hugo": "member"}, roles

	workspaces.set_member_role(session, workspace, hugo, role_key="admin", actor=administering)
	workspaces.remove_member(session, workspace, hugo, actor=administering)


def test_an_agent_cannot_make_an_owner_where_no_owner_can_act (
	session: sqlalchemy.orm.Session,
) -> None:
	"""`SR#4276`, L-AA-4 of the cold review of 2026-10-03, decision `#3808` as amended that day.

	An agent holding ``user:admin`` could make itself owner of a workspace whose owners can no
	longer act, with nobody else involved. **Refused, saying a person must**; a person who
	administers it still may.
	"""

	workspace, keanu, carrie_anne, _hugo = _metacortex(session)
	workspaces = subroutine.domain.workspaces
	dozer = subroutine.domain.users.create(
		session, username="dozer", is_service_account=True, responsible_user_id=carrie_anne.id
	)
	workspaces.add_member(session, workspace, dozer, role_key="admin")
	keanu.is_active = False
	session.flush()

	with pytest.raises(subroutine.errors.Forbidden) as refused:
		workspaces.set_member_role(
			session,
			workspace,
			dozer,
			role_key="owner",
			actor=subroutine.domain.authentication.Principal(user=dozer),
		)

	assert (
		"making an owner of a workspace where no owner can act is a person's act"
		in refused.value.detail
	), refused.value.detail

	workspaces.set_member_role(
		session,
		workspace,
		carrie_anne,
		role_key="owner",
		actor=subroutine.domain.authentication.Principal(user=carrie_anne),
	)


@pytest.mark.parametrize("gone", ["deactivated", "only an agent owns it"])
def test_an_administrator_makes_an_owner_where_no_owner_can_act (
	session: sqlalchemy.orm.Session, gone: str
) -> None:
	"""`SR#4004`, M-7 of the cold review of 2026-09-30, and decision `#3808` as revised.

	The only owner could be deactivated, and then every member was refused making an owner and
	nobody could delete the workspace. **An administrator may make an owner once no owner can
	act**, themselves or anybody else, and not before. **No owner who can act is the one
	predicate's answer** (`SR#4569`, decision `#4526`): an agent owning it is not counted, so a
	workspace left to one - as one could be before the only owner was refused stepping down - is
	repaired the same way.
	"""

	workspace, keanu, carrie_anne, hugo = _metacortex(session)
	administering = subroutine.domain.authentication.Principal(user=carrie_anne)
	workspaces = subroutine.domain.workspaces

	with pytest.raises(subroutine.errors.Forbidden):
		workspaces.set_member_role(
			session, workspace, carrie_anne, role_key="owner", actor=administering
		)

	if gone == "deactivated":
		keanu.is_active = False

	else:
		dozer = subroutine.domain.users.create(
			session, username="dozer", is_service_account=True, responsible_user_id=keanu.id
		)
		workspaces.add_member(session, workspace, dozer, role_key="owner")

		# Written as an earlier release could leave it, with the founder stepped down past the
		# rule that now refuses it.
		seated = next(
			found for found, holder, _held in workspaces.members(session, workspace)
			if holder.id == keanu.id
		)
		seated.role_id = workspaces.find_role(session, workspace.id, "member").id

	session.flush()

	workspaces.set_member_role(session, workspace, carrie_anne, role_key="owner", actor=administering)
	session.flush()

	roles = {
		holder.username: held.key
		for _found, holder, held in workspaces.members(session, workspace)
	}

	assert roles["carrie-anne"] == "owner", roles

	# **And with an owner able to act again, the rule is back**: the new owner's colleague, an
	# administrator, may not make a second one.
	workspaces.set_member_role(session, workspace, hugo, role_key="admin", actor=administering)
	session.flush()

	with pytest.raises(subroutine.errors.Forbidden):
		workspaces.set_member_role(
			session,
			workspace,
			hugo,
			role_key="owner",
			actor=subroutine.domain.authentication.Principal(user=hugo),
		)


def test_an_owner_or_the_operator_makes_and_removes_owners (
	session: sqlalchemy.orm.Session,
) -> None:
	"""The other half of decision `#3808`: an owner may, and so may the installation's operator."""

	workspace, keanu, _carrie_anne, hugo = _metacortex(session)
	laurence = subroutine.domain.users.create(session, username="laurence", is_superuser=True)
	owning = subroutine.domain.authentication.Principal(user=keanu)
	operating = subroutine.domain.authentication.Principal(user=laurence)
	workspaces = subroutine.domain.workspaces

	workspaces.set_member_role(session, workspace, hugo, role_key="owner", actor=owning)
	workspaces.set_member_role(session, workspace, hugo, role_key="member", actor=operating)
	workspaces.set_member_role(session, workspace, hugo, role_key="owner", actor=operating)
	workspaces.remove_member(session, workspace, hugo, actor=owning)

	assert "hugo" not in {
		holder.username for _found, holder, _held in workspaces.members(session, workspace)
	}


def test_agent_create_names_a_home_and_pins_only_with_pin (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#4561`, P10 of the cold review of 2026-10-05: one flag was both the home and the pin.

	On an instance with two workspaces a new agent was pinned to the one named, while nothing else
	pins a credential unasked. **``--workspace`` is where it joins, and ``--pin`` pins it there**;
	``--pin`` alone is refused, since the instance would choose the home and this could not say
	which.
	"""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "dojo", "The Dojo")

	home = run("agent", "create", "spar-bot", "--workspace", "dojo").output

	assert "spar-bot (agent), in dojo (" in home, home
	assert "This credential may do everything its owner can do." in home, home

	pinned = run("agent", "create", "deploy-bot", "--workspace", "dojo", "--pin").output

	assert "deploy-bot (agent), in dojo (" in pinned, pinned

	rows = run("token", "list").output.splitlines()
	described = {
		rows[at].split()[1]: rows[at + 1] for at in range(len(rows) - 1) if rows[at].split()[1:2]
	}

	assert "in dojo only" in described["deploy-bot"], rows
	assert "in dojo only" not in described["spar-bot"], rows

	alone = run("agent", "create", "lone-bot", "--pin", expect=1).output

	assert "'--pin' pins it to the workspace '--workspace' names, so it needs one." in alone, alone


def test_a_new_credential_says_what_it_may_do_and_until_when (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4564`, decision `#4527`: ``token create`` named the projects and nothing else.

	A credential nothing narrows was described by nothing at all, and one that stops working
	said so only in ``token list``. **What it may do, then where, then until when**, on the
	command that makes it and on ``whoami`` presenting it - which said nothing of a credential that
	only expires.
	"""

	run("init", "--workspace", "Acme")

	# Decades off, because `whoami` below presents it and an expired credential is refused
	# (`#5549`).
	made = run("token", "create", "--title", "Laptop", "--expires", "2058-01-15").output

	assert "This credential may do everything its owner can do; until 2058-01-1" in made, made
	assert "anything filed underneath" not in made, "it names no project"

	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in made.split() if word.startswith("sr_"))
	)
	answered = run("whoami").output

	assert "This credential may do everything its owner can do; until 2058-01-1" in answered, (
		answered
	)


def test_handing_an_agent_over_names_before_and_after_what_nobody_could_see (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch, piped: None
) -> None:
	"""`SR#5101`, decision `#5097`: ``user transfer`` said only where the agent stops.

	**``lab`` is made in the database**, owned by ``bot``, which answers to the operator, so only
	``bot`` makes it visible to anybody; jo is in another workspace. Named before, and the question
	put: declining leaves ``bot`` where it was, and ``--yes`` hands it over and names ``lab`` again,
	with the way back. An instance that cannot be asked says so rather than reading as *nothing
	stranded*.
	"""

	run("init", "--workspace", "Acme")
	run("workspace", "create", "dojo", "The Dojo")
	run("user", "create", "jo", "--name", "Jo", "--workspace", "dojo")
	run("agent", "create", "bot", "--workspace", "acme")

	engine = subroutine.db.session.create_engine(subroutine.config.load_settings().database_url)

	try:
		with sqlalchemy.orm.Session(engine) as session:
			operator = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.User.username).where(
					subroutine.db.models.identity.User.is_superuser.is_(True)
				)
			).one()
			acme = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.Workspace).where(
					subroutine.db.models.identity.Workspace.slug == "acme"
				)
			).one()
			subroutine.domain.projects.create(
				session,
				workspace_id=acme.id,
				key="lab",
				title="Lab",
				visibility="private",
				owner_id=subroutine.domain.users.by_username(session, "bot").id,
			)
			session.commit()

	finally:
		engine.dispose()

	declined = run("user", "transfer", "bot", "--to", "jo", input="n\n").output

	assert "Nobody will be able to see 1 private project(s): acme/lab" in declined, declined
	assert "Left as it was." in declined and "now answers for" not in declined, declined

	made = run("user", "transfer", "bot", "--to", "jo", "--yes").output

	assert "jo now answers for bot" in made, made
	assert "  acme/lab can be seen by nobody" in made, made
	assert "project share" in made, "and it says how to let somebody back in"

	def older (self: typing.Any, **asked: typing.Any) -> typing.NoReturn:
		"""Answer as an instance from before the question does."""

		raise subroutine.errors.ValidationError(
			"This endpoint does not accept 'to'.", code="unknown_field"
		)

	monkeypatch.setattr(subroutine.clients.local.Client, "unreachable_projects", older)
	unasked = run("user", "transfer", "bot", "--to", operator, input="y\n").output

	assert (
		"Whether this strands a private project was not checked: this instance cannot be asked it."
		in unasked
	), unasked
	assert f"{operator} now answers for bot" in unasked, unasked


def test_an_agent_stopped_in_its_workspace_is_told_why_at_the_terminal (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5105`, decision `#5097`: the terminal says what the instance says, read off ``/v1/me``.

	bot answers to laurence, who has been taken out of Metacortex, so bot is stopped there. It was
	told it was a member of no workspace, which sent its person to the wrong remedy.
	"""

	run("init", "--workspace", "Metacortex", "--username", "laurence")
	run("user", "create", "keanu", "--role", "owner")
	run("user", "create", "bot", "--agent")
	run("user", "remove", "laurence")
	monkeypatch.setenv("SUBROUTINE_LOCAL_USER", "bot")

	refused = run("add", "Order a new phone for reception", expect=1).output

	assert (
		"You are a member of metacortex, and stopped there because laurence, whom you answer to, "
		"is not a member." in " ".join(refused.split())
	), refused
	assert "not a member of any workspace" not in refused, refused


def test_whoami_workspace_list_and_adopting_a_checkout_say_where_an_agent_is_stopped (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#5299`, M-11 of the cold review of 2026-11-11: each blamed the credential, or the project.

	bot answers to laurence, who has been taken out of Metacortex, so bot reaches nothing.
	``whoami`` and ``workspace list`` said no workspace could be read with its credential, and ``use
	--here --project`` that there was no such project, so its person was sent to the wrong remedy.
	"""

	run("init", "--workspace", "Metacortex", "--username", "laurence")
	run("user", "create", "keanu", "--role", "owner")
	run("user", "create", "bot", "--agent")
	run("user", "remove", "laurence")
	monkeypatch.setenv("SUBROUTINE_LOCAL_USER", "bot")
	monkeypatch.chdir(tmp_path)

	for said in (
		run("whoami").output,
		run("workspace", "list").output,
		run("use", "--here", "--project", "inbox", expect=1).output,
	):
		flat = " ".join(said.split())

		assert (
			"You are a member of metacortex, and stopped there because laurence, whom you answer "
			"to, is not a member. Ask an administrator of metacortex to add laurence." in flat
		), said
		assert "can be read with this credential" not in said, said
		assert "There is no project" not in said, said

	assert not (tmp_path / ".subroutine").exists(), "and nothing was adopted"


def test_whoami_and_workspace_list_say_where_an_agent_is_stopped_beside_where_it_reaches (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5299`, decided in `#5285`: an agent told where it is stopped, wherever else it reaches.

	bot is in the Dojo with laurence, and in Metacortex, which laurence has left. Both commands
	listed the Dojo and said nothing of Metacortex.
	"""

	run("init", "--workspace", "Metacortex", "--username", "laurence")
	run("user", "create", "keanu", "--role", "owner")
	run("user", "create", "bot", "--agent")
	run("workspace", "create", "dojo", "The Dojo")
	run("user", "add", "bot", "--role", "member", "--workspace", "dojo")
	run("user", "remove", "laurence", "--workspace", "metacortex")
	monkeypatch.setenv("SUBROUTINE_LOCAL_USER", "bot")

	for said in (run("whoami").output, run("workspace", "list").output):
		reaches = [line for line in said.splitlines() if line.split()[:1] == ["dojo"]]
		flat = " ".join(said.split())

		assert reaches, said
		assert (
			"You are a member of metacortex, and stopped there because laurence, whom you answer "
			"to, is not a member. Ask an administrator of metacortex to add laurence." in flat
		), said
		assert flat.index("dojo") < flat.index("You are a member of"), "below where it reaches"


def test_an_assignee_who_has_left_is_kept_when_sent_back_from_the_terminal (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5302`, on the local client the terminal and the agent tools write through: refused."""

	run("init", "--workspace", "Metacortex", "--username", "laurence")
	run("user", "create", "keanu")
	run("add", "Fix the sign-up form @keanu")
	run("add", "Water the plants")
	run("user", "remove", "keanu")

	kept = run("update", "1", "--assignee", "keanu").output
	refused = run("update", "2", "--assignee", "keanu", expect=1).output

	assert "keanu" in run("show", "1").output, kept
	assert "keanu" in refused, refused


def test_handing_an_agent_over_names_the_agents_that_stop_with_it (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5105`: an agent answering to the one handed over stops where it does, and is named."""

	run("init", "--workspace", "Acme")
	run("user", "create", "thomas", "--name", "Thomas Anderson")
	run("user", "remove", "thomas", "--workspace", "acme")
	run("agent", "create", "deploy-bot", "--workspace", "acme")
	run("agent", "create", "lint-bot", "--workspace", "acme")
	run("user", "transfer", "lint-bot", "--to", "deploy-bot")

	handed = " ".join(run("user", "transfer", "deploy-bot", "--to", "thomas").output.split())

	assert (
		"deploy-bot stops working in acme, where the person it now answers to is not a member."
		in handed
	), handed
	assert "lint-bot, one of deploy-bot's agents, stops working in acme." in handed, handed


def test_agent_create_refuses_the_colleague_profile_and_issues_nothing (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5119`, decision `#5097`: the profile pinned through ``token create`` and not
	through here.

	So ``agent create --profile colleague --workspace acme`` made an agent reaching everything its
	owner could. It is refused before anything is made, and ``token create`` still pins.
	"""

	run("init", "--workspace", "Acme")

	refused = " ".join(
		run("agent", "create", "carl", "--profile", "colleague", "--workspace", "acme", expect=1)
		.output.split()
	)

	assert "The 'colleague' profile is for another person, not an agent." in refused, refused
	assert "'--pin'" in refused, refused
	assert "carl" not in run("user", "list").output, "an account was made before the refusal"

	run("user", "create", "oli")
	run("token", "create", "--username", "oli", "--profile", "colleague", "--workspace", "acme")

	assert "in acme only" in run("token", "list").output


def test_agent_create_names_only_an_agents_profiles_where_one_is_unknown (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5324`, L-2 of the cold review of 2026-11-11: it listed ``colleague``, then refused it.

	``agent create --profile nope`` named the four profiles to choose from, ``colleague`` among
	them, which ``agent create`` refuses as for another person. It names the three an agent may be
	made with; ``token create`` still names all four.
	"""

	run("init", "--workspace", "Acme")

	refused = " ".join(
		run("agent", "create", "carl", "--profile", "nope", "--workspace", "acme", expect=1)
		.output.split()
	)

	assert "There is no 'nope' profile." in refused, refused

	for key in ("worker", "collaborator", "observer"):
		assert f"{key} - " in refused, refused

	assert "colleague" not in refused, refused

	listed = " ".join(
		run("token", "create", "--profile", "nope", "--workspace", "acme", expect=1).output.split()
	)

	assert "colleague - " in listed, listed


def test_handing_an_agent_over_names_a_project_beneath_its_share (
	run: typing.Callable[..., typer.testing.Result], piped: None
) -> None:
	"""`SR#5296`, M-8 of the cold review of 2026-11-11: ``bot`` alone is shared into private
	``lab``, and the operator, whom it answers to, alone into ``bench`` inside it. Handed to hugo,
	a member, ``lab`` stays seen and ``bench`` is seen by nobody - and ``user transfer`` named it
	neither before nor after.
	"""

	run("init", "--workspace", "Acme")
	run("user", "create", "hugo", "--name", "Hugo", "--workspace", "acme")
	run("agent", "create", "bot", "--workspace", "acme")

	engine = subroutine.db.session.create_engine(subroutine.config.load_settings().database_url)

	try:
		with sqlalchemy.orm.Session(engine) as session:
			operator = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.User).where(
					subroutine.db.models.identity.User.is_superuser.is_(True)
				)
			).one()
			acme = session.scalars(
				sqlalchemy.select(subroutine.db.models.identity.Workspace).where(
					subroutine.db.models.identity.Workspace.slug == "acme"
				)
			).one()
			lab = subroutine.domain.projects.create(
				session,
				workspace_id=acme.id,
				key="lab",
				title="Lab",
				visibility="private",
				owner_id=subroutine.domain.users.by_username(session, "bot").id,
			)
			subroutine.domain.projects.create(
				session,
				workspace_id=acme.id,
				key="bench",
				title="Bench",
				parent=lab,
				visibility="private",
				owner_id=operator.id,
			)
			session.commit()

	finally:
		engine.dispose()

	declined = run("user", "transfer", "bot", "--to", "hugo", input="n\n").output

	assert "Nobody will be able to see 1 private project(s):" in declined, declined
	assert "bench" in declined and "Left as it was." in declined, declined

	made = run("user", "transfer", "bot", "--to", "hugo", "--yes").output

	assert "hugo now answers for bot" in made, made
	assert "bench can be seen by nobody" in made, made
