"""Creating the tenancy root, and the one member it cannot exist without.

A workspace is invisible to a person using Subroutine alone — ``subroutine init`` makes
one and never mentions it again (docs/design.md §1.4). It matters here because everything else
hangs off it: the vocabulary, the roles, and the rule that every query is scoped by it.
"""

import datetime
import typing
import uuid

import sqlalchemy
import sqlalchemy.orm

import subroutine.addressing
import subroutine.db.models.identity
import subroutine.db.models.project
import subroutine.db.seed
import subroutine.db.types
import subroutine.domain.accountability
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.dates
import subroutine.domain.events
import subroutine.domain.patch
import subroutine.domain.projects
import subroutine.domain.repair
import subroutine.domain.scoping
import subroutine.domain.settings
import subroutine.domain.text
import subroutine.domain.versions
import subroutine.errors
import subroutine.permissions

#: The role the creating user is given. docs/design.md §10.7 invariant 7 requires at least one
#: owner per workspace, and creating one without its owner would break that between two
#: statements of the same transaction.
FOUNDING_ROLE = "owner"

#: Column widths from docs/design.md §10.6. See `subroutine.domain.text` for why these are checked
#: in Python rather than left to the backend.
MAX_SLUG_LENGTH = 64
MAX_TITLE_LENGTH = 255


#: The project a task with no project is filed in. Named here rather than in ``bootstrap``
#: because this is where an Inbox is made — ``bootstrap`` was the only caller when it owned
#: these, and stopped being so when `#301` moved the creation (§6.14).
INBOX_KEY = "inbox"
INBOX_TITLE = "Inbox"

#: Two statuses and no evidence requirement: the clearest case for the personal template,
#: since the Inbox is where a capture lands before anybody has decided anything about it.
INBOX_TEMPLATE = "personal"


def create (
	session: sqlalchemy.orm.Session,
	*,
	slug: str,
	title: str,
	owner: subroutine.db.models.identity.User,
	description: str | None = None,
	timezone: str | None = None,
	settings: dict[str, typing.Any] | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.identity.Workspace:
	"""Create a workspace, stock its vocabulary, and make ``owner`` its owner.

	All four in one transaction, because a workspace without roles cannot be joined and a
	workspace without an owner cannot be administered — neither is a state worth being
	able to reach.
	"""

	# The instance tier (docs/design.md §7.1). This act happens outside every workspace, so it is
	# checked against the installation rather than against one — and `authorize_instance`
	# honours a token's scopes even for a superuser, which is what makes it safe to hand an
	# agent a token that may do this and nothing else.
	if actor is not None:
		subroutine.domain.authorization.authorize_instance(
			actor, subroutine.permissions.INSTANCE_WORKSPACE_CREATE
		)

	title = subroutine.domain.text.fit(
		subroutine.domain.text.require(title, field="title"),
		field="title",
		limit=MAX_TITLE_LENGTH,
	)
	normalized = validated_slug(session, slug)

	# **`create` takes one as of `#1601`, and until then only `update` did.** So every
	# workspace began without a description and nothing asked for one — `#301` and `#1127`'s
	# asymmetry inverted, a field the update path accepts and the create path had never heard
	# of. `POST /v1/workspaces` did accept it and assigned it to the row *after* this call
	# returned, which meant it reached storage having passed no check at all: a description
	# holding an escape sequence or a NUL was refused on update and stored on create.
	description = subroutine.domain.text.summary(description)

	# Same check as `update`, and it was missing here: `create` took whatever string it was
	# handed, so `{"timezone": "Mars/Olympus"}` was stored and only surfaced later, as a
	# refusal that named the caller's request rather than the workspace holding the bad value.
	#
	# **None is stored as it came, meaning *not stated*** (`#2982`), so the workspace follows
	# the instance's zone and moves when it does. This defaulted to UTC, as did both routes
	# that call it, so no workspace made after the column became nullable ever followed one.
	if timezone is not None:
		subroutine.domain.dates.zone(timezone)

	# **Checked here as `update` checks it, and it was not** (`#1127`). This took whatever map
	# it was handed, so a key `PATCH /v1/workspaces/{slug}` refuses by name was accepted
	# silently by the call that *makes* the workspace — and create is the end a caller reaches
	# first. `#1025` chose *refuse on write, ignore on read* deliberately, so that a typo is
	# caught where somebody can still fix it; create is a write.
	#
	# **`applied` rather than `validated`, with an empty base**, so this is the same call
	# `update` makes rather than a second spelling of it. Merging into `{}` reduces to *refuse
	# an unknown key and read every value*, which is exactly what is wanted here.
	#
	# **No `settings.authorized` call, and that is the decision rather than the omission**
	# (`#2120`). A setting declaring `workspace:admin` is asking *may this actor administer this
	# workspace* — a question with no answer here, because the workspace does not exist until
	# three lines below and its founding member is not added until after that, so the check
	# would refuse the very person creating it. The gate that does apply is a tier up and
	# strictly higher: `instance:workspace_create`, checked at the top of this function, which
	# no role carries and only a superuser holds. What that leaves reachable is a token narrowed
	# to that one verb setting a colour on the workspace it is simultaneously creating and
	# owning, which is nobody else's answer to protect.
	chosen = subroutine.domain.settings.applied(
		{}, dict(settings or {}), scope=subroutine.domain.settings.WORKSPACE
	)

	workspace = subroutine.db.models.identity.Workspace(
		slug=normalized,
		title=title,
		description=description,
		timezone=timezone,
		settings=chosen,
	)
	session.add(workspace)
	session.flush()

	report = subroutine.db.seed.seed_workspace(session, workspace)

	# **After the seeding, because these are the workspace-aware checks** — a setting naming a
	# status refuses one this workspace does not have, and until the line above it has none. So
	# the order is not incidental: validate the *shape* before storing, and the *references*
	# once there is something to refer to.
	#
	# Against what the caller sent rather than against `workspace.settings`, which the seeder
	# has just written its own key into. `update` passes its merged map for the reason its own
	# comment gives; here the merged map and the caller's are the same thing plus that key.
	subroutine.domain.settings.verified(session, workspace.id, chosen)

	# **The founder's membership and the Inbox ask the credential nothing more** (`#4135`, decision
	# `#4136`): founding is one act, and ``instance:workspace_create`` above is what it asks. Both
	# asked again, so a credential narrowed to that verb, which the permission's own description
	# says may found a workspace, was refused ``user:admin`` and then ``project:write`` instead.
	# The actor is still passed, so both record who founded it, with what and by which route.
	_joined(
		session,
		workspace,
		owner,
		find_role(session, workspace.id, FOUNDING_ROLE),
		role_key=FOUNDING_ROLE,
		actor=actor,
	)

	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace",
		entity_id=workspace.id,
		action=subroutine.domain.events.EventAction.CREATED,
		changes={"slug": {"from": None, "to": normalized}},
		actor=actor,
	)
	record_seeding(session, workspace, report, actor=actor)

	# **An Inbox is part of what a workspace is** (`#301`), which is the same argument the
	# paragraph above makes about roles and an owner: a workspace without one refuses every
	# task filed with no project, and that is the ordinary way to file one (§6.14, §1.4).
	#
	# It was `bootstrap`'s job until now, so `init` produced a complete workspace and every
	# other route produced one that could not be captured into — `POST /v1/workspaces` has
	# shipped that since M1. Made here so there is one answer rather than a step each caller
	# has to remember.
	subroutine.domain.projects.create_inbox(
		session,
		workspace_id=workspace.id,
		key=INBOX_KEY,
		title=INBOX_TITLE,
		template=INBOX_TEMPLATE,
		owner_id=owner.id,
		actor=actor,
	)
	session.flush()

	return workspace


