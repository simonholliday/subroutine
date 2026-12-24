"""Which workspace — and which project — a request is about (docs/design.md §8.2, §5.2).

Resolution order: what the caller asked for, then the workspace their token is pinned to,
then their only one. **Ambiguity is a refusal, never a guess** — with two workspaces and
nothing specified, picking one means a task filed somewhere the caller did not look, and
they find out days later.

The refusal lists the workspaces they can reach, with both id and slug, so the second
attempt is informed rather than another guess.

**In the domain rather than in ``api``, because the CLI applies the identical rule.** §13.7
resolves a current context in five steps — flag, environment, stored context, the sole
workspace, then refuse — and steps four and five *are* this function. Two copies of "which
workspace is this about" would be two copies free to disagree about the one case that
matters, which is the ambiguous one.
"""

import typing
import uuid

import sqlalchemy
import sqlalchemy.orm

import subroutine.addressing
import subroutine.db.migrate
import subroutine.db.models.identity
import subroutine.db.models.project
import subroutine.db.models.vocabulary
import subroutine.db.models.work
import subroutine.domain.accountability
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.bootstrap
import subroutine.domain.hierarchy
import subroutine.domain.projects
import subroutine.domain.refs
import subroutine.domain.scoping
import subroutine.domain.text
import subroutine.domain.trash
import subroutine.domain.users
import subroutine.domain.workspaces
import subroutine.errors
import subroutine.permissions


def workspace (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	*,
	requested: str | None = None,
	field: str = "workspace_id",
) -> subroutine.db.models.identity.Workspace:
	"""Return the workspace this request is about, or refuse with the alternatives.

	``requested`` accepts an id or a slug. The parameter is named ``workspace_id`` in the
	API because §8.2 names it that, and it takes a slug as well because a person typing one
	by hand has the slug in front of them and the id nowhere.

	**``field`` is what the caller sent it as**, for a refusal to name. ``workspace_id``
	everywhere a workspace is a parameter; ``id_or_slug`` on the routes that take it in their
	path (`#2643`), where a refusal naming ``workspace_id`` would name something those routes
	refuse to be sent.

	**Never the trash.** A deleted workspace is addressable only through
	``workspaces.for_restore``, which is what restoring it uses (`#704`) — a slug can name a
	deleted workspace *and* a live one, so a resolver that returned either would have to guess.
	"""

	reachable = subroutine.domain.workspaces.readable(session, principal)

	if requested is not None:
		try:
			return _named(requested, reachable, field=field)

		except subroutine.errors.NotFound:
			_refuse_where_stopped(session, principal, reachable, requested=requested, field=field)
			outside = _outside(session, principal, requested)

			if outside is None:
				raise

			raise _not_a_member(principal, outside, field=field) from None

	if not reachable:
		_refuse_where_stopped(session, principal, reachable)

	if principal.pinned_workspace_id is not None:
		# The pin already narrowed `reachable` to one; this is only reporting it clearly if
		# that workspace has since been deleted or the membership withdrawn.
		return _only(reachable, "The workspace this token is pinned to is no longer readable.")

	return _only(reachable, "You are not a member of any workspace.")


def workspace_to_administer (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	*,
	requested: str | None = None,
	field: str = "workspace_id",
) -> subroutine.db.models.identity.Workspace:
	"""Return a workspace as the server's membership routes find it, outside it included - `#4144`.

	**Those routes let an administrator of the installation name a workspace they are not in**
	(`#1418`), so one can repair a workspace nobody inside can administer by joining it, or by
	changing a member's role. The local client found the same commands' workspace through
	:func:`workspace`, which refuses a non-member, and its refusal told the reader to join with the
	command that had just been refused. Listing, adding, regrading and removing members, and
	deleting the workspace, come here on both transports.

	Anybody :func:`_outside` does not let discover a workspace is refused as :func:`workspace`
	refuses them, which confirms nothing.
	"""

	try:
		return workspace(session, principal, requested=requested, field=field)

	except subroutine.errors.NotFound:
		outside = None if requested is None else _outside(session, principal, requested)

		if outside is None:
			raise

		return outside


#: The word a caller uses for its own account. **Opt-in per call site rather than accepted
#: everywhere** (`#518`): the resolver below also serves minting a sign-in link and signing an
#: account out of every browser, and a sentinel that quietly worked there would widen the
#: grammar of two credential routes as a side effect of adding a listing filter. `#829` is what
#: that costs when it goes unnoticed, so a caller that means to allow this says so. **The
#: word is** :data:`subroutine.domain.users.CALLER`, which assigning work reads too (`SR#5144`).
CALLER = subroutine.domain.users.CALLER


def user (
	session: sqlalchemy.orm.Session,
	given: str,
	*,
	caller: subroutine.db.models.identity.User | None = None,
) -> subroutine.db.models.identity.User:
	"""Return the account this names, whether it was named by username or by id.

	``caller`` is the account ``me`` stands for, and passing none means ``me`` is an ordinary
	username that will not resolve — which is the answer every credential route here wants.

	**``me`` is the person, where ``?actor=me`` on the change feed is the credential** (`#158`).
	Two spellings of one word and they are not the same thing, which `#335` measured: an agent
	with a shell is two principals. The field is what settles it — *who did this* is a question
	about a credential, *who holds this* is a question about an account — and each takes the one
	it is about. Documented here because "which does `me` mean" is the question a reader of
	either will have.

	**The house pattern for an identifier a person types** (`#501`). ``/v1/tasks/{id_or_ref}``
	and ``/v1/projects/{id_or_key}`` both take either form, and an assignee should not be the
	one place a caller has to be holding a UUID — asking *"what is Simon working on"* needs
	the word ``simon``, which is what somebody has.

	**Resolved here rather than in each client, deliberately.** Two clients resolving a
	username would be two copies of one rule, which is this codebase's recorded signature
	defect; and the refusal is the half that matters — ``users.by_username`` names the account
	it could not find and points at the command that lists them, so both transports inherit
	one sentence rather than inventing two.

	A value that parses as a UUID is taken as an id, and as a username where no account has it
	as an id. **This said a username could not collide with one** (`SR#5144`), since a UUID's
	first group is eight characters of hex - true of the hyphenated form only: 32 hex characters
	parse too, and nothing refused them as a username until :func:`subroutine.domain.users.create`
	did. The order is stated rather than left to be inferred, because "which wins" is exactly the
	question a reader of this will have.
	"""

	if caller is not None and given == CALLER:
		return caller

	try:
		identifier = uuid.UUID(given)

	except ValueError:
		return subroutine.domain.users.by_username(session, given)

	found = session.get(subroutine.db.models.identity.User, identifier)

	if found is None or found.deleted_at is not None:
		# **Then as a name** (`SR#5144`), for an account named before such names were refused.
		try:
			return subroutine.domain.users.by_username(session, given)

		except subroutine.errors.NotFound:
			pass

		raise subroutine.errors.NotFound(
			f"There is no account with the id {given!r} here.",
			hint="Name the account by its username instead - 'subroutine user list' shows them.",
		)

	return found


