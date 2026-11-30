"""Specifications, designs, notes, decisions, findings and dead ends.

The sibling of a task, and the reason there are two entities rather than one (docs/design.md
§5.6): a bug is done or not done and carries an assignee, a deadline and an estimate; a
specification is never "done" — it is draft, then active, then superseded — and has an
owner rather than a worker. Half the columns differ, and splitting on that keeps both
models honest.

So there is deliberately **no** ``due_at``, ``starts_at``, ``estimate_minutes`` or
``assignee_id`` here. "The spec must be signed off by Friday" is a *task* of type ``chore``
that ``documents`` the spec, which keeps the deadline in the agenda where a deadline belongs
and means no scheduling query ever has to exclude a document.

What is shared is shared completely: the ref space, the project tree, permissions
(``task:*`` — a document is a work item under the same rules as the task beside it), the
event feed, and the mention index.
"""

import dataclasses
import datetime
import typing
import uuid

import sqlalchemy
import sqlalchemy.orm

import subroutine.config
import subroutine.db.mixins
import subroutine.db.models.project
import subroutine.db.models.vocabulary
import subroutine.db.models.work
import subroutine.db.seed
import subroutine.db.types
import subroutine.domain.accountability
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.events
import subroutine.domain.filtering
import subroutine.domain.hierarchy
import subroutine.domain.mentions
import subroutine.domain.patch
import subroutine.domain.projects
import subroutine.domain.refs
import subroutine.domain.scoping
import subroutine.domain.stewardship
import subroutine.domain.tags
import subroutine.domain.tasks
import subroutine.domain.text
import subroutine.domain.trash
import subroutine.domain.users
import subroutine.domain.versions
import subroutine.errors
import subroutine.permissions

#: docs/design.md §6.10, matching tasks — including the reasoning, which is on
#: :data:`subroutine.domain.tasks.MAX_TITLE_LENGTH` and is not repeated here.
MAX_TITLE_LENGTH = subroutine.domain.tasks.MAX_TITLE_LENGTH

#: What the column holds, and what a title nobody is changing may still be — see tasks.
STORED_TITLE_LENGTH = subroutine.domain.tasks.STORED_TITLE_LENGTH

#: What to do with the rest, in the words tasks uses.
TITLE_HINT = subroutine.domain.tasks.TITLE_HINT

#: The status of a document that is in force — ``active``, by category (`#506`).
CURRENT_CATEGORY = "current"

#: The status of a document nobody has put in force yet — ``draft``, by category.
#:
#: **The complement of :data:`CURRENT_CATEGORY` for one question only**: which governing
#: documents exist and do not bind. ``superseded`` and ``archived`` are deliberately not this —
#: those were in force and were replaced, which is a finished lifecycle rather than an unfinished
#: one, so surfacing them would ask a reader to act on something already settled.
DRAFT_CATEGORY = "draft"

#: The categories a document is retired in (`#3549`, Simon 2026-09-26): in force once and then
#: replaced, or put away - the finished lifecycle the paragraph above says they are. **The open
#: listing leaves them out**, as a task listing leaves finished work out, unless the request
#: asks for them; :func:`kept_open` says when.
RETIRED_CATEGORIES = frozenset({"superseded", "archived"})

#: The types that are true the moment they are written, and so start *active* rather than
#: *draft* (`#506`, Simon 2026-08-05; widened to every seeded type by `#537`, Simon
#: 2026-08-24).
#:
#: **The writing is the act, so a document is in force unless its author says otherwise.** A
#: decision that has been taken is already in force; a finding is already true; a dead end
#: already records that a route does not work; a note is already noted; and a specification is
#: *the* specification until something supersedes it. ``draft`` is a claim only the writer can
#: make, and ``status_key`` is how they make it.
#:
#: **This originally excluded ``spec``, ``design`` and ``note``, and the argument for that was
#: about the lifecycle rather than about the first state.** §6.14's lifecycle does fit a
#: specification — drafted, agreed, replaced — and that is all true; what it got wrong is where
#: the lifecycle starts. **Measured on the only instance with real documents on it: 76 of 78
#: were in force and 47 of those were labelled ``draft``.** A default that is wrong three times
#: in five is not a lifecycle, it is a trap, and its cost is not cosmetic — ``links.governing``
#: requires the *current* category, so a specification linked to the work it governs was absent
#: from the next reader's *Read first* while sitting plainly in its Links.
#:
#: **It also ends an asymmetry inside one category.** ``note`` and ``finding`` are both
#: ``record`` — what was observed — and only ``finding`` started in force.
#:
#: **Measured before it was changed**: all 72 open documents on this project's own instance
#: sat in ``draft``, including 26 decisions that plainly govern. A vocabulary that is
#: specified, seeded, published in ``/v1/meta`` and used by nothing is `#247`'s defect in a
#: fourth disguise, and the first one in *data* rather than in code.
#:
#: ``dead_end`` reads oddly here and is right: *this way does not work* is a conclusion in
#: force, not a draft of anything, and it is not superseded until somebody shows it was wrong.
#:
#: **This reverses a recorded decision, so here is the answer to it.** ``test_reach`` excused
#: setting a status at creation as *deliberate*, arguing that "a new document is a draft and
#: becomes something else by an act somebody took" — `#84`'s rule that a parent never
#: auto-completes, one entity along. That rule is about the system **inferring** a judgement
#: nobody made: completing the last child credits somebody with deciding the parent is done,
#: and it cannot reverse when a child is added later.
#:
#: Writing a decision is not an inference. **The act somebody took is the writing**, and the
#: status records it rather than concluding anything from it — so `#84`'s argument does not
#: reach this, and applying it here made the product unable to say the one thing a decision
#: document exists to say. A caller who *is* still drafting says so with ``status_key``, which
#: is why that had to become reachable from a client in the same change.
#:
#: **Derived from the seed rather than written out, and that is not the same as "always".** It
#: now covers every document type this program ships, so a hand-written copy would be a second
#: statement of the seed — the tell `#1157` recorded, where the guard saying the two agreed was
#: the evidence a copy had just been made. What it still discriminates is a type somebody
#: **added themselves** (`#826`), which falls through to the workspace's own default: we can say
#: what our six types mean and we cannot say what a ``proposal`` means, so deferring to the
#: vocabulary its author curated is more correct than assuming. That is also what keeps the
#: seeded ``is_default`` on ``draft`` from becoming a control nothing reaches.
#:
#: **A seventh seeded document type therefore starts in force by default**, and whoever adds one
#: should say here if it should not. ``db/seed.py`` carries a pointer back to this beside the
#: document types, so that decision is met rather than discovered.
#:
#: It reads *keys*, like ``documents.GOVERNS`` beside it, so a renamed type falls out of it —
#: which is `#1171`, tracked for the day `#1129` makes item types renameable and unchanged by
#: this widening.
IN_FORCE_WHEN_WRITTEN = frozenset(
	one.key for one in subroutine.db.seed.SEEDED_ITEM_TYPES if one.entity_type == "document"
)


class Governing (typing.NamedTuple):
	"""A document type that binds the next reader, and what it obliges them to.

	The sentence travels with the classification deliberately. *Why is this type in the set*
	and *what does a reader owe one of these* are the same question, so splitting them would
	let a seventh type join the set with nothing said about what following it means.
	"""

	#: The type key, as this installation seeds it.
	key: str

	#: The heading its section takes in the conventions index.
	heading: str

	#: What a reader owes a document of this type, in one line, rendered beneath the heading.
	obliges: str


#: The document types that **bind** somebody arriving here, in the order the conventions
#: index shows them (`#1036`).
#:
#: **Two questions were being answered by one field.** *Is this true yet* is answered by
#: ``status``, correctly, and `#506` settled it. *Must I follow it* was answered by nothing, so
#: ``subroutine://conventions`` guessed from ``type`` — which answers a third question, *what
#: kind of writing is this*. Measured on this project's own instance: six documents were in
#: force, governing, and excluded by the type filter alone, including the release procedure and
#: the accountability model.
#:
#: **A type cannot answer whether something is in force and never could**, which is why the
#: obvious fix — give ``spec`` and ``design`` an in-force default beside the three above — is
#: wrong. `#506` admits a type when it is *true the moment it is written*; a design is not. A
#: design with its questions still open is correctly a draft, and one whose questions have all
#: been answered is not — measured on 2026-09-04 (`#1852`), twenty of the twenty-two governing
#: documents at draft, twenty-one of them designs, still carried open questions and two did not.
#: One type, both states, so only the status separates them and this set says nothing about it.
#:
#: *This named two documents until `#2058`, one of them as a draft whose decisions were all
#: taken; it had six questions still open. A claim about one row of an instance, written into
#: source, is true on one instance at one moment — so the measurement carries its date instead.*
#:
#: **``finding`` is deliberately out, and the cost is named rather than hidden** (Simon,
#: 2026-08-20). 37 of 39 findings in force here are code reviews, whose actionable half already
#: became items; a review describes, and its value is retrieval on demand rather than
#: always-on. The known cost is that `#927`'s *Not issues* section genuinely binds — *read it
#: before touching anything it covers* — so a reviewer may re-raise something already cleared.
#: The index keeps a pointer to findings and notes for that reason.
GOVERNING = (
	Governing(
		"decision",
		"What has been decided here",
		"Taken deliberately, with the alternatives weighed. Reopening one needs a reason the "
		"record does not already answer.",
	),
	Governing(
		"spec",
		"What has been specified here",
		"Agreed and written down, to be read rather than reconstructed. A procedure you "
		"reinvent is one you get subtly wrong.",
	),
	Governing(
		"design",
		"How things here were designed",
		"How something was settled before it was built, and why the alternatives were not "
		"taken. One still carrying open questions is a draft and is not listed.",
	),
	Governing(
		"dead_end",
		"What has been tried here and does not work",
		"Routes taken and closed. The reason a path is *not* taken leaves no trace in the "
		"code, so this is the only record that it was considered at all.",
	),
)