def update (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	*,
	slug: str = subroutine.domain.patch.UNSET,
	title: str = subroutine.domain.patch.UNSET,
	description: str | None = subroutine.domain.patch.UNSET,
	timezone: str | None = subroutine.domain.patch.UNSET,
	prioritised_project: subroutine.db.models.project.Project | None = (
		subroutine.domain.patch.UNSET
	),
	settings: dict[str, typing.Any] = subroutine.domain.patch.UNSET,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.identity.Workspace:
	"""Change a workspace, recording only what actually changed.

	Anything left at ``patch.UNSET`` is untouched; passing ``None`` clears the field (§8.3).
	**Everything is validated before anything is assigned**, for the reason ``projects.update``
	gives: the caller holds a live session it may still commit, so a half-applied change that
	raised on the way through would be committed silently alongside whatever else was in flight.

	**The slug may be changed as of `#295`**, and the argument against it did not survive
	being checked. It ran: a project key is an address within one instance, while a slug also
	appears in other people's notes, in shell history and in ``config.toml`` on other
	machines. The third is simply false — no connection and no setting names a workspace, so
	nothing on another machine holds one except a ``.subroutine`` marker, which is exactly
	what renaming a project key already breaks (`#176`). And nothing *inside* the database
	references a slug at all: every table keys on ``workspace_id``, so a rename moves no
	relationship and breaks no join.

	What is left is real and is handled the way `#176` handled it — by counting first and
	saying what stops working, rather than by refusing. The one difference worth respecting is
	that a workspace is a tenancy boundary, so a rename changes the address for everybody who
	can reach it: hence ``WORKSPACE_WRITE`` below, and hence the CLI naming members as well as
	items before it asks.

	``timezone`` may be set to ``None``, and that is meaningful rather than sloppy: null means
	"not stated", which lets the instance's own zone show through (§12.3). It was
	``NOT NULL DEFAULT 'UTC'`` until migration ``233f898a2bee`` precisely because a default here
	shadowed the instance and left a step in the chain nothing could reach.

	``prioritised_project`` is where decision ``#982``'s single pointer is written, and ``None``
	clears it. **Setting one project unsets whatever was prioritised before, atomically and with
	no clearing logic**, because one column holds one value — that is the radio-button semantic
	the design is built on rather than a convenience.

	**It is set from the *workspace* rather than by a route on the project**, deliberately. A
	project-side endpoint would read as a per-project flag, which is the mental model the design
	exists to refuse: there is one fact here and it belongs to the workspace. The command line
	says it the other way round — ``subroutine project prioritise`` — because that is what a
	person says, and a command's shape is not a claim about where the state lives.

	**A project from another workspace is refused rather than stored.** Every caller resolves
	the project through :mod:`subroutine.domain.selection`, which is workspace-scoped, so this is
	defence rather than the only guard — and it stays for `#916`'s reason: a pointer across a
	tenancy boundary would put one workspace's focus inside another's ordering, which is a
	scoping hole, and a check that cannot be reached is cheaper than one that was never written.
	"""

	if actor is not None:
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.WORKSPACE_WRITE,
			workspace_id=workspace.id,
		)

	subroutine.domain.versions.require(workspace, expected_version, noun="This workspace")

	changed: dict[str, typing.Any] = {}

	if slug is not subroutine.domain.patch.UNSET:
		# Validated by the same function `create` uses, so a rename cannot arrive at a name
		# creation would have refused — which is how two paths drift, and how renaming becomes
		# the way to reach a slug nobody could have chosen.
		changed["slug"] = validated_slug(session, slug, except_id=workspace.id)

	if title is not subroutine.domain.patch.UNSET:
		changed["title"] = subroutine.domain.text.fit(
			subroutine.domain.text.require(title, field="title"),
			field="title",
			limit=MAX_TITLE_LENGTH,
		)

	if description is not subroutine.domain.patch.UNSET:
		changed["description"] = subroutine.domain.text.summary(description)

	if settings is not subroutine.domain.patch.UNSET:
		# **What the registry says gates each key, asked before any value is read** (`#2120`).
		# `WORKSPACE_WRITE` above is what changing a workspace's own fields costs; a setting may
		# declare more, and every one the registry holds today does — a workspace's setting is what
		# everything under it inherits, so writing one is administration.
		subroutine.domain.settings.authorized(
			session,
			actor,
			settings,
			scope=subroutine.domain.settings.WORKSPACE,
			workspace_id=workspace.id,
		)

		# **Merged per key rather than replaced**, and validated against the registry — see
		# `domain.settings.applied` for why this one field departs from §8.3's whole-value rule.
		# The dict is *replaced* on the row rather than mutated, which is `#42`: SQLAlchemy does
		# not watch inside a JSON column, so an in-place write is silently never stored.
		changed["settings"] = subroutine.domain.settings.applied(
			workspace.settings, settings, scope=subroutine.domain.settings.WORKSPACE
		)

		# **The half a registry entry cannot check on its own** — a `Kind` has no session, and a
		# setting naming this workspace's own vocabulary needs one. Against the merged map, so a
		# stored key stays checked when something beside it changes.
		subroutine.domain.settings.verified(session, workspace.id, changed["settings"])

	if timezone is not subroutine.domain.patch.UNSET:
		# Validated on the way *in*. Unvalidated, a bad zone is stored happily and then fails
		# on every later date computation with a 422 naming the *request's* timezone — a message
		# about the wrong thing entirely, arriving days after the mistake.
		if timezone is not None:
			subroutine.domain.dates.zone(timezone)

		changed["timezone"] = timezone

	if prioritised_project is not subroutine.domain.patch.UNSET:
		if (
			prioritised_project is not None
			and prioritised_project.workspace_id != workspace.id
		):
			raise subroutine.errors.ValidationError(
				f"{prioritised_project.key!r} is in another workspace, so it cannot be the "
				f"priority here.",
				errors=[
					subroutine.errors.FieldError(
						field="prioritised_project",
						code="invalid_field_value",
						message="A workspace can only prioritise one of its own projects.",
						hint="Name a project in this workspace, or clear the priority.",
					)
				],
			)

		changed["prioritised_project_id"] = (
			None if prioritised_project is None else prioritised_project.id
		)

	before = {name: getattr(workspace, name) for name in changed}

	for name, value in changed.items():
		setattr(workspace, name, value)

	differences = subroutine.domain.events.changes_between(before, changed)

	if differences:
		# **Bumped by hand, and that is still true although the reason has changed.**
		# `db/mixins` puts a `version_id_col` on every versioned mapper now, with its generator
		# **off** (`#927` H-12): SQLAlchemy owns the `WHERE version = :held` and the services
		# own the number. So the row is protected against a lost update either way, and a
		# service that forgets to increment leaves §8.9's check comparing a number that never
		# moves — `expected_version` then silently *passes* for every stale caller, which is a
		# concurrency guard that is present, exercised and useless.
		#
		# This paragraph said *"there is no `version_id_col` on the mapper"* for five days
		# after there was one. Only the incrementing half was still true, so it argued from a
		# false premise to a correct conclusion — the worst kind to leave, because it reads as
		# considered.
		workspace.version += 1

		subroutine.domain.events.record(
			session,
			workspace_id=workspace.id,
			entity_type="workspace",
			entity_id=workspace.id,
			action=subroutine.domain.events.EventAction.UPDATED,
			changes=differences,
			actor=actor,
		)

	session.flush()

	return workspace