def _named (
	requested: str,
	reachable: typing.Sequence[subroutine.db.models.identity.Workspace],
	*,
	field: str,
) -> subroutine.db.models.identity.Workspace:
	"""Return the requested workspace, if the caller can reach it."""

	for candidate in reachable:
		if subroutine.addressing.names_workspace(
			requested, slug=candidate.slug, identifier=candidate.id
		):
			return candidate

	# Not distinguishing "no such workspace" from "not yours", per §8.7: saying which would
	# confirm the existence of a workspace this caller has no business knowing about.
	raise subroutine.errors.NotFound(
		f"There is no workspace {requested!r} that you can reach.",
		errors=[
			subroutine.errors.FieldError(
				field=field,
				code="not_found",
				message=f"No readable workspace matches {requested!r}.",
				hint=_alternatives(reachable),
			)
		],
	)


def _outside (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	requested: str,
) -> subroutine.db.models.identity.Workspace | None:
	"""Return the live workspace a name means, where this caller may discover it and is outside it.

	**Only for somebody decision `#1860` lets discover workspaces** - ``instance:admin``, on a
	credential that answers for the installation, neither pinned nor narrowed, all of which
	``may_instance`` asks. Anybody else keeps :func:`_named`'s refusal, which confirms nothing
	(§8.7).
	"""

	if not subroutine.domain.authorization.may_instance(
		principal, subroutine.permissions.INSTANCE_ADMIN, reading=True
	):
		return None

	# **The server's reading** (`#4315`): an id, then a short name, so one of 32 hex digits is found.
	return subroutine.domain.workspaces.named_live(session, requested)


def _not_a_member (
	principal: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	*,
	field: str,
) -> subroutine.errors.NotFound:
	"""Tell an administrator they are outside a workspace, and how to join it - `#2626`.

	Still *not found*, because nothing inside it is theirs to reach until they join, and a status
	that changed for this one caller would be a second answer to one question. The sentence is what
	changes: *there is no workspace* sent an administrator following the unreachable-projects
	listing to look for a workspace that is there.
	"""

	return subroutine.errors.NotFound(
		f"You are not a member of {workspace.slug}, so nothing in it can be reached from here.",
		hint=(
			f"Join it first - 'subroutine user add {principal.user.username} --workspace "
			f"{workspace.slug} --role <role>', or POST /v1/workspaces/{workspace.slug}/members - "
			"and joining is recorded."
		),
		errors=[
			subroutine.errors.FieldError(
				field=field,
				code="not_found",
				message=f"You do not belong to {workspace.slug}.",
			)
		],
	)


def _refuse_where_stopped (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	reachable: typing.Sequence[subroutine.db.models.identity.Workspace],
	*,
	requested: str | None = None,
	field: str = "workspace_id",
) -> None:
	"""Refuse an agent where it is stopped, saying where and whose absence stops it - `SR#5105`.

	**Told it was a member of no workspace, or could reach none, it told its person the wrong thing
	to fix** (M-23 of the cold review of 2026-10-17, decision `#5097`). Where it reaches nothing at
	all, wherever it is stopped is said, whatever it named; where it reaches some, only a workspace
	it named and is stopped in. Anywhere else, the refusal it would have had stands.
	"""

	stopped = subroutine.domain.authorization.stopped_in(session, principal)

	if requested is not None and reachable:
		stopped = [
			(found, person)
			for found, person in stopped
			if subroutine.addressing.names_workspace(
				requested, slug=found.slug, identifier=found.id
			)
		]

	if not stopped:
		return

	detail, hint = subroutine.domain.accountability.stopped_refusal(
		[found.slug for found, _person in stopped], stopped[0][1]
	)

	raise subroutine.errors.NotFound(
		detail,
		hint=hint,
		errors=(
			[]
			if requested is None
			else [
				subroutine.errors.FieldError(
					field=field,
					code="not_found",
					message=f"No readable workspace matches {requested!r}.",
					hint=hint,
				)
			]
		),
	)


def _only (
	reachable: typing.Sequence[subroutine.db.models.identity.Workspace], empty: str
) -> subroutine.db.models.identity.Workspace:
	"""Return the sole reachable workspace, refusing when there is a choice to be made."""

	if not reachable:
		raise subroutine.errors.NotFound(
			empty,
			hint="Ask an administrator to add you to one, or create one if you may "
			"(POST /v1/workspaces).",
		)

	if len(reachable) > 1:
		raise subroutine.errors.ValidationError(
			"This request could be about any of several workspaces, so it needs to say which.",
			errors=[
				subroutine.errors.FieldError(
					field="workspace_id",
					code="missing_field",
					message="You can reach more than one workspace, and this request named none.",
					hint=_alternatives(reachable),
				)
			],
			# **The field is not named here, and that is deliberate** (`#547`). This refusal is
			# raised below the transport and read on two of them, which call the same thing by
			# two names — ``workspace_id`` in a problem document, ``workspace`` as an MCP tool's
			# argument. Naming one spelling in the prose made the advice wrong for the other
			# reader, who then followed it and was refused again. The ``FieldError`` beside this
			# carries the name, and each surface renders that in its own vocabulary.
			hint="Say which workspace this is about, or use a token pinned to one.",
		)

	return reachable[0]


def _alternatives (
	reachable: typing.Sequence[subroutine.db.models.identity.Workspace],
) -> str:
	"""Describe the workspaces the caller can reach, by both names.

	**Saying that either form is accepted, without naming the field it goes in** — `#676`
	asked for the parameter to be named here and `#547` is why it is not: this refusal is
	raised below the transport and read on two of them, which call the same thing
	``workspace_id`` and ``workspace``, so any spelling in this prose is wrong for one of
	its two readers. The ``FieldError`` carries the name and each surface renders it.

	What the pairs *did* leave unsaid is that both halves of each pair work. Listing a name
	beside an id and saying nothing reads as a menu of one kind of value with an
	unexplained bracket after it, and a caller who takes the id when a name would have done
	has learned the harder of the two.
	"""

	if not reachable:
		return "You are not a member of any workspace."

	listed = ", ".join(f"{candidate.slug} ({candidate.id})" for candidate in reachable)

	return f"Workspaces you can reach, by either name or id: {listed}."


def project (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str | None,
) -> typing.Any:
	"""Find a project by key or id, defaulting to the workspace's Inbox.

	The Inbox default is what makes ``POST /v1/tasks {"title": "…"}`` work without the caller
	knowing that projects exist — §1.4's rule, applied to the API rather than only to the CLI.

	**Here rather than in the router**, for the reason :mod:`subroutine.views` is: both
	transports have to resolve ``SR`` to the same project and refuse an unknown key the same
	way. It lived in ``api/tasks.py``, which the local client may not import, so
	``subroutine list --project`` had no way to reach it and would have grown a second
	resolver — which is the divergence S3-07 removed for the task shape, and ``domain/links``
	for the link view.

	Narrowed by :func:`subroutine.domain.scoping.nameable_projects` — reach, privacy and the
	credential's project scope, without asking ``project:read`` — so a private project somebody
	is not a member of is *not found* rather than forbidden, and a token's project scope narrows
	this exactly as it narrows a listing.

	**A project the caller names, never a list of them** (`#3909`): resolving where to file,
	move or narrow to asks nothing of a credential's ``project:read``, which gates asking *for*
	projects. See :func:`_nameable`.
	"""

	if wanted is None:
		return _files_where(session, actor, workspace)

	return addressed(session, actor, workspace, wanted, field="project", nameable=True)