#: Derived from :data:`GOVERNING` rather than written twice, so the set a guard compares and
#: the sections a reader sees cannot drift apart.
GOVERNS = frozenset(one.key for one in GOVERNING)

#: The document types that **describe** rather than bind. Not a leftover: a type belongs to
#: exactly one of these two, so a seventh has to be classified rather than defaulting to
#: invisible — which is how six governing documents came to be missing from the one channel
#: that claims to name what binds you.
DESCRIBES = frozenset({"note", "finding"})


#: Every field :func:`update` compares, and so every field an ``updated`` event on a document
#: can name.
#:
#: **Declared rather than derived, unlike a task's**, and that asymmetry is the honest part: a
#: task's set is `tasks._snapshot`'s keys, read off a function whose whole job is to be complete,
#: while a document builds its changes as it goes. So this is a second statement of something
#: and can fall behind — which `tests/test_content_changes.py` closes in the direction that can
#: be closed, by driving every name here and insisting an event carries it. A field added to the
#: assignment pass and not to this list is caught by nothing, and is the reason to write the two
#: in the same edit.
#:
#: It exists at all so that `#1112`'s classification can be asked whether it is *complete*. A
#: rule with no list of what it has to cover cannot be incomplete, which is exactly how a
#: deadline stayed uncounted for the life of the column.
COMPARED: frozenset[str] = frozenset(
	{
		"title",
		"body",
		"owner_id",
		"status_id",
		"type_id",
		"tags",
		"project_id",
		"binds",
	}
)

#: What a document binds until somebody marks it - `#4133`: its own project, as every document
#: did before there was a choice.
BINDS_ITS_PROJECT = "project"

#: What a marked document binds - the whole workspace, decision `#4134`.
BINDS_THE_WORKSPACE = "workspace"

#: What to do instead, for every refusal of a mark from a credential that reaches part of the
#: workspace.
_ASK_FROM_THE_WHOLE = "Ask from a credential that reaches the whole workspace."