def delete (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	*,
	now: datetime.datetime | None = None,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.identity.Workspace:
	"""Move a workspace to the trash, where it stays recoverable (`#704`).

	Soft, and idempotent, exactly as ``projects.delete`` is: when something was thrown away
	is a fact worth not overwriting. **Nothing cascades and nothing needs to.** Every listing
	derives the workspaces it may read from :func:`readable`, which excludes the trash, so a
	deleted workspace takes its projects, items, vocabulary and members out of sight in one
	write — and brings them back the same way. The ref counter is untouched, so a restored
	workspace goes on numbering where it left off.

	**The short name is released**, because the unique index on ``slug`` is partial. That is
	deliberate and is the same rule every other identifier here follows: a plain UNIQUE would
	retire a name permanently, so deleting a typo would cost you the name you meant to type.
	:func:`restore` is where the consequence lands.

	**The last one standing is refused**, and that is the one rule this has that projects do
	not have an exact twin for — ``projects.delete`` refuses the Inbox for the same reason.
	An instance with no live workspace cannot answer the question every personal command asks
	first: ``local.current`` raises *does not belong to any workspace* and tells the reader to
	run ``init``, which is advice that cannot help, and ``bootstrap`` reports the database as
	interrupted part-way through setup. Deleting the only workspace would therefore report
	success and leave an installation whose diagnosis is wrong about itself.
	"""

	if actor is not None:
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.WORKSPACE_DELETE,
			workspace_id=workspace.id,
		)

	subroutine.domain.versions.require(workspace, expected_version, noun="This workspace")

	if workspace.deleted_at is not None:
		return workspace

	_refuse_removing_the_last_workspace(session, workspace)

	workspace.deleted_at = now if now is not None else subroutine.db.types.utcnow()
	workspace.version += 1
	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace",
		entity_id=workspace.id,
		action=subroutine.domain.events.EventAction.DELETED,
		actor=actor,
	)
	session.flush()

	return workspace


def restore (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	*,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.identity.Workspace:
	"""Take a workspace back out of the trash, and everything in it with it (`#704`).

	The same permission as deleting, and the same symmetry: restoring twice is not an error,
	and neither call moves a timestamp that is already where it belongs.

	**The short name it had may not be free any more**, which is the direct cost of the index
	being partial. `#308` met this on project keys and it is worth stating rather than
	discovering: delete a workspace, create another with the same short name, and restoring the
	first would violate the constraint at flush time — an ``IntegrityError`` surfacing as a 500
	and a bare traceback, for an ordinary sequence of three commands. Refused by name here, with
	the way out, because renaming a workspace is something `#295` made possible.
	"""

	if actor is not None:
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.WORKSPACE_DELETE,
			workspace_id=workspace.id,
		)

	subroutine.domain.versions.require(workspace, expected_version, noun="This workspace")

	if workspace.deleted_at is None:
		return workspace

	if _slug_taken(session, workspace.slug, except_id=workspace.id):
		raise subroutine.errors.Conflict(
			f"{workspace.slug!r} is another workspace's short name now.",
			code="duplicate_key",
			errors=[
				subroutine.errors.FieldError(
					field="slug",
					code="duplicate_key",
					message=f"A live workspace already answers to {workspace.slug!r}.",
				)
			],
			hint=f"Rename that one with 'subroutine workspace rename {workspace.slug} "
			f"<new-name>', then restore this.",
		)

	workspace.deleted_at = None
	workspace.version += 1
	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace",
		entity_id=workspace.id,
		action=subroutine.domain.events.EventAction.RESTORED,
		actor=actor,
	)
	session.flush()

	return workspace


def for_restore (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	id_or_slug: str,
) -> subroutine.db.models.identity.Workspace:
	"""Find the workspace a restore is about, preferring the trash (`#704`).

	**A separate function rather than a flag on the ordinary resolver, because a slug in the
	trash is not unique.** The index on ``slug`` is partial, so deleting one frees the name —
	which means a slug can name a deleted workspace *and* a live one at the same time, and can
	name two deleted ones. Both are reachable in four ordinary commands, and both were measured
	rather than imagined: a resolver taking the first match reported *Restored acme* about a
	workspace that had never been deleted, and left the deleted one where it was.

	So the trash is searched first, and a live workspace answers only when nothing in the trash
	does — which is what keeps restoring something already restored a no-op rather than a
	refusal, the way a project's restore behaves.

	Two deleted workspaces sharing a name are refused rather than guessed between, the way
	``selection._by_name`` refuses two projects sharing a key: *there is no such workspace* is
	acted on by checking the spelling, and *there are two* by saying which. An id resolves
	either of them.
	"""

	wanted = id_or_slug.strip()

	# **An installation administrator restores what they may delete** (`SR#5108`, M-23 of the cold
	# review of 2026-10-17, decision `#5097`): the one clause lets them delete any workspace, member
	# or not, and the trash was searched among their memberships alone, so only a workspace's owners
	# could bring it back and one whose owners had left stayed there. ``may_instance`` is the
	# clause's own question, so a pinned or narrowed credential still finds only what it is a
	# member of.
	if subroutine.domain.authorization.may_instance(
		principal, subroutine.permissions.INSTANCE_ADMIN, reading=True
	):
		reachable = list(
			session.scalars(sqlalchemy.select(subroutine.db.models.identity.Workspace))
		)

	else:
		reachable = readable(session, principal, include_deleted=True)

	deleted = [found for found in reachable if found.deleted_at is not None]

	named = [
		found
		for found in deleted
		if subroutine.addressing.names_workspace(wanted, slug=found.slug, identifier=found.id)
	]

	if len(named) == 1:
		return named[0]

	if len(named) > 1:
		listed = ", ".join(
			f"{found.title!r} ({found.id})"
			for found in sorted(named, key=lambda row: row.created_at)
		)

		raise subroutine.errors.ValidationError(
			f"More than one deleted workspace answers to {wanted!r}: {listed}.",
			errors=[
				subroutine.errors.FieldError(
					field="id_or_slug",
					code="invalid_field_value",
					message=f"{wanted!r} names each of: {listed}.",
					hint="Say which, by its id.",
				)
			],
		)

	# Nothing in the trash answers to this, so a live one may — and restoring it is a no-op
	# that reports the row, rather than a 404 about something the caller can plainly see.
	for found in reachable:
		if found.deleted_at is None and subroutine.addressing.names_workspace(
			wanted, slug=found.slug, identifier=found.id
		):
			return found

	raise subroutine.errors.NotFound(
		f"There is no workspace {wanted!r} that you can reach.",
		hint="Only a member of it, or an administrator of this instance, can restore one.",
	)


#: What PostgreSQL serialises the count of live workspaces on (`#3899`): a key no other lock here
#: takes, so a delete waits only for another delete.
_LAST_WORKSPACE = 1_178_001


def _refuse_removing_the_last_workspace (
	session: sqlalchemy.orm.Session, workspace: subroutine.db.models.identity.Workspace
) -> None:
	"""Refuse when this is the only workspace the installation has left.

	**Counted across the instance rather than across what the caller can read**, because the
	damage is instance-wide: it is ``bootstrap`` and ``local.current`` that break, and neither
	of them is looking through anybody's credential. A caller narrowed to one workspace would
	otherwise be told the deletion succeeded while the installation stopped working.

	The disclosure that costs is small and is the same one ``_refuse_removing_the_last_
	administrator`` accepts: the refusal only ever fires when the workspace in front of the
	caller is the only live one, which tells them a count of a thing they can already see.
	"""

	model = subroutine.db.models.identity.Workspace

	# **One caller at a time counts what is left** (`#1178`). Two deletes of the last two
	# workspaces each counted the other as a survivor, and both went through, so the second has to
	# wait for the first and count what it left. **On PostgreSQL, a lock nothing else takes**
	# (`#3899`): locking every live workspace held up filing in all of them while one was deleted,
	# since filing writes its workspace's counter. **On SQLite, a write that changes nothing**:
	# SQLite renders no lock for a read, and a writer there holds its one lock only from its first
	# write, so two callers that counted first both went through.
	if session.get_bind().dialect.name == "postgresql":
		session.execute(sqlalchemy.select(sqlalchemy.func.pg_advisory_xact_lock(_LAST_WORKSPACE)))

	else:
		session.execute(
			sqlalchemy.update(model)
			.where(model.id == workspace.id)
			.values(updated_at=model.updated_at)
			.execution_options(synchronize_session=False)
		)

	survivors = session.scalars(
		sqlalchemy.select(model.id).where(
			model.deleted_at.is_(None), model.id != workspace.id
		)
	).first()

	if survivors is not None:
		return

	raise subroutine.errors.ValidationError(
		f"{workspace.slug!r} is the only workspace here, so it cannot be deleted.",
		errors=[
			subroutine.errors.FieldError(
				field="workspace",
				code="invalid_field_value",
				message="An installation with no workspace cannot file a task, and reports "
				"itself as interrupted part-way through setup.",
			)
		],
		hint="Create the workspace that replaces this one first, then delete this.",
	)