def document_project (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str | None,
	parent: subroutine.db.models.work.Document | None,
) -> typing.Any:
	"""Find where a document goes: the project named, or for a section its document's - `#4031`.

	**A section goes where its document is, when nothing names a project** (`#3942`). The default
	that suits a document with no parent - the Inbox, or a checkout's project - refused every
	section that named no project, as a sub-task's did (`#3769`). **Chosen here, once** (L-11 (2)
	of the cold review of 2026-09-30): each transport chose it, which is two copies of one rule.
	"""

	if wanted is None and parent is not None:
		return session.get_one(subroutine.db.models.project.Project, parent.project_id)

	return project(session, actor, workspace, wanted)


def project_to_share (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str,
) -> subroutine.db.models.project.Project:
	"""Find a project to let somebody into, including one nobody can reach - `#1453`.

	:func:`project` narrows by visibility, so a private project nobody can see is *not found*
	for everybody - including the administrator the decision says may repair it. This widens
	that one lookup, **for sharing only**, to a project in this workspace that
	:func:`subroutine.domain.projects.rescuable` says this caller may let somebody into. Reading
	the project, its tasks or its settings still goes through :func:`project` and still answers
	*not found*: naming is not reading, which is `#1418`'s line.

	**Widened by :func:`addressed`'s own rule, over both halves at once** (`#2620`). An id or a
	whole address names one project exactly, whether anybody can see it or not, so it is tried
	first: the listing gives a stranded root as its bare key, and asking the ordinary resolver
	first let a namesake the administrator could see answer to that address instead. Only then
	does a bare name resolve by search - over what this caller can see *and* what it may let
	somebody into - and two answers are refused by name, as decision `#957` refuses them.
	"""

	if not subroutine.domain.projects.may_rescue(actor):
		found: subroutine.db.models.project.Project = project(session, actor, workspace, wanted)

		return found

	model = subroutine.db.models.project.Project
	private = list(
		session.scalars(
			sqlalchemy.select(model).where(
				model.workspace_id == workspace.id,
				model.visibility == "private",
				# **The trash too** (`SR#5313`, decision `#5285`): the rescue restores it, then
				# shares it.
			)
		)
	)
	addresses = subroutine.domain.projects.paths_for(session, [row.id for row in private])
	asked = subroutine.domain.projects.normalize_path(wanted)

	for row in private:
		if wanted.strip() == str(row.id) and subroutine.domain.projects.rescuable(
			session, actor, row
		):
			return row

	exactly = [
		row
		for row in private
		if asked == addresses.get(row.id, row.key)
		and subroutine.domain.projects.rescuable(session, actor, row)
	]

	# **An address is no answer where it names two** (`SR#5519`, M-3 of the cold review of
	# 2026-11-30): a key is unique among live rows only, so a project in the trash can share its
	# address with a live one, or with another in the trash, and the first row found was taken -
	# the one in the trash, which the rescue then failed to restore, telling the administrator to
	# rename the live one he meant. Refused by name with the ids, which reach each.
	if exactly:
		try:
			there = project(session, actor, workspace, wanted)

		except subroutine.errors.NotFound:
			there = None

		if (
			there is not None
			and there.id not in {row.id for row in exactly}
			and _named_exactly(session, there, wanted)
		):
			exactly.append(there)

		if len(exactly) > 1:
			raise _named_by_id(session, workspace, wanted, exactly, field="project", actor=actor)

		return exactly[0]

	segments = subroutine.domain.projects.path_segments(wanted)
	named = [
		row
		for row in private
		if len(segments) == 1
		and row.key == segments[0]
		and subroutine.domain.projects.rescuable(session, actor, row)
	]

	try:
		visible: subroutine.db.models.project.Project | None = project(
			session, actor, workspace, wanted
		)

	except subroutine.errors.NotFound:
		if not named:
			raise

		visible = None

	# **A project found by its own id or address is the answer**, whatever else shares its name;
	# only one found by searching for a name can collide with a namesake nobody can reach.
	if visible is not None and (not named or _named_exactly(session, visible, wanted)):
		return visible

	candidates = ([visible] if visible is not None else []) + named

	if len(candidates) > 1:
		raise _named_twice(session, workspace, wanted, candidates, field="project", actor=actor)

	return candidates[0]


def _named_exactly (
	session: sqlalchemy.orm.Session,
	found: subroutine.db.models.project.Project,
	wanted: str,
) -> bool:
	"""Report whether this text named the project by its id or whole address, not by a search."""

	if wanted.strip() == str(found.id):
		return True

	address = subroutine.domain.projects.paths_for(session, [found.id]).get(found.id, found.key)

	return address == subroutine.domain.projects.normalize_path(wanted)


def task (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	id_or_ref: str,
) -> subroutine.db.models.work.Task:
	"""Find one task by id or ref, or report that there is no such thing.

	**In the domain since `#1829`, and it was ``api/tasks._resolve``.** The filter registry
	compiles ``parent`` and ``under`` and has to refuse an unreachable task by *name*, exactly
	as this does — and `api` is a place :mod:`subroutine.domain.filtering` may not import. So it
	moved here beside :func:`project`, for the reason that one is here: both transports resolve
	the same address the same way or they grow two answers to one question (`#501`).

	The endpoint keeps a one-line delegate rather than fifteen call sites changing, which is
	what makes this a move rather than a rewrite.

	Searched **through the scoping helper**, so a task the caller may not see is reported
	as absent rather than forbidden — saying "forbidden" about a task in a private project
	would confirm that it exists (docs/design.md §7.3a).

	Deleted tasks resolve. A reference to something in the trash is more useful than a
	dangling one, and ``deleted_at`` is in the response for the caller to see.
	"""

	model = subroutine.db.models.work.Task
	wanted = id_or_ref.strip()
	statement = subroutine.domain.scoping.readable_tasks(
		session,
		actor,
		workspace_ids=[workspace.id],
		include_deleted=True,
		include_archived=True,
		include_templates=True,
	)

	# A ref is all digits and a project key must start with a letter (docs/design.md §6.2), so
	# the two path spaces cannot overlap and the order of these branches is not a guess.
	ref = subroutine.domain.refs.parse_ref(wanted)

	if ref is not None:
		found = session.scalars(statement.where(model.ref == ref)).first()

	else:
		try:
			found = session.scalars(statement.where(model.id == uuid.UUID(wanted))).first()

		except ValueError:
			# Neither a ref nor an id, so nothing can answer to it.
			found = None

	if found is None:
		# **Hidden rather than absent** (decision `#4091`): beneath something in the trash, it is
		# answered by saying where, so the reader can bring it back.
		out_of_sight = subroutine.domain.trash.hidden(
			session, actor, workspace_id=workspace.id, wanted=wanted
		)

		if out_of_sight is not None:
			raise out_of_sight

		instead = subroutine.domain.scoping.the_other_kind(
			session, actor, workspace_id=workspace.id, ref=ref, asked_for="task"
		)

		if instead is not None:
			# `#488`. Saying "there is no task 480" about a document the caller has just listed
			# is a refusal naming a cause it has not established, and it is the one an agent
			# meets when it tries to revise a conclusion — which is how `#293`'s reporter came
			# to believe documents were immutable and stopped filing them at all.
			raise subroutine.errors.NotFound(
				f"{subroutine.domain.refs.format_ref(instead.ref)} is a document, not a task "
				f"- {instead.title}",
				errors=[
					subroutine.errors.FieldError(
						field="id_or_ref",
						code="not_found",
						message=f"{id_or_ref!r} names a document in {workspace.slug}.",
						hint=f"Read it at GET /v1/documents/{instead.ref}, or revise it with "
						f"PATCH /v1/documents/{instead.ref}.",
					)
				],
			)

		raise subroutine.errors.NotFound(
			f"There is no task {id_or_ref!r} here.",
			errors=[
				subroutine.errors.FieldError(
					field="id_or_ref",
					code="not_found",
					message=f"No task in {workspace.slug} answers to {id_or_ref!r}.",
					hint="Use a ref like '42' or a task id. GET /v1/tasks lists what you "
					"can see.",
				)
			],
		)

	return found