def create (
	session: sqlalchemy.orm.Session,
	*,
	project: subroutine.db.models.project.Project,
	title: str,
	body: str | None = None,
	type_key: str = "note",
	status_key: str | None = None,
	parent: subroutine.db.models.work.Document | None = None,
	owner_id: uuid.UUID | None = None,
	tags: typing.Sequence[str] | None = None,
	binds: str | None = None,
	max_depth: int | None = None,
	settings: subroutine.config.Settings | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.work.Document:
	"""Write a document into a project, allocating its ref and recording that it happened."""

	cleaned_title = _clean_title(title)
	body = subroutine.domain.text.readable(body, field="body")
	bound = BINDS_ITS_PROJECT if binds is None else _binding(binds)

	# **Nothing is filed under a document in the trash** (decision `#4096`), for the reason
	# ``tasks.create`` gives: what is beneath the trash is out of sight with it (`#4091`).
	if parent is not None:
		subroutine.domain.trash.refuse_reaching(session, parent, doing="nothing can be filed under it")

	if parent is not None and parent.project_id != project.id:
		raise subroutine.errors.ValidationError(
			"A section belongs to the same project as the document it is part of.",
			errors=[
				# **`parent`, not `parent_id`** (`#1534`). `documents.Create` accepts
				# `parent`, so a caller who did what this said was refused a second
				# time by `unknown_field` — `#1315`'s defect, one field along from the
				# dates `#1317` fixed.
				subroutine.errors.FieldError(
					field="parent",
					code="invalid_field_value",
					message="That document is in a different project.",
				)
			],
		)

	workspace_id = project.workspace_id

	# **Of the document a section is filed under, where there is one** (`SR#5125`): it is in the
	# same project, so the permission is the same, and a rule binding the whole workspace is read
	# beyond a credential's places, so filing under it is refused as beyond them rather than as a
	# project nobody named. Its trash is asked above, in its own words.
	subroutine.domain.authorization.authorize_on(
		session,
		actor,
		subroutine.permissions.TASK_WRITE,
		project if parent is None else parent,
		doing=None,
	)

	# **The maintainer after the verb** (`SR#5548`, found building `SR#5536`): resolved before it, a
	# credential that may only read tasks was told 403 for a member's id and that there was nobody
	# with any other, so it could sort ids into the workspace's members and the rest.
	if owner_id is not None:
		# The same question, and this path asked nothing at all: an id naming nobody reached
		# the foreign key and left as an unhandled `IntegrityError`, which is a 500 for a
		# field a caller sent, and a real account outside the workspace was accepted.
		#
		# ``reader`` is held here by the field's type (`SR#5539`, an L-6 survivor of the cold review
		# of 2026-11-30): ``owner_id`` is an id at every door, whose miss lists nobody, and ``reader``
		# is read only for ``me``, which an id never is - so no mutation of it can fail a test.
		named = subroutine.domain.users.member(
			session, project.workspace_id, str(owner_id), field="owner_id", reader=actor
		)

		# **A person's act** (`SR#4565`, decision `#4515`, with `#4523`): an agent names itself or
		# another agent as a document's maintainer, never a person.
		subroutine.domain.accountability.refuse_a_person_act(
			session,
			subroutine.permissions.NAMING_A_MAINTAINER,
			by=None if actor is None else actor.user,
			on=named,
		)

		# **And one who can see it** (`SR#4571`, decision `#4509`): a document in a private project
		# was given a maintainer it hid from (S14 of the cold review of 2026-10-05).
		subroutine.domain.projects.member_who_sees(
			session,
			project.workspace_id,
			named.id,
			within=project,
			field="owner_id",
			what="they cannot maintain a document there",
			actor=actor,
		)

	item_type = item_type_for(session, workspace_id, type_key)
	status = (
		status_for(session, workspace_id, status_key)
		if status_key is not None
		else _first_status(session, workspace_id, type_key)
	)

	# **Written binding everyone only by somebody who may mark a rule** (decision `#4134`), and
	# asked of what it is written as (`SR#4576`): a draft, or a note, marked binds nobody yet.
	_refuse_writing_a_rule(
		session, actor, project, bound=bound, item_type=item_type, status=status, parent=parent
	)

	# **Whoever writes it maintains it unless they name somebody, set here rather than by each door**
	# (`SR#4573`, decision `#4523`): two doors defaulted it and two did not, so the same agent's
	# conclusion was its own through the agent tools and nobody's from a direct call.
	if owner_id is None and actor is not None:
		owner_id = actor.user.id

	ref = subroutine.domain.refs.allocate(session, workspace_id)

	document = subroutine.db.models.work.Document(
		id=subroutine.db.types.new_uuid(),
		workspace_id=workspace_id,
		project_id=project.id,
		parent_id=None if parent is None else parent.id,
		type_id=item_type.id,
		ref=ref,
		title=cleaned_title,
		body=body,
		status_id=status.id,
		owner_id=owner_id,
		binds=bound,
		path="",
		depth=0,
		created_by=None if actor is None else actor.user.id,
	)
	subroutine.domain.hierarchy.place(document, parent, max_depth=subroutine.domain.hierarchy.depth_limit(max_depth, settings))

	session.add(document)
	session.flush()

	if tags:
		# After the flush, because the join row needs the document's id — and through `ensure`,
		# which is what holds §6.2's rule that a name of only digits is a reference rather than
		# a tag, however the tag arrived. The same call a task makes, against the same
		# workspace-scoped vocabulary (`#819`).
		subroutine.domain.tags.apply_to(
			session,
			document,
			subroutine.domain.tags.ensure(
				session, workspace_id=project.workspace_id, names=list(tags)
			),
		)

	subroutine.domain.mentions.synchronize(
		session,
		workspace_id=workspace_id,
		source_type="document",
		source_id=document.id,
		texts=(document.title, document.body),
	)

	subroutine.domain.events.record(
		session,
		workspace_id=workspace_id,
		entity_type="document",
		entity_id=document.id,
		action=subroutine.domain.events.EventAction.CREATED,
		changes={"ref": {"from": None, "to": ref}, "title": {"from": None, "to": cleaned_title}},
		actor=actor,
	)
	session.flush()

	return document


def update (
	session: sqlalchemy.orm.Session,
	document: subroutine.db.models.work.Document,
	*,
	title: str = subroutine.domain.patch.UNSET,
	body: str | None = subroutine.domain.patch.UNSET,
	status_key: str = subroutine.domain.patch.UNSET,
	type_key: str = subroutine.domain.patch.UNSET,
	owner_id: uuid.UUID | None = subroutine.domain.patch.UNSET,
	project: subroutine.db.models.project.Project = subroutine.domain.patch.UNSET,
	tags: typing.Sequence[str] | None = subroutine.domain.patch.UNSET,
	binds: str = subroutine.domain.patch.UNSET,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.work.Document:
	"""Change a document, recording only what actually changed.

	Anything left at ``UNSET`` is untouched; passing ``None`` clears the field (§8.3).
	**Everything is validated before anything is assigned**, for the reason ``tasks.update``
	gives: a rejected update must leave the row exactly as it was, because the caller holds a
	live session it may still commit. **Nothing but restoring changes a document in the trash**
	(`#3935`), which the permission check asks (`#4548`).
	"""

	subroutine.domain.authorization.authorize_on(
		session, actor, subroutine.permissions.TASK_WRITE, document
	)
	subroutine.domain.versions.require(document, expected_version, noun="This document")

	# **Filing it somewhere else** (`#294`). A document could be created into a project and
	# never moved, so a conclusion written before anybody decided where it belonged stayed in
	# the Inbox for good — and unlike a task's, a document's project is what decides *who can
	# read it* (§7.3a), so this was a permissions consequence rather than a tidiness one.
	moving = project is not subroutine.domain.patch.UNSET and project.id != document.project_id
	descendants: list[subroutine.db.models.work.Document] = []

	if moving:
		if project.workspace_id != document.workspace_id:
			# The same refusal `tasks.update` gives, for the same reason: a cross-workspace
			# move rewrites the ref's tenancy (§6.2) and would leave the document pointing at
			# another workspace's vocabulary. `#297` is the shape a real one takes.
			raise subroutine.errors.ValidationError(
				"A document cannot be moved to a project in another workspace.",
				errors=[
					subroutine.errors.FieldError(
						field="project",
						code="invalid_field_value",
						message=f"{project.key!r} is in a different workspace.",
						hint="Move it to a project in the same workspace, or write it there.",
					)
				],
			)

		# Both ends checked in the pass that may raise, so somebody who may write here and not
		# there cannot move a conclusion out of their own reach — nor learn it exists.
		subroutine.domain.authorization.authorize_on(
			session, actor, subroutine.permissions.TASK_WRITE, project
		)

		# **Across a privacy boundary only by the steward of the project it leaves** (`SR#4570`, decision
		# `#4509`): a contributor moved a task assigned to somebody else, and a document somebody else
		# maintains, into a private project they were shared into, and the assignee, the maintainer, the
		# administrator and the source project's owner all lost sight of both (S5 of the cold review of
		# 2026-10-05). Somebody filing their own capture from the Inbox into their own private project
		# asks the Inbox's steward now, or files it there in the first place.
		leaving = session.get(subroutine.db.models.project.Project, document.project_id)

		if leaving is not None:
			subroutine.domain.stewardship.refuse_crossing(
				session,
				actor,
				steward_of=leaving,
				leaving=subroutine.domain.stewardship.private_above(session, leaving),
				arriving=subroutine.domain.stewardship.private_above(session, project),
				what="this document",
				field="project",
			)

		if document.parent_id is not None:
			# `create` refuses a section in a different project from the document it is part
			# of, so moving a child alone would break that invariant from the other side.
			raise subroutine.errors.ValidationError(
				"A section belongs to the same project as the document it is part of.",
				errors=[
					subroutine.errors.FieldError(
						field="project",
						code="invalid_field_value",
						message="This document is part of another, which decides its project.",
						hint="Move the one it belongs to - its sections go with it.",
					)
				],
			)

		descendants = list(
			session.scalars(
				# **The trash beneath it goes too** (`#3935`), for `tasks.update`'s reason: a section
				# left behind was restored into a different project from the document it is part of.
				sqlalchemy.select(subroutine.db.models.work.Document).where(
					subroutine.domain.hierarchy.subtree(
						subroutine.db.models.work.Document, document
					),
					subroutine.db.models.work.Document.id != document.id,
				)
			)
		)

	# Validation pass. Nothing below this point may raise.
	cleaned_title: typing.Any = (
		subroutine.domain.patch.UNSET
		if title is subroutine.domain.patch.UNSET
		else _clean_title(title, was=document.title)
	)
	body = (
		body
		if body is subroutine.domain.patch.UNSET
		else subroutine.domain.text.readable(body, field="body")
	)
	status: typing.Any = (
		subroutine.domain.patch.UNSET
		if status_key is subroutine.domain.patch.UNSET
		else status_for(session, document.workspace_id, status_key)
	)

	# `#42`, and this is the half it was really about: a note becomes a decision once somebody
	# has read it and agreed, which is exactly when you find out what it was. Written as a
	# `note` and frozen as one is the commonest way a document ends up mis-filed.
	item_type: typing.Any = (
		subroutine.domain.patch.UNSET
		if type_key is subroutine.domain.patch.UNSET
		else item_type_for(session, document.workspace_id, type_key)
	)

	# **Only a change is asked** (`SR#5302`, M-14 of the cold review of 2026-11-11), as a project's
	# owner is since `SR#5104`: resolving a maintainer sent back unchanged refused every save of a
	# document whose maintainer had since left the workspace.
	if (
		owner_id is not subroutine.domain.patch.UNSET
		and owner_id is not None
		and str(owner_id) != str(document.owner_id)
	):
		# **Membership, not existence**, and it asked only about existence — so a document
		# could be handed to an account that is not in this workspace and cannot see it, and
		# the request was answered 201. `users.member` is the same question `assignee_for`
		# already asked properly about a task.
		#
		# ``reader`` is held here by the field's type (`SR#5539`, an L-6 survivor of the cold review
		# of 2026-11-30): ``owner_id`` is an id at every door, whose miss lists nobody, and ``reader``
		# is read only for ``me``, which an id never is - so no mutation of it can fail a test.
		named = subroutine.domain.users.member(
			session, document.workspace_id, str(owner_id), field="owner_id", reader=actor
		)

		# **A person's act** (`SR#4565`, decision `#4515`, with `#4523`): an agent hands a document
		# to itself or another agent, never to a person. Asked of a change only, so an agent may
		# still edit a person's document and send its maintainer back as it was.
		if named.id != document.owner_id:
			subroutine.domain.accountability.refuse_a_person_act(
				session,
				subroutine.permissions.NAMING_A_MAINTAINER,
				by=None if actor is None else actor.user,
				on=named,
			)

			# **And one who can see it, where it will be** (`SR#4571`), as :func:`create` asks.
			subroutine.domain.projects.member_who_sees(
				session,
				document.workspace_id,
				named.id,
				within=project
				if moving
				else session.get(subroutine.db.models.project.Project, document.project_id),
				field="owner_id",
				what="they cannot maintain this document",
				actor=actor,
			)

	bound: typing.Any = (
		subroutine.domain.patch.UNSET
		if binds is subroutine.domain.patch.UNSET
		else _binding(binds)
	)

	# **One predicate decides the mark, by every door** (`SR#4576`, decision `#4134` as revised on
	# 2026-10-05 and 2026-10-09): an edit that changes whether this document, or a section moving with
	# it, binds everyone - by the mark, a status, a type or a move across a privacy boundary - or that
	# rewrites one that does, takes what marking takes. A contributor and a narrowed credential could
	# rewrite a marked rule that reaches every agent's conventions (E #5 of the cold review).
	_refuse_editing_a_rule(
		session,
		actor,
		document,
		bound=bound,
		status=status,
		item_type=item_type,
		moving_to=project if moving else None,
		title=cleaned_title,
		body=body,
	)

	# **Nor across a privacy boundary by a credential narrowed to some projects** (`SR#5102`,
	# decision `#5097`): asked after the rules' refusal above, whose reason is the more particular.
	if moving:
		subroutine.domain.stewardship.refuse_narrowed_crossing(
			session,
			actor,
			workspace_id=document.workspace_id,
			leaving=subroutine.domain.stewardship.private_above(
				session, session.get(subroutine.db.models.project.Project, document.project_id)
			),
			arriving=subroutine.domain.stewardship.private_above(session, project),
			permission=subroutine.permissions.TASK_WRITE,
			field="project",
		)

	# Assignment pass.
	changes: dict[str, typing.Any] = {}
	previous_text = (document.title, document.body)

	for field, value in (
		("title", cleaned_title),
		("body", body),
		("owner_id", owner_id),
		("status_id", None if status is subroutine.domain.patch.UNSET else status.id),
		("type_id", None if item_type is subroutine.domain.patch.UNSET else item_type.id),
		("binds", bound),
	):
		if value is subroutine.domain.patch.UNSET:
			continue

		# **Both of these carry `None` for "not asked", not for "clear it".** Neither is
		# nullable, so the loop's own `UNSET` test cannot speak for them — a resolved value is
		# an object and an unasked one is `None`, which is the one shape the loop above reads
		# as a value worth writing.
		if field == "status_id" and status is subroutine.domain.patch.UNSET:
			continue

		if field == "type_id" and item_type is subroutine.domain.patch.UNSET:
			continue

		existing = getattr(document, field)

		if existing == value:
			continue

		setattr(document, field, value)
		changes[field] = {"from": existing, "to": value}

	# **Tags replace rather than merge**, which is what §8.3 means by a field on a `PATCH` —
	# every other field here is assigned, and a `tags` that merged would be the only one a
	# caller could not use to *remove* anything. `None` clears, exactly as `[]` does.
	#
	# Compared by name before and after so the event carries a change somebody can read, and
	# so an update that re-sends the same tags records nothing — the rule `if not changes`
	# below depends on.
	if tags is not subroutine.domain.patch.UNSET:
		was = subroutine.domain.tags.names_on(session, document)
		subroutine.domain.tags.set_on(
			session,
			document,
			subroutine.domain.tags.ensure(
				session, workspace_id=document.workspace_id, names=list(tags or ())
			),
		)
		now = subroutine.domain.tags.names_on(session, document)

		if was != now:
			changes["tags"] = {"from": was, "to": now}

	if moving:
		# Captured before the assignment, because the descendants' events are recorded after
		# it and would otherwise report moving from the project they are moving *to*.
		came_from = document.project_id
		changes["project_id"] = {"from": came_from, "to": project.id}
		document.project_id = project.id

	if not changes:
		return document

	document.version += 1
	document.updated_by = None if actor is None else actor.user.id

	# **The same rule a task uses, from the same list** (`#1112`). This was written out here as
	# `"title" in changes or "body" in changes`, and `tasks.update` had a longer version of it
	# spelled a different way — so a document's status and type did not count while a task's
	# did, and neither disagreement was visible from inside either module.
	if subroutine.domain.events.touches_content("document", changes):
		document.content_updated_at = subroutine.db.types.utcnow()

	session.flush()

	if (document.title, document.body) != previous_text:
		subroutine.domain.mentions.synchronize(
			session,
			workspace_id=document.workspace_id,
			source_type="document",
			source_id=document.id,
			texts=(document.title, document.body),
		)

	subroutine.domain.events.record(
		session,
		workspace_id=document.workspace_id,
		entity_type="document",
		entity_id=document.id,
		action=subroutine.domain.events.EventAction.UPDATED,
		changes=changes,
		actor=actor,
	)

	# **Sections travel with the document they are part of, and each gets its own event.**
	# `create` holds the invariant that a section shares its parent's project, so a move that
	# left them behind would break it — and the history somebody reads is the *section's*, so
	# a count on the parent's event is not an answer to "what happened to this one" (§10.7
	# invariant 9). They are already loaded, so this writes no rows the move did not imply.
	for descendant in descendants:
		descendant.project_id = project.id
		descendant.version += 1

		subroutine.domain.events.record(
			session,
			workspace_id=descendant.workspace_id,
			entity_type="document",
			entity_id=descendant.id,
			action=subroutine.domain.events.EventAction.UPDATED,
			changes={"project_id": {"from": came_from, "to": project.id}},
			actor=actor,
		)

	session.flush()

	return document


def move (
	session: sqlalchemy.orm.Session,
	document: subroutine.db.models.work.Document,
	*,
	parent: subroutine.db.models.work.Document | None,
	max_depth: int | None = None,
	settings: subroutine.config.Settings | None = None,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> int:
	"""Re-nest a document and everything under it, returning how many rows were rewritten.

	**The worse half of `#44`, and it was worse for being invisible.** A document's
	``parent_id`` was reported by the view and accepted by no endpoint at all — not on create,
	not on update — so nesting existed in the schema and in every response and could not be
	reached from outside. A section of a specification could be read as belonging to its
	document and could never be made to.

	``parent=None`` makes it a top-level document. Everything else follows
	``tasks.move``, including refusing a parent in another project.
	"""

	filed_in = session.get(subroutine.db.models.project.Project, document.project_id)

	# `task:write`, like every other document write here — a document has no permission
	# of its own, which `#373` records as a deliberate not-yet rather than an oversight. Asked of
	# the document, so the trash is asked too (`#4548`).
	subroutine.domain.authorization.authorize_on(
		session, actor, subroutine.permissions.TASK_WRITE, document, doing="it cannot be moved"
	)

	subroutine.domain.versions.require(document, expected_version, noun="document")

	# Nor moved under one (decision `#4096`).
	if parent is not None:
		subroutine.domain.trash.refuse_reaching(session, parent, doing="nothing can be moved under it")

	if parent is not None and parent.project_id != document.project_id:
		destination = session.get(subroutine.db.models.project.Project, parent.project_id)
		here = "another project" if filed_in is None else f"'{filed_in.key}'"
		there = None if destination is None else destination.key

		raise subroutine.errors.ValidationError(
			"A section belongs to the same project as the document it is part of.",
			errors=[
				subroutine.errors.FieldError(
					field="parent",
					code="invalid_field_value",
					message=(
						f"#{document.ref} is in {here} and #{parent.ref} is in "
						f"{'another project' if there is None else repr(there)}."
					),
					# **`document edit --project`, because there is no `doc move`** (`#1708`).
					# The word this named for months was borrowed from `subroutine move`, which
					# is a *task* command taking `--under` and `--top` — so a reader who acted
					# on it was refused a second time, about an unknown command rather than
					# about their document.
					#
					# **Both branches name the same remedy.** The other one said only *move it
					# there first* with no command at all, which leaves a reader exactly where
					# the broken one did; where the project cannot be seen from here we can
					# still say what to run, and only the key is theirs to supply.
					hint=(
						f"Move it there first, with 'subroutine document edit {document.ref} "
						f"--project {there}', then put it under #{parent.ref}."
						if there is not None
						else f"Move it into that project first, with 'subroutine document edit "
						f"{document.ref} --project <key>', then put it under #{parent.ref}."
					),
				)
			],
		)

	previous_parent = document.parent_id
	previous_path = document.path

	moved = subroutine.domain.hierarchy.reparent(
		session, subroutine.db.models.work.Document, document, parent, max_depth=subroutine.domain.hierarchy.depth_limit(max_depth, settings)
	)

	if moved == 0:
		return 0

	document.parent_id = None if parent is None else parent.id

	# The ETag argument from ``tasks.move``: the bulk path rewrite sets no version, so a
	# client holding one for a descendant could not tell that the descendant had moved.
	document.version += 1
	document.updated_by = None if actor is None else actor.user.id

	model = subroutine.db.models.work.Document
	session.execute(
		sqlalchemy.update(model)
		.where(
			model.workspace_id == document.workspace_id,
			subroutine.domain.hierarchy.subtree(model, document),
			model.id != document.id,
		)
		.values(version=model.version + 1, updated_by=document.updated_by)
		.execution_options(synchronize_session=False)
	)
	session.expire_all()
	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=document.workspace_id,
		entity_type="document",
		entity_id=document.id,
		action=subroutine.domain.events.EventAction.MOVED,
		changes={
			"parent_id": {"from": previous_parent, "to": document.parent_id},
			"path": {"from": previous_path, "to": document.path},
			"descendants_rewritten": {"from": None, "to": moved - 1},
		},
		actor=actor,
	)
	session.flush()

	return moved


def delete (
	session: sqlalchemy.orm.Session,
	document: subroutine.db.models.work.Document,
	*,
	now: datetime.datetime | None = None,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.work.Document:
	"""Move a document to the trash, where it stays recoverable (docs/design.md §6.9)."""

	subroutine.domain.authorization.authorize_on(
		session, actor, subroutine.permissions.TASK_DELETE, document
	)
	subroutine.domain.versions.require(document, expected_version, noun="This document")

	if document.deleted_at is not None:
		return document

	# **Nor deleted, nor a document holding one** (`#4286`): a section goes to the trash with the
	# document it is part of (decision `#4091`), so a marked section leaves with an unmarked parent.
	# Only one that binds everyone counts (`SR#4576`).
	_refuse_changing_what_binds_everyone(
		session,
		actor,
		document.workspace_id,
		subroutine.domain.hierarchy.subtree(subroutine.db.models.work.Document, document),
		lambda rules: rules.trashing(document.id, trashed=True),
		field="binds",
		hint=_LEAVE_IT,
	)

	document.deleted_at = now if now is not None else subroutine.db.types.utcnow()

	# **The version moves, because a delete is a change.** §8.9's promise is that a change is
	# based on the state you read, and a version that stands still across a soft delete breaks
	# it silently: read at v3, somebody trashes it, and `expected_version: 3` still passes — so
	# you edit a deleted item believing nothing happened. `projects.delete` did this and the
	# other two did not, which is what kept the gap invisible.
	document.version += 1
	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=document.workspace_id,
		entity_type="document",
		entity_id=document.id,
		action=subroutine.domain.events.EventAction.DELETED,
		actor=actor,
	)
	session.flush()

	return document


def restore (
	session: sqlalchemy.orm.Session,
	document: subroutine.db.models.work.Document,
	*,
	expected_version: int | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> subroutine.db.models.work.Document:
	"""Take a document back out of the trash — ``tasks.restore``'s counterpart (docs/design.md §6.9).

	Both, because one ref counter serves both kinds (§6.2) and ``show`` takes either, so a
	restore that worked on half the numbers would be a surprise nobody could predict from the
	ref they were holding.
	"""

	subroutine.domain.authorization.authorize_on(
		session, actor, subroutine.permissions.TASK_DELETE, document
	)
	subroutine.domain.versions.require(document, expected_version, noun="This document")

	if document.deleted_at is None:
		return document

	# **Bringing a marked rule back from the trash is bringing it into force** (`#4389`, R2-M6 of the
	# cold review of 2026-10-04, decision `#4134` as amended): a credential refused the delete put
	# one back, rewritten, into every agent's conventions. A section that stays in the trash on its
	# own comes back with nothing (`SR#4576`).
	_refuse_changing_what_binds_everyone(
		session,
		actor,
		document.workspace_id,
		subroutine.domain.hierarchy.subtree(subroutine.db.models.work.Document, document),
		lambda rules: rules.trashing(document.id, trashed=False),
		field="binds",
		hint=_LEAVE_IT,
	)

	# **The place this document held may have been taken while it was in the trash** —
	# `SR#2285`, and this is the door the retired unique index closed by firing at flush time.
	# It was a *partial* index, so deleting a replacement really did free the slot; coming back
	# has to ask again, or *a document is superseded once* is a rule with a way round it.
	for replaced, ref in _superseded_by(session, document):
		refuse_a_second_successor(
			session,
			workspace_id=document.workspace_id,
			superseded=replaced,
			ref=ref,
			by=document.id,
			actor=actor,
		)

	document.deleted_at = None
	document.version += 1
	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=document.workspace_id,
		entity_type="document",
		entity_id=document.id,
		action=subroutine.domain.events.EventAction.RESTORED,
		actor=actor,
	)
	session.flush()

	return document


#: The relation that says one document replaces another, by key — `SR#2285`.
#:
#: **Read off the seed rather than written out again**, so the word this rule turns on exists
#: in one place. Named here rather than in :mod:`subroutine.domain.links` because the rule it
#: carries is about a *document* — a document is superseded once — and that module already
#: reads this one for :data:`GOVERNS` and :data:`CURRENT_CATEGORY`, so the dependency runs the
#: way it already runs.
SUPERSEDES = subroutine.db.seed.SUPERSEDES_LINK[0].key


def refuse_a_second_successor (
	session: sqlalchemy.orm.Session,
	*,
	workspace_id: uuid.UUID,
	superseded: uuid.UUID,
	ref: int,
	by: uuid.UUID | None = None,
	field: str | None = None,
	actor: subroutine.domain.authentication.Principal | None = None,
) -> None:
	"""Refuse a second live document superseding one, naming what already replaced it.

	**A guarantee the schema used to carry and nothing replaced** — `SR#2285`. The retired
	``document.supersedes_id`` had ``UNIQUE (supersedes_id) WHERE deleted_at IS NULL``, so a
	document could be replaced once; superseding is a link now, and a link type enforces no
	cardinality at all. Driven when the item was filed: two documents superseding one, both
	accepted, and every surface that renders supersession draws both — so a reader asking
	*which one is current* is given two answers and no way to choose.

	**Partial, exactly as that index was.** A superseding document that has been thrown away is
	not superseding anything, so it does not hold the place: delete the replacement and another
	may take it, which is what ``WHERE deleted_at IS NULL`` meant. :func:`restore` is the other
	door onto the same fact and asks this question again on the way back in — otherwise this
	would be a rule with a way round it, which reads as an invariant and is not one.

	``by`` is the document about to do the superseding, excluded so that asking twice is not a
	conflict: :func:`subroutine.domain.links.create` is idempotent by (source, target, type),
	and a refusal here would make a retried request fail where a repeated one succeeds.

	``field`` is named only where the caller sent one. Creating the link did — ``target`` is
	what they would change — and restoring did not: there is no body, and the path parameter
	named exactly the document they meant. `#1534`'s rule is that a refusal names a field the
	caller can correct or names none, never one they had no way to send.

	**Each document is named only to a caller who reads it** (`SR#4574`, decision `#4521`): a member
	who could not see a private replacement was told its ref and title, and to withdraw a link they
	could not see. One they cannot read is *something you cannot see*, and the hint offers only what
	they can do. ``None`` is an internal caller, who reads everything.
	"""

	link = subroutine.db.models.work.Link
	kind = subroutine.db.models.vocabulary.LinkType
	successor = sqlalchemy.orm.aliased(subroutine.db.models.work.Document)

	asking = [] if by is None else [successor.id != by]

	held = session.scalars(
		sqlalchemy.select(successor)
		.join(link, link.source_id == successor.id)
		.join(kind, kind.id == link.link_type_id)
		.where(
			link.workspace_id == workspace_id,
			link.source_type == "document",
			link.target_type == "document",
			link.target_id == superseded,
			link.deleted_at.is_(None),
			kind.key == SUPERSEDES,
			successor.deleted_at.is_(None),
			*asking,
		)
	).first()

	if held is None:
		return

	read = _read_among(session, actor, workspace_id=workspace_id, wanted={held.id, superseded})
	unseen = subroutine.domain.scoping.UNSEEN
	there = subroutine.domain.refs.format_ref(ref) if superseded in read else unseen
	replacement = subroutine.domain.refs.format_ref(held.ref) if held.id in read else unseen
	said = f"{there} has already been superseded by {replacement}."

	# **Only what this caller can do** (decision `#4521`): withdrawing the link takes sight of both
	# its ends, and superseding the replacement sight of it.
	if held.id not in read:
		instead = "Somebody who can see the replacement may withdraw its link."

	elif superseded not in read:
		instead = "Supersede the replacement instead."

	else:
		instead = "Withdraw that link first, or supersede the replacement instead."

	raise subroutine.errors.Conflict(
		said[0].upper() + said[1:],
		code="duplicate_key",
		errors=[
			subroutine.errors.FieldError(
				field=field,
				code="duplicate_key",
				message=f"{held.title!r} supersedes it."
				if held.id in read
				else f"{unseen[0].upper()}{unseen[1:]} supersedes it.",
			)
		] if field is not None else [],
		hint=f"A document is replaced once, so that 'which one is current' has one answer. {instead}",
	)


def _read_among (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	*,
	workspace_id: uuid.UUID,
	wanted: typing.Collection[uuid.UUID],
) -> set[uuid.UUID]:
	"""Return which of these documents the actor reads, in the trash or out of it - every one for ``None``."""

	if actor is None:
		return set(wanted)

	model = subroutine.db.models.work.Document

	return set(
		session.scalars(
			subroutine.domain.scoping.readable_documents(
				session,
				actor,
				workspace_ids=[workspace_id],
				include_deleted=True,
				include_beneath_trash=True,
				include_archived=True,
			)
			.with_only_columns(model.id)
			.where(model.id.in_(set(wanted)))
		)
	)


def _superseded_by (
	session: sqlalchemy.orm.Session, document: subroutine.db.models.work.Document
) -> list[tuple[uuid.UUID, int]]:
	"""Return the documents this one supersedes, as id and ref — `SR#2285`.

	A list rather than one, because nothing stops a document replacing several: the rule this
	feeds is about how many successors a document has, and never about how many predecessors.
	"""

	link = subroutine.db.models.work.Link
	kind = subroutine.db.models.vocabulary.LinkType
	replaced = sqlalchemy.orm.aliased(subroutine.db.models.work.Document)

	return list(
		session.execute(
			sqlalchemy.select(replaced.id, replaced.ref)
			.join(link, link.target_id == replaced.id)
			.join(kind, kind.id == link.link_type_id)
			.where(
				link.workspace_id == document.workspace_id,
				link.source_type == "document",
				link.source_id == document.id,
				link.target_type == "document",
				link.deleted_at.is_(None),
				kind.key == SUPERSEDES,
			)
		).all()
	)


def binding_among (
	session: sqlalchemy.orm.Session, identifiers: typing.Iterable[uuid.UUID]
) -> dict[uuid.UUID, bool]:
	"""Return whether each of these documents binds everyone in its workspace - `SR#5120`.

	**The instance's answer, for the document view** (M-7 of the cold review of 2026-10-17, decision
	`#5097`): :func:`binding_everyone` over the whole tree. A client worked it out from its own
	listing of projects, which a credential narrowed to a project inside a private one never sees,
	so it was told a rule there bound the whole workspace. One statement for the page.
	"""

	wanted = list(dict.fromkeys(identifiers))

	if not wanted:
		return {}

	document = subroutine.db.models.work.Document
	project = subroutine.db.models.project.Project
	binding = set(
		session.scalars(
			sqlalchemy.select(document.id)
			.join(project, project.id == document.project_id)
			.where(document.id.in_(wanted), binding_everyone(document, project))
		)
	)

	return {identifier: identifier in binding for identifier in wanted}


def children_among (
	session: sqlalchemy.orm.Session, identifiers: typing.Iterable[uuid.UUID]
) -> dict[uuid.UUID, int]:
	"""Return how many documents are filed directly under each of these — `#2173`.

	**Derived rather than stored**, which is design `#1801` §7's decision and its measurement:
	a derived *filter* or *count over a page* grows with the page it narrows, where a derived
	*ordering* grows with the table. This is the first kind — one grouped scan for the page,
	never one per row — and a maintained column would be a second copy of a fact, drifting
	silently the moment anything moved a row outside the write path.

	**Direct children, not the whole subtree.** `#84`'s `3/3` beside a milestone is what this
	is for, and that counts contents rather than descendants: a reader asking what a
	specification holds means its sections, not their sections. The subtree already has a
	spelling — `under.eq=<ref>` — which answers the other question exactly.

	**Deleted children are not counted**, because the number sits beside a title and says what
	is *there*; a count including the trash would send a reader looking for rows no listing
	shows. `ondelete=RESTRICT` is a separate matter and refuses deleting the parent.
	"""

	wanted = list(identifiers)

	if not wanted:
		return {}

	model = subroutine.db.models.work.Document
	counted = session.execute(
		sqlalchemy.select(model.parent_id, sqlalchemy.func.count())
		.where(model.parent_id.in_(wanted), model.deleted_at.is_(None))
		.group_by(model.parent_id)
	).all()

	return {parent: total for parent, total in counted if parent is not None}


def status_for (
	session: sqlalchemy.orm.Session, workspace_id: uuid.UUID, key: str | None
) -> subroutine.db.models.vocabulary.Status:
	"""Return a document status by key, or the workspace's default when none is named."""

	return typing.cast(
		subroutine.db.models.vocabulary.Status,
		_vocabulary(
			session,
			subroutine.db.models.vocabulary.Status,
			workspace_id,
			key,
			field="status",
			noun="status",
		),
	)


def kept_open (
	session: sqlalchemy.orm.Session,
	workspace_id: uuid.UUID,
	*,
	comparisons: "typing.Sequence[subroutine.domain.filtering.Comparison]",
	status: str | None,
	status_category: str | None,
	deleted: bool,
	words: str | None,
) -> list[uuid.UUID] | None:
	"""Return the statuses the open listing keeps, or ``None`` where retired ones were asked for.

	**A retired document is finished, for an open listing** (`#3549`, Simon 2026-09-26). Every
	surface called its listing *open* and kept every superseded and archived document in it, so
	retiring one - how an agent says a document is no longer in force - never took it off, and a
	tidied backlog looked no shorter. So the open listing keeps :data:`DRAFT_CATEGORY` and
	:data:`CURRENT_CATEGORY` alone, in a search as in a list, since a search is that listing
	with words.

	**Unless the request asks for the others, by the rule that decides it for finished tasks**, so
	the two kinds cannot answer one question two ways: naming a retired category, or a status in
	one, as a parameter or in the search line; asking about the trash; asking what was touched
	when; or naming one item by its number. :func:`subroutine.domain.tasks.completion_wanted` is
	that rule, told which categories are finished here and asked as a listing that said nothing
	about them, so nothing here is refused.

	**Only where the caller asks for the open listing.** A document listing left unasked still
	answers every document, which a parent's children and anything reading the API directly
	were told before this, and still are.
	"""

	categories = ([] if status_category is None else [status_category]) + (
		subroutine.domain.filtering.values_for(
			comparisons,
			subroutine.domain.filtering.STATUS_CATEGORY,
			only=subroutine.domain.filtering.ASKING_FOR,
		)
	)
	named = [
		status_for(session, workspace_id, key)
		for key in ([] if status is None else [status])
		+ subroutine.domain.filtering.values_for(comparisons, subroutine.domain.filtering.STATUS)
	]
	wanted = subroutine.domain.tasks.completion_wanted(
		categories,
		None,
		status_named=named,
		about_activity=subroutine.domain.filtering.about(
			(comparison.field for comparison in comparisons),
			subroutine.domain.filtering.TOUCHED_AT,
		),
		about_deletion=deleted,
		naming_one_item=words is not None and subroutine.domain.refs.parse_ref(words) is not None,
		finished=RETIRED_CATEGORIES,
	)

	if wanted:
		return None

	return [
		*statuses_in_category(session, workspace_id, DRAFT_CATEGORY),
		*statuses_in_category(session, workspace_id, CURRENT_CATEGORY),
	]


def statuses_in_category (
	session: sqlalchemy.orm.Session, workspace_id: uuid.UUID, category: str
) -> list[uuid.UUID]:
	"""Return the ids of every document status in one category, for a listing to narrow by.

	**The twin of :func:`subroutine.domain.tasks.statuses_in_category`, and it had to exist**
	(`#1087`). A status *key* is a workspace's own and renameable; ``category`` is the fixed
	field beside it, published so a client may branch on it (§5.5). Without this a caller
	asking *which documents are in force here* had to name keys — and the keys are exactly the
	thing an installation may have changed, so the honest question could not be asked at all.

	**Measured before it was built**: `#1036` found an installation that renamed ``active``,
	and the whole of what binds an agent became a protocol error reading *there is no document
	status called 'active' here* — because both transports refuse an unknown key by name. The
	workaround was a client reading ``/v1/meta``, filtering by category and sending the keys
	back, which is a copy of a rule the server should be answering (`#925`).

	A task's categories are refused here by name, as a document's are on the task side. They
	are different vocabularies for a good reason — a superseded specification is not "done" —
	and passing one to the wrong listing is a mistake worth being told about rather than an
	empty page.
	"""

	if category not in subroutine.db.mixins.DOCUMENT_STATUS_CATEGORIES:
		known = ", ".join(subroutine.db.mixins.DOCUMENT_STATUS_CATEGORIES)

		raise subroutine.errors.ValidationError(
			f"{category!r} is not a status category a document can be in.",
			errors=[
				subroutine.errors.FieldError(
					field="status_category",
					code="invalid_field_value",
					message=f"No document status category called {category!r}.",
					hint=f"A document is in one of: {known}.",
				)
			],
		)

	model = subroutine.db.models.vocabulary.Status

	return list(
		session.scalars(
			sqlalchemy.select(model.id).where(
				model.workspace_id == workspace_id,
				model.entity_type == "document",
				model.category == category,
			)
		)
	)


def item_type_for (
	session: sqlalchemy.orm.Session, workspace_id: uuid.UUID, key: str | None
) -> subroutine.db.models.vocabulary.ItemType:
	"""Return a document type by key, or the workspace's default when none is named."""

	return typing.cast(
		subroutine.db.models.vocabulary.ItemType,
		_vocabulary(
			session,
			subroutine.db.models.vocabulary.ItemType,
			workspace_id,
			key,
			field="type",
			noun="type",
		),
	)


def _vocabulary (
	session: sqlalchemy.orm.Session,
	model: typing.Any,
	workspace_id: uuid.UUID,
	key: str | None,
	*,
	field: str,
	noun: str,
) -> typing.Any:
	"""Look one vocabulary row up by key, or fall back to the workspace's default.

	One function for both tables because the two lookups differ only in which table they
	read: both are workspace-scoped, both carry an ``entity_type`` discriminator, and both
	have to name the valid alternatives when they fail (docs/design.md §5.5).
	"""

	# **Half a character is refused by name** (`#4287`, M4 of the cold review of 2026-10-03):
	# the driver cannot encode a lone surrogate, so it reached the database as a 500 and the
	# terminal as a traceback.
	subroutine.domain.text.readable(key, field=field)

	statement = sqlalchemy.select(model).where(
		model.workspace_id == workspace_id, model.entity_type == "document"
	)

	if key is None:
		found: typing.Any = session.scalars(
			statement.where(model.is_default.is_(True)).order_by(model.position)
		).first()

	else:
		found = session.scalars(statement.where(model.key == key)).one_or_none()

	if found is not None:
		return found

	available: list[str] = sorted(
		session.scalars(
			sqlalchemy.select(model.key).where(
				model.workspace_id == workspace_id, model.entity_type == "document"
			)
		)
	)

	raise subroutine.errors.ValidationError(
		f"This workspace has no default document {noun}."
		if key is None
		else f"There is no document {noun} called {key!r} here.",
		code="invalid_status" if noun == "status" else "invalid_field_value",
		errors=[
			subroutine.errors.FieldError(
				field=field,
				code="not_found",
				message=f"No document {noun} with key {key!r} exists in this workspace.",
				hint=f"Valid keys here: {', '.join(available)}."
				if available
				else "This workspace's vocabulary is incomplete.",
			)
		],
	)


def _first_status (
	session: sqlalchemy.orm.Session, workspace_id: uuid.UUID, type_key: str
) -> subroutine.db.models.vocabulary.Status:
	"""Return the status a new document of this type starts in (`#506`).

	:data:`IN_FORCE_WHEN_WRITTEN` says which types are true as soon as somebody writes them;
	everything else starts wherever the workspace's default is, which is ``draft`` as seeded.

	**By category, and falling back rather than refusing.** An installation may rename or
	remove its statuses (§5.5), so this asks for the one meaning *in force* rather than for a
	key — and a workspace that has removed it gets the ordinary default instead of a refusal.
	Writing a decision must not fail because somebody edited a vocabulary, which is the same
	reasoning applied to the other end of the same lifecycle.
	"""

	if type_key not in IN_FORCE_WHEN_WRITTEN:
		return status_for(session, workspace_id, None)

	model = subroutine.db.models.vocabulary.Status
	found = session.scalars(
		sqlalchemy.select(model)
		.where(
			model.workspace_id == workspace_id,
			model.entity_type == "document",
			model.category == CURRENT_CATEGORY,
		)
		.order_by(model.position)
	).first()

	return found if found is not None else status_for(session, workspace_id, None)


def _binding (value: str) -> str:
	"""Return what a document is to bind, or refuse a word that is not one - `#4133`."""

	if value in subroutine.db.mixins.DOCUMENT_BINDS:
		return value

	raise subroutine.errors.ValidationError(
		f"A document binds its project or the whole workspace, so {value!r} is not one.",
		errors=[
			subroutine.errors.FieldError(
				field="binds",
				code="invalid_field_value",
				message="A document binds its project or the whole workspace.",
				hint=f"Valid values: {', '.join(subroutine.db.mixins.DOCUMENT_BINDS)}.",
			)
		],
	)


def _permitted_to_mark (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	workspace_id: uuid.UUID,
	*,
	hint: str,
	field: str = "binds",
) -> None:
	"""Check that an actor may change whom a document binds, or raise - `#4133`, decision `#4134`.

	**What sharing a view takes** (`#3151`): ``project:write`` at the workspace's place, which a
	credential narrowed to some projects does not hold (`#4558`, decision `#4527`). A rule that binds
	the whole workspace is listed for every reader of the conventions, which every agent is told to
	read before its first write - the channel §14.12 warns about, through which one user can place
	text in another user's agent's context. So only somebody holding ``project:write`` in the
	workspace - a member or above - from a credential that reaches all of its projects, can change
	whether a rule binds everyone, by any door, or rewrite one that does (`SR#4576`). ``None`` is an
	internal caller.
	"""

	if actor is None:
		return

	subroutine.domain.authorization.authorize(
		session,
		actor,
		subroutine.permissions.PROJECT_WRITE,
		workspace_id=workspace_id,
		instead=hint,
		field=field,
	)


#: What to do instead, for every refusal to retire a rule that binds the whole workspace.
_LEAVE_IT = f"Leave the rule as it is, or set it back to its project first. {_ASK_FROM_THE_WHOLE}"

#: What to do instead, for every refusal to hide or show a project holding one.
_IT_HOLDS_ONE = f"It holds a rule that binds the whole workspace. {_ASK_FROM_THE_WHOLE}"


def binds_everyone (*, binds: str, type_key: str, category: str, live: bool, public: bool) -> bool:
	"""Return whether a document with these facts binds everyone in its workspace - `SR#4576`.

	**One predicate, decision `#4134` as revised on 2026-10-05** (Q5 and Q6 of the cold review of the
	permission model): marked ``workspace``, of a governing type, in force, live, and not beneath a
	private project. It decides every check on the mark and what a credential narrowed to some
	projects may read, where six helpers each asked part of it and counted a draft, a superseded
	rule, a trashed one and one only a private project's members can see as binding everybody (E #7
	of that review). :func:`binding_everyone` is the same predicate as SQL, for a read, and a test
	holds the two to one answer over every combination.
	"""

	return (
		binds == BINDS_THE_WORKSPACE
		and type_key in GOVERNS
		and category == CURRENT_CATEGORY
		and live
		and public
	)


def binding_everyone (document: typing.Any, project: typing.Any) -> sqlalchemy.ColumnElement[bool]:
	"""Return :func:`binds_everyone` as SQL, over a document and the project it is filed in, joined.

	``document`` is :class:`~subroutine.db.models.work.Document` and ``project`` the
	:class:`~subroutine.db.models.project.Project` entity, or an alias of it, joined to it. Privacy
	inherits down the tree as the trash does, so a private project at or above hides a rule exactly
	as one in the trash does (:func:`subroutine.domain.scoping.in_the_trash_at_or_above`).
	"""

	item_type = subroutine.db.models.vocabulary.ItemType
	status = subroutine.db.models.vocabulary.Status
	above = sqlalchemy.orm.aliased(subroutine.db.models.project.Project)

	return sqlalchemy.and_(
		document.binds == BINDS_THE_WORKSPACE,
		document.type_id.in_(sqlalchemy.select(item_type.id).where(item_type.key.in_(GOVERNS))),
		document.status_id.in_(
			sqlalchemy.select(status.id).where(status.category == CURRENT_CATEGORY)
		),
		document.deleted_at.is_(None),
		sqlalchemy.not_(
			subroutine.domain.scoping.beneath_the_trash(subroutine.db.models.work.Document, document)
		),
		sqlalchemy.not_(subroutine.domain.scoping.in_the_trash_at_or_above(project)),
		sqlalchemy.not_(
			sqlalchemy.exists(
				sqlalchemy.select(above.id)
				.where(
					above.workspace_id == project.workspace_id,
					above.visibility == "private",
					# A path is hex and separators, so a `LIKE` reads no wildcard in it, and not a
					# range, for the collation reason `hierarchy.subtree` records.
					project.path.like(above.path.concat("%")),
				)
				.correlate(project)
			)
		),
	)


@dataclasses.dataclass(frozen=True)
class Standing:
	"""What decides whether one document binds everyone, as stored or as a write would leave it."""

	binds: str
	type_key: str
	category: str
	project_id: uuid.UUID

	#: The documents above it and itself, outermost first, as its path names them.
	chain: tuple[uuid.UUID, ...]


@dataclasses.dataclass(frozen=True)
class Place:
	"""What decides whether a project hides the documents filed in it."""

	private: bool
	deleted: bool

	#: The projects above it and itself, outermost first, as its path names them.
	chain: tuple[uuid.UUID, ...]


@dataclasses.dataclass(frozen=True)
class Rules:
	"""The marked documents a write touches, and every fact that decides whether each binds everyone.

	**Read as stored and as the write would leave them, before the first write**, so a refusal leaves
	nothing behind rather than reporting what is done. Each door says what it is about to change, in
	the terms of the five facts. A document nobody has marked binds nobody either side of a write, so
	only marked documents are loaded, and one about to be marked; where there are none, nothing is.
	"""

	documents: typing.Mapping[uuid.UUID, Standing]

	#: Documents in the trash on their own, among every chain in :attr:`documents`.
	trashed: frozenset[uuid.UUID]

	#: Every project in the workspace, where a document was loaded.
	places: typing.Mapping[uuid.UUID, Place]

	def binding (self) -> frozenset[uuid.UUID]:
		"""Return which of these documents bind everyone."""

		return frozenset(one for one, standing in self.documents.items() if self._binds(standing))

	def _binds (self, standing: Standing) -> bool:
		"""Return whether one document binds everyone, read through :func:`binds_everyone`."""

		above = self.places[standing.project_id].chain

		return binds_everyone(
			binds=standing.binds,
			type_key=standing.type_key,
			category=standing.category,
			live=not any(one in self.trashed for one in standing.chain)
			and not any(self.places[one].deleted for one in above),
			public=not any(self.places[one].private for one in above),
		)

	def changed (self, document_id: uuid.UUID, **facts: typing.Any) -> "Rules":
		"""Return these rules with one document's mark, type or status as a write would leave it."""

		if document_id not in self.documents:
			return self

		standing = dataclasses.replace(self.documents[document_id], **facts)

		return dataclasses.replace(self, documents={**self.documents, document_id: standing})

	def adding (self, document_id: uuid.UUID, standing: Standing) -> "Rules":
		"""Return these rules with a document that is about to be written."""

		return dataclasses.replace(self, documents={**self.documents, document_id: standing})

	def filed (self, project_id: uuid.UUID) -> "Rules":
		"""Return these rules with every document filed in another project, as a move files sections."""

		return dataclasses.replace(
			self,
			documents={
				one: dataclasses.replace(standing, project_id=project_id)
				for one, standing in self.documents.items()
			},
		)

	def trashing (self, document_id: uuid.UUID, *, trashed: bool) -> "Rules":
		"""Return these rules with one document put in the trash, or taken out of it."""

		return dataclasses.replace(
			self, trashed=self.trashed | {document_id} if trashed else self.trashed - {document_id}
		)

	def placed (self, project_id: uuid.UUID, **facts: typing.Any) -> "Rules":
		"""Return these rules with one project made private or public, deleted or restored."""

		if not self.documents:
			return self

		place = dataclasses.replace(self.places[project_id], **facts)

		return dataclasses.replace(self, places={**self.places, project_id: place})

	def moved (self, project_id: uuid.UUID, under: uuid.UUID | None) -> "Rules":
		"""Return these rules with a project and everything beneath it moved, under another or out."""

		if not self.documents:
			return self

		above = () if under is None else self.places[under].chain

		return dataclasses.replace(
			self,
			places={
				one: dataclasses.replace(
					place, chain=above + place.chain[place.chain.index(project_id):]
				)
				if project_id in place.chain
				else place
				for one, place in self.places.items()
			},
		)


#: The id a document about to be written stands under in :class:`Rules`, having none yet.
_UNWRITTEN = uuid.UUID(int=0)


def _chain (path: str) -> tuple[uuid.UUID, ...]:
	"""Return the ids a path names, outermost first."""

	return tuple(uuid.UUID(one) for one in subroutine.domain.hierarchy.path_segments(path))


def _rules (
	session: sqlalchemy.orm.Session,
	workspace_id: uuid.UUID,
	touched: sqlalchemy.ColumnElement[bool],
	*,
	marking: typing.Collection[uuid.UUID] = (),
	writing_under: subroutine.db.models.work.Document | None = None,
	writing: bool = False,
) -> Rules:
	"""Load the marked documents ``touched`` selects, and those in ``marking``, with their facts.

	``writing`` loads the places and the trash for a document about to be written, under
	``writing_under`` where it is a section, which no query can select yet.
	"""

	model = subroutine.db.models.work.Document
	item_type = subroutine.db.models.vocabulary.ItemType
	status = subroutine.db.models.vocabulary.Status
	rows = session.execute(
		sqlalchemy.select(
			model.id, model.binds, item_type.key, status.category, model.project_id, model.path
		)
		.join(item_type, item_type.id == model.type_id)
		.join(status, status.id == model.status_id)
		.where(
			model.workspace_id == workspace_id,
			touched,
			sqlalchemy.or_(model.binds == BINDS_THE_WORKSPACE, model.id.in_(set(marking))),
		)
	).all()
	documents = {
		identifier: Standing(
			binds=binds, type_key=key, category=category, project_id=project_id, chain=_chain(path)
		)
		for identifier, binds, key, category, project_id, path in rows
	}

	if not documents and not writing:
		return Rules(documents={}, trashed=frozenset(), places={})

	chains = {one for standing in documents.values() for one in standing.chain}

	if writing_under is not None:
		chains |= set(_chain(writing_under.path))

	projects = subroutine.db.models.project.Project
	places = {
		identifier: Place(private=visibility == "private", deleted=deleted is not None, chain=_chain(path))
		for identifier, visibility, deleted, path in session.execute(
			sqlalchemy.select(projects.id, projects.visibility, projects.deleted_at, projects.path).where(
				projects.workspace_id == workspace_id
			)
		)
	}
	trashed = frozenset(
		session.scalars(
			sqlalchemy.select(model.id).where(model.id.in_(chains), model.deleted_at.is_not(None))
		)
	)

	return Rules(documents=documents, trashed=trashed, places=places)


def _changes (
	session: sqlalchemy.orm.Session,
	workspace_id: uuid.UUID,
	touched: sqlalchemy.ColumnElement[bool],
	change: typing.Callable[[Rules], Rules],
	*,
	marking: typing.Collection[uuid.UUID] = (),
	rewriting: uuid.UUID | None = None,
	writing_under: subroutine.db.models.work.Document | None = None,
	writing: bool = False,
) -> typing.Literal["whom", "what"] | None:
	"""Return what a write changes about the rules it touches - `SR#4576`, decision `#4134`.

	``"whom"`` where it changes which of them bind everyone, ``"what"`` where it only rewrites
	``rewriting``, which binds everyone (Q5 of the cold review of 2026-10-05: the text is what reaches
	every agent's conventions, as a shared view's is), and ``None`` where it does neither.
	"""

	before = _rules(
		session, workspace_id, touched, marking=marking, writing_under=writing_under, writing=writing
	)
	was = before.binding()

	if change(before).binding() != was:
		return "whom"

	return "what" if rewriting is not None and rewriting in was else None


def _refuse_changing_what_binds_everyone (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	workspace_id: uuid.UUID,
	touched: sqlalchemy.ColumnElement[bool],
	change: typing.Callable[[Rules], Rules],
	*,
	field: str,
	hint: str,
	marking: typing.Collection[uuid.UUID] = (),
	writing_under: subroutine.db.models.work.Document | None = None,
	writing: bool = False,
) -> None:
	"""Refuse a write that changes which documents bind everyone, unless the actor may mark one.

	**Every door asks this one question** (`SR#4576`, decision `#4134` as revised on 2026-10-05 and
	2026-10-09), where `#4286` and `#4389` each listed the doors that retire a rule or bring one into
	force. A draft, a superseded rule or a trashed one blocks nothing, so marking one, and moving a
	rule between two public places, ask nothing more than they did before the mark. ``None`` is an
	internal caller.
	"""

	if actor is None:
		return

	if (
		_changes(
			session,
			workspace_id,
			touched,
			change,
			marking=marking,
			writing_under=writing_under,
			writing=writing,
		)
		is None
	):
		return

	_permitted_to_mark(session, actor, workspace_id, hint=hint, field=field)


def _refuse_writing_a_rule (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	project: subroutine.db.models.project.Project,
	*,
	bound: str,
	item_type: subroutine.db.models.vocabulary.ItemType,
	status: subroutine.db.models.vocabulary.Status,
	parent: subroutine.db.models.work.Document | None,
) -> None:
	"""Refuse writing a document that binds everyone the moment it exists, unless the actor may mark one."""

	if bound != BINDS_THE_WORKSPACE:
		return

	standing = Standing(
		binds=bound,
		type_key=item_type.key,
		category=status.category,
		project_id=project.id,
		chain=(() if parent is None else _chain(parent.path)) + (_UNWRITTEN,),
	)

	_refuse_changing_what_binds_everyone(
		session,
		actor,
		project.workspace_id,
		sqlalchemy.false(),
		lambda rules: rules.adding(_UNWRITTEN, standing),
		field="binds",
		hint=f"Write it binding its project. {_ASK_FROM_THE_WHOLE}",
		writing_under=parent,
		writing=True,
	)


def _refuse_editing_a_rule (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	document: subroutine.db.models.work.Document,
	*,
	bound: typing.Any,
	status: typing.Any,
	item_type: typing.Any,
	moving_to: subroutine.db.models.project.Project | None,
	title: typing.Any,
	body: typing.Any,
) -> None:
	"""Refuse an edit that changes whether a document binds everyone, or what one that does says.

	A move takes the document's sections with it, so they are asked about too. Each value is the one
	about to be written, or ``UNSET`` where the edit leaves it alone.
	"""

	if actor is None:
		return

	unset = subroutine.domain.patch.UNSET
	sent = [
		("binds", bound is not unset and bound != document.binds),
		("status", status is not unset and status.id != document.status_id),
		("type", item_type is not unset and item_type.id != document.type_id),
		("project", moving_to is not None),
	]
	rewritten = [
		("title", title is not unset and title != document.title),
		("body", body is not unset and body != document.body),
	]

	if not any(changed for _name, changed in sent + rewritten):
		return

	model = subroutine.db.models.work.Document

	def change (rules: Rules) -> Rules:
		"""Leave the rules as this edit would."""

		rules = rules.changed(
			document.id,
			**({} if bound is unset else {"binds": bound}),
			**({} if status is unset else {"category": status.category}),
			**({} if item_type is unset else {"type_key": item_type.key}),
		)

		return rules if moving_to is None else rules.filed(moving_to.id)

	changes = _changes(
		session,
		document.workspace_id,
		subroutine.domain.hierarchy.subtree(model, document)
		if moving_to is not None
		else model.id == document.id,
		change,
		marking=[document.id] if bound == BINDS_THE_WORKSPACE else (),
		rewriting=document.id if any(changed for _name, changed in rewritten) else None,
	)

	if changes is None:
		return

	field = next(
		(name for name, changed in (sent if changes == "whom" else rewritten) if changed), "binds"
	)

	_permitted_to_mark(
		session,
		actor,
		document.workspace_id,
		hint=f"Leave what it binds as it is. {_ASK_FROM_THE_WHOLE}" if field == "binds" else _LEAVE_IT,
		field=field,
	)


def refuse_changing_what_its_rules_bind (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal | None,
	project: subroutine.db.models.project.Project,
	*,
	field: str,
	private: bool | None = None,
	deleted: bool | None = None,
	parent: typing.Any = subroutine.domain.patch.UNSET,
) -> None:
	"""Refuse hiding or showing a project, deleting or restoring it, or moving it, where that changes
	which of the rules filed in it bind everyone, unless the actor may mark one - `SR#4576`.

	**Privacy and the trash inherit down the tree** (decision `#4091`), so each takes the rules beneath
	the project with it. Only a rule that binds everyone, or would, counts: one in a private project
	beneath binds nobody outside it, and refusing for it named a rule to somebody who could not see
	it (E #7 of the cold review of 2026-10-05).
	"""

	projects = subroutine.db.models.project.Project

	def change (rules: Rules) -> Rules:
		"""Leave the rules as this change to the project would."""

		if private is not None:
			rules = rules.placed(project.id, private=private)

		if deleted is not None:
			rules = rules.placed(project.id, deleted=deleted)

		if parent is not subroutine.domain.patch.UNSET:
			rules = rules.moved(project.id, None if parent is None else parent.id)

		return rules

	_refuse_changing_what_binds_everyone(
		session,
		actor,
		project.workspace_id,
		subroutine.db.models.work.Document.project_id.in_(
			sqlalchemy.select(projects.id).where(
				projects.workspace_id == project.workspace_id,
				subroutine.domain.hierarchy.subtree(projects, project),
			)
		),
		change,
		field=field,
		hint=_IT_HOLDS_ONE,
	)


def successor_to_mark (
	session: sqlalchemy.orm.Session,
	*,
	superseded: uuid.UUID,
	by: uuid.UUID,
	actor: subroutine.domain.authentication.Principal | None,
	field: str,
) -> subroutine.db.models.work.Document | None:
	"""Return the document a ``supersedes`` link would mark, having checked it may - `#4133`.

	**A successor carries the mark** (decision `#4134`): a document superseding one that binds the
	whole workspace binds it too, so a rule does not stop binding by being revised, and nobody can
	retire one by replacing it with one that does not. So the link takes what marking takes, where
	marking it changes whom it binds (`SR#4576`): a draft successor is marked freely, and putting it
	in force is what asks. Asked before the link is written and applied after it, by
	:func:`mark_the_successor`, so a refusal leaves nothing behind.
	"""

	old = session.get(subroutine.db.models.work.Document, superseded)
	new = session.get(subroutine.db.models.work.Document, by)

	if old is None or new is None:
		return None

	if old.binds != BINDS_THE_WORKSPACE or new.binds == BINDS_THE_WORKSPACE:
		return None

	_refuse_changing_what_binds_everyone(
		session,
		actor,
		new.workspace_id,
		subroutine.db.models.work.Document.id == new.id,
		lambda rules: rules.changed(new.id, binds=BINDS_THE_WORKSPACE),
		field=field,
		hint=f"Its successor would bind the whole workspace too. {_ASK_FROM_THE_WHOLE}",
		marking=[new.id],
	)

	return new


def mark_the_successor (
	session: sqlalchemy.orm.Session,
	successor: subroutine.db.models.work.Document,
	*,
	actor: subroutine.domain.authentication.Principal | None,
) -> None:
	"""Mark a document as binding the whole workspace, because it supersedes one that does.

	**A link writing a row it joins, which a decision asks for** (`#4134`). `#1685`'s rule is that a
	link does not rewrite another row, and this is the one place a later decision asks it to:
	without it, the ordinary act of revising a rule would retire its mark. Recorded as the
	document's own change, so its history says when the mark arrived and who brought it.
	"""

	changes = {"binds": {"from": successor.binds, "to": BINDS_THE_WORKSPACE}}

	successor.binds = BINDS_THE_WORKSPACE
	successor.version += 1
	successor.updated_by = None if actor is None else actor.user.id

	if subroutine.domain.events.touches_content("document", changes):
		successor.content_updated_at = subroutine.db.types.utcnow()

	session.flush()

	subroutine.domain.events.record(
		session,
		workspace_id=successor.workspace_id,
		entity_type="document",
		entity_id=successor.id,
		action=subroutine.domain.events.EventAction.UPDATED,
		changes=changes,
		actor=actor,
	)


def _clean_title (title: str, *, was: str | None = None) -> str:
	"""Return a usable document title, or refuse with a reason.

	**``was`` is what is stored, and passing it is what makes a lower cap safe on rows that
	already exist** — `#2022`. The browser's edit form sends every control it shows (`#1250`),
	so without this, lowering the limit would make an unrelated change — a status, a project —
	fail on a title nobody touched. A title being *resent unchanged* is held only to what the
	column can store; a title being **written** is held to what a board can show.

	Compared through :func:`text.one_line` rather than raw, because that is the shape `fit`
	measures: a title resent with a newline collapsed is the same title, and refusing it would
	be the defect this argument exists to prevent, arriving through whitespace.
	"""

	asked = subroutine.domain.text.require(title, field="title")

	return subroutine.domain.text.fit(
		asked,
		field="title",
		limit=(
			STORED_TITLE_LENGTH
			if was is not None and subroutine.domain.text.one_line(asked) == was
			else MAX_TITLE_LENGTH
		),
		hint=TITLE_HINT,
	)