def record_seeding (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	report: subroutine.db.seed.SeedReport,
	*,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> None:
	"""Record that a workspace's vocabulary was seeded, if anything was written.

	One event carrying the version and the counts, rather than ~35 events for individual
	role and status rows — a change feed whose first page is entirely vocabulary is exactly
	the noise the feed exists to cut through (docs/design.md §10.7 invariant 9).

	It matters most on the path that has no creation event to stand in for it: a later
	release seeding new rows into a workspace that already exists. Without this, those rows
	appear with nothing in the history to say where they came from.
	"""

	if report.total == 0:
		return

	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace",
		entity_id=workspace.id,
		action=subroutine.domain.events.EventAction.SEEDED,
		changes={
			"seed_version": {"from": report.from_version, "to": report.to_version},
			"roles": {"from": None, "to": report.roles},
			"statuses": {"from": None, "to": report.statuses},
			"item_types": {"from": None, "to": report.item_types},
			"link_types": {"from": None, "to": report.link_types},
		},
		actor=actor,
	)


def _refuse_a_second_membership (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
) -> None:
	"""Refuse adding somebody who is already in this workspace, by name — item `#1439`.

	**Because the unique index decided it until now, and a constraint is not a sentence.** The
	insert answered ``UNIQUE constraint failed: workspace_member.workspace_id,
	workspace_member.user_id``, wrapped by the client into *"the database could not be read"*
	with a hint to check ``database_url`` — a message about our internals, a false claim about
	what failed, and a remedy pointing at a setting that is correct.

	**Here rather than in the CLI**, so the API and MCP inherit it: three surfaces each growing
	their own check is the defect this codebase keeps finding, and this is the one function all
	of them pass through.

	**It says who they already are**, which is the fact the reader needs and is one query the
	insert was about to make anyway. Nothing here *changes* the role — doing it quietly would
	be a permission moved by a command whose own docstring says a role is named rather than
	assumed. That is :func:`set_member_role`, which the hint names: this refusal is where a
	reader meets the question, so it is where the answer has to be.
	"""

	# **The role's key, not the membership row**, because the row carries an id and the reader
	# needs the word. One join rather than a second query: the answer is a sentence about what
	# they may already do, and fetching the membership only to look the role up afterwards
	# would be two questions where the database can answer one.
	member = subroutine.db.models.identity.WorkspaceMember
	held = session.scalars(
		sqlalchemy.select(subroutine.db.models.identity.Role.key)
		.join(member, member.role_id == subroutine.db.models.identity.Role.id)
		.where(member.workspace_id == workspace.id, member.user_id == user.id)
	).one_or_none()

	if held is None:
		return

	raise subroutine.errors.Conflict(
		f"{user.username} is already {held} in {workspace.slug}.",
		hint=f"Nothing to do, unless you meant to change what they may do there - "
		f"'subroutine user role {user.username} <role>' moves them.",
	)


def _refuse_an_owner_to_anybody_but_an_owner (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	*roles: subroutine.db.models.identity.Role,
	actor: subroutine.domain.authentication.Principal | None,
	making: subroutine.db.models.identity.Role | None = None,
) -> None:
	"""Refuse making, demoting or removing an owner unless an owner asks - decision `#3808`.

	**An owner is a role that may delete the workspace**, the one thing the seeded owner may do and
	the administrator may not: *Everything an owner can do, except delete the workspace itself*.
	Granting a role asked only ``user:admin``, which both hold, so an administrator could make any
	member owner - themselves included - and then delete the workspace, or remove the owner who
	founded it (`#3813`). So a role carrying ``workspace:delete`` is granted, taken away or removed
	only by somebody who holds it. Whoever administers the installation still may, by the one
	clause that lets them administer and delete any workspace (docs/design.md §7.3).

	**Asked by the permission, not by the role's key**, since a workspace's roles are its own to
	rename and a key would stop naming its owners the day it did.

	**Unless no owner can act, when an administrator may make one** (`#4004`, decision `#3808` as
	revised on 2026-09-30). The only owner could be deactivated, and then nobody in the workspace
	could make an owner or delete it. ``making`` is the role being granted, so demoting and removing
	an owner stay an owner's. **No owner who can act is the one predicate's answer** (`SR#4569`,
	decision `#4526`): people only, so a workspace only an agent owns is one a person may repair.
	"""

	if actor is None:
		return

	if not any(_deletes(role) for role in roles):
		return

	taking = [role for role in roles if role is not making]
	repairing = (
		making is not None
		and _deletes(making)
		and not any(_deletes(role) for role in taking)
		and not subroutine.domain.repair.repairers(
			session, subroutine.domain.repair.Ownership(workspace.id)
		)
	)

	# **A person's act, asked before the permission and the superuser's way past it** (`SR#4565`,
	# decision `#4515`; `#4276`, decision `#3808` as amended on 2026-10-03): an agent holding
	# ``user:admin`` could make itself owner of a workspace where no owner can act with nobody else
	# involved, and a superuser agent still could, because this was asked after the bypass (G3 of
	# the cold review of 2026-10-05).
	if repairing:
		subroutine.domain.accountability.refuse_a_person_act(
			session, subroutine.permissions.MAKING_AN_OWNER_WHERE_NONE_CAN_ACT, by=actor.user
		)

	failure = subroutine.domain.authorization.refusal(
		session, actor, subroutine.permissions.WORKSPACE_DELETE, workspace_id=workspace.id
	)

	if failure is None or repairing:
		return

	# **The owner sentence only where the role is what refused** (`SR#5107`, M-23 of the cold review
	# of 2026-10-17; `#4020` before it): every other failure is the credential's or the session's,
	# and its own sentence says so. Asked the other way round, by listing the credential's failures,
	# an owner working through the agent tools was told that only an owner may, about a workspace
	# they own, and sent to ask one; a kind added later would have fallen into the same sentence.
	if failure is not subroutine.domain.authorization.AuthorizationFailure.ROLE_LACKS_PERMISSION:
		subroutine.domain.authorization.authorize(
			session, actor, subroutine.permissions.WORKSPACE_DELETE, workspace_id=workspace.id
		)

	raise subroutine.errors.Forbidden(
		f"Only an owner of {workspace.slug} makes, demotes or removes an owner.",
		hint="Ask an owner of this workspace, or whoever runs this instance.",
	)


def _deletes (role: subroutine.db.models.identity.Role) -> bool:
	"""Report whether a role may delete its workspace, which is what makes it an owner's."""

	return subroutine.permissions.WORKSPACE_DELETE in (role.permissions or [])


#: What a role grants that administers the workspace, which an account that cannot act may not gain.
_ADMINISTERING = frozenset(
	{subroutine.permissions.WORKSPACE_ADMIN, subroutine.permissions.WORKSPACE_DELETE}
)