def document (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	id_or_ref: str,
) -> subroutine.db.models.work.Document:
	"""Find one document by id or ref, or report that there is no such thing.

	**In the domain since `#2173`, and it was ``api/documents._resolve``** — the twin of
	:func:`task` above, moved for the same reason: the filter registry compiles ``parent`` and
	``under`` on a document too, has to refuse an unreachable ref by *name*, and may not import
	``api``. The endpoint keeps a delegate under the old name.
	"""

	model = subroutine.db.models.work.Document
	wanted = id_or_ref.strip()
	statement = subroutine.domain.scoping.readable_documents(
		session, actor, workspace_ids=[workspace.id], include_deleted=True, include_archived=True
	)

	# A ref is all digits and a project key must start with a letter (docs/design.md §6.2), so
	# the two path spaces cannot overlap and the order of these branches is not a guess.
	ref = subroutine.domain.refs.parse_ref(wanted)

	if ref is not None:
		found = session.scalars(statement.where(model.ref == ref)).first()

	else:
		try:
			found = session.scalars(statement.where(model.id == uuid.UUID(wanted))).first()

		except ValueError:
			# Neither a ref nor an id, so nothing can answer to it.
			found = None

	if found is None:
		# Hidden rather than absent, as for a task above (decision `#4091`).
		out_of_sight = subroutine.domain.trash.hidden(
			session, actor, workspace_id=workspace.id, wanted=wanted
		)

		if out_of_sight is not None:
			raise out_of_sight

		instead = subroutine.domain.scoping.the_other_kind(
			session, actor, workspace_id=workspace.id, ref=ref, asked_for="document"
		)

		if instead is not None:
			# `#488`, the mirror. This hint already *said* a ref might name a task instead —
			# which is a hedge, and a hedge is what a refusal offers when it has not looked.
			# Having looked, it can say which.
			raise subroutine.errors.NotFound(
				f"{subroutine.domain.refs.format_ref(instead.ref)} is a task, not a document "
				f"- {instead.title}",
				errors=[
					subroutine.errors.FieldError(
						field="id_or_ref",
						code="not_found",
						message=f"{id_or_ref!r} names a task in {workspace.slug}.",
						hint=f"Read it at GET /v1/tasks/{instead.ref}, or change it with "
						f"PATCH /v1/tasks/{instead.ref}.",
					)
				],
			)

		raise subroutine.errors.NotFound(
			f"There is no document {id_or_ref!r} here.",
			errors=[
				subroutine.errors.FieldError(
					field="id_or_ref",
					code="not_found",
					message=f"No document in {workspace.slug} answers to {id_or_ref!r}.",
					hint="Use a ref like '42' or a document id. GET /v1/documents lists "
					"what you can see. Note tasks and documents share one ref space, so a "
					"ref that exists may name a task instead.",
				)
			],
		)

	return found


#: The kinds of item a ref names, which are the kinds :func:`item` finds.
ITEMS = ("task", "document")


def item (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	entity_type: str,
	id_or_ref: str,
) -> subroutine.db.models.work.Task | subroutine.db.models.work.Document:
	"""Find one task or document by id or ref, as ``entity_type`` says - `#4543`.

	**One lookup for an item of either kind, on every transport** (decision `#4532`). The local
	client kept four of its own beside :func:`task` and :func:`document` - by ref, beside the trash,
	and for the id a comment hangs off - and each asked a slightly different question of the same
	rows. One never asked whether an item was beneath the trash, so completing a task under a
	deleted parent was *There is no task #5* through a local connection and *#5 is beneath #4,
	which is in the trash* through every other transport (D3 of `#4506`).
	"""

	if entity_type == "task":
		return task(session, actor, workspace, id_or_ref)

	if entity_type == "document":
		return document(session, actor, workspace, id_or_ref)

	raise _not_a_kind(entity_type, ITEMS)


def subject (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	entity_type: str,
	address: str,
) -> typing.Any:
	"""Find what comments and a history hang off - a task, a project or a document - `#4543`.

	**Resolving the subject is the permission check** for everything hanging off it: each kind is
	found through the statement that already narrows it, so an item the caller cannot see is absent
	rather than forbidden (docs/design.md §7.3a). It was ``api/subjects.resolve``'s body, and the
	local client asked its own question for a task or a document and read a project as a document.
	"""

	if entity_type == "project":
		return addressed(session, actor, workspace, address, field="id_or_key")

	if entity_type in ITEMS:
		return item(session, actor, workspace, entity_type, address)

	raise _not_a_kind(entity_type, ("task", "project", "document"))


def _not_a_kind (entity_type: str, kinds: tuple[str, ...]) -> subroutine.errors.ValidationError:
	"""Refuse a kind of thing that has no such lookup, naming the kinds that do."""

	return subroutine.errors.ValidationError(
		f"{entity_type!r} is not a kind of item that can be named here.",
		errors=[
			subroutine.errors.FieldError(
				field="entity_type",
				code="invalid_field_value",
				message=f"Unknown entity type {entity_type!r}.",
				hint=f"Name one of: {', '.join(kinds)}.",
			)
		],
	)


def identifier (given: str | uuid.UUID, *, field: str, what: str) -> uuid.UUID:
	"""Read the id a caller wrote, refusing one that is not an id by name - `#4543`.

	**The routes take these typed, in their path**, so a malformed one is refused there before
	anything looks. The local client called ``uuid.UUID`` on what it was given and raised a bare
	``ValueError`` at whoever asked.
	"""

	if isinstance(given, uuid.UUID):
		return given

	try:
		return uuid.UUID(given.strip())

	except ValueError:
		said = f"{given!r} is not the id of a {what}."

		raise subroutine.errors.ValidationError(
			said,
			errors=[
				subroutine.errors.FieldError(field=field, code="invalid_field_value", message=said)
			],
		) from None


def status (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	which: str | uuid.UUID,
) -> subroutine.db.models.vocabulary.Status:
	"""Find one status in a workspace the caller can reach, by its id - `#4543`."""

	return _vocabulary(session, actor, subroutine.db.models.vocabulary.Status, which, what="status")


def link_type (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	which: str | uuid.UUID,
) -> subroutine.db.models.vocabulary.LinkType:
	"""Find one link type in a workspace the caller can reach, by its id - `#4543`."""

	return _vocabulary(
		session, actor, subroutine.db.models.vocabulary.LinkType, which, what="link type"
	)