def _refuse_administering_by_who_cannot_act (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
	role: subroutine.db.models.identity.Role,
	*,
	seated: bool,
	held: subroutine.db.models.identity.Role | None = None,
) -> None:
	"""Refuse a role that administers the workspace to an account that cannot act - `SR#5309`.

	**One rule for making somebody the owner of a workspace and of a project** (decision `#5285`,
	L-1 of the cold review of 2026-11-11, in `SR#5104`'s words): gloria, who had left, was made
	owner, and the workspace gained an owner who could do nothing. Somebody returning is reactivated
	first.

	**Asked by the permission**, as :func:`_deletes` is, since a workspace's roles are its own to
	rename. **Only a member is asked about this workspace** (Simon, 2026-11-18): nobody being added
	is one yet, and an active agent whose person is not here may be added before them, listed as
	stopped until they arrive. A member's agent whose person was taken out has stopped, and is
	refused.

	**Only for what the change adds** (`SR#5537`, a bullet of L-2 of the cold review of 2026-11-30,
	decision `#5515`): a departed owner moved down to administrator was refused, with a hint to
	choose somebody who can act, though a demotion adds no power. Refused only where the role gives
	``workspace:admin`` or ``workspace:delete`` that ``held``, the role they hold now, did not -
	nothing where they are being added - so a departed administrator made owner still is.
	"""

	adds = _ADMINISTERING.intersection(role.permissions or []) - set(
		() if held is None else held.permissions or []
	)

	if not adds:
		return

	if subroutine.domain.accountability.can_act(
		session, user, workspace_id=workspace.id if seated else None
	):
		return

	raise subroutine.errors.ValidationError(
		f"{user.username} "
		f"{'has stopped working here' if user.is_service_account else 'has left'}, "
		f"so they cannot administer {workspace.slug}.",
		errors=[
			subroutine.errors.FieldError(
				field="role",
				code="invalid_field_value",
				message=f"{user.username} cannot act here.",
				hint="Choose somebody who can act.",
			)
		],
	)


def add_member (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
	*,
	role_key: str,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.identity.WorkspaceMember:
	"""Give a user a role in a workspace.

	**Requires ``user:admin``, and did not check anything at all until `#188`.** It took an
	actor, recorded an event attributed to it, and performed no check — while `CLAUDE.md`'s list
	of the services that check permissions named this one explicitly. It was not exploitable
	only because nothing reached it: no endpoint, no command. `#174` is what changes that, which
	is why this is being fixed in the same sitting rather than after.

	``user:admin`` rather than ``workspace:write``, because deciding who belongs in a
	workspace is not the same act as doing work in one — and a member who can add members can
	grant themselves anything the roles allow.
	"""

	if actor is not None:
		# **`user:admin`, which is what both published descriptions of it say** (`#930`).
		# `permissions.py` calls it "managing who belongs to this workspace — inviting,
		# removing, changing a member's role" and `COVERAGE` says "who belongs to this
		# workspace"; this checked `workspace:admin`, so the verb named for the job gated
		# nothing and the verb named for something else did it.
		#
		# **A no-op for every role and not for a token.** Measured: `workspace:admin` and
		# `user:admin` are held by owner and admin and by nobody else, so
		# no seeded role changes hands here — but a token scoped `user:admin` could not
		# administer membership and one scoped `workspace:admin` could, which is backwards
		# from what an operator reading either description would expect.
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.USER_ADMIN,
			workspace_id=workspace.id,
		)

	_refuse_a_second_membership(session, workspace, user)

	role = find_role(session, workspace.id, role_key)
	_refuse_an_owner_to_anybody_but_an_owner(session, workspace, role, actor=actor, making=role)
	_refuse_administering_by_who_cannot_act(session, workspace, user, role, seated=False)

	return _joined(session, workspace, user, role, role_key=role_key, actor=actor)


def _joined (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
	role: subroutine.db.models.identity.Role,
	*,
	role_key: str,
	actor: subroutine.domain.authentication.Principal | None,
) -> subroutine.db.models.identity.WorkspaceMember:
	"""Write a membership somebody has already been allowed to make, and record who made it.

	:func:`add_member` asks first, and :func:`create` asks nothing more of the founder's own
	membership, since founding has been asked (decision `#4136`).
	"""

	membership = subroutine.db.models.identity.WorkspaceMember(
		workspace_id=workspace.id, user_id=user.id, role_id=role.id
	)
	session.add(membership)
	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace_member",
		entity_id=membership.id,
		action=subroutine.domain.events.EventAction.CREATED,
		changes={"user_id": {"from": None, "to": user.id}, "role": {"from": None, "to": role_key}},
		actor=actor,
	)

	return membership


def set_member_role (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
	*,
	role_key: str,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.identity.WorkspaceMember:
	"""Change what somebody may do in a workspace they are already in — item `#1440`.

	**A third verb rather than a flag on ``add_member``**, because ``add`` is documented as
	letting somebody work in a workspace and doing this under that name would make one word
	mean two acts on either half of its domain. That is `#1444`'s first conflict, where the
	answer was also to split the verbs rather than to rename one.

	**What it was before is recorded on the event and reported by nothing.** A caller cannot be
	handed it without either a second round trip — whose answer is stale the moment a race
	exists — or a field on a published view that is not a property of a membership. So the
	command confirms the role somebody now holds, and *bob went from member to admin* is read
	where every other change of this kind is read, which is `#1429`'s split between the record
	and the confirmation.

	``user:admin``, which is the same verb ``add_member`` and ``remove_member`` check and is
	described as *managing who belongs to this workspace and what they may do here*. This is
	the half of that description nothing implemented.
	"""

	if actor is not None:
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.USER_ADMIN,
			workspace_id=workspace.id,
		)

	member = subroutine.db.models.identity.WorkspaceMember
	role = subroutine.db.models.identity.Role

	row = (
		session.execute(
			sqlalchemy.select(member, role)
			.join(role, role.id == member.role_id)
			.where(member.workspace_id == workspace.id, member.user_id == user.id)
		)
		.first()
	)

	if row is None:
		raise subroutine.errors.NotFound(
			f"{user.username} is not a member of {workspace.slug}.",
			hint=f"'subroutine user add {user.username} --role {role_key} "
			f"--workspace {workspace.slug}' puts them in it.",
		)

	found, held = row
	wanted = find_role(session, workspace.id, role_key)

	# **Nothing written when nothing differs**, which is not only tidiness: an event saying a
	# role changed when it did not is a false line in the one record somebody reads to find
	# out who granted what, and `TimestampMixin` would move ``updated_at`` besides.
	if wanted.id == found.role_id:
		return found

	# **Both ends**: making somebody owner, and moving an owner to anything else (`#3813`).
	_refuse_an_owner_to_anybody_but_an_owner(
		session, workspace, held, wanted, actor=actor, making=wanted
	)
	_refuse_administering_by_who_cannot_act(
		session, workspace, user, wanted, seated=True, held=held
	)

	# **The guard is reached from here too, and it was written for removals only** — a
	# demotion strands a workspace exactly as a removal does, by a different verb, and the
	# rule could not see it because it takes the membership being deleted. Asked only of what
	# the role being granted gives up: moving one administrator to another administering role
	# takes nothing away. **Ownership too** (`SR#4569`, decision `#4526`): the only owner who can
	# act no longer demotes themselves, and makes somebody else an owner first.
	_refuse_leaving_nobody_to_repair(
		session,
		workspace,
		found,
		administering=subroutine.permissions.WORKSPACE_ADMIN not in (wanted.permissions or []),
		owning=subroutine.permissions.WORKSPACE_DELETE not in (wanted.permissions or []),
	)

	found.role_id = wanted.id
	session.flush()

	# **The keys, not the ids.** ``add_member`` records the role's key for the same reason:
	# a change somebody has to read as a sentence cannot be two UUIDs, and the register that
	# renders these has no way to look a role up.
	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace_member",
		entity_id=found.id,
		action=subroutine.domain.events.EventAction.UPDATED,
		changes={"role": {"from": held.key, "to": wanted.key}},
		actor=actor,
	)

	return found