def tag (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	which: str | uuid.UUID,
) -> subroutine.db.models.vocabulary.Tag:
	"""Find one tag the caller can see, by its id - `#4543`.

	**Nor one only private work the caller cannot see uses** (decision `#4094`), answered as
	though there were none, as anything else hidden is.
	"""

	found = _vocabulary(session, actor, subroutine.db.models.vocabulary.Tag, which, what="tag")

	if not subroutine.domain.scoping.tag_is_seen(session, actor, found):
		raise subroutine.errors.NotFound("There is no tag with that id.")

	return found


_Vocabulary = typing.TypeVar(
	"_Vocabulary",
	subroutine.db.models.vocabulary.Status,
	subroutine.db.models.vocabulary.LinkType,
	subroutine.db.models.vocabulary.Tag,
)


def _vocabulary (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	model: type[_Vocabulary],
	which: str | uuid.UUID,
	*,
	what: str,
) -> _Vocabulary:
	"""Find one row of a workspace's vocabulary by its id, where the caller can reach it.

	**A 404 rather than a 403 for a row in a workspace the caller cannot reach**, which is the
	same choice §7.3a makes about a private project: saying "forbidden" would confirm the id
	names something.
	"""

	found = session.get(model, identifier(which, field="which", what=what))
	reachable = {row.id for row in subroutine.domain.workspaces.readable(session, actor)}

	if found is None or found.workspace_id not in reachable:
		raise subroutine.errors.NotFound(f"There is no {what} with that id.")

	return found


def addressed (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str,
	*,
	field: str,
	include_deleted: bool = False,
	nameable: bool = False,
) -> subroutine.db.models.project.Project:
	"""Find the one project this names — by id, by whole address, or by bare name.

	**A name resolves by search; an address resolves exactly** (decision `#957`, Simon's
	answer of 2026-08-17). ``dist`` works while only one project is keyed that way and is
	**refused by name, with the candidates listed**, once two are; ``substation/dist`` always
	works. So nothing anybody has already typed stops working, and the address is what you
	reach for when the name stops being enough rather than a form you must learn first.

	The accepted cost is that a command can begin failing because somebody *else* created a
	second ``dist``. The refusal is what teaches the address form, at the moment it matters.

	**An address is absolute within the workspace**, walked from a root. A relative one would
	put the ambiguity back: ``substation/dist`` would then also match a ``dist`` under some
	other ``substation`` further down, which is the thing being removed.

	``field`` is the name the caller's own surface gives this, because this refusal is read on
	both transports and they do not agree on one — ``project`` in a filter, ``id_or_key`` in a
	path (`#547`, met where a refusal named a parameter no tool declares).

	**One function, so no two surfaces can drift.** ``api/projects.resolve`` and
	``domain.tasks._project_by_key`` were each a second copy of *text → project* — the same
	shape S3-07 removed for tasks — and both are this now. `#957` said there was one resolver
	and there were three; the capture path's was the one that mattered, because it read a key
	with ``.one_or_none()`` and so raised a raw ``MultipleResultsFound`` at the reader the
	first time two projects shared a name.

	``actor`` is ``None`` for the unauthenticated internal caller — bootstrap and the tests —
	which holds no credential and so is narrowed by none of this (§12.1a). It is the one case
	``readable_projects`` cannot express, since it has no principal to be handed.

	``nameable`` is for a caller naming a project on the way to something else - filing,
	moving, narrowing a read - rather than asking for the project (`#3909`): :func:`_nameable`.
	"""

	# **Half a character is refused by name** (`#4287`, M4 of the cold review of 2026-10-03):
	# the driver cannot encode a lone surrogate, so it reached the database as a 500 and the
	# terminal as a traceback.
	subroutine.domain.text.readable(wanted, field=field)

	model = subroutine.db.models.project.Project
	# **Every project in the workspace, for walking the ancestors of an address** (`#2645`), and
	# the whole of what the unauthenticated internal caller may resolve — see :func:`_walked`.
	through = sqlalchemy.select(model).where(
		model.workspace_id == workspace.id,
		sqlalchemy.true() if include_deleted else model.deleted_at.is_(None),
	)
	if actor is None:
		statement = through

	elif nameable:
		statement = _nameable(
			session, actor, workspace_ids=[workspace.id], include_deleted=include_deleted, include_archived=True
		)

	else:
		statement = subroutine.domain.scoping.readable_projects(
			session,
			actor,
			workspace_ids=[workspace.id],
			include_deleted=include_deleted,
			include_archived=True,
		)

	# A key and an id are told apart by whether the text parses as one, rather than by a
	# flag: §5.2 makes a key start with a letter, so the two spaces cannot overlap.
	try:
		identifier = uuid.UUID(wanted.strip())

	except ValueError:
		identifier = None

	if identifier is not None:
		found = session.scalars(statement.where(model.id == identifier)).first()

	else:
		# **The address is tried first, whatever its length, and then the name.** For a single
		# segment that means *a root keyed this* before *anything keyed this*, and the order is
		# forced rather than chosen: with a root ``dist`` beside a nested ``substation/dist``,
		# the root's own address is the bare word — so searching first would refuse it as
		# ambiguous with itself and leave that project reachable by no string at all.
		#
		# It is not a guess, which is what `#957` ruled out. An exact address resolving exactly
		# is that decision's other half, and this is the one-segment case of it.
		segments = subroutine.domain.projects.path_segments(wanted)
		found = _walked(session, statement, segments, through=through)

		# **Only a single segment falls back to a search.** A whole address that does not
		# resolve is a whole address that does not resolve; searching for its first segment
		# instead would answer ``substation/nope`` with ``substation``, which is a different
		# project and a plausible, complete, wrong answer.
		if found is None and len(segments) == 1:
			found = _by_name(
				session, statement, segments[0], wanted, workspace, field=field, actor=actor
			)

	if found is None:
		misread = _a_workspace_read_as_a_project(
			session,
			actor,
			workspace,
			statement,
			segments if identifier is None else [],
			through=through,
		)

		raise subroutine.errors.NotFound(
			misread or f"There is no project {wanted!r} that you can reach.",
			errors=[
				subroutine.errors.FieldError(
					field=field,
					code="not_found",
					# **The browser reads this sentence** (`#3773`): `aboutTheProject` looks in it for the
					# key it asked for, quoted as `repr` quotes it, to tell the page's own project gone from
					# a search naming another. A change to the quoting is caught by the test that reads
					# this refusal off the application,
					# `test_a_collection_that_does_not_keep_a_ref_is_forgiven_by_the_other`.
					message=f"No project in {workspace.slug} answers to {wanted!r}.",
					hint=_alternative_projects(session, statement, actor),
				)
			],
		)

	return found


def _a_workspace_read_as_a_project (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	workspace: subroutine.db.models.identity.Workspace,
	statement: typing.Any,
	segments: typing.Sequence[str],
	*,
	through: typing.Any,
) -> str | None:
	"""Say that an address begins with a workspace, if that is what went wrong — item `#1417`.

	**An address is absolute *within* a workspace**, which :func:`addressed` states and nothing
	says at the moment somebody gets it wrong. So ``+projects/ui`` answers *there is no project
	'projects/ui' here* and lists ``inbox, ui`` — every word of it true, and the reader has to
	notice for themselves that their first segment is the name of the workspace they are in.

	**It became worth answering when `#1436` made ``projects`` the workspace a fresh instance
	starts with.** A workspace named after a first-class entity stops being one instance's
	quirk: the mistake is now the obvious thing to type, on every new installation.

	Two different mistakes and they need different sentences. **This** workspace as the first
	segment is a reader writing out something the address form leaves implicit; **another**
	workspace is a reader who thinks an address spans them, which it does not — items are
	numbered per workspace and a project cannot move between them (`#297`).

	``None`` when the first segment names no workspace, which is every ordinary typo — the
	existing refusal is right for those and is not replaced.

	**Only on the refusal path**, so the second query costs nothing anybody is waiting on, and
	only where the caller wrote more than one segment: a bare ``+projects`` is somebody naming a
	project that does not exist, and telling them it is a workspace would be answering a
	question they did not ask.
	"""

	if len(segments) < 2:
		return None

	first, rest = segments[0], subroutine.domain.projects.PATH_SEPARATOR.join(segments[1:])

	if first == workspace.slug:
		# **Named only when it resolves.** Suggesting `+ui` for an address whose remainder is
		# also wrong would replace one refusal with another, and the reader would have learned
		# nothing about which half they got wrong.
		instead = _walked(session, statement, segments[1:], through=through)
		advice = f" - write {rest!r} instead" if instead is not None else ""

		return (
			f"{first!r} is the workspace you are in, not a project in it{advice}. An address "
			f"is absolute within a workspace, so it never begins with one."
		)

	if actor is None:
		return None

	elsewhere = [
		candidate
		for candidate in subroutine.domain.workspaces.readable(session, actor)
		if candidate.slug == first
	]

	if not elsewhere:
		return None

	return (
		f"{first!r} is another workspace, not a project in {workspace.slug}. An address is "
		f"absolute within one workspace, so reach it with '-w {first}' or 'subroutine use "
		f"{first}' instead."
	)


def _alternative_projects (
	session: sqlalchemy.orm.Session,
	statement: typing.Any,
	actor: subroutine.domain.authentication.Principal | None,
) -> str:
	"""Say what the caller could have meant, in the form they would have to type.

	**Addresses rather than bare keys**, because a key stopped being unique (`#957`): a list
	holding ``dist`` twice tells somebody the spelling was right and nothing else, where
	``substation/dist, websites/dist`` is the answer *and* teaches the form that resolves.

	**Narrowed, because ``statement`` already is.** ``domain.tasks``' own version of this was
	the outlier that was not, and answered ``+nosuchkey`` with every private project's key in
	the workspace — the disclosure ``projects.keys_for`` describes, met one module along.

	**It names making one as well as choosing one** (`#588`). A capture line's two structural
	tokens behave oppositely on first use: ``#errand`` creates a tag silently and ``+music`` is
	refused, and `explain capture` taught ``+KEY puts it in a particular list`` without saying
	the list has to exist first. The asymmetry is defensible — a tag is a label and a project is
	structure, so one is cheap to make by accident and the other is not — but a refusal that
	names only the absence leaves somebody who wanted the obvious next thing to go looking for
	it. Listing what exists answers *which did you mean*; it does not answer *and if I meant a
	new one*.

	Only on the refusal path, so the extra read costs nothing anybody is waiting on.

	**And none to a credential that may not list them** (`#3909`), which reaches this now that a
	project it names resolves without ``project:read``: the list would be the listing that
	permission gates.
	"""

	making = "Make one with 'subroutine project create'."

	if actor is not None and not subroutine.domain.scoping.reads(actor, "project"):
		return f"This credential cannot list projects, so none are named here. {making}"

	rows = list(session.scalars(statement))

	if not rows:
		return f"There are no projects here you can see. {making}"

	addresses = subroutine.domain.projects.paths_for(session, [row.id for row in rows])
	listed = ", ".join(sorted(addresses.values()))

	return f"Projects here, by name or whole address: {listed}. {making}"


def _walked (
	session: sqlalchemy.orm.Session,
	statement: typing.Any,
	segments: typing.Sequence[str],
	*,
	through: typing.Any,
) -> subroutine.db.models.project.Project | None:
	"""Follow a whole address, a key at a time, from a root of the workspace.

	One query per segment, which is at most :data:`hierarchy.DEFAULT_MAX_DEPTH` and in
	practice two — this resolves a single entity, where the same walk on a listing would be
	`#39`'s N+1. Reading ``project.path`` instead is not the shortcut it looks like: that
	path is made of **ids**, so composing one from keys would need every ancestor fetched
	anyway.

	**Only the project at the end has to be one the caller can read** (`#2645`). The ancestors
	are walked among ``through``, every project in the workspace, and the last step among
	``statement``. A credential narrowed to ``parent/child`` cannot read ``parent``, and walking
	among what it could read answered *there is no project* for the address its own listing
	prints. Walking through tells it nothing, since that whole address is already in its
	listing, and a guessed ancestor still finds nothing, because the project the walk reaches
	has to be readable before it is returned.
	"""

	model = subroutine.db.models.project.Project
	found: subroutine.db.models.project.Project | None = None

	for position, segment in enumerate(segments):
		within = statement if position == len(segments) - 1 else through
		found = session.scalars(
			within.where(
				model.key == segment,
				model.parent_id == found.id if found is not None else model.parent_id.is_(None),
			)
		).first()

		if found is None:
			return None

	return found