#: One membership with the three rows it joins, already loaded. Returned instead of the bare
#: join row so that rendering a listing is not `#39`'s N+1 with a different name on it.
Membership = tuple[
	subroutine.db.models.identity.WorkspaceMember,
	subroutine.db.models.identity.User,
	subroutine.db.models.identity.Role,
]


def members (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	*,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> list[Membership]:
	"""Return who belongs to this workspace and with what role — item ``#174``.

	Requires ``workspace:read``: knowing who you are working alongside is part of working in a
	workspace, and it is the question anybody about to add or remove somebody has to ask first.
	"""

	if actor is not None:
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.WORKSPACE_READ,
			workspace_id=workspace.id,
		)

	member = subroutine.db.models.identity.WorkspaceMember
	account = subroutine.db.models.identity.User
	role = subroutine.db.models.identity.Role

	rows = session.execute(
		sqlalchemy.select(member, account, role)
		.join(account, account.id == member.user_id)
		.join(role, role.id == member.role_id)
		.where(member.workspace_id == workspace.id, account.deleted_at.is_(None))
		.order_by(account.created_at, account.username)
	).all()

	return [(found, holder, held) for found, holder, held in rows]


def remove_member (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
	*,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> None:
	"""Take somebody out of a workspace — item ``#174``.

	**Worth having beside ``add_member`` rather than later**, for the reason `#140` gives about
	anything that can be added: somebody added by mistake sees a private project they should
	not, and a membership that can only be granted is one whose mistakes are permanent.

	**The last administrator cannot be removed.** A workspace nobody can administer is one where
	the remedy for every later mistake — including this one — has been thrown away, and it
	cannot be undone from inside. **Nor the last owner who can act, nor the last person who can
	see a private project here** (`SR#4569`, decision `#4526` and Simon's answer of 2026-10-09):
	one predicate, people only, holds every last one, and each refusal says what to do first.

	**Their private views here stay** (`SR#4569`, decision `#4526`, reversing `#3142`), as
	deactivating them keeps them: out of reach while they are not a member, and theirs again if
	they are added back. Their shared ones stay too, for the workspace they were shared with, and
	an administrator may forget one.
	"""

	if actor is not None:
		subroutine.domain.authorization.authorize(
			session,
			actor,
			subroutine.permissions.USER_ADMIN,
			workspace_id=workspace.id,
		)

	model = subroutine.db.models.identity.WorkspaceMember
	found = session.scalars(
		sqlalchemy.select(model).where(
			model.workspace_id == workspace.id, model.user_id == user.id
		)
	).first()

	if found is None:
		# **This named `subroutine workspace members`, which has never existed** (`#1709`), so
		# somebody acting on it was refused a second time about an unknown command rather than
		# about the account they typed. Nothing at a terminal lists a workspace's membership —
		# the route, the domain function and the client method are all built and no command
		# calls them, which is `#1710`.
		#
		# **So the hint answers the likelier mistake instead of promising the listing.** Being
		# told somebody is not a member when you meant to remove them is nearly always a
		# misspelt username, and `user list` is a real command that settles that.
		raise subroutine.errors.NotFound(
			f"{user.username} is not a member of {workspace.slug}.",
			hint="Nothing was changed. Check the spelling - 'subroutine user list' shows who "
			"is on this instance.",
		)

	held = session.get(subroutine.db.models.identity.Role, found.role_id)

	if held is not None:
		_refuse_an_owner_to_anybody_but_an_owner(session, workspace, held, actor=actor)

	_refuse_leaving_nobody_to_repair(session, workspace, found, administering=True, owning=True)
	_refuse_stranding_a_private_project(session, workspace, user, actor=actor)

	subroutine.domain.events.record(
		session,
		workspace_id=workspace.id,
		entity_type="workspace_member",
		entity_id=found.id,
		action=subroutine.domain.events.EventAction.DELETED,
		changes={"user_id": {"from": user.id, "to": None}},
		actor=actor,
	)

	session.delete(found)
	session.flush()


def _refuse_leaving_nobody_to_repair (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	losing: subroutine.db.models.identity.WorkspaceMember,
	*,
	administering: bool,
	owning: bool,
) -> None:
	"""Refuse an act that would leave a workspace with nobody to administer it, or no owner.

	``losing`` is the membership about to stop administering or owning — removed outright, or moved
	to a role that does not carry what it did. **It was named ``going`` and read as being about
	removals**, which is why `#1440`'s demotion went past it: the hazard is the same and only the
	verb differs. A workspace with no administrator cannot be repaired from inside, including by
	granting somebody the role that would repair it.

	**Counted by the one predicate** (`SR#4569`, decision `#4526`): people who can act, so an agent
	administering it no longer counts (reversing `#4020`), and **ownership too**, which had no rule
	at all (G10 of the cold review of 2026-10-05) - the only owner who can act makes somebody else
	an owner before leaving or stepping down. Refusing only a change from somebody to nobody: a scope
	nobody could repair already is not this act's to refuse.
	"""

	# **The workspace is locked before anybody is counted** (`#1178`), so two callers each removing
	# or demoting one of the last two cannot each count the other as staying.
	subroutine.domain.repair.lock_for_counting(session, workspace.id)

	if administering and _strands(
		session, subroutine.domain.repair.Administration(workspace.id), losing.user_id
	):
		raise subroutine.errors.ValidationError(
			f"{workspace.slug} would be left with nobody who can administer it.",
			hint=(
				"Give somebody else an administrator's role there first. A workspace with no "
				"administrator cannot be repaired from inside it."
			),
		)

	if owning and _strands(
		session, subroutine.domain.repair.Ownership(workspace.id), losing.user_id
	):
		raise subroutine.errors.ValidationError(
			f"{workspace.slug} would be left with no owner who can act.",
			hint="Make somebody else an owner there first.",
		)


def _strands (
	session: sqlalchemy.orm.Session, scope: subroutine.domain.repair.Scope, account: uuid.UUID
) -> bool:
	"""Report whether taking this one account out of a scope leaves nobody who could repair it."""

	could = subroutine.domain.repair.repairers(session, scope)

	return account in could and not could - {account}


def _refuse_stranding_a_private_project (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	user: subroutine.db.models.identity.User,
	*,
	actor: subroutine.domain.authentication.Principal | None,
) -> None:
	"""Refuse taking somebody out of a workspace where they are the last person to see a project.

	**As unsharing them is refused** (`SR#4569`, Simon's answer of 2026-10-09): belonging to the
	workspace is what grants reach at all (`#1860`), so taking them out of it strands every private
	project only they could see, as surely as taking their row away. Asked of the projects they,
	or an agent that answers to them, hold a row on (`SR#4944`), since only those can they be the
	last to see. **Taking an agent out strands nothing**: its rows stay, as a person's do, and
	whoever it answers to goes on seeing through them.

	**Named only to a caller who can see them** (`SR#5100`, H-4 of the cold review of 2026-10-17,
	decision `#4521`): an administrator who could not see a private project read its key, and who
	alone sees it, member by member. One the caller cannot see is *something you cannot see*, and
	the hint names the person being taken out, who can, rather than an act on a project the caller
	cannot reach.
	"""

	project = subroutine.db.models.project.Project
	membership = subroutine.db.models.project.ProjectMember
	held = session.scalars(
		sqlalchemy.select(project)
		.where(
			project.id.in_(
				sqlalchemy.select(membership.project_id).where(
					membership.user_id.in_(subroutine.domain.accountability.sees_as(user.id))
				)
			),
			project.workspace_id == workspace.id,
			project.visibility == "private",
			# **The trash too** (`SR#5313`, decision `#5285`): a private project in it only
			# they see is theirs to restore, and was left to nobody.
		)
		.order_by(project.key)
	)
	stranded = [one for one in held if _strands(session, one, user.id)]

	if not stranded:
		return

	keys = [subroutine.domain.projects.key_named_to(session, actor, one) for one in stranded]
	seen = [key for key in keys if key is not None]
	named = seen if len(seen) == len(keys) else [*seen, subroutine.domain.scoping.UNSEEN]

	# **Counted from what is named** (`SR#5310`, L-1 of the cold review of 2026-11-11, decision
	# `#4521`): every project the caller cannot see is one *something you cannot see*, so a pronoun
	# counted from the projects stranded told them there were several.
	one = len(named) == 1
	sharing = "it" if one else "each"
	hint = f"Share {sharing} with somebody else first, or make it public."

	# **Restored before it is shared** (`SR#5313`, Simon's answer of 2026-11-21, which `#5515`
	# records): a project in the trash is neither shared nor made public, so the hint says how it
	# comes out first.
	if any(row.deleted_at is not None for row in stranded):
		hint = subroutine.domain.projects.trash_hint(
			session,
			workspace.id,
			user,
			asking=actor is None or actor.user.id != user.id,
			several=not one,
			actor=actor,
		)

	# **One neutral sentence where any is unseen** (`SR#5534`, Open Question 1 of the cold review
	# of 2026-11-30, decision `#5515`): live or in the trash alike, so the words tell neither apart,
	# nor say what that person's role allows. Their own account, on a credential that may not read
	# it, is not asked to ask itself.
	if len(seen) != len(keys):
		see = f"let somebody else see {'it' if one else 'them'} first."
		hint = (
			see.capitalize()
			if actor is not None and actor.user.id == user.id
			else f"Ask {user.username} to {see}"
		)

	raise subroutine.errors.ValidationError(
		f"{user.username} is the only person who can see {', '.join(named)}, so taking them "
		f"out of {workspace.slug} would leave no person able to reach {'it' if one else 'them'}.",
		hint=hint,
	)


def readable (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	*,
	include_deleted: bool = False,
) -> list[subroutine.db.models.identity.Workspace]:
	"""Return every workspace this principal may read, oldest first.

	Membership is what grants reach, so this is the member rows joined to their workspaces.
	A token pinned to one workspace narrows the result to that one — which is the whole
	point of pinning, and doing it here means every caller inherits it rather than each
	remembering to (docs/design.md §7.3).

	**This is where a deleted workspace stops existing**, and that is the whole of `#704`'s
	exclusion rather than a step in it. Every listing in the application derives the ids it
	scopes by from here, so one ``WHERE`` takes a workspace's projects, items, comments,
	vocabulary and history out of sight together — including the features nobody has written
	yet. ``include_deleted`` is for :func:`restore` and its route, which have to name a row in
	the trash in order to bring it back.
	"""

	# **Asked of the one predicate the permission check asks** (`#4674`): membership, a pin, a
	# narrowing to some projects (`#4555`) and an agent's person (`#4546`) were spelled here and again
	# there.
	workspace = subroutine.db.models.identity.Workspace

	return list(
		session.scalars(
			sqlalchemy.select(workspace)
			.where(
				subroutine.domain.authorization.reaches(
					session, principal, workspace.id, include_deleted=include_deleted
				)
			)
			.order_by(workspace.created_at)
		)
	)


def find_role (
	session: sqlalchemy.orm.Session, workspace_id: uuid.UUID, key: str
) -> subroutine.db.models.identity.Role:
	"""Return a workspace's role by key, or say which keys exist."""

	# Half a character is refused as text before it is looked up (`#4428`).
	subroutine.domain.text.readable(key, field="role")

	model = subroutine.db.models.identity.Role

	role = session.scalars(
		sqlalchemy.select(model).where(model.workspace_id == workspace_id, model.key == key)
	).one_or_none()

	if role is not None:
		return role

	available = sorted(
		session.scalars(sqlalchemy.select(model.key).where(model.workspace_id == workspace_id))
	)

	raise subroutine.errors.ValidationError(
		f"This workspace has no role called {key!r}.",
		errors=[
			subroutine.errors.FieldError(
				field="role",
				code="not_found",
				message=f"No role with key {key!r} exists in this workspace.",
				hint=f"Roles here: {', '.join(available)}." if available else None,
			)
		],
	)


def validated_slug (
	session: sqlalchemy.orm.Session,
	slug: str,
	*,
	except_id: uuid.UUID | None = None,
) -> str:
	"""Return the stored form of a workspace short name, or refuse and say which rule it broke.

	**One copy, shared by ``create`` and ``update``** (`#295`). A rename has to arrive at a
	name creation would have accepted, or the two paths drift and renaming becomes the way to
	get a slug nobody could have chosen. Five rules, in the order a reader meets them: it must
	contain something usable, fit the length, begin with a letter, not be a reserved word, and
	not already be in use.

	``except_id`` is the workspace being renamed, which must not collide with itself. Renaming
	``acme`` to ``acme`` is a no-op rather than a duplicate-key conflict — and that call
	arrives from any client that sends every field whether or not it changed.
	"""

	normalized = normalize_slug(slug)

	if not normalized:
		raise subroutine.errors.ValidationError(
			"A workspace needs a short name made of letters, numbers and hyphens.",
			errors=[
				subroutine.errors.FieldError(
					field="slug",
					code="invalid_field_value",
					message=f"{slug!r} contains nothing usable as a short name.",
					hint="Try something like 'metacortex' or 'personal'.",
				)
			],
		)

	normalized = subroutine.domain.text.fit(
		normalized, field="slug", limit=MAX_SLUG_LENGTH, label="short name"
	)

	# **A short name must begin with a letter, and this is structural rather than cosmetic.**
	# §5.4 forces the same on a project key so that `/v1/tasks/42` and `/v1/projects/WEB`
	# cannot be confused; §13.7 then made a workspace slug the middle segment of
	# `connection/workspace/ref`, and gave it no equivalent rule. A slug of `2026` reads as a
	# number wherever an address is written, and `subroutine use 2026` is a sentence nobody can
	# parse at a glance.
	if not normalized[0].isascii() or not normalized[0].isalpha():
		raise subroutine.errors.ValidationError(
			"A workspace's short name has to start with a letter.",
			errors=[
				subroutine.errors.FieldError(
					field="slug",
					code="invalid_field_value",
					message=f"{normalized!r} starts with {normalized[0]!r}.",
					hint="A short name is part of an address - 'work/metacortex/42' - so it must not "
					"read as a number. Try 'metacortex' or 'personal'.",
				)
			],
		)

	if subroutine.addressing.is_reserved_workspace_word(normalized):
		raise subroutine.errors.ValidationError(
			f"{normalized!r} cannot be a workspace's short name.",
			errors=[
				subroutine.errors.FieldError(
					field="slug",
					code="invalid_field_value",
					message=f"{normalized!r} is reserved, because it means something else in "
					"an address or a command.",
					hint="Reserved short names: "
					f"{', '.join(sorted(subroutine.addressing.RESERVED_WORKSPACE_WORDS))}.",
				)
			],
		)

	if _slug_taken(session, normalized, except_id=except_id):
		raise subroutine.errors.Conflict(
			f"A workspace called {normalized!r} already exists.",
			code="duplicate_key",
			errors=[
				subroutine.errors.FieldError(
					field="slug",
					code="duplicate_key",
					message=f"The short name {normalized!r} is already in use.",
				)
			],
		)

	return normalized


def normalize_slug (slug: str) -> str:
	"""Return the stored form of a workspace short name: :func:`subroutine.addressing.normalize_slug`."""

	return subroutine.addressing.normalize_slug(slug)


def named_live (
	session: sqlalchemy.orm.Session, wanted: str
) -> subroutine.db.models.identity.Workspace | None:
	"""Return the live workspace a written id or short name means: its id first, then its name.

	**The one reading for a caller outside the workspace** (`#4315`, of the cold review of
	2026-10-03). The server's administrator lookup tried an id and then a short name, and the local
	client's tried only the id where the text parsed as one, so a short name of 32 hex digits was
	found over HTTP and refused locally. An id first, so a short name that reads as an id cannot
	shadow the workspace it names.
	"""

	model = subroutine.db.models.identity.Workspace
	named, short = subroutine.addressing.workspace_named(wanted)
	live = sqlalchemy.select(model).where(model.deleted_at.is_(None))

	if named is not None:
		found: subroutine.db.models.identity.Workspace | None = session.scalars(
			live.where(model.id == named)
		).first()

		if found is not None:
			return found

	return session.scalars(live.where(model.slug == short)).first()


def _slug_taken (
	session: sqlalchemy.orm.Session, slug: str, *, except_id: uuid.UUID | None = None
) -> bool:
	"""Report whether a live workspace already uses this short name.

	Deleted workspaces are ignored, matching the partial unique index: a name in the trash
	is available again. ``except_id`` exempts the workspace asking, so renaming one to the
	name it already has is not a conflict with itself.
	"""

	model = subroutine.db.models.identity.Workspace
	statement = sqlalchemy.select(model.id).where(
		model.slug == slug, model.deleted_at.is_(None)
	)

	if except_id is not None:
		statement = statement.where(model.id != except_id)

	return session.scalars(statement).first() is not None


#: One workspace as the installation sees it: what it is called, how many people can reach it,
#: and whether the caller asking is one of them. **Nothing from inside it**, which is the whole
#: point — this answers *what exists here*, and reading a workspace's contents still needs
#: membership.
class OnInstance(typing.NamedTuple):
	"""A workspace, its membership count, and whether the caller belongs to it."""

	workspace: subroutine.db.models.identity.Workspace
	members: int
	joined: bool


def on_instance (
	session: sqlalchemy.orm.Session,
	*,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> list[OnInstance]:
	"""Return every live workspace on this installation, oldest first — item `#1418`.

	**Discovery, not reach.** :func:`readable` is unchanged and still says membership is what
	grants reach, so nothing a workspace *contains* widens: every listing of tasks, documents
	and projects derives its workspace ids from ``selection.workspace``, which goes through
	``readable``. What this answers is the narrower question nothing answered at all — *what
	exists on this installation* — and it was the absence of that answer that let a workspace
	sit here for eighteen days invisible to the person who owns the instance.

	**Requires ``instance:admin``**, which no role carries and only a superuser holds. That is
	the same verb that gates a backup and the same population that can already create a
	workspace, so this grants nothing to anybody who could not already make one nobody else
	could see.

	**The failure it exists to prevent is an empty list.** Anybody with
	``instance:workspace_create`` can make a workspace the instance owner is not in, and until
	now the owner's answer to *what is here* silently omitted it — which reads as *there is
	nothing there* rather than as *there is something you cannot see*.
	"""

	if actor is not None:
		# **The pin is refused there too** (`SR#2282`, `#4006`): a token pinned to one workspace
		# listed every workspace on the installation until it was.
		subroutine.domain.authorization.authorize_instance(
			actor, subroutine.permissions.INSTANCE_ADMIN, reading=True
		)

	workspace = subroutine.db.models.identity.Workspace
	member = subroutine.db.models.identity.WorkspaceMember

	# **``.all()`` is load-bearing.** A `Result` has a `.keys()`, so `dict()` treats it as a
	# mapping and raises `TypeError: 'ChunkedIteratorResult' object is not subscriptable`. This is
	# a recorded trap in this project, and it arrived both times as a ruff C416 suggestion taken
	# on working code.
	counts = dict(
		session.execute(
			sqlalchemy.select(member.workspace_id, sqlalchemy.func.count())
			.group_by(member.workspace_id)
		).all()
	)

	mine = (
		set()
		if actor is None
		else set(
			session.scalars(
				sqlalchemy.select(member.workspace_id).where(member.user_id == actor.user.id)
			)
		)
	)

	rows = session.scalars(
		sqlalchemy.select(workspace)
		.where(workspace.deleted_at.is_(None))
		.order_by(workspace.created_at, workspace.id)
	)

	return [
		OnInstance(
			workspace=row, members=counts.get(row.id, 0), joined=row.id in mine
		)
		for row in rows
	]


def unadministered (
	session: sqlalchemy.orm.Session,
	*,
	actor: subroutine.domain.authentication.Principal | None = None,
	leaving: subroutine.db.models.identity.User | None = None,
) -> list[OnInstance]:
	"""Return the workspaces no person who can act may administer - `#4154`.

	**Decided on `#3950`**: deactivating a workspace's last administrator who can act is allowed,
	and never silent, as a private project's last member is (`#1453`). Such a workspace still works
	for its members, and nobody in it can add, regrade or remove a member or delete it, so only an
	administrator of the installation can make somebody its administrator again.

	**``leaving`` asks what one person's departure would leave so**: workspaces nobody could
	administer once they, and every agent answering to them, had stopped, where they or one of those
	agents administers it now. That is what ``user deactivate`` names before it acts. Without it,
	the ones that are so already, which ``instance workspaces`` marks.

	**People only** (`SR#4569`, decision `#4526`): a workspace only an agent administers is marked,
	and still named when the agent's person leaves.

	Needs what :func:`on_instance` needs, and asks it there.
	"""

	return _left_with_nobody(session, subroutine.domain.repair.Administration, actor, leaving)


def unowned (
	session: sqlalchemy.orm.Session,
	*,
	actor: subroutine.domain.authentication.Principal | None = None,
	leaving: subroutine.db.models.identity.User | None = None,
) -> list[OnInstance]:
	"""Return the workspaces with no owner who can act, as :func:`unadministered` asks - `SR#4569`.

	**Each scope a deactivation leaves without anybody is named with its repair** (decision
	`#4526`): where no owner can act, an administrator there who is a person makes one (`#3808`), so
	a departure that leaves one so is said before and after, as a workspace left with no
	administrator is. People only, so a workspace only an agent owns is counted.
	"""

	return _left_with_nobody(session, subroutine.domain.repair.Ownership, actor, leaving)


def _left_with_nobody (
	session: sqlalchemy.orm.Session,
	kind: type[subroutine.domain.repair.Administration] | type[subroutine.domain.repair.Ownership],
	actor: subroutine.domain.authentication.Principal | None,
	leaving: subroutine.db.models.identity.User | None,
) -> list[OnInstance]:
	"""Return the workspaces this scope leaves with nobody, now or once ``leaving`` has gone."""

	gone: tuple[uuid.UUID, ...] = ()
	theirs: set[uuid.UUID] = set()

	if leaving is not None:
		gone = (leaving.id,)
		theirs = subroutine.domain.repair.departing(session, leaving)

	# **Asked once over every workspace** (`SR#5177`), where it was asked once a workspace.
	everywhere = on_instance(session, actor=actor)
	places = [one.workspace.id for one in everywhere]
	repairing = subroutine.domain.repair.repairers_of_each(session, kind, places, leaving=gone)
	involved = (
		set(places)
		if leaving is None
		else subroutine.domain.repair.taking_part(session, kind, places, theirs)
	)

	return [
		one
		for one in everywhere
		if not repairing[one.workspace.id] and one.workspace.id in involved
	]