def _by_name (
	session: sqlalchemy.orm.Session,
	statement: typing.Any,
	key: str,
	wanted: str,
	workspace: subroutine.db.models.identity.Workspace,
	*,
	field: str,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.project.Project | None:
	"""Find the project a bare name refers to, refusing rather than guessing between two.

	``None`` when nothing matches, so the caller raises the one *not found* both routes here
	share. Ambiguity raises instead, because the two are different answers: *there is no such
	project* is acted on by checking the spelling, and *there are two* by saying which.

	**Every candidate here is below a root**, because :func:`addressed` tried the address
	first and a root's address is its bare key. So the addresses this offers back are all
	longer than what was typed, which is what makes the advice actionable rather than a
	repetition of the question.
	"""

	model = subroutine.db.models.project.Project
	candidates = list(session.scalars(statement.where(model.key == key)))

	if len(candidates) < 2:
		return candidates[0] if candidates else None

	raise _named_twice(session, workspace, wanted, candidates, field=field, actor=actor)


def _named_twice (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str,
	candidates: typing.Sequence[subroutine.db.models.project.Project],
	*,
	field: str,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.errors.ValidationError:
	"""Say that a name answers to more than one project, naming each by its whole address.

	**One sentence for both searches** - :func:`_by_name`'s over what a caller can see, and
	:func:`project_to_share`'s over that and what nobody can reach (`#2620`) - so the two cannot
	come to teach the address form in different words.

	**Without the list to a credential that may not list projects** (`#4020`, L-2 (4) of the cold
	review of 2026-09-30), as :func:`_alternative_projects` withholds it on a miss: the addresses
	are what ``project:read`` gates, and naming one without reading it reaches here (`#3909`).

	**By id where two of them share an address** (`SR#5519`, and `SR#5962` for a restore, which looks
	in the trash as well): the address cannot tell those apart, and the hint named the address just
	refused. Where any two do, so that one elsewhere does not hide them.
	"""

	addresses = subroutine.domain.projects.paths_for(
		session, [candidate.id for candidate in candidates]
	)

	if len(set(addresses.values())) < len(candidates):
		return _named_by_id(session, workspace, wanted, candidates, field=field, actor=actor)

	if actor is not None and not subroutine.domain.scoping.reads(actor, "project"):
		return subroutine.errors.ValidationError(
			f"More than one project in {workspace.slug} is called {wanted!r}.",
			errors=[
				subroutine.errors.FieldError(
					field=field,
					code="invalid_field_value",
					message=f"{wanted!r} names more than one project.",
					hint="Say which, by its whole address - its parent's, then its own.",
				)
			],
		)

	listed = ", ".join(sorted(addresses[candidate.id] for candidate in candidates))

	return subroutine.errors.ValidationError(
		f"More than one project in {workspace.slug} is called {wanted!r}: {listed}.",
		errors=[
			subroutine.errors.FieldError(
				field=field,
				code="invalid_field_value",
				message=f"{wanted!r} names each of: {listed}.",
				hint=f"Say which, by its whole address - '{sorted(addresses.values())[0]}'.",
			)
		],
	)


def project_to_restore (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str,
	*,
	field: str,
) -> subroutine.db.models.project.Project:
	"""Find the project a restore names: one in the trash at that address, before a live one.

	**A restore means a row in the trash** (`SR#5538`, NEW-C-2 of the verification of the cold
	review of 2026-11-30). Resolving across the trash and the live rows at once took the first of
	two holding one address, from an unordered query, so a live project renamed to the address
	could be answered with 200, restoring nothing, on either backend. One in the trash there is
	the answer, and the live key then refuses its restore by name; two are refused by their ids, as
	:func:`project_to_share` refuses them (`SR#5519`). **None falls back to the ordinary lookup**,
	so restoring a project that is not in the trash is no error, as ``projects.restore`` promises.
	"""

	model = subroutine.db.models.project.Project

	# An id names one project wherever it is, so only an address or a name is looked for here.
	try:
		identifier: uuid.UUID | None = uuid.UUID(wanted.strip())

	except ValueError:
		identifier = None

	if identifier is None:
		trashed = list(
			session.scalars(
				subroutine.domain.scoping.readable_projects(
					session,
					actor,
					workspace_ids=[workspace.id],
					include_deleted=True,
					include_archived=True,
				).where(model.deleted_at.is_not(None))
			)
		)
		addresses = subroutine.domain.projects.paths_for(session, [row.id for row in trashed])
		asked = subroutine.domain.projects.normalize_path(wanted)
		exactly = [row for row in trashed if addresses.get(row.id, row.key) == asked]

		if len(exactly) > 1:
			raise _named_by_id(session, workspace, wanted, exactly, field=field, actor=actor)

		if exactly:
			return exactly[0]

	return addressed(session, actor, workspace, wanted, field=field, include_deleted=True)


def _named_by_id (
	session: sqlalchemy.orm.Session,
	workspace: subroutine.db.models.identity.Workspace,
	wanted: str,
	candidates: typing.Sequence[subroutine.db.models.project.Project],
	*,
	field: str,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.errors.ValidationError:
	"""Say that a name or an address answers to more than one project, naming each by its id.

	`SR#5519`: a project in the trash can hold the address of a live one, or of another in the
	trash, so the whole address :func:`_named_twice` teaches cannot tell them apart; the id can.
	The one in the trash is marked. **Without the list to a credential that may not list
	projects**, as :func:`_named_twice` withholds it (`#4020`).
	"""

	if actor is not None and not subroutine.domain.scoping.reads(actor, "project"):
		return subroutine.errors.ValidationError(
			f"{wanted!r} names more than one project in {workspace.slug}.",
			errors=[
				subroutine.errors.FieldError(
					field=field,
					code="invalid_field_value",
					message=f"{wanted!r} names more than one project.",
					hint="Say which by its id.",
				)
			],
		)

	addresses = subroutine.domain.projects.paths_for(
		session, [candidate.id for candidate in candidates]
	)
	ordered = sorted(
		candidates, key=lambda candidate: (candidate.deleted_at is not None, str(candidate.id))
	)
	listed = ", ".join(
		f"{candidate.id} ({addresses[candidate.id]}"
		f"{', in the trash' if candidate.deleted_at is not None else ''})"
		for candidate in ordered
	)

	return subroutine.errors.ValidationError(
		f"{wanted!r} names more than one project in {workspace.slug}, so say which by its id: "
		f"{listed}.",
		errors=[
			subroutine.errors.FieldError(
				field=field,
				code="invalid_field_value",
				message=f"{wanted!r} names each of: {listed}.",
				hint=f"Say which by its id - '{ordered[0].id}'.",
			)
		],
	)


def _files_where (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
) -> typing.Any:
	"""Return where a caller who named no project means, which is not always the Inbox.

	**The Inbox is the answer for a caller who can reach it** — §1.4's rule, and what makes
	``POST /v1/tasks {"title": "…"}`` work without knowing that projects exist.

	**It is the wrong answer for a credential scoped to a project** (`#369`). The Inbox is
	outside such a credential's reach, so the default sent the primary capture path — the one
	thing §1.4 is built around — into a refusal, on the first write, for exactly the agents
	`#216` exists to bound. Measured over HTTPS before it was fixed: ``403 Not permitted``.

	So a credential that can reach one project files there, which is the same rule the Inbox
	default is: **the default is the only place the caller could have meant.** Reaching two or
	more is ambiguous and is refused with them named, for the reason :func:`workspace` refuses
	an unspecified choice between two — a task filed somewhere the author did not look is found
	days later, if at all.

	**Where it may *write*, not merely where it can see** (`#416`). `#369` fixed this by the
	reach, which was the only list there was; `#371` then added a narrower one and this went on
	asking the wider question. A ``collaborator`` reaching ``SR`` and ``WEB`` but writing only in
	``WEB`` was told its task "could be filed under any of several projects" — with exactly one
	of them legal, and the answer sitting unread in the credential. That is `#369` again on
	§1.4's primary path, for the shape decision `#370` was taken for.

	The same correction one line up: a credential that can *reach* the Inbox and not write there
	filed into it and met a ``403`` on the write, which is the original defect with an extra
	step.
	"""

	inbox = subroutine.domain.bootstrap.inbox_for(session, workspace)

	# The unrestricted caller, unchanged and by far the commonest: §1.4's reader, who has not
	# heard of a project and must not have to.
	if actor.project_scope is None and actor.project_write_scope is None:
		if inbox is None:
			raise subroutine.errors.InternalError(
				"This workspace has no Inbox to file a task in.",
				hint="It was interrupted part-way through setup; run "
				f"'{subroutine.db.migrate.command('init')}' again.",
			)

		return inbox

	# **Could it put a new item in the Inbox at all**: both restrictions, a null on either being no
	# narrowing on that axis and a list being subtree-inclusive (`#413`), asked as the permission
	# check asks them (`#4676`) rather than by a Python copy of the rule. Deliberately **not** the
	# role or the scopes: those decide whether this caller may write *anything*, and the check
	# answers that a moment later with a message about the verb. This answers only *which project
	# did they mean*, where a place they could never write to is not a candidate.
	if inbox is not None:
		model = subroutine.db.models.project.Project
		fileable = session.scalar(
			sqlalchemy.select(model.id).where(
				model.id == inbox.id,
				subroutine.domain.hierarchy.beneath_any(model, actor.project_scope),
				subroutine.domain.hierarchy.beneath_any(model, actor.project_write_scope),
			)
		)

		if fileable is not None:
			return inbox

	# **Its write places: its write set where it has one, its reach where it does not**, asked of
	# the one spelling the check uses (`#4558`), so what a credential is *offered* here and what it
	# is *allowed* at the check cannot come apart.
	writes = actor.project_write_scope
	pointed = subroutine.domain.authentication.write_places(actor)
	candidates = _named_within(session, actor, workspace, pointed)

	if len(candidates) == 1:
		return candidates[0]

	# Says which of the two restrictions left nowhere to file, because they have different
	# remedies and only one of them is about what the credential can see.
	bounded = "write in" if writes is not None else "reach"

	if not candidates:
		raise subroutine.errors.Forbidden(
			f"This credential cannot {bounded} any project in this workspace, so there is "
			f"nowhere to file it.",
			errors=[
				subroutine.errors.FieldError(
					field="project",
					code="forbidden",
					message=f"The credential is restricted to projects it can {bounded} "
					f"elsewhere.",
					hint="Ask whoever issued it to widen it, or name a workspace it reaches.",
				)
			],
		)

	named = ", ".join(sorted(found.key for found in candidates))

	raise subroutine.errors.ValidationError(
		"This could be filed under any of several projects, so it needs to say which.",
		errors=[
			subroutine.errors.FieldError(
				field="project",
				code="missing_field",
				message=f"This credential can {bounded} {named}, and this request named none.",
				hint=f"Name one of: {named}.",
			)
		],
	)


def _named_within (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	workspace: subroutine.db.models.identity.Workspace,
	identifiers: typing.Sequence[str] | None,
) -> list[typing.Any]:
	"""Return the projects a restricted credential is pointed at inside one workspace.

	**The projects it was *named* with, not everything those reach.** A scope of ``SR`` reaches
	``SR/WEB`` as well, and answering "which project did you mean" with the whole subtree would
	make a one-project credential look ambiguous.

	Still narrowed through :func:`_nameable`, what the caller may see without asking for
	``project:read`` (`#3909`), so a credential is never offered somewhere it cannot see — the
	write set is a subset of the reach, but that is enforced at issue and this is not the place to
	assume it held. **Only ever that narrowing** (`#4031`, L-11 (3) of the cold review of
	2026-09-30): a ``nameable`` switch chose between it and the listing's, and was always on.
	"""

	if identifiers is None:
		return []

	model = subroutine.db.models.project.Project
	wanted = [uuid.UUID(item) for item in identifiers]
	statement = _nameable(session, actor, workspace_ids=[workspace.id], include_archived=True)

	return list(session.scalars(statement.where(model.id.in_(wanted))))


def _nameable (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	*,
	workspace_ids: typing.Sequence[uuid.UUID],
	include_deleted: bool = False,
	include_archived: bool = False,
) -> sqlalchemy.Select[subroutine.db.models.project.Project]:
	"""Return the projects a caller may name - to file in, move to or narrow a read by - `#3909`.

	**Without asking for ``project:read``**, which gates asking *for* projects. An agent given
	``task:read`` and ``task:write``, as the hosting guide recommends, could file nothing in a
	project: resolving the one it named went through the listing's check, which is `#930`'s rule
	refusing a caller who never asked to see a project. Every other narrowing still applies -
	what the caller may see, and the credential's project scope - so nothing is reached that was
	not, and a miss names no projects to it (:func:`_alternative_projects`).
	"""

	return subroutine.domain.scoping.nameable_projects(
		session,
		principal,
		workspace_ids=workspace_ids,
		include_deleted=include_deleted,
		include_archived=include_archived,
	)


def token_projects (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	wanted: typing.Sequence[str] | None,
	*,
	workspace: subroutine.db.models.identity.Workspace | None = None,
) -> list[subroutine.db.models.project.Project] | None:
	"""Resolve what somebody typed into the projects a credential is restricted to — `#216`.

	``None`` when nothing was named, which is a credential not restricted by project at all.

	**An empty sequence is passed through as an empty list rather than folded into ``None``**,
	and the difference is the whole of §7.3's sentinel: not given means every project, given as
	empty means something the caller has not said clearly enough to act on, and
	``authentication`` refuses it by name. Folding them here would answer that question on the
	caller's behalf — and in the widening direction, which is the one that matters. The
	existing endpoint test caught exactly that when this function first took the argument.

	**Keys in, ids out.** ``api_token.project_scope`` holds ids, because a key can be renamed
	(`#176`) and a credential must not quietly follow it onto whatever takes the old name; a
	person setting an agent up types ``SR``. Resolving one to the other is the whole of this
	function — and it means every surface insists the project *exists* and that its caller can
	name it, ``POST /v1/tokens`` included, which answers 404 for one that does not: issuing goes
	through here whichever way it arrives. A mistyped key is otherwise a credential silently
	refused everywhere it is presented. This said the API deliberately did not insist, which was
	false (B I-11 of the cold review of 2026-10-05).

	``workspace`` narrows where each name is looked for. Without one, every workspace this
	actor can read is a candidate and an ambiguous name is refused rather than picked —
	a key is unique per workspace, not per instance (§5.2), so two of them may each hold a
	``WEB``, and handing an agent authority over the wrong tree is a mistake nothing
	downstream could notice: the credential works.

	**Here rather than in the CLI, for the reason ``expires_on`` is in the domain**: the
	grammar has to be the same grammar whichever surface took it, and this is where a project
	name is already turned into a project. It also keeps the resolution narrowed through
	:func:`subroutine.domain.scoping.nameable_projects`, so a project the operator cannot see
	is not one they can scope a credential to.
	"""

	if wanted is None:
		return None

	asked = [item.strip() for item in wanted if item.strip()]

	if not asked:
		return []

	places = (
		[workspace]
		if workspace is not None
		else subroutine.domain.workspaces.readable(session, actor)
	)

	return [_sole_project(session, actor, places, item) for item in asked]


def _sole_project (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	places: typing.Sequence[subroutine.db.models.identity.Workspace],
	wanted: str,
) -> subroutine.db.models.project.Project:
	"""Find the one project a name refers to, refusing an unknown or an ambiguous one."""

	found: list[tuple[subroutine.db.models.identity.Workspace, typing.Any]] = []

	for place in places:
		try:
			found.append((place, project(session, actor, place, wanted)))

		except subroutine.errors.NotFound:
			continue

	if not found:
		raise subroutine.errors.NotFound(
			f"There is no project {wanted!r} that you can reach.",
			errors=[
				subroutine.errors.FieldError(
					field="project",
					code="not_found",
					message=f"No workspace you can read holds a project called {wanted!r}.",
					hint="Run 'subroutine project list' to see the keys, and check you are "
					"naming a project rather than a workspace.",
				)
			],
		)

	if len(found) > 1:
		where = ", ".join(sorted(place.slug for place, _found in found))

		raise subroutine.errors.ValidationError(
			f"More than one workspace here has a project called {wanted!r}: {where}.",
			errors=[
				subroutine.errors.FieldError(
					field="project",
					code="invalid_field_value",
					message=f"{wanted!r} names a project in each of: {where}.",
					hint="Say which workspace the credential is for - 'token create "
					"--workspace <name>'.",
				)
			],
		)

	single: subroutine.db.models.project.Project = found[0][1]

	return single
