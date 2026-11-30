"""How a task and a project look on the wire, and the envelope a collection travels in.

**This is deliberately not in the ``api`` package**, and moving it out was a requirement
rather than tidying. docs/design.md §13.7 makes the local database a connection like any other, so
``subroutine agenda`` fans out across it and every remote through one code path that does not
know which of its answers arrived over a socket — and that is only true if the local client
and the HTTP client return *the same objects*. Two definitions of "a task" that happen to
agree would be two definitions free to stop agreeing. So the schemas live where both can
reach them and the routers are a transport over them, which is what §4's layering rule asks
for anyway. The practical test is ``tests/test_transport_equivalence.py``.

The second consequence: nothing here may import ``fastapi``, or every ``subroutine add``
would pay to load a web framework to print one line. That is why
:func:`subroutine.domain.text.truncated` lives in the domain rather than beside the rest of
``api.shaping``.

Two decisions shape everything else here.

**Vocabulary is resolved, not left as ids.** A task carries ``status`` and ``type`` as
*keys* — ``"in_progress"``, ``"bug"`` — as well as the ids. §8.5 says unrequested relations
appear as ids only, and that is right for an assignee or a parent; it is wrong for the
status, because a caller cannot act on ``status_id`` without fetching the vocabulary, and
an agent that has to do that on every listing pays for it in context on every listing
(docs/design.md §13.1). The keys are batch-loaded per page, never per row.

**A collection is enveloped and a single entity is not** (§8.4). ``total`` is null unless
asked for, because an exact count is a second full scan for a number most callers ignore.
"""

import datetime
import logging
import typing
import uuid

import pydantic
import sqlalchemy
import sqlalchemy.orm

import subroutine
import subroutine.db.migrate
import subroutine.db.models.activity
import subroutine.db.models.identity
import subroutine.db.models.project
import subroutine.db.models.saved
import subroutine.db.models.system
import subroutine.db.models.vocabulary
import subroutine.db.models.work
import subroutine.db.types
import subroutine.domain.accountability
import subroutine.domain.agenda
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.dates
import subroutine.domain.documents
import subroutine.domain.durations
import subroutine.domain.events
import subroutine.domain.grammar
import subroutine.domain.instances
import subroutine.domain.journal
import subroutine.domain.links
import subroutine.domain.milestones
import subroutine.domain.projects
import subroutine.domain.readiness
import subroutine.domain.recurrence
import subroutine.domain.refs
import subroutine.domain.schedule
import subroutine.domain.scoping
import subroutine.domain.settings
import subroutine.domain.tags
import subroutine.domain.tasks
import subroutine.domain.text
import subroutine.domain.workspaces
import subroutine.errors
import subroutine.installations
import subroutine.permissions
import subroutine.releases

Item = typing.TypeVar("Item")


class Page(pydantic.BaseModel):
	"""Where a collection response sits in the sequence it came from."""

	#: How many rows this page was limited to, or **null when nothing limited it** —
	#: `SR#1569`, L-3.
	#:
	#: Six collections are returned whole and refuse ``?limit=`` — the vocabularies, the
	#: tokens, the accounts and the calendar feeds. They filled this with the number of rows
	#: they happened to return, which is a row count wearing the name of a limit: a caller
	#: reading ``{"limit": 10}`` had been told something that was not true of the request they
	#: made. ``has_more`` and ``next_cursor`` were always right about completeness, so what was
	#: wrong was this field alone.
	#:
	#: **Twelve more did the same** (`SR#5143`, L-7 of the cold review of 2026-10-17): an item's
	#: links, tree, backlinks, governing documents and proposed links, a task's verifications,
	#: the members of a project and of a workspace, and the four instance listings. A scan in
	#: `tests/test_a_whole_collection_limits_nothing.py` refuses a thirteenth.
	limit: int | None = None
	next_cursor: str | None = None
	has_more: bool = False

	#: Null unless ``include_total=true`` was asked for, or the collection is returned whole, where
	#: it is how many rows there are - `SR#5336`, decided in `#5285`. **Every whole collection says
	#: so**: a workspace's and a project's members and the four instance listings said null, where
	#: every other one counted, and 1.0 freezes whichever it is. :meth:`whole` builds such a page.
	total: int | None = None

	#: How many otherwise-startable rows were held back because something above them in the
	#: tree cannot start — `SR#1610`, and null unless ``ready=true`` was asked for.
	#:
	#: **Beside ``total`` because it is the same kind of fact and pays the same way**: a second
	#: count, only when a caller asked a question that makes it meaningful. What it answers is
	#: only askable of a real plan — *is this short because there is nothing to do, or because
	#: it is all waiting on something above it?* Those read identically without it, which is
	#: `SR#1265`'s argument for ``assigned_elsewhere_total`` one surface along.
	#:
	#: **The container half is deliberately not counted.** A parent with unfinished sub-tasks
	#: is absent from ``--ready`` because it was never work; that needs no explaining, and a
	#: number for it would put a figure on the ordinary shape of every plan.
	held_back: int | None = None

	#: Terms in a written search line that named a real field and could not be honoured, each
	#: saying why — `SR#1806`, and null when the line held none.
	#:
	#: **Beside ``held_back`` because it is the same kind of fact**: something the server did
	#: with the request that the rows alone cannot show. `SR#615`'s rule is that a term which
	#: was not understood must stay in the text *and be said*, and a listing has nowhere else to
	#: say it — a refusal would be wrong, because the line was answered.
	#:
	#: **A term naming no field at all is not reported here**, deliberately. ``15:30`` is words,
	#: not a filter that failed, and reporting it would put a line of explanation under every
	#: ordinary search that happens to contain a colon.
	unread: list[str] | None = None

	@classmethod
	def whole (cls, count: int) -> typing.Self:
		"""Return the page of a collection returned whole, which holds ``count`` rows - `SR#5336`.

		**One way to say it**: nothing limited it, nothing follows it, and its total is its count.
		Each listing built this by hand, and six said null where the rest counted.
		"""

		return cls(limit=None, next_cursor=None, total=count)


# ``LinkEnd`` and ``Edge`` sit above ``Collection`` because ``Collection.links`` annotates
# a field with ``Edge``, and a pydantic field annotation is evaluated when the class body
# runs — not lazily. Defined below, this module imports fine under mypy and raises
# ``NameError`` on import. Same trap as ``Item`` above ``World`` in ``cli/personal.py``.
class WorkBeneath(pydantic.BaseModel):
	"""What the work filed under one task adds up to.

	**No item reference in this docstring, and that is not an oversight.** A response model's
	class docstring is published as the OpenAPI ``description``, which `/v1/openapi.json`
	answers with no credential - so a ref here would point a stranger at an instance they
	cannot reach. The item behind this is cited on the field below, which is a comment nothing
	publishes.

	**The coverage is reported beside the total and never folded into it.** A sum over the
	rows that carry an estimate is not an estimate of the subtree, and the difference is not
	small: when this was built, 150 of the 243 tasks with a parent carried no estimate. So
	this says how many of them it could add up, and a reader can see at a glance whether the
	number is worth anything - which is also what makes somebody go and fill the gap in.

	**Null on the item means nothing is filed under it**, and on a listing it means nobody
	asked. Both render as silence, which is the same answer either way.
	"""

	#: The estimates that exist, added up, in minutes. Zero is a real answer: it means things
	#: are filed underneath and not one of them carries a number.
	estimate_minutes: int

	#: The same duration as a person would say it. **`estimate_human`'s precedent exactly**,
	#: and for its reason: a grammar rendered once, on the server, so no client needs its own
	#: copy. The browser has no duration formatter at all - it reads `estimate_human` off a
	#: task for this reason - so without this it would carry a second implementation of
	#: `durations.humanize`, free to disagree with the first in silence.
	estimate_human: str

	#: How many of the tasks beneath carry an estimate.
	estimated: int

	#: How many there are. **Of the whole subtree**, which is deliberately not the set the
	#: *N of M done* rollup counts - that one is the direct children. Two different
	#: denominators, so no surface may print them in one parenthesis.
	tasks: int


class Revisions(pydantic.BaseModel):
	"""How often an item's body has been rewritten, and who last rewrote it.

	**A count and a name, never a diff.** It answers one question - *has what I am reading
	been replaced?* - and the superseded text stays where it is, in the change feed.

	**Only a replacement of the body counts.** A rename or a status change is something a
	reader already sees; writing prose onto an item that had none is a first draft rather
	than a revision of nothing.

	**Null means nobody asked.** A single item resolves it and a listing does not, so a row
	saying nothing here is not saying *never*.
	"""

	#: How many times the body was replaced. Never zero: no revisions is reported by the
	#: field being absent, not by a count of nothing.
	count: int

	#: When the last rewrite happened.
	last_at: datetime.datetime

	#: Who did it, or null where the event records no actor — a migration, or a caller with
	#: no credential at all (§12.1a). Somebody revised it either way, so only the name is
	#: missing and the count still stands.
	last_by: str | None = None


class LinkEnd(pydantic.BaseModel):
	"""What is at the far end of a link, with enough of the row to **judge** it.

	Enough, and no more. A caller looking at an item's links wants to know what it is joined
	to, not to receive every field of everything it touches - and an end the caller may not
	see is never reported at all, which is :mod:`subroutine.domain.links`' obligation rather
	than this model's.

	**What changed when this widened is what *enough* means, not the rule.** It was five fields,
	which identify a thing; Simon, reading a milestone's own links: *"I cannot look at a task and
	see whether all of its blockers are complete, without looking at each blocker
	individually."* Identifying an end is not judging one, and a list of blockers nobody can
	judge is a list that has to be clicked through one item at a time.

	**The set is derived rather than chosen.** These are the fields the browser's ``marks``
	reads - the indicator vocabulary its list, board and agenda rows already share - so a link
	line renders through the same function as a row and cannot drift from it.
	``tests/test_web.py`` fails if ``marks`` grows a read this cannot answer.

	**And it is a projection of the full rendering rather than a parallel one**, which is what
	:func:`_end` is about: sixteen of :class:`Task`'s fifty-nine, resolved by the code that
	resolves them for a row. The one field deliberately not taken is ``description`` - the
	whole body of every item this one touches, which is what the paragraph above refuses and
	what measurement made a first-order cost.
	"""

	entity_type: str
	id: uuid.UUID
	ref: int
	title: str

	#: What it is and where it lives. A ref says which item; these say whether it is a bug in
	#: another project or a decision document in this one, which is most of what a reader
	#: scanning a blocker list is asking.
	type: str = ""

	#: The workspace's own word for it, which is what a person is shown — `SR#2392`. Carried
	#: here for the reason every field on this model is: a link line renders through the same
	#: function as a row, and a row that says *Specification* beside a link line saying `spec`
	#: is the disagreement this model exists to prevent.
	type_label: str = ""

	#: What kind of thing that type is, for a client that does not recognise the key (`#1134`).
	#: Here for the reason every field on this model is: ``marks`` reads it, and a link line
	#: renders through the same function as a row.
	type_category: str = ""

	#: Whether the type is the default for its kind — `#1148`. ``marks`` draws the type chip
	#: only when somebody chose the type, because the card's strip already says *Task* or
	#: *Document*; without this a link line would print ``task`` where a row prints nothing,
	#: which is the disagreement this model exists to prevent.
	type_is_default: bool = False
	project_path: str = ""

	#: Which workspace the far end is in — `#1932`. Here because `marks` reads it and an end
	#: renders through `marks`, which `test_a_links_far_end_carries_every_field_the_marks_read`
	#: is what holds: a link line and a listing row must say the same things about one item.
	#: Projected from the rendering like every field but ``entity_type``.
	workspace: str | None = None

	#: What state it is in. ``status_is_default`` is what stops every open item carrying a
	#: mark that says nothing (§12.2a), and ``status_category`` is what tells *cancelled* from
	#: *done* — a distinction ``is_complete`` deliberately does not make and which read as
	#: `done` on the item page until this landed.
	status: str = ""
	#: The workspace's own word for that state, which is what a person is shown — `#1717`.
	#: ``status`` stays the key because **an agent reads keys and sends them back**, and the
	#: two are the same word only by luck: three of the four seeded task statuses are single
	#: words whose key passes for a name, and ``needs_input`` is the first where it does not.
	#: A workspace that renames one moves this and not the key.
	status_label: str = ""
	status_category: str = ""
	status_is_default: bool = False

	#: Whether this end is itself waiting on something, or holding something up. A blocker
	#: that is itself blocked is the answer to *why has this not moved*, and it was reachable
	#: only by opening it.
	blocked: bool = False
	blocking: bool = False
	sub_tasks_done: bool = False
	included_done: bool = False
	included_count: int = 0
	included_done_count: int = 0
	included_unseen: bool = False

	#: How many documents are filed under this end — `#2208`. Here because `marks` reads it and
	#: an end renders through `marks`, which is what `test_a_links_far_end_carries_every_field`
	#: exists to hold: a link line and a listing row must say the same things about one item.
	#: The guard put this here rather than anybody remembering, on the first run after the mark
	#: was written.
	#:
	#: **Zero on a task, and that is the declared default rather than a silence.** A task has
	#: no such count at all (`#2210`), so the mark cannot draw for one — which is the same
	#: shape as the deadline and the lease above, absent because the kind cannot have one.
	sub_documents: int = 0

	#: Who has it and who is on it now. A lease expires, so ``claim_expires_at`` travels with
	#: the holder for the reason :class:`Task` gives: a client answers *is this still held*
	#: without a request per row.
	assignee: str | None = None
	claimed_by_id: uuid.UUID | None = None
	claimed_by: str | None = None
	claim_expires_at: datetime.datetime | None = None

	#: **Copied from the rendered task by name**, like every field above — `_end` builds this
	#: model out of `LinkEnd.model_fields`, so declaring them here is the whole of the work.
	#: A link line that named an agent as though it were a colleague while the row above it
	#: said otherwise is `#674`'s subject exactly (`#1414`).
	assignee_is_agent: bool = False
	assignee_answers_to: str | None = None
	claimed_by_is_agent: bool = False
	claimed_by_answers_to: str | None = None

	#: When, with the zone that stored it. ``timezone`` is not decoration: a day-scale date
	#: rendered in the reader's zone rather than the one it was written in is `#773`, which
	#: shipped once and was correct in winter.
	due_at: datetime.datetime | None = None

	#: Whether that deadline names a whole day or an o'clock (`#1298`). Beside the defer's own
	#: flag, which has been here since `#858` for the same reason — a mark that says *Overdue 2
	#: Dec* on a listing row and on a link line has to answer one question the same way twice.
	due_is_all_day: bool = False
	snoozed_until: datetime.datetime | None = None
	snoozed_is_all_day: bool = False
	timezone: str | None = None

	#: That it comes back at all (`#925`). Generated on the server, like every other reading
	#: of a rule, because a client would otherwise need a second copy of the grammar.
	recurrence_description: str | None = None

	#: What somebody labelled it (`#1019`). Here because a link line draws the same marks a
	#: row does and the two must not say different things about one item, which is the whole
	#: obligation this model carries — the guard derives its field list from what ``marks``
	#: reads, so a mark added to a row fails until this can answer it.
	tags: list[str] = pydantic.Field(default_factory=list)

	#: Whether the thing at this end is finished (`#210`). A link is how `#84` models a
	#: milestone — an item whose blockers are its contents — so a client rendering "N of M"
	#: needs this and would otherwise have to fetch every end to count them.
	#:
	#: **Only a task can be finished.** A document has no state that could, so one is reported
	#: as incomplete rather than judged by a status it does not have.
	is_complete: bool = False

	#: Whether the thing at this end is in the trash (`#1403`).
	#:
	#: **A milestone counting a deleted blocker can never reach N of N.** SR#1400 was deleted and
	#: the milestone it blocked went on reading `0 of 6` with a trashed row among the six — so it
	#: was quietly unfinishable, and the reader's natural move is to go looking for work that is
	#: not there.
	#:
	#: **Reported rather than dropped**, which is §12.2a's rule: delete here is reversible and
	#: `restore` is offered in the confirmation, so removing the row would lose the record that
	#: the link exists and leave an absence somebody has to infer. `readiness.unblocked` has
	#: excluded a deleted blocker since it was written — this is the display catching up with
	#: the rule, not a change to what is startable.
	#:
	#: **Defaulted for the reason every field added to this model after it shipped is** (`#345`,
	#: `#1155`): an instance one release behind sends a link without it, and a required field
	#: would make a newer client refuse the whole instance.
	deleted_at: datetime.datetime | None = None


# **`{"visible": false}`, which docs/design.md §7.3a and invariant 14 promised and nothing produced**
# (`SR#4575`, decision `#4521`). The docstring below is published, so it says the rule and no item.
# **`extra="forbid"` is what tells the two apart**: a whole end has fields this does not, so it can
# never be read as one, where a defaulted `visible` alone would read any end as unseen.
class Unseen(pydantic.BaseModel):
	"""The end of a link that the reader cannot see.

	The link is shown, so a reader told an item is blocked sees the link that blocks it, and nothing
	about what is at the other end is said: not its kind, its number or its title.
	"""

	model_config = pydantic.ConfigDict(extra="forbid")

	visible: typing.Literal[False] = False


# docs/design.md §5.7 and §8.4. **The docstring below is published** since `#4052` made this an
# export's answer, so it is written for the reader of `/v1/openapi.json`: no em dash, and the
# reason in place of the citation.
class Edge(pydantic.BaseModel):
	"""A link named by both its ends, as a stored fact rather than as one item's view of it.

	The counterpart to :class:`Link`, which is the same row seen from one item. There is no
	``direction`` here and no inverted label, because there is no single item to look from -
	and an edge that named only "the other end" would mean nothing when both ends are in hand.
	"""

	id: uuid.UUID
	link_type: str

	#: The forward title only — "Blocks", never "Blocked by". A client wanting the inverse
	#: reads it from the target's side.
	label: str

	#: Either end may be one the reader cannot see, and never both.
	source: LinkEnd | Unseen
	target: LinkEnd | Unseen

	#: **What :class:`Link` says of the same row** (`#4052`): what the type *is*, when the link
	#: was made and who made it. An export writes a link as an edge, since it has no item to be
	#: seen from, and without these an edge held less than either of its ends' listings did.
	#: Defaulted, because this model is not new (`#345`).
	link_category: str | None = None
	created_at: datetime.datetime | None = None
	created_by: uuid.UUID | None = None

	def address (self) -> str:
		"""Return what a caller addresses this by. A link has no ref of its own."""

		return str(self.id)


class Collection(pydantic.BaseModel, typing.Generic[Item]):
	"""Every list response, in one shape."""

	items: list[Item]
	page: Page

	# **``?include=links`` adds a `links` sibling and it is deliberately not a field here.**
	# A pydantic field with a default of ``None`` is *serialised*, so declaring it would put
	# `"links": null` on every listing of every entity for the benefit of the callers not
	# using it — §14.10 exists to stop exactly that. So the include path returns a
	# ``JSONResponse`` instead, which FastAPI passes through untouched, and a listing that did
	# not ask is byte-for-byte what it was. The shape is ``views.Edge``; the parameter's own
	# description documents it, since OpenAPI cannot see a key that is not on the model.


class Group(pydantic.BaseModel, typing.Generic[Item]):
	"""One group of a grouped listing, with an allowance of its own.

	The envelope is :class:`Page`, unchanged and not a new shape: ``limit``, ``has_more``,
	``total`` and ``next_cursor`` already mean exactly what a group needs them to mean. There
	were three ways of saying *there is more* before this one, and a fourth spelling of a fact
	three fields already carry is a thing to learn rather than a thing to read.

	``next_cursor`` is usable on an ordinary listing narrowed to this group, which is what makes
	drawing one column further cost nothing new: a cursor names a position in a sort order, and
	a group's order is the listing's order. Ask again with the group's own key as a filter and
	that cursor, and the answer continues exactly where the group stopped.
	"""

	#: Which value of the axis this group holds — a status category, today.
	key: str

	items: list[Item]
	page: Page

	#: Whether the request reached this group at all — `SR#2293`, and **false is the whole
	#: point of it**: an empty group that was never asked about is not an empty group.
	#:
	#: A listing reaches finished work only when something in the request asks for it
	#: (:func:`subroutine.domain.tasks.completion_wanted`), and grouping asks for an *axis*
	#: rather than a value — so a board naming no completion sends four columns and gets rows
	#: for two of them. The two empty ones then say *nothing here* about work the query never
	#: looked at, which is the false statement `SR#718`, `SR#738` and `SR#744` were each filed
	#: about on whichever surface was rendering it.
	#:
	#: **The distinction grouping exists to preserve.** :mod:`subroutine.domain.grouping` says
	#: it in its own words — *a group derived from what came back cannot distinguish this
	#: column holds nothing from this column was not asked about* — and until this field the
	#: server's answer could not express it, so the browser carried a model of the completion
	#: rule instead and was wrong wherever that rule has a spelling the model does not know.
	#:
	#: **Defaulted true**, so nothing an older client reads changes and a listing with no such
	#: rule — a document board — says nothing new.
	reached: bool = True


class Grouped(pydantic.BaseModel, typing.Generic[Item]):
	"""A listing split along one axis, so that no group is starved by its neighbours.

	An ordinary page spends one allowance across the whole answer in one order, so a group
	holding older rows loses them to an unrelated group's recency — and nothing in the response
	says so. Each group here is the same query narrowed to one value, ordered by the same keys
	and capped on its own.

	Every group the axis has is present, including the empty ones. An answer assembled from the
	rows that came back cannot tell *this group holds nothing* from *this group was not asked
	about*, and a reader looking at a column to decide whether anything is left needs those told
	apart.

	This is deliberately not a :class:`Collection` and does not contain one. A grouped answer has
	no single page: there is no one ``has_more`` that is true of it, and a cursor over the whole
	result would name a position in an order the groups do not share.
	"""

	#: Which axis the rows were split on, echoed back so a caller reading a stored response
	#: knows what ``key`` means without the request beside it.
	group_by: str

	#: How many rows a readiness rule held back, and which terms of the search line could not
	#: be read as filters — `SR#2281`. **Here rather than on each group's page**, because both
	#: are facts about the answer: a column did not hold anything back, the request's own rules
	#: did, and ``held_back`` repeated per group would invite summing four copies of one number.
	#: :class:`Page` carries them for an ungrouped listing and this is the same pair one level
	#: out, with the same ``None`` meaning *nothing to say*.
	held_back: int | None = None
	unread: list[str] | None = None

	groups: list[Group[Item]]


class Instance(pydantic.BaseModel):
	"""Which installation this is, and where it thinks it is.

	``id`` is the one value in this program that must never change. A client
	keys its caches on it, notices the same instance configured twice under two names by it,
	and labels merged results with it - so an id that moved would silently corrupt all three
	at once. ``name`` is the server's own label and may be changed freely; neither is the
	*connection* name, which is the nickname in the reader's own configuration.

	``timezone`` is here so that a merged view can say what 16:00 on a New York server is
	*there*, which is the difference between a calendar entry a person can act on and one
	they have to do arithmetic on.
	"""

	id: uuid.UUID
	name: str
	timezone: str


class WorkspaceRef(pydantic.BaseModel):
	"""One workspace, by both the name it is stored under and the name a person types.

	Typed rather than left as a bare mapping because a client resolves ``acme/42`` through
	this: the slug comes off a command line and the id goes into a query.
	"""

	id: uuid.UUID
	slug: str
	title: str

	#: The zone this caller's *typed* days are read in here — §6.5's chain already resolved,
	#: for this account, in this workspace (decision `#1088`).
	#:
	#: **Published rather than left to the client to derive** (`#925`, `#1083`). A written day
	#: like ``friday`` or ``today`` means the day it is in the **account's** zone, and only the
	#: instance holds that chain: a client resolving it reached for whatever zone the machine it
	#: runs on was set to — the laptop for a terminal, and the *server's* ``/etc/localtime`` for
	#: a relayed agent, since `#539` runs those tools inside the instance. One word therefore
	#: meant up to three different days depending on who asked.
	#:
	#: **The chain is resolved here rather than published in parts**, which is the difference
	#: between this and the raw ``timezone`` on :class:`WorkspaceAccess`: a client given the
	#: three levels would hold a copy of §6.5, and two copies of a rule is what this codebase
	#: spends most of its time removing.
	#:
	#: **Null means this response does not carry it**, not that no zone applies — an instance one
	#: release behind sends no such key (`#345`, `#482`), and only ``GET /v1/meta`` fills it in.
	#: A caller that finds it null falls back to its own machine, which is what it did before.
	reader_timezone: str | None = None

	#: The address of the one project whose work rises in this workspace's ranked listings
	#: (decision ``#982``), or null for none — which is most workspaces.
	#:
	#: **The whole disclosure lives on this one field, and that is the design rather than
	#: economy.** `#851` requires a computed rank to be able to say why, and 84% of this
	#: instance's open tasks are in the project most likely to be prioritised — so a mark on
	#: each task row would appear on 84% of them, which §12.2a drops as saying nothing. The fact
	#: is about the *list*, so it is said once in a header; and wherever projects are listed, the
	#: one project whose address equals this is the one to mark. A path is unique inside a
	#: workspace, so that comparison is exact and needs no second field.
	#:
	#: **A path rather than an id**, because every reader wants the same string: it is what a
	#: person reads, and since `#957` it is what a caller can send back to ``PATCH
	#: /v1/workspaces``.
	#:
	#: **Never a magnitude.** The bonus is a fixed number in the ordering and is deliberately
	#: unpublished: a visible one invites *"can I set it to 2?"*, which is the dial decision
	#: ``#982`` declines. Surfaces say *prioritised*.
	#:
	#: **Null where the caller cannot see the project**, not where none is set — the two are
	#: indistinguishable here on purpose, since a focus somebody's credential cannot reach is
	#: one they receive no bonus from either (``scoping.prioritised_projects``).
	#:
	#: **Defaulted** (`#345`, `#482`): an instance older than this field sends no such key.
	prioritised_project: str | None = None


class Reading(pydantic.BaseModel):
	"""What a written repeat turned out to mean."""

	#: The stored form — RFC 5545, and what every calendar application reads.
	rule: str

	#: The same thing as a sentence, generated rather than echoed. This is the field that
	#: makes the endpoint a check rather than a mirror.
	description: str

	#: The words that were sent, when they were words. Null when a rule was sent directly,
	#: which is the honest answer: nobody wrote a sentence.
	text: str | None

	#: The next few occurrences, in UTC, computed where the caller is.
	occurrences: list[datetime.datetime]

	#: **Where that is** - the zone the request named, or the one the caller's account, workspace
	#: or instance supplied when it named none (`#2903`). An occurrence is an instant, and which
	#: day it falls on depends on where it is read: the browser read each in UTC, and *every
	#: monday* typed in Los Angeles in the evening previewed three Tuesdays. **Null only from an
	#: instance older than this field**, so a client ahead of its server still reads the answer.
	timezone: str | None = None


class Occurrences(pydantic.BaseModel):
	"""When a repeating task comes round, over a stretch of time.

	Built for a calendar, and a decision taken since is why it is computed rather than
	stored: **one occurrence is real and the rest are arithmetic**. A birthday is one row for
	ever rather than one row per year since 1974, and *show me every occurrence* turns out to
	be a question about a **view** rather than about the backlog.

	**Dates and nothing else.** An occurrence that has not happened has no status, no assignee
	and no comments - it is not a row and reporting it in a task's shape would invite a client
	to act on something that does not exist. What it does carry is the description, so a
	calendar can say what the rule *is* beside the dates it produced.
	"""

	#: The rule these came from, and the same rule as a sentence. Both, because a calendar
	#: drawing a month needs something to label the series with and `RRULE` is not it — while
	#: a client feeding another calendar needs exactly the `RRULE` and nothing else.
	rule: str
	description: str

	occurrences: list[datetime.datetime]

	#: Whether the answer stopped at `limit` rather than at `until`. A rule with no end runs
	#: for ever, so *there are no more* and *I stopped counting* are different facts and a
	#: caller drawing a month cannot tell them apart from the list alone.
	has_more: bool


class Task(pydantic.BaseModel):
	"""A task as the API reports it."""

	id: uuid.UUID
	ref: int
	title: str
	description: str | None

	#: **How much prose this item carries, in bytes** (`#595`). A row in a listing is the same
	#: shape whether the item is three words or 128,083 characters — which is what one document
	#: on this instance measured, about 32,000 tokens, read into an agent's context with nothing
	#: anywhere to warn it. Context economy is a first-order cost here (§13), the tool surface
	#: is budgeted to a few thousand bytes and held by a test, and one unannounced read spends
	#: ten times that.
	#:
	#: **A number rather than a flag**, because the threshold is the caller's: a session with
	#: room to spare and one nearly full need different answers to "is this too big", and a
	#: boolean decides for both of them.
	#:
	#: The prose only — not the whole response, which also carries links, comments and possibly
	#: a history. Those are bounded by what somebody typed; this is the part that is not, and
	#: the part that dominates when it is large.
	#: **Optional, and null is not zero** (`#482`). A field added since the last release must
	#: carry a default or a client one commit ahead refuses the whole response — `#345`, twice
	#: in one day. Null says *this instance did not tell you*; zero says *there is no prose*,
	#: and a reader deciding whether to spend a context window needs those apart.
	size_bytes: int | None = None

	#: Which workspace this is in, as the word a person recognises — `#1932`. ``workspace_id``
	#: beside it is a UUID: correct, unambiguous, and unprintable.
	#:
	#: **A listing that spans more than one workspace has to say which**, and the browser
	#: already implemented that rule and could not apply it — `projectLabel` reaches for this
	#: field when the page is not scoped to a workspace, found nothing, and silently drew a
	#: bare project path. A correctly written rule made inert by a field nobody sent, which is
	#: this codebase's second signature defect with the halves the other way round.
	#:
	#: **Optional for `#482`'s reason**, like every field added since the last release: a
	#: client one commit ahead must not refuse the whole response over it.
	workspace: str | None = None

	workspace_id: uuid.UUID
	project_id: uuid.UUID
	project_key: str

	#: Where it lives, as a whole address inside its workspace — ``subroutine/ui`` (`#512`).
	#:
	#: **Beside ``project_key`` rather than instead of it.** The key is what a project is
	#: *called* and is what a heading says; this is what it is *addressed* by, and since
	#: `#957` those are two different strings whenever a key is shared. A caller wanting one
	#: word still has one.
	#:
	#: **Workspace-relative, so it is what a caller can send back** — `#151`'s rule. It goes
	#: straight into ``--project``, ``?project=`` and ``+key``. The workspace is reported
	#: separately and a surface composing a label prefixes it when the request did not already
	#: say which workspace (decision `#957` §4).
	#:
	#: **Composed on the server, once, rather than by every client.** A client would need the
	#: whole ancestor chain to build this, which is a second query and a second implementation
	#: — ``recurrence_description``'s argument (`#925`) applied to a tree: when a client would
	#: need a copy of a rule to render a field, publish the rendering.
	#:
	#: Empty only where an ancestor could not be read, which no supported path produces.
	#: **Defaulted** (`#345`, `#482`): an instance older than this field sends no such key.
	project_path: str = ""

	#: The colour this item is marked with — a palette *name*, never a value (`#1026`).
	#:
	#: **What is in force, not what was chosen.** A project's own colour, or the nearest
	#: ancestor's, or its workspace's, or ``None``. Which of those supplied it is deliberately
	#: not reported: a row renders a mark and has no use for the provenance, and a settings form
	#: reads the entity's own ``settings`` to tell chosen from inherited.
	#:
	#: **A name so that every surface can render it its own way**, or ignore it — the terminal
	#: draws nothing today (Simon, 2026-08-19) and needs no resolver to decline. A stored value
	#: could not be rendered under `#102`'s sixteen-ANSI rule at all.
	#:
	#: **Defaulted** (`#345`, `#482`), and ``None`` is a real answer meaning *nothing up this
	#: tree has chosen one* rather than *this instance did not say*.
	project_colour: str | None = None
	parent_task_id: uuid.UUID | None

	#: Who holds a lease on this, and until when (§14.11, `#350`).
	#:
	#: **An expired lease is still reported.** Who was working on this is worth knowing even
	#: once the lease has run out, and ``claim_expires_at`` against the clock is what says
	#: whether it still counts — the same reading ``domain.claims.held_by`` applies. Defaulted,
	#: so a client can read a response from an instance that predates them (`#345`).
	claimed_by_id: uuid.UUID | None = None
	claimed_at: datetime.datetime | None = None
	claim_expires_at: datetime.datetime | None = None

	#: The holder's username, batch-loaded beside the assignee's (`#726`).
	#:
	#: **This said "ids, not names" and gave `assignee_id` as its precedent** — and `#511` then
	#: gave the assignee a name, so the sentence went on citing as support the one thing that
	#: contradicted it. The reasoning it rested on is the reasoning against it: a username is how
	#: a person is addressed, so reporting only an id makes every surface resolve a UUID before
	#: it can print anything, which is review dimension 4's second call multiplied by the page.
	#:
	#: Loaded in the same query as the assignee, so a page of rows costs no request it did not
	#: already make. Defaulted for `#345`'s reason, like the three above it.
	claimed_by: str | None = None

	#: The same two facts about the holder as about the assignee (`#1414`) — see them there.
	#:
	#: **Both, because Simon named both**: *"when we see an agent listed on a ticket — as the
	#: assignee, the claimant, or in a drop-down"*. A lease and an assignment are different
	#: facts (`#726`) and a reader wants the same of each: is this a person, and who is on the
	#: hook. They cost nothing extra — the holder is already in the same query.
	claimed_by_is_agent: bool = False
	claimed_by_answers_to: str | None = None

	#: Whether something unfinished is blocking this — item `#425`, and **one query for the
	#: page** rather than one per row (`#39`'s N+1, which is what kept it unreported).
	#:
	#: **Only the `blocks` half of readiness, deliberately.** ``?ready=true`` also excludes work
	#: that is deferred or claimed by somebody else, and those two are already visible: a defer
	#: renders as its date and a claim as its holder. A blocker was the one that could not be
	#: seen at all, so a listing put a blocked item above the thing blocking it with nothing to
	#: say so — reported by an agent reading a default listing as "start with #2".
	#:
	#: A fact about the *work*, not about the viewer, so unlike a claim it reads the same for
	#: everybody. Defaulted, so a client can read an instance that predates it (`#345`) — and
	#: ``False`` there means "nothing says so", which is the honest reading of silence.
	blocked: bool = False

	#: Whether this is holding something unfinished up — item `#569`, and **the mirror of
	#: `blocked` above**. `#425` made work that cannot be started visible and nothing made the
	#: work *doing the blocking* visible, so a board showed the urgent item marked `blocked` and
	#: said nothing about the five-minute errand holding it up — which was the only thing on the
	#: board worth doing, and an agent reading that board said so.
	#:
	#: **A boolean and not the far end's ref, which is a rule rather than an omission.** This
	#: says *that* something is held up; naming *what* would report the existence and standing
	#: of an item the reader may not be allowed to see. `subroutine show` names it, through
	#: `domain.links.edges`, which drops an end the caller cannot see — so the listing says
	#: *that* and the detail view says *what*. `#856` is what happens when that line is crossed.
	#:
	#: Same query shape as `blocked`: one `EXISTS` scan for the page, never one per row.
	#: Defaulted for `#345`'s reason, and `False` honestly means "nothing says so".
	blocking: bool = False

	#: Whether every sub-task under this is finished and this is not — `#1615`.
	#:
	#: **The question `#84` leaves to a person, which nothing was putting.** A parent never
	#: auto-completes, for two reasons that still hold: it credits whoever closed the last child
	#: with a decision they did not take, and it cannot reverse when a child is added later. So
	#: `3/3` beside an open parent is the question — and until this, the only surface that
	#: showed the count at all was the one you had already opened.
	#:
	#: **The failure is silent and delayed**: a milestone is finished, somebody moves on, and
	#: the next milestone never becomes ready because `readiness.a_container` correctly declines
	#: to start a parent while nothing says the parent is answerable.
	#:
	#: Same query shape as `blocked`: one `EXISTS` scan for the page, never one per row.
	#: Defaulted for `#345`'s reason, and `False` honestly means "nothing says so".
	sub_tasks_done: bool = False

	#: Whether this is a milestone whose included work is all finished, and it is not — `#3395`.
	#:
	#: **:attr:`sub_tasks_done`'s question, put for a milestone** (decision `#3391`). Progress is
	#: derived and completion stays an act, so when everything a milestone includes is done the
	#: milestone says so and a person decides. The word is the link's own, which Simon chose on
	#: 2026-09-24 as ``sub_tasks_done`` takes its section's.
	#:
	#: Derived from the two counts below, on a milestone nobody has completed. Defaulted for
	#: `#345`'s reason, and `False` honestly means "nothing says so".
	included_done: bool = False

	#: How many pieces of work this milestone includes, and how many of those are finished —
	#: `#3396`, so a row reads *2 of 5 included done* and a roadmap can be read down a listing
	#: rather than one milestone at a time.
	#:
	#: **Derived on every read, never stored** (Simon asked, 2026-09-24): one grouped count over
	#: the page's milestones and their ``includes`` links, and none at all on a page with no
	#: milestone. Zero on every other row. Defaulted for `#345`'s reason.
	#:
	#: **Of the work its reader can see** (Simon, 2026-09-25, `#3597`), so a row and the
	#: milestone's own Links heading count the same links, and an outsider is told nothing about
	#: work in a project they cannot see. :attr:`included_done` stays about all of it.
	included_count: int = 0
	included_done_count: int = 0

	#: Whether this milestone includes work its reader cannot see — `#3597`. **That, and never how
	#: much**, which is readiness's bound for a hidden blocker: the counts beside it are the
	#: reader's, so without this *1 of 1 included done* would read as finished to somebody who
	#: cannot see the piece still open. Derived with the counts; false on every other row.
	included_unseen: bool = False

	#: What is actually holding this up — `#1287`, Simon's decision of 2026-08-27, and **the
	#: argued exception to the rule stated two fields above rather than a hole in it.**
	#:
	#: That rule is that a listing says *that* and a detail view says *what*, because naming a
	#: far end reports the existence and standing of an item the reader may not be allowed to
	#: see. Both halves of it survive here. The disclosure half is answered on its own terms:
	#: these ends come from `readiness.blockers_among`, narrowed by
	#: `scoping.readable_tasks` exactly as `domain.links` narrows an end on `show`, so this
	#: names nothing the caller could not already read one call away. The surface half is
	#: answered by decision `#1267` §3c, which is what asked for this: a mark *"cannot carry
	#: the thing that makes this useful, which is who you are waiting on"*.
	#:
	#: **So it is resolved for every blocked row on the agenda, and for nothing else** — for a
	#: *row*, not for a section (`SR#1847`, Simon 2026-09-04). It was one bucket until then,
	#: and `#1846` moved `overdue` above that bucket: a task both blocked and late landed there
	#: carrying the **Blocked** mark and not the line naming who, which is the mark saying the
	#: useless half of what it knows.
	#:
	#: The §3c sentence above is why the section was never the right carrier — *a mark cannot
	#: carry the thing that makes this useful* is a statement about a blocked row, and the
	#: section only held the exception because it was the bucket that needed it first.
	#:
	#: Every other listing is unchanged: marked `blocked` still says only *that*, and
	#: `subroutine show` still says *what*.
	#:
	#: **Null means nobody asked; an empty list would mean nothing is holding this up.** Two
	#: different answers, and a listing that resolved neither must not claim the second — which
	#: is `Page.held_back`'s rule one model along, and the reason this is not defaulted to `[]`.
	#:
	#: **The word is the one the relation already has.** Decision `#1267` §2 records a naming
	#: hazard this is the fourth meeting of: `waiting` already means *a question parked for
	#: you*, `assigned_to_me` on a calendar feed already means *strictly assigned*, and
	#: `blocked_by_others` on the agenda is a bucket of the reader's own rows. A field called
	#: `waiting_on` would have collided with the first two; this is the seeded `blocks` link
	#: read from the target end, which every surface already labels *Blocked by*, and it pairs
	#: with `blocked` above as *that* and *what*.
	#:
	#: **No parameter widens it**, deliberately: there is no way to ask a listing to name its
	#: blockers, because `#856` is what happens when a listing carries the far end.
	blocked_by: list[LinkEnd] | None = None

	#: Somebody else's unfinished work this is holding up, named — `#1427`, Simon's decision of
	#: 2026-09-15, and :attr:`blocked_by` read from the other end of the same links.
	#:
	#: **Only the agenda resolves it**, for :attr:`blocked_by`'s reason: naming a far end on a
	#: listing is `#856`'s line, and the agenda is the argued exception because a mark cannot
	#: say who is waiting. **Somebody else** is neither the reader nor an agent answerable to
	#: them (`#1432`), so it never appears for somebody alone on an instance.
	#:
	#: **Null unless there is somebody to name**, on the agenda as everywhere else. An item
	#: holding up only the reader's own work, or only work the reader may not see, says nothing
	#: here: unlike :attr:`blocked_by` there is no section that makes it true by construction,
	#: and a count of what was withheld would disclose more than *that*.
	blocks_others: list[LinkEnd] | None = None

	#: How often the body has been rewritten, and by whom — `#1768`. **Null means nobody
	#: asked**, exactly as ``blocked_by`` above: only a single-item read resolves it, because
	#: counting it per row on a listing is a scan nothing can currently see the cost of
	#: (`#1764`). A first draft answers ``None`` from the resolved path too, which is §12.2a:
	#: an item nobody has revised says nothing, as an unranked one shows no priority.
	revisions: Revisions | None = None

	#: What the work filed under this adds up to - `#1356`. **Null means nothing is filed
	#: under it, or that nobody asked**, exactly as ``revisions`` above: only a single-item
	#: read resolves it, because `#2210` is holding the per-row version behind `#2060` and
	#: the population says the scan would be near-entirely waste - 16 parents in 2,476 tasks
	#: when this was written.
	beneath: WorkBeneath | None = None

	#: The parent's **ref and title**, resolved. A ref is how an item is addressed (§6.2), so
	#: a client given only `parent_task_id` has to fetch the parent before it can print
	#: anything at all — and on a listing that is one call per row. Both are batch-loaded with
	#: the status and project names, and both are null when the item has no parent.
	#:
	#: Denormalised like `project_key` and `status`, and for the same reason: a response that
	#: forces a second call to be readable is the failure review dimension 4 names.
	parent_ref: int | None = None
	parent_title: str | None = None

	#: The vocabulary, resolved. ``status`` is the key an installation may have renamed;
	#: ``status_category`` is the fixed set a client can branch on (docs/design.md §5.5).
	status: str
	status_category: str
	status_id: uuid.UUID

	#: Whether this is the status every item starts in, so a surface can tell a decision
	#: somebody made from the absence of one. `#168`: without it `subroutine show` had no way
	#: to print `blocked` while staying quiet about `open`, so it printed neither — and a
	#: status somebody set was stored and then invisible everywhere.
	status_is_default: bool = False
	#: The workspace's own word for that state — `#1717`, and see :class:`Task` for why
	#: the key stays beside it.
	status_label: str = ""
	type: str

	#: The workspace's own word for that type, which is what a person is shown — `SR#2392`.
	#: ``type`` stays the key because **an agent reads keys and sends them back**, and the two
	#: are the same word only by luck: most seeded keys pass for a name once capitalised, and
	#: ``spec`` and ``dead_end`` are the two that do not — a listing rendered `spec` where this
	#: workspace's word is *Specification*. ``status_label``'s counterpart, one vocabulary
	#: along, and it arrived later for no better reason than that nobody had looked.
	type_label: str = ""

	#: The fixed set a client may branch on when it does not recognise ``type`` — decision
	#: `#1133`, and ``status_category``'s counterpart one vocabulary along. A workspace may call
	#: a type anything; this says whether the thing is work, a defect, a question, a decision, a
	#: reference or a record.
	type_category: str = ""

	#: Whether this is the type every item of its kind starts as (`#1135`), so a surface can say
	#: nothing about a type nobody chose — §12.2a's rule that a column saying the same thing on
	#: every row says nothing, applied to a fact rather than a column.
	#:
	#: ``status_is_default``'s counterpart, and it was the missing half: the terminal decided by
	#: hardcoding ``("task", "note")``, which are the keys *this installation's seeder* happens
	#: to use. That is latent until `#1129` lets a workspace rename ``task``, at which point a
	#: workspace whose default is ``story`` prints `story` on every line.
	type_is_default: bool = False
	type_id: uuid.UUID

	assignee_id: uuid.UUID | None

	#: The assignee's username, batch-loaded beside the statuses and types (`#511`). §8.5 says
	#: an unrequested relation appears as an id, and an id is what every surface then had to
	#: print — so work could be handed over on all three surfaces and no surface said to whom.
	#: A username is what somebody types into `--assignee` and what §14.10's `@assignee` means,
	#: which makes this enrichment rather than a second representation of the same field.
	#:
	#: **Defaulted because it was added after this model shipped** (`#345`, guarded by `#482`).
	assignee: str | None = None

	#: Whether the assignee is an agent, and who is accountable for it (`#1414`, spec `#1368`).
	#:
	#: **A name is a claim by whoever created the account and is not evidence.** Somebody may
	#: name an agent `claude-super` and point a different model at the same credential, so the
	#: name says what it was called and these two say what it *is* and who answers for it. The
	#: chain is enforced on every authenticated request and was surfaced nowhere, which is
	#: `#1367`'s measurement of four superpowers built and unused.
	#:
	#: **``answers_to`` is null for a person** rather than their own username: *si (@si)* says
	#: nothing, and a parenthesis on every row of an instance with no agents is noise. Null on
	#: an agent means the chain could not be walked, which is a misconfiguration a listing
	#: reports by saying less rather than by refusing to draw.
	assignee_is_agent: bool = False
	assignee_answers_to: str | None = None

	#: Who put it in that person's queue (`#477`). Derived from whoever made the change, so it
	#: is reported and never accepted — an assigner a caller could type would be a claim rather
	#: than a record. Null with the assignee, and null for a change nobody was acting for.
	#:
	#: **Defaulted because it was added after this model shipped** (`#345`): an instance one
	#: release behind sends a body without it, and a required field here makes this client
	#: refuse that instance outright rather than read the rest of what it said.
	assigned_by_id: uuid.UUID | None = None

	#: **The assigner by name** (`#2789`), beside its id as ``assignee`` sits beside
	#: ``assignee_id``. A question goes back to whoever assigned the work (decision `#2700` §3),
	#: and an agent handed only a UUID needs a second call to learn who that is. Defaulted for
	#: `#345`'s reason.
	assigned_by: str | None = None

	#: §6.3's two independent axes, 1-5 where 5 is highest, and the product of them.
	#: Null means *not assessed* and is distinct from 1. ``priority_score`` is derived and
	#: read-only — null unless both axes are set — and exists so that an agent sorting by
	#: "most important" has one key rather than a convention it invented.
	importance: int | None
	urgency: int | None
	priority_score: int | None

	#: **Where this row sat in the ordering the listing was asked for, and nothing else**
	#: (`#569`). Compare it; do not read meaning into the number. It is not a score a person
	#: assessed — ``priority_score`` above is that — and it is deliberately opaque, because
	#: what goes into it is an ordering decision that may change without the two axes changing.
	#:
	#: **Null unless the listing was sorted by it.** Its only job is to let a client merging
	#: pages from several places reproduce the order it asked each of them for, which is what
	#: ``subroutine list`` does across connections; computing it for callers who did not ask
	#: would spend a correlated subquery per row on a number nobody reads.
	#:
	#: **Defaulted because it was added after this model shipped** (`#345`, `#482`): an
	#: instance one release behind sends a body without it, and a required field here makes a
	#: newer client refuse that instance outright rather than read the rest of what it said.
	rank: int | None = None

	#: How well this row answered the search that selected it (`#823`), and **published for
	#: exactly ``rank``'s reason**: a client merging pages from several places has to be able
	#: to reproduce the order it asked each of them for. The browser holds tasks and documents
	#: as two collections and re-sorts them into one list, so without this it could only merge
	#: on a date — which is `#875`, where the server ranked a search and the client threw the
	#: ranking away.
	#:
	#: **Null unless the listing was ranked**, which needs both a search and a backend that can
	#: score one. Compare it; do not read meaning into the number. It is not comparable between
	#: two different searches, and it is not a property of the item — it is the score of one
	#: query, which is why it took a decision to publish rather than being obvious.
	#:
	#: **Defaulted because it was added after this model shipped** (`#345`, `#482`).
	relevance: float | None = None

	due_at: datetime.datetime | None
	due_is_all_day: bool

	#: **An instant with a flag since `#854`**, where it was a bare date called
	#: ``planned_for``. Both halves are defaulted because they are new to a model that has
	#: already shipped, which `#345` and `#482` made a rule rather than a courtesy: a client
	#: one release behind must not be refused outright for a field it has never heard of.
	starts_at: datetime.datetime | None = None
	starts_is_all_day: bool = False

	#: **When it is over** — decision `#1235`, and the far half of a span. Null on almost
	#: everything: a task has a start because somebody planned it, and an end only when it
	#: occupies a period — a booked fortnight, a code freeze, an hour with the dentist.
	#:
	#: Defaulted for ``starts_at``'s reason above (`#345`, `#482`).
	ends_at: datetime.datetime | None = None

	snoozed_until: datetime.datetime | None = None
	snoozed_is_all_day: bool = False
	timezone: str | None

	#: How this repeats, and what that means (§6.7, decision `#915`). **All defaulted**, per
	#: `#345` and `#482`: a client one release behind must not be refused outright for fields
	#: it has never heard of.
	#:
	#: The rule and its qualifiers are *stored* on the **template** and **reported on both**,
	#: so an occurrence can say how it repeats without a second call; ``occurrence_at`` and
	#: ``recurrence_template_ref`` belong to an **instance** alone. Reading which is which is
	#: what ``is_template`` answers, and it is the only thing that explains why a row with a
	#: ref appears in no listing.
	#:
	#: **Write them on whichever end is in hand.** A repeat addressed to an occurrence is
	#: addressed to its series (§6.7), because the template is in no listing and nobody
	#: navigates to one — so the field a client reads here is the field it sends back.
	recurrence_rule: str | None = None
	recurrence_text: str | None = None
	recurrence_anchor: str | None = None
	recurrence_trigger: str | None = None

	#: The rule as a sentence, **generated from what is stored rather than echoed from what was
	#: typed** — `#925`. §6.7's whole argument is that reading a repeat back in *different words*
	#: is what turns an ambiguous natural-language feature into a checkable one, and until this
	#: the only surface that could do it was one holding a copy of the grammar.
	#:
	#: **`estimate_human`'s precedent exactly**, and the same reason: a grammar rendered once, on
	#: the server, so no client needs its own copy. The browser receives a rule and an anchor and
	#: has no way to turn either into English — so without this it could either say nothing about
	#: a repeating task, which is what it did, or carry a second implementation of `describe`
	#: free to disagree with the first in silence.
	#:
	#: It carries the anchor where that is news, so *every 3 days, from when it is done* reads as
	#: one fact rather than two fields a reader has to combine.
	recurrence_description: str | None = None

	occurrence_at: datetime.datetime | None = None
	recurrence_template_ref: int | None = None
	is_template: bool = False

	#: §6.4 promises both spellings, and until 2026-07-30 only the first was here — the
	#: section, two docstrings in ``domain.durations`` and a test docstring all described a
	#: response field that no response carried. ``estimate_human`` is what a person would
	#: say, and it feeds straight back into ``estimate`` on a write: an agent that reads
	#: ``"1h 30m"`` and sends it back is understood.
	estimate_minutes: int | None
	estimate_human: str | None

	#: How long before this a reminder is wanted — `#1211`. Both spellings, for
	#: ``estimate``'s reason above: ``reminder_human`` is what a person says and feeds
	#: straight back into ``reminder`` on a write.
	#:
	#: **Defaulted, so a client can read an instance that predates it** (`#345`, `#482`).
	reminder_minutes: int | None = None
	reminder_human: str | None = None

	#: The tag names on this task, alphabetical. Batch-loaded per page like the vocabulary
	#: above and for the same reason. A tag is never an id here: a client acts on the word,
	#: applies one by writing ``#health`` in a captured line, and would have to fetch a
	#: second list to learn what any id meant.
	tags: list[str] = pydantic.Field(default_factory=list)

	completed_at: datetime.datetime | None

	#: Whether this is finished, which is ``completed_at is not None`` and is here so that
	#: nothing has to work that out again (`#1281`).
	#:
	#: **It was on a link's end and nowhere else**, so four renderings of one fact existed: the
	#: link view derived it, the terminal and the agent's ``show`` each re-derived it from
	#: ``completed_at``, and the browser asked a *task* for the field — getting ``undefined``
	#: on every row. A parent's sub-tasks therefore counted **0 of 13** with thirteen finished,
	#: and none of them was struck through, on the one surface a person is most likely to be
	#: looking at.
	#:
	#: **Derived on the server rather than left to each client**, which is the whole point: the
	#: alternative offered was for the browser to read ``completed_at`` itself, and that is a
	#: fifth copy of the rule — in the same page where the defect being fixed is two lists
	#: disagreeing about one item.
	#:
	#: **It does not tell *done* from *cancelled***, deliberately, and neither does the link
	#: end's. ``status_category`` is what answers that; this answers *is it over*.
	is_complete: bool = False

	archived_at: datetime.datetime | None
	deleted_at: datetime.datetime | None

	created_at: datetime.datetime
	updated_at: datetime.datetime

	#: When the *meaning* last changed, as against when the row did (§6.1). Reported on a
	#: document since it existed and not on a task, off the same distinction — an
	#: inconsistency rather than an absence, which is the harder kind to notice.
	content_updated_at: datetime.datetime

	#: Who made it and who last changed it (§6.1). **Ids rather than resolved names**, the same
	#: choice ``assignee_id`` makes and for ``views.Event``'s reason: resolving every actor on
	#: every page is what the compact format exists to avoid, and a client that wants a name
	#: asks once and caches it.
	#:
	#: Null where a system action wrote the row — ``domain.bootstrap`` runs before any
	#: principal exists — so null means "nobody was signed in", never "unknown".
	created_by: uuid.UUID | None
	updated_by: uuid.UUID | None

	#: The concurrency token (docs/design.md §8.9), reported so a caller can send it back.
	version: int

	def address (self) -> int:
		"""Return what a caller addresses this by — its ref (docs/design.md §6.2)."""

		return self.ref

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this task as the cells of one compact line (docs/design.md §14.10).

		Each view renders its own columns because each knows which of its fields are worth a
		line, and the alignment across a page is ``shaping.aligned``'s job. The order is the
		one §14.10 gives: address, status, priority, deadline, plan, title, tags.

		Tags and the plan cost nothing on a page that has neither: ``shaping.aligned`` drops
		a column that is empty in every row, so the common case is the line it was before
		they existed.

		**The plan is written ``→2026-08-01`` and the deadline is bare, and that asymmetry is
		the point.** Two adjacent date columns would be told apart only by position, and
		position is exactly what a dropped column takes away — a page with no plans would
		shift every later cell one place left, so an agent parsing by index would read a
		deadline as a plan on some pages and not others. A marked cell says what it is
		wherever it lands. The deadline stays bare because it is never dropped and because
		marking it would cost four characters a row on every listing ever made.

		``@assignee`` arrived in `#511`, batch-loaded onto the view the way ``#tags`` already
		was — the lookup this docstring used to say the view did not carry. It sits *after*
		the title deliberately: like the plan and the tags it marks itself with a sigil, so
		its position is not what identifies it, and putting it there means no column that
		existed before this moves on any page.

		**Both dates are rendered in the zone they were stored in** (`#773`, `#1090`). A
		day-scale value is an instant at one end of its own day, so ``.date()`` on the stored
		UTC value reports the day either side of itself for anybody not on UTC — which this
		did, on both columns, until `#1090`. Decision `#1088`: a day is a label and never
		converts.
		"""

		return (
			subroutine.domain.refs.format_ref(self.ref),
			f"[{self.status}]",
			_priority_cell(self.importance, self.urgency),
			"-" if self.due_at is None else _day_cell(self.due_at, self.timezone),
			"" if self.starts_at is None else f"→{_day_cell(self.starts_at, self.timezone)}",
			subroutine.domain.text.truncated(self.title),
			principal_named(
				self.assignee,
				is_agent=self.assignee_is_agent,
				answers_to=self.assignee_answers_to,
			),
			" ".join(f"#{name}" for name in self.tags),
		)


class Backlink(pydantic.BaseModel):
	"""One piece of prose that refers to an item.

	**The mention table has been written by every title, description, body and comment since
	M1 and read by nothing.** `domain/mentions.backlinks` had no caller and the planned
	``?include=backlinks`` was honestly refused, so *what refers to this?* - the question the
	whole table exists for - was answerable on no surface at all.

	**It names something a reader can open**, which is what makes the list worth having: a ref
	and a title, the same argument that settled a link's far end. A comment has no ref, so
	it resolves to the item it is on and says ``via`` so nobody goes looking for the sentence
	in that item's own prose.
	"""

	#: What is doing the referring, once resolved: ``task`` or ``document``.
	kind: str

	ref: int
	title: str

	#: ``"comment"`` when the sentence is in a comment rather than in the item's own prose.
	via: str | None = None

	created_at: datetime.datetime

	def address (self) -> str:
		"""Return what a caller addresses the referring item by."""

		return str(subroutine.domain.refs.format_ref(self.ref))

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this backlink as the cells of one compact line."""

		return (self.address(), self.via or "", subroutine.domain.text.truncated(self.title))


class Comment(pydantic.BaseModel):
	"""One entry in an item's record of what happened.

	No ``parent_comment_id``: comments are flat and chronological by decision, and the column
	stays in the schema as the escape hatch rather than as a field anybody can set.
	"""

	id: uuid.UUID
	body: str

	entity_type: str
	entity_id: uuid.UUID
	workspace_id: uuid.UUID
	author_id: uuid.UUID | None

	#: Who wrote it, by username — `#636`. **The one view whose whole purpose is reading what
	#: people recorded could not say who recorded it**, so a surface wanting the name had a
	#: lookup per comment, which is `#39`'s N+1 where it can least be afforded.
	#:
	#: Every neighbouring view already answers this: a task publishes ``assignee`` beside
	#: ``assignee_id``, a link's far end carries ``ref`` and ``title`` rather than an id, and
	#: :class:`Token` carries ``username`` beside ``user_id`` — *a caller may be looking at
	#: credentials they issued for somebody else, so the name is here rather than only the id*.
	#: That argument is stronger for a comment, not weaker.
	#:
	#: **Defaulted, like everything added to a response model after it shipped** (`#345`,
	#: `#482`). An instance older than this field sends no such key, and a client one commit
	#: ahead must not refuse the whole response over it.
	author: str | None = None

	deleted_at: datetime.datetime | None
	created_at: datetime.datetime
	updated_at: datetime.datetime
	version: int

	def address (self) -> str:
		"""Return what a caller addresses this by. A comment has no ref of its own."""

		return str(self.id)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this comment as the cells of one compact line.

		``reader`` is the zone the *caller* reads days in, and every ``columns`` takes it
		whether or not it uses one — because a cell rendering a moment as a day has no answer
		without it (`#1091`), and a signature that only some of them carried would let the
		next one be added without the question being asked.
		"""

		return (
			moment_day(self.created_at, reader),
			subroutine.domain.text.truncated(self.body),
		)


class SavedView(pydantic.BaseModel):
	"""A query and an arrangement, under a name.

	**Two halves, reported as two halves.** ``q`` is the whole of what is narrowed, written in
	the same search grammar a person types into a search box; ``arrangement``, ``order`` and
	``group_by`` are the whole of how it is drawn. Nothing else belongs in either half, and a
	narrowing reported as an arrangement field would hide a filter inside a display setting.

	(No item numbers here, deliberately: this class docstring is published in
	``/v1/openapi.json``, which answers with no credential, and a ref nobody outside can
	resolve is a pointer to nothing.)

	**``order`` here and in the column too**: every listing takes ``order``, so that is what a
	caller sends and reads, and the column carries the same word although the database has to
	quote it, because one name for one fact is worth more than a word left unquoted.
	"""

	id: uuid.UUID
	workspace_id: uuid.UUID

	#: The address, derived from the title. Reported because it is what a caller writes
	#: everywhere else — in a terminal, in a browser address, in a message to a colleague —
	#: and deriving it a second time on the client would be this codebase's signature defect.
	key: str
	title: str

	q: str | None
	arrangement: str
	order: str | None
	group_by: str | None

	owner_id: uuid.UUID

	#: Whose it is, by username, on :class:`Comment`'s argument one entity over: a shared view
	#: is somebody's statement about how the team's queue is read, and a list of them that
	#: could not say whose would need a lookup per row. `SR#39`'s N+1, through a renderer.
	owner: str | None = None

	#: Whether the workspace can see it. **Mine by default, shared on purpose**, so this is
	#: the field that says which of the two a view is, and it is false unless somebody said.
	shared: bool

	#: Whether its query names whoever reads it - ``assignee:me`` - so each reader it is
	#: shared with sees their own work rather than its owner's. Derived from ``q`` and never
	#: sent: a shared view saying *me* is allowed, and this is what says so where it is listed.
	about_the_reader: bool = False

	#: **What its reader may do with it** (`SR#4577`, decision `#4532`): ``change``, ``share``,
	#: ``unshare`` and ``forget``, those this reader may, asked of the checks each act makes, so a
	#: client offers exactly what the instance allows and re-derives nothing. Defaulted, because this
	#: model is not new (`#345`).
	may: list[str] = pydantic.Field(default_factory=list)

	created_at: datetime.datetime
	updated_at: datetime.datetime
	version: int

	def address (self) -> str:
		"""Return what a caller addresses this by: its name, never its id."""

		return self.key

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this view as the cells of one compact line.

		**The query is truncated and the arrangement is not.** A ``q`` is as long as somebody
		typed and is the cell that would push everything off a line; an arrangement is one of
		three words. ``reader`` is taken and unused, as every ``columns`` takes it.
		"""

		return (
			self.key,
			self.arrangement,
			subroutine.domain.text.truncated(self.q or ""),
			self.owner or "",
			("shared, each reader's own" if self.about_the_reader else "shared")
			if self.shared
			else "",
		)


def saved_view_seen (
	row: subroutine.db.models.saved.SavedView,
	*,
	may: typing.Sequence[str],
	owner: str | None = None,
) -> SavedView:
	"""Render one saved view.

	``owner`` is passed rather than read off ``row.owner`` because a listing resolves every
	name in one query and a single read resolves one — and a relationship load here would be
	`SR#39`'s N+1 arriving through the renderer, which is the door it has come through before.
	``may`` is :func:`subroutine.domain.saved.may` for whoever reads it, and required, so no
	renderer can leave a reader offered nothing - or everything.
	"""

	return SavedView(
		id=row.id,
		workspace_id=row.workspace_id,
		key=row.key,
		title=row.title,
		q=row.q,
		arrangement=row.arrangement,
		order=row.order,
		group_by=row.group_by,
		owner_id=row.owner_id,
		owner=owner,
		shared=row.shared,
		about_the_reader=subroutine.domain.grammar.names_the_reader(row.q, entity="task"),
		may=list(may),
		created_at=row.created_at,
		updated_at=row.updated_at,
		version=row.version,
	)


class Event(pydantic.BaseModel):
	"""One thing that happened, as the history and the change feed both report it.

	**Addressed by ``seq``, not by ``id``.** The sequence number is the primary key, and it
	is the only field a client can order or resume on; the UUID is carried because every
	other entity here has one and a client keying a local cache by id should not have to
	special-case this table.

	``changes`` is whatever the service that recorded it chose to say - ``{"status": {"from":
	…, "to": …}}`` and similar. Deliberately untyped: the shape belongs to the action, a new
	action adds its own without a migration or a schema change here, and a client reads it
	after switching on ``action``.

	**Both actor fields, and both nullable.** A system action has no user and a
	session-authenticated one has no token; recording which is which is what makes an audit
	trail worth reading. Ids rather than names - an unrequested relation is
	an id, and resolving every actor on every page is what the compact format exists to avoid.

	``subject_*`` is what the event happened *on* when that differs from the entity, and it is
	null for almost everything. A comment's event names the comment and is reported in the
	commented-on item's history, so a client rendering that history needs the subject to tell
	"somebody edited this task" from "somebody commented on it" without a second call.
	"""

	seq: int
	id: uuid.UUID

	entity_type: str
	entity_id: uuid.UUID
	workspace_id: uuid.UUID

	#: How the item this event is *about* is named to a reader — its ref and its title. The
	#: subject's when there is one, the entity's otherwise, so a comment reports the item
	#: somebody wrote on rather than the comment row, which has neither.
	#:
	#: **Both null where there is nothing to name**: a workspace, an item outside the three that
	#: carry titles. `item_ref` is null for a project too, which addresses itself by key and
	#: never had one (§6.2).
	#:
	#: **A link event names its *source*, and this used to say it named nothing** (`#783`). That
	#: was true when written and stopped being true with `#252`, which gave link events a
	#: `subject_id` so the change feed could scope them — so a link reports the item it hangs
	#: off, exactly as a comment reports the item it was written on. A client watching one item
	#: therefore sees a link created **from** it and not one created **to** it, although the
	#: backlink appears on both ends; a client that needs both must re-read on any link event.
	#: Published as this model's OpenAPI description, so it is a statement to every caller.
	#:
	#: Here rather than left to each client because the alternative is every client resolving
	#: the same ids again — a CLI, an agent and a browser writing three answers to one
	#: question, which is the divergence this module sits outside `api/` to prevent.
	item_ref: int | None = None
	item_title: str | None = None

	subject_type: str | None
	subject_id: uuid.UUID | None

	action: str
	changes: dict[str, typing.Any] | None

	actor_user_id: uuid.UUID | None
	actor_token_id: uuid.UUID | None

	#: Which door the request came in through — `SR#1415`, decision `SR#1426`. One of ``mcp``,
	#: ``api``, ``browser``, ``feed`` or ``local``.
	#:
	#: **The one identity fact on this row that nobody asserted.** The two above it are things
	#: somebody chose: an account, and a credential whose name a human typed once. This is what
	#: we observed about where the request arrived, which is what an audit can lean on when the
	#: other two are disputed.
	#:
	#: **Reported here rather than held back, and the reason is the line above it.** This model
	#: already publishes which *credential* was presented, and naming a specific credential says
	#: strictly more about a colleague than naming a door does. Who may see an event at all is
	#: `scoping.visible_events`, unchanged.
	#:
	#: **Null is *nobody said*, not *unknown*, and not ``local``.** A system write — seeding, a
	#: migration's data fix, ``subroutine init`` — has no principal; so does an event recorded
	#: before this shipped. ``local`` is the positive claim that somebody was at the machine
	#: holding the database file, which is §12.1a's most privileged path.
	actor_interface: str | None = None

	created_at: datetime.datetime

	def address (self) -> str:
		"""Return what a caller addresses this by — its sequence number."""

		return str(self.seq)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this event as the cells of one compact line, dated where the caller is."""

		return (
			str(self.seq),
			moment_day(self.created_at, reader),
			self.action,
			self.entity_type,
		)


class Change(pydantic.BaseModel):
	"""One field moving, said in words a person reads.

	**The column is kept beside the phrase, deliberately.** ``field`` is what a program matches
	on and ``said`` is what a person reads; dropping the first would make this the one place a
	caller cannot tell *the deadline* from *when it starts* without parsing English, and
	dropping the second is the defect this exists to fix.
	"""

	#: The column that moved, exactly as `Event.changes` keys it.
	field: str

	#: What that column means, from the map every surface already renders changes through.
	said: str

	#: What it moved from and to, named where the value is an id and rendered plainly where it
	#: is not.
	#:
	#: **Null means *empty*, and an unresolvable id is null too.** A UUID in a journal is
	#: noise a reader has to learn to skip, and the phrase alone — *changed repeats* — is both
	#: shorter and honest. `#1430` records that choice; the guard is that no entry ever renders
	#: an identifier.
	before: str | None = None
	after: str | None = None

	#: What an empty side reads as: *never* for a date or a repeat, *nobody* for a person, and
	#: *nothing* otherwise — decision `#2823`. Defaulted, so an instance that predates it still
	#: answers with the word every empty side used to be.
	empty: str = "nothing"

	#: Whether a side is a name somebody chose — a status, a type, a project or a workspace — and
	#: so written in quotes, because such a name can contain " to " (decision `#2823`). A title
	#: is not among them: a change to one arrives with no value, and says only that it changed.
	quoted: bool = False

	#: Whether both sides are days, as ``2026-09-18``, or a day and a time, as
	#: ``2026-09-18T17:00`` — **already in the item's own zone**, so a surface writes the text
	#: in its own style and never converts it (decision `#1088`: a day is a label). ISO is what
	#: an agent is sent; the terminal and the browser write it as a person reads a date.
	dated: bool = False


class JournalEntry(pydantic.BaseModel):
	"""One thing that happened, with who did it and what they said.

	**The audit log's row is unchanged and this is a second reading of it.**
	:class:`Event` answers *what changed* and is what a client polling should read; this answers
	*what happened*, which needs three joins the feed deliberately does not carry: the comment's
	body, the actor's name, and the values inside ``changes``.
	"""

	#: The same sequence number the audit log uses, so the two readings can be lined up.
	seq: int
	id: uuid.UUID

	#: Which item this is about, as `Event` names it.
	item_ref: int | None = None
	item_title: str | None = None

	#: What kind of item it is and where it is filed — `#2727`. The type is the workspace's key,
	#: ``bug`` or ``decision``, as a row reports ``type``; the place is the whole address inside
	#: the workspace, as a row reports ``project_path``, and a project's own entry names that
	#: project. **Both are what is true now**, like the title beside them: an entry for a task
	#: filed last week and moved since names where it is, and the move is its own entry.
	#:
	#: **Null where there is nothing to name**, as ``item_ref`` is. The place is null too where
	#: this reader may not see the project, which cannot happen for an item they may read.
	item_type: str | None = None
	item_project_path: str | None = None

	#: Who did it, through `principal_named` — so an agent reads here exactly as it reads on a
	#: row: `@claude-super (agent, @si)`. **Null where the instance itself acted**, which is a
	#: real state and not a failure to look: `event.actor_user_id` is nullable precisely so a
	#: system action can say it had no person behind it.
	actor: str | None = None

	#: Which door it came in through — ``browser``, ``api``, ``mcp``, ``feed`` or ``local`` —
	#: exactly as `Event` reports it, and null where nobody said (`#2727`).
	#:
	#: **The door and never the credential's title** (Simon, 2026-09-16). A title is typed by
	#: whoever made the credential and says something about a colleague's own setup; the door
	#: is what the instance observed about where the request arrived, and it is what a person
	#: reading along wants — *through the browser*, *by an agent's tools*.
	actor_interface: str | None = None

	#: What kind of thing happened — `created`, `updated`, `claimed`. The feed's own word.
	action: str
	entity_type: str

	#: How what was written opens, where this entry is somebody writing something — on one line,
	#: at most `journal.OPENING` characters, and ended at a word unless that would keep fewer than
	#: a third of them (`#2728`, `#2852`, `#2892`). **Null for every other kind of entry, and null
	#: for a comment that has since been deleted**: deletion is soft, so the body is still in the
	#: table, and showing it would make the journal the one surface where a retracted paragraph
	#: is still readable.
	said: str | None = None

	#: Whether ``said`` is only the opening. **A field rather than an ellipsis**, so a program
	#: never parses the text to learn there is more; the item's own comments carry the rest.
	said_truncated: bool = False

	#: What moved, in words. Empty where nothing did — a claim, a comment, a link.
	#:
	#: **A change to a text says only that it changed** (`#2728`, `#2853`): a title, a description
	#: or a body has no before and no after here, whatever kind of thing it belongs to, and the
	#: audit log keeps both whole.
	changed: list[Change] = pydantic.Field(default_factory=list)

	created_at: datetime.datetime

	def address (self) -> str:
		"""Return what a caller addresses this by — its sequence number."""

		return str(self.seq)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this entry as the cells of one compact line, dated where the caller is."""

		return (
			str(self.seq),
			moment_day(self.created_at, reader),
			self.actor or "",
			self.action,
			"" if self.item_ref is None else f"#{self.item_ref}",
		)


class Changes(Collection[Event]):
	"""The change feed, and which kinds of thing it is able to tell you about.

	**Stated positively, and always**, which is Simon's refinement of 2026-08-22 on the
	obvious alternative. Naming what was *left out* would need the reader to know which kinds
	exist before the omission means anything, and would say nothing at all to a caller who is
	not narrowed. *This feed covers tasks and documents* is a complete sentence either way.

	**It exists because a feed is not a listing of one kind.** A credential narrowed away from
	one of the three used to be refused the whole feed, because each kind enforces its own read
	scope - so an agent whose skill tells it to *ask what changed first* failed on its first
	call rather than degrading to the two thirds it could see.

	``covers`` is a subset of ``scoping.readable_event_kinds``' vocabulary, in a stable order.
	Workspace-level events are not listed: they are narrowed by membership rather than by a
	read verb, so they are carried for everyone and naming them would imply they could be
	withheld.
	"""

	covers: list[str]


class Journal(Collection[JournalEntry]):
	"""What happened over a period, joined.

	**It carries `covers` for the same reason the feed does.** A journal reads the
	same store through the same scoping, so a credential narrowed away from a kind gets a
	journal of what it may read - and without this, *nothing happened on Friday* and *I am not
	shown that* are the same sentence. Said positively and always, per Simon's decision of
	2026-08-22.

	**Declared here rather than beside `JournalEntry`, and that is not tidiness.** pydantic's
	mypy plugin crashes on `Collection[JournalEntry]` when the item model is the class
	immediately above it - *unresolved placeholder type*, because the generic base is
	serialised before the plugin has finished the model it names. Anything in between is
	enough. `Changes` never met it only because `Event` is four hundred lines further up.
	"""

	covers: list[str]


class Beneath(pydantic.BaseModel):
	"""One item in a dependency walk, and how far under the item asked about it sits.

	**Flat with a ``depth``, not nested.** A nested model would need a recursive type on the
	wire and a recursive renderer on three surfaces to say the same thing; a flat list in
	reading order is a loop everywhere, and the indentation is a multiplication.

	The rows are what has to happen *first*: what blocks an item, and for a milestone what it
	includes as well, since both have to happen before it is reached.
	"""

	depth: int
	item: LinkEnd

	#: Why this row's own prerequisites are not drawn under it, or ``None`` when they are.
	#:
	#: ``"deeper"`` means the walk hit its depth limit; ``"again"`` means this item is drawn
	#: somewhere above and its subtree is not repeated. **Said rather than left out**, because a
	#: tree silently truncated answers *is this the order I meant* with a yes it has not earned.
	stopped: str | None = None


class Link(pydantic.BaseModel):
	"""One link, seen from the item that was asked about.

	A link is one stored row displayed from both ends, so ``label`` arrives already the right
	way round: "Blocks" from one end and "Blocked by" from the other, off the same row. A
	client that had to invert it would be a second place the inverse could be got wrong.
	"""

	id: uuid.UUID
	link_type: str

	#: What that type *is*, so a reader can decide what the link means without knowing what this
	#: workspace calls it — decision `#1157`. Three surfaces counted blockers by comparing
	#: ``link_type`` to the literal ``blocks``, and `#1156` measured what that costs.
	#:
	#: **Defaulted, because this model is not new** (`#345`, and `#1155` is the last time that
	#: was learned the expensive way): an instance one release behind sends a link without it,
	#: and a required field would make a newer client refuse the whole instance.
	#:
	#: **``None`` rather than ``""``, and that is the whole of `#1168`.** Being defaulted is not
	#: enough on a field somebody *branches* on. An absent category read as the empty string is
	#: read as *not gating*, so against a 0.7.6 instance every blocker count silently went to
	#: zero — held work reported as free to start. ``None`` says *this instance did not say*,
	#: which is a thing :meth:`_read_the_key_when_the_server_did_not_say` can answer and the
	#: empty string is not.
	link_category: str | None = None

	label: str
	direction: str

	#: **`{"visible": false}` where the reader cannot see what is at the other end** (`SR#4575`,
	#: decision `#4521`), in place of leaving the link out.
	other: LinkEnd | Unseen

	#: **When it was made and who made it** (`#4051`), as a task and a document report their own.
	#: Stored on every link since the first and reported by nothing, so who joined two items, and
	#: when, reached no reader and no export (decision `#4049`). ``created_by`` is an id, for
	#: ``Task.created_by``'s reason, and ``None`` where a system action made the link.
	#:
	#: **Both defaulted, because this model is not new** (`#345`): an instance one release behind
	#: sends a link without them, and a required field would make a newer client refuse it.
	created_at: datetime.datetime | None = None
	created_by: uuid.UUID | None = None

	@pydantic.model_validator(mode="after")
	def _read_the_key_when_the_server_did_not_say (self) -> "Link":
		"""Fill the category from the key when the answer came from before there were any.

		**Here rather than on the three surfaces that branch on it** (`#1168`, Simon's call).
		The alternative was a fallback at each consumer, which puts the ``blocks`` literal back
		on the terminal, the agent surface and the browser — the three copies `#1157` spent a
		commit removing and `#1156` was filed about.

		It runs on every ``Link``, and is a no-op for all but one caller: the local client and
		the API both build this from a NOT NULL column, so the value is already there. Only an
		HTTP client parsing an older instance's answer arrives with nothing.

		A key this program does not recognise is left as ``None``. That is honest — a relation
		somebody added by hand on an instance that had no categories cannot be classified from
		here — and it is what the pre-category rule did with it too.
		"""

		if self.link_category is None:
			said = subroutine.domain.links.BEFORE_CATEGORIES.get(self.link_type)

			if said is not None:
				# `object.__setattr__` is not needed — this model is not frozen — but assigning
				# inside an `after` validator re-runs validation unless assignment validation is
				# off, which it is. Checked rather than assumed: `model_config` sets no
				# `validate_assignment`, so pydantic's default of False applies.
				self.link_category = said

		return self

	def address (self) -> str:
		"""Return what a caller addresses this by. A link has no ref of its own."""

		return str(self.id)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this link as the cells of one compact line."""

		if isinstance(self.other, Unseen):
			return (self.label, "", subroutine.domain.scoping.UNSEEN)

		return (
			self.label,
			subroutine.domain.refs.format_ref(self.other.ref),
			subroutine.domain.text.truncated(self.other.title),
		)


class Governing(pydantic.BaseModel):
	"""A document in force that a typed link says binds this item.

	``subroutine://conventions`` narrowed to one item: that resource says what binds anybody
	working in this workspace, and this says what binds whoever picks *this* up.

	**Titles and refs, never bodies**, which is what makes it affordable. A document's title
	states its conclusion, so the list is readable on its own and a reader
	fetches only the one they need - a reading list that inlined its reading would be the cost
	it exists to remove.
	"""

	#: How it was said — ``documents`` is *this decision settles that work*, ``derives_from``
	#: is *this work comes out of that specification*. Two different sentences, and a reader
	#: deciding what to read first is served by knowing which one they have.
	link_type: str
	document: LinkEnd

	#: Which ancestor's link said so, and null where this item's own did - `#1354`. A rule
	#: whose source a reader cannot see is a rule they cannot go and argue with, and *this
	#: was decided for this task* and *this was decided for the milestone it is part of* are
	#: two different sentences. Null is the commoner answer and says the item's own link.
	inherited_from: LinkEnd | None = None

	def address (self) -> str:
		"""Return what a caller addresses this by."""

		return subroutine.domain.refs.format_ref(self.document.ref)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this as the cells of one compact line."""

		# **A fourth cell that is usually empty, and §12.2a is why that is free**: a column
		# empty on every row is dropped by `shaping.aligned`, so an item whose rules are all
		# its own renders exactly the three cells it always did.
		return (
			subroutine.domain.refs.format_ref(self.document.ref),
			self.document.type_label or self.document.type or "",
			subroutine.domain.text.truncated(self.document.title),
			(
				""
				if self.inherited_from is None
				else f"from {subroutine.domain.refs.format_ref(self.inherited_from.ref)}"
			),
		)


class Proposal(pydantic.BaseModel):
	"""A link the writing already implies and nobody has confirmed.

	**Deliberately not a :class:`Link`.** It carries no ``id`` because there is no row, and a
	client that could not tell the two apart would report a suggestion as a fact. What it is
	instead is an *offer*: everything needed to make the link, plus the evidence, so that a
	person or an agent can judge it rather than accept it.

	``because`` is the half that makes it judgeable. A citation in prose is written the same
	way whether it means *this follows that decision* or *this contradicts it*, so a proposal
	that could only be accepted or ignored would be asking for a rubber stamp.
	"""

	link_type: str
	label: str
	direction: str
	other: LinkEnd
	because: str

	def address (self) -> str:
		"""Return what a caller addresses this by. There is nothing to address until it exists."""

		return subroutine.domain.refs.format_ref(self.other.ref)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this proposal as the cells of one compact line."""

		return (
			subroutine.domain.refs.format_ref(self.other.ref),
			subroutine.domain.text.truncated(self.other.title),
			self.because,
		)

	def confirmed_as (self, near: int) -> tuple[int, int]:
		"""Return the two refs a confirming link takes, the governing end first.

		**The order is the whole of it, and a fixed one was `SR#1609`.** Both surfaces wrote
		the command as *the other end, then this one*, which is right only while the far end
		is the governing document. Standing **on** that document — reading a specification
		and being shown the work that cites it — the same order proposes that the work
		documents the specification, and confirming it writes exactly that.

		**Two different questions are spelled with the same two words, and that is why this
		was written wrongly.** ``direction`` says *which end governs*; the citation direction
		underneath ``because`` says *whose prose did the naming*. They are opposite ends in
		the ordinary case — a task cites the specification that governs it — so a command
		built from either one agrees with the other until somebody reads from the document.

		**Here rather than in the two renderers**, because a swap written twice is two copies
		of one rule, and the terminal and the tools an agent holds would come to disagree
		about an edge neither can see is backwards: *Read first* renders a governing link the
		same way whichever direction it runs.
		"""

		# Compared against the literal rather than a shared constant, deliberately. The same
		# word means the other thing a few lines from where this value is set, so a name
		# spanning both would assert they are one concept.
		if self.direction == "outgoing":
			return (near, self.other.ref)

		return (self.other.ref, near)


class Verification(pydantic.BaseModel):
	"""What was checked against a task, and which tree it was checked on.

	**A record, not a proof.** An agent can post an exit code of zero without having run
	anything, so what this is worth is being durable, attributable and invalidatable - never
	*verified work*. That sentence is settled and nothing built on this model may soften it.

	``is_stale`` is deliberately absent: it is derived from the tree the *reader* is standing
	on, which is not on this row and is not on the instance either. What is published is
	``tree_hash``, and the comparison belongs to whoever has a checkout.
	"""

	id: uuid.UUID
	task_ref: int
	passed: bool
	summary: str | None
	output_excerpt: str | None
	ran_at: datetime.datetime

	#: Null where the record was made from a machine with no checkout, which §1.4 requires to
	#: be possible. Such a record cannot expire, and saying nothing is a different answer from
	#: saying it is current.
	tree_hash: str | None
	commit_sha: str | None

	#: Who recorded it, by name. The whole value of the record is that it is attributable, and
	#: a uuid is attributable to somebody who can make a second request.
	recorded_by: str | None

	created_at: datetime.datetime

	def address (self) -> str:
		"""Return what a caller addresses this by."""

		return str(self.id)

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this record as the cells of one compact line."""

		return (
			"passed" if self.passed else "failed",
			moment_day(self.ran_at, reader),
			subroutine.domain.text.truncated(self.summary or ""),
		)


class Workspace(pydantic.BaseModel):
	"""A workspace as the API reports it.

	Richer than :class:`WorkspaceRef`, which is the two-field form embedded in other responses.
	This is what ``/v1/workspaces`` returns, and the difference is that a caller reading *this*
	is administering the workspace rather than resolving an address through it.

	``next_ref_number`` is deliberately absent. It is the counter behind the ref sequence, and
	publishing it would invite a client to predict the next ref - which is exactly the guess that
	breaks the moment two writes race.
	"""

	id: uuid.UUID
	slug: str
	title: str
	description: str | None

	#: Null means "not stated", which lets the instance's zone show through (§12.3). It is not
	#: a missing value to be helpfully defaulted.
	timezone: str | None

	#: The project this workspace has prioritised, as its address — see
	#: :class:`WorkspaceRef`, where the same field is documented and where most readers meet it.
	#: Settable through ``PATCH /v1/workspaces``, which is the point: the state belongs to the
	#: workspace, so this is the model that both reports and accepts it.
	#:
	#: **Defaulted** (`#345`, `#482`).
	prioritised_project: str | None = None

	settings: dict[str, typing.Any]

	deleted_at: datetime.datetime | None
	created_at: datetime.datetime
	updated_at: datetime.datetime
	version: int

	def address (self) -> str:
		"""Return what a caller addresses this by — its short name (docs/design.md §13.7)."""

		return self.slug

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this workspace as the cells of one compact line."""

		return (
			self.slug,
			self.timezone or "-",
			subroutine.domain.text.truncated(self.title),
		)


class User(pydantic.BaseModel):
	"""An account as the API reports it.

	**No email address, deliberately.** Everything here is an *identifier* or a fact about what
	the account can do, both of which somebody adding a colleague to a workspace needs. An email
	is personal data, it is needed for none of that, and a directory that hands one to every
	authenticated caller is a directory that leaks by default rather than on purpose. Decision
	The privacy line is the one being followed: identifiers are unique and public, content is
	neither.

	``is_service_account`` is reported because it changes what a name *means*. A list mixing
	people and agents with nothing to tell them apart is one where somebody eventually adds the
	robot to the stand-up.
	"""

	id: uuid.UUID
	username: str
	display_name: str | None

	#: **Null, with every field below but ``answers_to``, on an account the reader cannot read**
	#: (`SR#5103`, decision `#5097`): a project's members listing names such a holder by id and
	#: username, and an agent with who it answers to, which section 7.3a always shows.
	is_service_account: bool | None
	is_superuser: bool | None
	is_active: bool | None

	#: Who answers for this agent (decision `#473`). Null on a person, who answers for
	#: themselves. **Null on a service account means nobody does**, which is a state the
	#: instance refuses to act on rather than a value still to be filled in.
	#:
	#: Defaulted for `#345`'s reason: added after this model shipped, so an older instance's
	#: body must still parse.
	responsible_user_id: uuid.UUID | None = None

	#: The **name** of the person accountable for this agent, resolved from the chain (`#1420`).
	#:
	#: `responsible_user_id` above is one link; this is the end of the walk, so an agent
	#: answerable to an agent still reports the *person*. Null on a person, who answers for
	#: themselves, and null on an agent whose chain does not reach one.
	#:
	#: **Enrichment rather than a second representation**, exactly as `Task.assignee` sits
	#: beside `assignee_id`: an id makes every surface resolve a UUID before it can print
	#: anything, which is review dimension 4's second call multiplied by the page.
	#:
	#: **Defaulted for `#345`'s reason**, like the field above it.
	answers_to: str | None = None

	#: **The first link of that chain, by name** (`#2789`): the account this one was created by,
	#: and whom an agent hands a question to when nobody assigned the work (decision `#2700`
	#: §3). ``answers_to`` above is the last link, and for a sub-agent the two differ. Null on a
	#: person. Defaulted for `#345`'s reason, like the fields above it.
	account_parent: str | None = None

	#: Null means "not stated", so the workspace's zone and then the instance's show through
	#: (§12.3). It is not a missing value to be helpfully defaulted.
	timezone: str | None

	created_at: datetime.datetime | None

	def address (self) -> str:
		"""Return what a caller addresses this by — the username."""

		return self.username

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this account as the cells of one compact line.

		**"instance admin", not "admin"** (`#204`). ``admin`` is also the key of a workspace
		role, and ``user list`` and ``user list --workspace acme`` print their answers in the
		same column position two commands apart — so the same person read as ``admin`` in one
		and ``owner`` in the other, where the first word named a role she does not hold and the
		second could legitimately have printed it. Being a superuser is an *instance* fact and
		saying so collides with nothing.
		"""

		return (
			self.username,
			"agent" if self.is_service_account else "person",
			"instance admin" if self.is_superuser else "",
			"" if self.is_active else "inactive",
			self.display_name or "",
		)


class Caller(pydantic.BaseModel):
	"""The account somebody is acting as, told to that somebody.

	**Not :class:`User`, and it was written as a subclass of one first.** The privacy
	line is where the two part: an email is personal data that no caller needs a colleague's,
	and everybody is entitled to their own - so this carries one and a directory entry does
	not. What a directory carries and this does not is ``is_active`` and ``created_at``, facts
	about an account *as an administrator sees it* rather than about the authority being
	exercised.

	Inheriting looked tidier and was wrong for a reason worth keeping: it would have added two
	required fields to a response that has been shipping without them, so a client built from
	this tree could not read ``/v1/me`` from a server one release behind - and the failure it
	produced said the server was "not a Subroutine instance". Found by running the command
	against the live instance, which is a release behind, in the first minute of its existence.
	"""

	id: uuid.UUID
	username: str
	display_name: str | None

	#: Null when the account has none. Reported only about oneself.
	email: str | None

	#: Null means "not stated", so an agent's account parent's zone shows through, and then
	#: the workspace's and the instance's (§12.3, `#2974`).
	timezone: str | None

	is_superuser: bool
	is_service_account: bool

	#: **Whom an agent hands a question to when nobody assigned the work** (decision `#2700` §3,
	#: `#2789`): the account it was created by, by name. Null on a person, who answers for
	#: themselves. Defaulted, like everything added here after this model shipped (`#345`).
	account_parent: str | None = None

	#: The person at the end of the chain, as :attr:`User.answers_to` reports it about anybody -
	#: here about oneself, so a sub-agent can see both links. Defaulted for `#345`'s reason.
	answers_to: str | None = None

	#: When this account last **signed in** - a sign-in link redeemed into a browser session
	#: (`#526`). Null means never, which on a service account is the ordinary state, since an agent
	#: presents a token. **Told to the account itself here and to an administrator of accounts by
	#: :class:`SignIn`** (`SR#5111`, decision `#5097`), and on no account a colleague reads: it says
	#: how often somebody uses the browser. Defaulted for `#345`'s reason.
	last_login_at: datetime.datetime | None = None


class SignIn(pydantic.BaseModel):
	"""When one account last signed in, as somebody who administers accounts reads it.

	A sign-in is a sign-in link opened in a browser. It is not on the account a colleague reads,
	since it says how often somebody uses the browser: the account reads its own on ``GET /v1/me``.
	"""

	username: str

	#: Null means never, which is the ordinary answer for an agent: it presents a token and never
	#: signs in, and a token's ``last_used_at`` says when that was last used.
	last_login_at: datetime.datetime | None


class Credential(pydantic.BaseModel):
	"""The credential a caller presented, and how far it narrows their authority.

	**Not :class:`Token`, which answers a different question.** That one describes a credential
	in an inventory - whose it is, whether it still works, when it was revoked - and every one
	of those facts is settled here by the fact that this request was answered at all. What is
	left is the part a caller acts on: what it lets them do.

	Never the secret, and never anything from which one could be rebuilt: ``prefix`` is the
	public half a token is looked up by and is safe to quote in a log.
	"""

	kind: str
	id: uuid.UUID
	title: str
	prefix: str

	#: Empty means **no narrowing**, not "no permissions" (docs/design.md §7.3).
	scopes: list[str]

	#: Null means every project, for the same reason.
	project_scope: list[str] | None

	#: The same restriction, with each id resolved to the key a person types — `#216`. Null
	#: alongside ``project_scope``, and never a *narrower* list than it: an id resolving to
	#: nothing visible is passed through as it was stored, because a credential's reported
	#: reach must not be smaller than its real one. Resolved by the instance rather than left
	#: to the caller, since a client would otherwise pay a second call to read back what it
	#: has just set (§13.1) — and one of the two transports has no endpoint to ask.
	#:
	#: **Defaulted, because this model reads a response from a server that may be older**
	#: (`#345`). Every instance sends it; the default is what lets a client one commit ahead
	#: still parse an instance one commit behind, which is the ordinary state of a fleet with
	#: more than one machine in it. Sending null and omitting it mean the same thing here, and
	#: a caller that wants certainty reads ``project_scope``, which has always been sent.
	project_scope_keys: list[str] | None = None

	#: Where it may *change* things, within that reach — item `#371`. Null means its whole
	#: reach, which for a restricted credential is **not** everywhere: a caller reading this
	#: as "unrestricted" would report a bounded agent as unbounded.
	#:
	#: **Defaulted**, so a client can read a response from an instance that predates the field
	#: (`#345`).
	project_write_scope: list[str] | None = None

	#: The same, with each id resolved to the key a person types. Null alongside
	#: ``project_write_scope``, and never a narrower list than it, for ``project_scope_keys``'
	#: reason.
	project_write_scope_keys: list[str] | None = None

	#: Set when the credential may only be used in one workspace.
	workspace_id: uuid.UUID | None

	#: Whether this credential restricts its owner at all. Spelled out so that reading
	#: ``scopes: []`` the wrong way round is not the only thing standing between an agent and a
	#: wrong conclusion.
	narrows: bool

	expires_at: datetime.datetime | None
	last_used_at: datetime.datetime | None

	#: **Whether this session only reads** (`SR#5126`, decision `#5097`): it came through a
	#: connection configured read-only, so the instance refuses it every change whatever the
	#: credential holds, and the instance permissions listed beside it are what it reads with. An
	#: agent behind such a connection learned it only from its refusals. **Defaulted** for `#345`'s
	#: reason.
	read_only: bool = False


class WorkspaceOnInstance(pydantic.BaseModel):
	"""One workspace as the installation sees it - what exists, rather than what is in it.

	**Deliberately thinner than :class:`Workspace`**, which carries settings and the project a
	workspace has prioritised. Those are facts from inside, and the caller here may not be a
	member: this answers *what is on this installation* and nothing more. Reading a workspace's
	contents still needs membership, and `joined` is what says whether the reader has it.
	"""

	id: uuid.UUID
	slug: str
	title: str
	created_at: datetime.datetime

	#: How many people can reach it. A count rather than the roster, because who belongs to a
	#: workspace is a question that workspace's own members answer.
	members: int

	#: Whether the caller asking is one of them. The whole reason this listing exists is that
	#: a workspace somebody is not in was indistinguishable from one that does not exist.
	joined: bool

	def address (self) -> str:
		"""Return what a caller addresses this by — its short name."""

		return self.slug

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return one workspace as the cells of one compact line."""

		return (
			self.slug,
			self.title,
			str(self.members),
			"" if self.joined else "not a member",
		)


class WorkspaceAccess(WorkspaceRef):
	"""One workspace a caller can reach, and what they may actually do in it.

	:class:`WorkspaceRef` is how a client *addresses* a workspace; this adds what the caller
	may do once they are there. Extending it rather than repeating three fields keeps a slug
	meaning one thing in both.
	"""

	#: Null means "not stated", so the instance's own zone shows through (§12.3).
	timezone: str | None

	#: What this workspace is for, in a sentence — `#1601`. Bounded by
	#: :data:`subroutine.domain.text.MAX_DESCRIPTION_LENGTH`, so a caller in five workspaces
	#: knows the worst case of asking.
	#:
	#: **Here rather than on :class:`WorkspaceRef`**, which is how a client *addresses* a
	#: workspace and is what ``GET /v1/meta`` carries — the response every client fetches
	#: first. *Which slug do I type* and *what is this place for* are different questions and
	#: only the second wants prose.
	#:
	#: **Defaulted, like everything added to a response model after it shipped** (`#345`,
	#: `#482`). An instance older than this field sends no such key and must keep working.
	description: str | None = None

	#: The role held here, before the credential narrowed anything.
	role: str | None

	#: What they may actually do, after every narrowing in §7.3 has been applied. **This is
	#: the field to act on**; the others explain how it came out this way.
	permissions: list[str]

	narrowed_by_credential: bool


class PublishedRelease(pydantic.BaseModel):
	"""One release, as the published record lists it.

	``schema_revision`` rather than the record's own ``schema``, which is the name
	:class:`Me` already gives the same fact and which a pydantic model cannot take as a field.
	"""

	version: str
	schema_revision: str
	date: str


class ReleaseNews(pydantic.BaseModel):
	"""What this instance has found out about releases, so a client asks nothing itself.

	**Four answers, and three of them used to be one null.** An operator who has not agreed to
	ask, an instance that has agreed and not yet asked, and a check that could not be made each
	leave nothing to report - and a shape that flattened them would let *we could not check*
	read as *you are up to date*, which the terminal's own check already refuses to say. So
	``checking`` says whether anybody agreed, ``asked_at`` whether a check has run, and
	``failure`` whether it answered.

	**The whole list rather than a verdict**, because the verdict differs by reader. Only the
	instance knows whether *it* is behind, but only a client knows which program and plugin it is
	running, and the record is the order that *how far behind* is counted in - so each surface
	works out its own standing from one list the instance fetched on everybody's behalf.
	"""

	#: Whether this instance's operator has agreed to ask, with ``[releases] check``.
	checking: bool

	#: When the answer below was asked for. Null before the first check has finished.
	asked_at: datetime.datetime | None = None

	#: Why the latest check could not be made, when it could not. Null when it could.
	failure: str | None = None

	#: The published releases, newest first, as the most recent check that answered found
	#: them. Empty until one has - **and kept through a check that fails** (`#2891`), because a
	#: failure says nothing about what was published, only that this instance could not ask.
	releases: list[PublishedRelease] = pydantic.Field(default_factory=list)

	#: Each plugin's current version, by the name of its directory. Empty unless a check has
	#: answered, and empty from a record published before plugins were recorded in it.
	plugins: dict[str, str] = pydantic.Field(default_factory=dict)


def release_news (watch: subroutine.releases.Watch | None) -> ReleaseNews:
	"""Render what a watch has heard, or that nobody agreed to ask — `#2223`.

	Reads only what the watch already holds, so publishing it makes no request: the check itself
	happens once a day in the background of somebody's request, and every client then learns the
	answer from here.
	"""

	if watch is None:
		return ReleaseNews(checking=False)

	heard = watch.latest

	if heard is None:
		return ReleaseNews(checking=True)

	# **What was published is the last record heard, even when the latest check failed**
	# (`#2891`). A failure used to replace it, so for a day the browser's notice vanished and
	# `whoami` said only that a check had failed - about an instance an earlier check had found
	# behind.
	record = heard.record or (watch.kept.record if watch.kept is not None else None)

	return ReleaseNews(
		checking=True,
		asked_at=heard.at,
		failure=heard.failure,
		releases=[
			PublishedRelease(version=one.version, schema_revision=one.schema, date=one.date)
			for one in (record.releases if record is not None else ())
		],
		plugins=dict(record.plugins) if record is not None else {},
	)


class StoppedIn(pydantic.BaseModel):
	"""A workspace an agent is a member of and stopped in, and whose absence stops it.

	An agent acts in a workspace only while the person at the top of its chain is a member there
	too; this is one where they are not, which :class:`Me` lists so an agent told it reaches
	nothing can say why.
	"""

	id: uuid.UUID
	slug: str

	#: The person at the top of the agent's chain, who is not a member there: who to add.
	answers_to: str


class Me(pydantic.BaseModel):
	"""Who the caller is and exactly what they may do, in one round trip.

	The answer :func:`me` assembles, reported by ``GET /v1/me`` and by the local client alike.
	An agent should not have to discover its own authority by being refused things,
	and should not have to infer its own *identity* from a side effect
	either.
	"""

	#: The contract the API's base path names, ``"1.0"`` while it is ``/v1`` (decision `#4076`):
	#: see :data:`subroutine.API_VERSION`.
	api_version: str
	user: Caller

	#: What the installation that answered this call is *running* — item ``#381``. Not
	#: :attr:`api_version`, which names only the path's contract and moves only with a ``/v2``:
	#: this is the program, and it is the only thing that says whether a feature an agent has read
	#: about exists here yet.
	#:
	#: **Defaulted, like everything added to this model after it shipped** (`#345`). An
	#: instance one release behind sends no such key and must keep working.
	instance_version: str | None = None

	#: Which migration that installation's database is actually at — the same twelve-hex
	#: token ``subroutine db current`` prints and ``/readyz`` compares. Null only where the
	#: database carries no ``alembic_version`` at all, which no installation this program
	#: creates ever does: ``init`` migrates, and the suite *stamps* so that a test database
	#: describes itself the way a real one does.
	#:
	#: Here because the pair is what makes skew legible: a program newer than its schema is
	#: `#376`, and it looked from inside a session exactly like a feature that did not work.
	schema_revision: str | None = None

	#: Absent in local mode, where the CLI acts as a user with no credential at all.
	credential: Credential | None

	#: Permissions over the installation itself — creating workspaces and accounts. Held only
	#: by a superuser, and narrowed by the credential even then (docs/design.md §7.1).
	instance_permissions: list[str]

	#: The zone this caller reads days in for a question that is **not** about a workspace —
	#: a credential's expiry, a feed's last poll, an instance's own history (`#1091`). §6.5
	#: with the workspace step omitted rather than guessed at, resolved here so the terminal's
	#: administrative commands do not fall back to whichever machine happens to be running
	#: them. Each workspace publishes its own answer beside this one.
	#:
	#: **Defaulted**, because an instance a release behind sends no such key and a client one
	#: commit ahead must not refuse the whole response over it (`#345`, `#482`).
	reader_timezone: str | None = None

	#: Whose zone that is: this account's own username where it has set one, an account's above
	#: it where it has not and that account has - an agent follows the account that made it -
	#: and null where nobody on the chain has, so a workspace's zone or the instance's decides.
	#: Published beside the zone so every sentence about it names the account that set it.
	reader_timezone_set_by: str | None = None

	workspaces: list[WorkspaceAccess]

	#: **The workspaces this agent is a member of and stopped in** (`SR#5105`, decision `#5097`):
	#: each one where the person at the top of its chain is not a member, with who that is.
	#: ``workspaces`` leaves them out, since nothing there can be reached; this says why. Empty for
	#: a person, and narrowed by the credential as ``workspaces`` is. Defaulted for `#345`'s reason.
	stopped_in: list[StoppedIn] = pydantic.Field(default_factory=list)

	#: **What this instance has found out about releases** (`#2223`), so ``whoami``, the agent
	#: tools and the browser learn it with no outbound request of their own - one instance asking
	#: on everybody's behalf, and only if its operator agreed. **Here rather than on
	#: ``/v1/meta``**, which the plan named: every surface that reports versions reads this
	#: response - both ``whoami`` renderings, and the browser's hourly poll, which chose it over
	#: ``/v1/meta`` as the far smaller of the two.
	#:
	#: **Defaulted for `#345`'s reason**, and so null only from an instance older than this
	#: field. Every instance that has it says whether it is checking, which is how a reader tells
	#: *not asked* from *asked and nothing is newer*.
	releases: ReleaseNews | None = None


class SignInLink(pydantic.BaseModel):
	"""A sign-in link, at the one moment it can be read.

	**The secret is in the URL and nowhere else in this object.** Two fields carrying one
	credential would be two places for it to be logged, and a caller that wants the parts has
	the URL to take them from.

	Unlike :class:`Token`, there is no ``prefix`` here. Nothing revokes an individual link -
	it is spent by being used and gone within the half hour either way - so the public half
	would be a field with no question to answer.
	"""

	url: str

	#: Whose sign-in this is. Said back because a link is usually minted *for* somebody, and
	#: an administrator handing out four of them needs to know which is which.
	username: str
	expires_at: datetime.datetime

	#: Whether the address in ``url`` was worked out rather than configured (`#1007`). True
	#: when nobody has set ``public_url`` and the address came from where this instance
	#: listens, or from the request that asked. Both are right on a laptop and both are wrong
	#: behind a proxy, where the internal address is not where anybody browses — so a surface
	#: that prints the link can say which it is, and the reader can tell a working link from
	#: one that will not resolve before they hand it over.
	#:
	#: **Defaulted, because an older instance answers without it** and a client refusing the
	#: body over a field it has just invented is `#345` for the third time.
	address_assumed: bool = False


class SignedOut(pydantic.BaseModel):
	"""What signing somebody out of everything actually did.

	The count is here because the alternative is a 204 that looks identical whether it ended
	four sessions or none, and "none" is the answer somebody needs to see when they have
	revoked the wrong account.
	"""

	username: str
	sessions_ended: int


class Token(pydantic.BaseModel):
	"""A credential as it can safely be described.

	**Everything but the secret, and nothing from which it could be rebuilt.** Only a
	``sha256`` of the secret is stored, so there is nothing here to leak; ``prefix`` is
	the public half a token is looked up by and is what revoking takes.

	``usable`` is stated rather than left to be worked out from two nullable columns, for the
	reason ``token list`` states it: a reader who has to compare ``expires_at`` against the
	clock is one who eventually reads a dead credential as live, on the day they are checking
	whether it is.
	"""

	id: uuid.UUID
	title: str
	prefix: str

	#: Whose authority this carries. A caller may be looking at credentials they issued *for*
	#: somebody else, so the name is here rather than only the id.
	user_id: uuid.UUID
	username: str

	#: Empty means **no narrowing**, not "no permissions" (docs/design.md §7.3).
	scopes: list[str]

	#: Null means every project, for the same reason.
	project_scope: list[str] | None

	#: The same restriction with each id resolved to its key, where the caller can see it —
	#: `#203`, `#348`. **Defaulted**, so a client can read a response from an instance that
	#: predates the field (`#345`), and never a *narrower* list than ``project_scope``: an id
	#: that resolves to nothing visible is passed through as it was stored, because a
	#: credential's reported reach must not be smaller than its real one.
	project_scope_keys: list[str] | None = None

	#: Where it may *change* things, within that reach — item `#371`. Null means its whole
	#: reach, which for a restricted credential is **not** everywhere: a caller reading this
	#: as "unrestricted" would report a bounded agent as unbounded.
	#:
	#: **Defaulted**, so a client can read a response from an instance that predates the field
	#: (`#345`).
	project_write_scope: list[str] | None = None

	#: The same, with each id resolved to the key a person types. Null alongside
	#: ``project_write_scope``, and never a narrower list than it, for ``project_scope_keys``'
	#: reason.
	project_write_scope_keys: list[str] | None = None

	#: Set when the credential may only be used in one workspace.
	workspace_id: uuid.UUID | None

	#: That workspace's short name, as a person types it, where the instance could resolve it
	#: (`#4020`), so what a credential may do can be said on both transports. **Defaulted**, so a
	#: client can read a response from an instance that predates the field (`#345`).
	workspace: str | None = None

	#: Whether this credential restricts its owner at all. Spelled out so that reading
	#: ``scopes: []`` the wrong way round is not the only thing between a caller and a wrong
	#: conclusion about what a leaked token could do.
	narrows: bool

	#: Whether it would be accepted right now. False for revoked and for expired alike: the
	#: question somebody is asking at this moment is whether it still works.
	usable: bool

	created_at: datetime.datetime
	expires_at: datetime.datetime | None
	last_used_at: datetime.datetime | None
	revoked_at: datetime.datetime | None

	def address (self) -> str:
		"""Return what a caller addresses this by — the prefix, as revoking takes it."""

		return self.prefix

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this credential as the cells of one compact line."""

		return (
			self.prefix,
			self.username,
			self.title,
			"" if self.usable else "not usable",
			self._may(),
		)

	def _may (self) -> str:
		"""Say what this credential may do, in every surface's words - :func:`narrowing`.

		**The write set is the second answer** (`#3944`, `#403`'s rule), and **the pin and the
		projects it reaches the third and fourth** (`#4020`, L-2 (5) of the cold review of
		2026-09-30): the row called a credential narrowed to ``web`` *everything its owner can do*.
		Its expiry is not here, because the row carries no zone to say a day in.
		"""

		return narrowing(self)


class IssuedToken(Token):
	"""A credential at the one moment its secret exists in readable form.

	Returned by ``POST /v1/tokens`` and by nothing else, ever. Nothing recovers the secret
	afterwards, including this program - which is why it is a separate type rather than an
	optional field on :class:`Token`: a field that is usually absent is one somebody eventually
	expects to find.
	"""

	#: Show it once and let it go.
	token: str

	#: Whether a machine identity had to be created to hold this — item `#348`. Reported
	#: because "created service account claude" is worth saying and cannot be worked out
	#: afterwards without a second call and a race with anybody else creating accounts.
	#:
	#: **Defaulted**, so a client one release ahead of its instance can still read this
	#: response (`#345`). False and absent mean the same thing: nothing was created.
	account_created: bool = False


class Calendar(pydantic.BaseModel):
	"""A calendar feed as it can safely be described.

	**Everything but the secret**, exactly as :class:`Token` is: only a hash of it is stored,
	so there is nothing here to rebuild one from. ``prefix`` is the public half, and is what a
	listing prints and what resetting and revoking take.

	``last_polled_at`` is why this view is worth having at all: a URL nobody has fetched
	for six months is one to revoke, and there is no other way to tell - a feed has no login,
	so *when was this last used* is the only signal that it is still wanted.
	"""

	id: uuid.UUID
	title: str
	prefix: str

	#: Whose feed it is, and so whose sight it reads with (`SR#4566`). A caller may be looking at
	#: the feeds of the agents that answer to them, or as an instance administrator at anybody's
	#: (decision `#4524` as revised on 2026-10-09), so the name is here rather than only the id.
	#: **Defaulted**, so a client can read a response from an instance that predates the fields
	#: (`#345`).
	owner_id: uuid.UUID | None = None
	owner: str | None = None

	#: Which workspace's work it shows. A feed is pinned to one, and that is the column's own
	#: reason as well as this field's: an address that spanned workspaces could collide on refs.
	workspace_id: uuid.UUID

	#: ``everything`` or ``assigned_to_me`` — docs/design.md §20.1.
	audience: str

	#: The project it is narrowed to, and everything filed under it. Null means the whole
	#: workspace.
	project_id: uuid.UUID | None

	#: The same, as the address a person types — resolved here rather than by whoever prints
	#: it, for `#348`'s reason: a UUID in a listing is something to go and look up. Null
	#: alongside ``project_id``, and passed through unresolved where it names nothing visible,
	#: because a feed's reported reach must never look narrower than its real one.
	project_key: str | None = None

	#: The item types it shows, or null for all of them. **Ids rather than keys**, decision
	#: `#972` §5: §5.5 makes the vocabulary renameable and a feed has no reader to complain
	#: when it silently stops matching.
	item_type_ids: list[uuid.UUID] | None

	#: The same, as the keys that workspace currently gives them — what a person types back
	#: into ``--type``, which is `#151`'s rule that what a caller is shown is what it can send.
	#: A type that has since been deleted is simply absent, which is the honest rendering of a
	#: filter that no longer matches anything.
	item_types: list[str] | None = None

	#: Whether the URL would be answered right now. False for revoked and expired alike, for
	#: :class:`Token`'s reason: the question being asked at this moment is whether it works.
	usable: bool

	created_at: datetime.datetime
	last_polled_at: datetime.datetime | None
	expires_at: datetime.datetime | None
	revoked_at: datetime.datetime | None

	def address (self) -> str:
		"""Return what a caller addresses this by — the prefix, as resetting takes it."""

		return self.prefix

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this feed as the cells of one compact line."""

		return (
			self.prefix,
			self.owner or "",
			self.title,
			self.project_key or "everything",
			self.audience,
			"never polled" if self.last_polled_at is None else "",
			"" if self.usable else "not usable",
		)


class IssuedCalendar(Calendar):
	"""A feed at the one moment its URL exists in readable form.

	Returned by creating one and by resetting one, and by nothing else. A separate type rather
	than an optional field, for :class:`IssuedToken`'s reason: a field that is usually absent
	is one somebody eventually expects to find.
	"""

	#: Where to subscribe. **Null when the instance has not been told its own ``public_url``**
	#: — the whole URL is the credential, so a host guessed from a request header is a secret
	#: sent somewhere nobody chose. What a caller gets then is the feed with no URL, which says
	#: plainly that the instance cannot address itself.
	url: str | None = None


class Member(pydantic.BaseModel):
	"""One person's role in one workspace.

	The join is reported as a thing in its own right rather than as a field on either side,
	because that is what it is: sight of a private project is granted to holders of a
	``project_member`` row, and membership of a workspace is the same shape one level up.
	"""

	user: User
	role: str
	workspace: WorkspaceRef
	created_at: datetime.datetime

	#: **Why this member cannot act here, where it cannot** (`#5062`): ``"outside"`` for an agent
	#: whose person - ``user.answers_to`` - is not a member of this workspace, which stops it here
	#: and nowhere else (`#4546`). Null for everybody who can. Defaulted for `#345`.
	stopped: str | None = None

	def address (self) -> str:
		"""Return what a caller addresses this by — the member's username."""

		return self.user.username

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this membership as the cells of one compact line."""

		# **And whether they have left** (`#3944`), the cell ``User.columns`` has: the roster of one
		# workspace showed a leaver as an ordinary member. **Or are stopped here** (`#5062`), in the
		# same cell, naming whose membership would start them again.
		return (
			self.user.username,
			self.role,
			"agent" if self.user.is_service_account else "person",
			"inactive" if not self.user.is_active else self.stopped_cell(),
			self.user.display_name or "",
		)

	def stopped_cell (self) -> str:
		"""Return what the listing says of a member stopped here, or nothing - `#5062`."""

		if self.stopped != subroutine.domain.accountability.OUTSIDE:
			return ""

		return f"stopped: {self.user.answers_to or 'its person'} is not a member here"


class ProjectMember(pydantic.BaseModel):
	"""One person who has been shared into a project.

	Sight of the project, and nothing else - what somebody may do in it is still their role in
	the workspace. There is deliberately no ``role`` here, unlike a workspace membership:
	project visibility reads whether the row exists and nothing that is in it, so a role would
	be a published field no surface can set.
	"""

	user: User
	project: str

	#: **Which project, by its id as well as its key** (`#4075`). A key is unique only among one
	#: parent's children, so a line of an export, read without the route that named the project,
	#: needs the id to say which. Defaulted for `#345`.
	project_id: uuid.UUID | None = None
	created_at: datetime.datetime

	def address (self) -> str:
		"""Return what a caller addresses this by — the member's username."""

		return self.user.username

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return one shared-in person as the cells of one compact line."""

		# **A holder out of the reader's reach states no kind** (`SR#5103`): an agent's is said by
		# who it answers to, and a person's by nothing. A whole row's ``answers_to`` says nothing of
		# its kind, since a person answers for themselves.
		if self.user.is_service_account is None:
			kind = "" if self.user.answers_to is None else "agent"

		else:
			kind = "agent" if self.user.is_service_account else "person"

		return (self.user.username, kind, self.user.display_name or "")


class Project(pydantic.BaseModel):
	"""A project as the API reports it."""

	id: uuid.UUID
	key: str
	title: str
	description: str | None

	#: Its whole address inside its workspace — ``subroutine/ui`` (`#512`).
	#:
	#: **Not ``project.path``, which is ids and stays off this model.** §6.9 calls that an
	#: implementation of the hierarchy rather than a field of it, and it is ours to change;
	#: this is the *rendering*, which is a promise. A client assembling a tree still reads
	#: ``parent_id``, which is a fact.
	#:
	#: **Defaulted** (`#345`, `#482`): an instance older than this field sends no such key.
	path: str = ""

	workspace_id: uuid.UUID
	parent_id: uuid.UUID | None
	depth: int

	visibility: str
	template: str
	is_inbox: bool
	owner_id: uuid.UUID | None

	status: str
	status_category: str
	status_id: uuid.UUID
	#: Whether this is the status it starts in — see :class:`Task`, same reason (`#168`).
	status_is_default: bool = False
	#: The workspace's own word for that state — `#1717`, and see :class:`Task` for why
	#: the key stays beside it.
	status_label: str = ""

	settings: dict[str, typing.Any]

	#: The statuses this project does not offer, resolved up the tree — `#1029`.
	#:
	#: **Beside ``settings`` rather than inside it, because they answer different questions.**
	#: ``settings`` is what *this* project was told; this is what is **in force**, which may
	#: come from a parent or from the workspace. A client reading the raw map would see nothing
	#: on a project that inherits, and would have to hold every ancestor's settings and repeat
	#: the walk to find out why — `#925`'s rule, the same one that put ``project_colour`` on a
	#: row rather than publishing the chain.
	#:
	#: **On the project rather than on every item**, which is not only bytes: a form knows which
	#: project is *selected* before anything exists to hang a field on, so this is what lets the
	#: add form narrow at all. An item finds its own through ``project_id``, which every row
	#: already carries.
	#:
	#: Defaulted, because `#345`/`#482`: a client one commit ahead of an instance must not
	#: refuse the whole response for a field the instance has never heard of.
	hidden_statuses: list[str] = []

	#: The document statuses this project does not offer, resolved the same way - `SR#5147`. A
	#: task's statuses and a document's are two vocabularies that share keys (``superseded`` is
	#: seeded in both), so each has a list of its own, and ``hidden_statuses`` is the tasks'.
	hidden_document_statuses: list[str] = []

	archived_at: datetime.datetime | None
	deleted_at: datetime.datetime | None
	created_at: datetime.datetime
	updated_at: datetime.datetime

	#: **Who made it and who last changed it** (`#4051`), as ``Task.created_by`` and
	#: ``Task.updated_by`` say of a task, and for the same reasons: ids, and ``None`` where a system
	#: action wrote the row. Both were stored and reported by nothing. Defaulted for `#345`.
	created_by: uuid.UUID | None = None
	updated_by: uuid.UUID | None = None

	version: int

	def address (self) -> str:
		"""Return what a caller addresses this by — its path, never a ref (docs/design.md §5.2).

		**The whole address since `#957`**, because a key stopped being one: two projects may
		be keyed ``dist``, and handing back a word that names either is handing back something
		a caller cannot send. `#151`'s rule.
		"""

		return self.path or self.key

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this project as the cells of one compact line."""

		return (
			self.path or self.key,
			f"[{self.status}]",
			"private" if self.visibility == "private" else "",
			subroutine.domain.text.truncated(self.title),
		)


class Document(pydantic.BaseModel):
	"""A document as the API reports it.

	No ``due_at``, ``starts_at``, ``estimate_minutes`` or ``assignee_id``, and their
	absence is the point: a specification is never "done" and nobody is
	working on it. A deadline about a document belongs on a task that ``documents`` it.
	"""

	id: uuid.UUID
	ref: int
	title: str
	body: str | None

	#: **How much prose this item carries, in bytes** (`#595`). A row in a listing is the same
	#: shape whether the item is three words or 128,083 characters — which is what one document
	#: on this instance measured, about 32,000 tokens, read into an agent's context with nothing
	#: anywhere to warn it. Context economy is a first-order cost here (§13), the tool surface
	#: is budgeted to a few thousand bytes and held by a test, and one unannounced read spends
	#: ten times that.
	#:
	#: **A number rather than a flag**, because the threshold is the caller's: a session with
	#: room to spare and one nearly full need different answers to "is this too big", and a
	#: boolean decides for both of them.
	#:
	#: The prose only — not the whole response, which also carries links, comments and possibly
	#: a history. Those are bounded by what somebody typed; this is the part that is not, and
	#: the part that dominates when it is large.
	#: **Optional, and null is not zero** (`#482`). A field added since the last release must
	#: carry a default or a client one commit ahead refuses the whole response — `#345`, twice
	#: in one day. Null says *this instance did not tell you*; zero says *there is no prose*,
	#: and a reader deciding whether to spend a context window needs those apart.
	size_bytes: int | None = None

	#: Which workspace this is in, as the word a person recognises — `#1932`. ``workspace_id``
	#: beside it is a UUID: correct, unambiguous, and unprintable.
	#:
	#: **A listing that spans more than one workspace has to say which**, and the browser
	#: already implemented that rule and could not apply it — `projectLabel` reaches for this
	#: field when the page is not scoped to a workspace, found nothing, and silently drew a
	#: bare project path. A correctly written rule made inert by a field nobody sent, which is
	#: this codebase's second signature defect with the halves the other way round.
	#:
	#: **Optional for `#482`'s reason**, like every field added since the last release: a
	#: client one commit ahead must not refuse the whole response over it.
	workspace: str | None = None

	workspace_id: uuid.UUID
	project_id: uuid.UUID
	project_key: str

	#: Where it lives, as a whole address inside its workspace — ``subroutine/ui`` (`#512`).
	#:
	#: **Beside ``project_key`` rather than instead of it.** The key is what a project is
	#: *called* and is what a heading says; this is what it is *addressed* by, and since
	#: `#957` those are two different strings whenever a key is shared. A caller wanting one
	#: word still has one.
	#:
	#: **Workspace-relative, so it is what a caller can send back** — `#151`'s rule. It goes
	#: straight into ``--project``, ``?project=`` and ``+key``. The workspace is reported
	#: separately and a surface composing a label prefixes it when the request did not already
	#: say which workspace (decision `#957` §4).
	#:
	#: **Composed on the server, once, rather than by every client.** A client would need the
	#: whole ancestor chain to build this, which is a second query and a second implementation
	#: — ``recurrence_description``'s argument (`#925`) applied to a tree: when a client would
	#: need a copy of a rule to render a field, publish the rendering.
	#:
	#: Empty only where an ancestor could not be read, which no supported path produces.
	#: **Defaulted** (`#345`, `#482`): an instance older than this field sends no such key.
	project_path: str = ""

	#: The colour this item is marked with — a palette *name*, never a value (`#1026`).
	#:
	#: **What is in force, not what was chosen.** A project's own colour, or the nearest
	#: ancestor's, or its workspace's, or ``None``. Which of those supplied it is deliberately
	#: not reported: a row renders a mark and has no use for the provenance, and a settings form
	#: reads the entity's own ``settings`` to tell chosen from inherited.
	#:
	#: **A name so that every surface can render it its own way**, or ignore it — the terminal
	#: draws nothing today (Simon, 2026-08-19) and needs no resolver to decline. A stored value
	#: could not be rendered under `#102`'s sixteen-ANSI rule at all.
	#:
	#: **Defaulted** (`#345`, `#482`), and ``None`` is a real answer meaning *nothing up this
	#: tree has chosen one* rather than *this instance did not say*.
	project_colour: str | None = None
	parent_id: uuid.UUID | None

	#: The **ref** of the document this one is filed under, and its title — `#2201`.
	#:
	#: **Because `parent_id` alone is not an address.** A ref is how this product names an item
	#: (§6.2), so a view reporting the id and nothing else forces every client to fetch the
	#: parent before it can print a word — the second call review dimension 4 exists to
	#: prevent, multiplied by the page. `Task` has carried the pair since `#510` for exactly
	#: this reason and a document carried neither, which nothing noticed because until `#2173`
	#: nothing could nest one.
	#:
	#: **Both null together**, and null honestly means *this is a top-level document*.
	parent_ref: int | None = None
	parent_title: str | None = None

	#: How many documents are filed directly under this one — `#2173`, and `#84`'s `3/3`
	#: beside a milestone applied to the other kind.
	#:
	#: **Derived on every read, never stored** (design `#1801` §7). A counter is a second copy
	#: of a fact and drifts silently: the column says three, the truth is two, and nothing
	#: complains. The cost is one grouped scan for the page — the *filter* shape that §7
	#: measured at about 1.5x the page it narrows, not the *ordering* shape that grows with
	#: the table.
	#:
	#: **Direct contents rather than the whole subtree**, because that is what a reader asking
	#: what a specification holds means. The other question already has a spelling —
	#: ``under.eq=<ref>`` — and answers it exactly.
	#:
	#: **Zero honestly means none**, like every other defaulted field here (`#345`).
	sub_documents: int = 0

	#: Whom it is in force for: ``project``, its own, or ``workspace``, every reader in the
	#: workspace - `#4133`, decision `#4134`. **Defaulted, as every field added since a release
	#: is**, so a client reads an older instance's documents as binding their project, which they do.
	binds: str = "project"

	#: **Whether it binds everyone in its workspace** (`SR#5120`, decision `#5097`): marked
	#: ``workspace``, of a governing type, in force, live and beneath no private project - worked
	#: out by the instance, which sees the whole tree, where a reader narrowed to a project inside a
	#: private one could not see that project to tell. **Null from an older instance**, which does
	#: not say; defaulted for `#345`'s reason.
	binds_everyone: bool | None = None

	status: str
	status_category: str
	status_id: uuid.UUID
	#: Whether this is the status it starts in — see :class:`Task`, same reason (`#168`).
	status_is_default: bool = False
	#: The workspace's own word for that state — `#1717`, and see :class:`Task` for why
	#: the key stays beside it.
	status_label: str = ""
	type: str

	#: The workspace's own word for that type, which is what a person is shown — `SR#2392`.
	#: ``type`` stays the key because **an agent reads keys and sends them back**, and the two
	#: are the same word only by luck: most seeded keys pass for a name once capitalised, and
	#: ``spec`` and ``dead_end`` are the two that do not — a listing rendered `spec` where this
	#: workspace's word is *Specification*. ``status_label``'s counterpart, one vocabulary
	#: along, and it arrived later for no better reason than that nobody had looked.
	type_label: str = ""

	#: The fixed set a client may branch on when it does not recognise ``type`` — decision
	#: `#1133`, and ``status_category``'s counterpart one vocabulary along. A workspace may call
	#: a type anything; this says whether the thing is work, a defect, a question, a decision, a
	#: reference or a record.
	type_category: str = ""

	#: Whether this is the type every item of its kind starts as (`#1135`), so a surface can say
	#: nothing about a type nobody chose — §12.2a's rule that a column saying the same thing on
	#: every row says nothing, applied to a fact rather than a column.
	#:
	#: ``status_is_default``'s counterpart, and it was the missing half: the terminal decided by
	#: hardcoding ``("task", "note")``, which are the keys *this installation's seeder* happens
	#: to use. That is latent until `#1129` lets a workspace rename ``task``, at which point a
	#: workspace whose default is ``story`` prints `story` on every line.
	type_is_default: bool = False
	type_id: uuid.UUID

	owner_id: uuid.UUID | None

	#: The tag names on this document, alphabetical — `#819`. **The same vocabulary a task's
	#: tags come from**, decided with Simon: a tag is scoped to a workspace rather than to a
	#: kind, so `#health` here and `#health` on a task are one tag. Unlike a status or an item
	#: type, which §5.5 keeps per kind because *done* means nothing about a specification.
	#:
	#: `document_tag` has existed since the initial migration and nothing wrote to it until now,
	#: which is why this field is new on a table that is not.
	tags: list[str] = pydantic.Field(default_factory=list)

	#: How well this row answered the search that selected it — the same field :class:`Task`
	#: carries, for the same reason, and it has to be on **both** or a merged list is back to
	#: having no shared key (`#875`). §6.2 gives the two kinds one ref counter, so a search
	#: spans them and the client holds two collections it must interleave.
	#:
	#: Null unless the listing was ranked. **Defaulted** (`#345`, `#482`).
	relevance: float | None = None

	archived_at: datetime.datetime | None
	deleted_at: datetime.datetime | None
	created_at: datetime.datetime
	updated_at: datetime.datetime
	content_updated_at: datetime.datetime

	#: Who made it and who last changed it (§6.1). **Ids rather than resolved names**, the same
	#: choice ``assignee_id`` makes and for ``views.Event``'s reason: resolving every actor on
	#: every page is what the compact format exists to avoid, and a client that wants a name
	#: asks once and caches it.
	#:
	#: Null where a system action wrote the row — ``domain.bootstrap`` runs before any
	#: principal exists — so null means "nobody was signed in", never "unknown".
	created_by: uuid.UUID | None
	updated_by: uuid.UUID | None

	version: int

	#: How often the body has been rewritten, and by whom — `#1768`. **Null means nobody
	#: asked**, as it does on a task: only a single-item read resolves it. This is the entity
	#: the defect was reported on, because `subroutine://conventions` delivers a decision
	#: **body only** — so an amendment folded into the body is the whole of what an agent
	#: sees, and nothing said the body had moved.
	revisions: Revisions | None = None

	def address (self) -> int:
		"""Return what a caller addresses this by — its ref, shared with tasks (§6.2)."""

		return self.ref

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return this document as the cells of one compact line.

		No deadline and no priority column, for the reason the class docstring gives: a
		document has neither, and padding the line with two em dashes would spend tokens
		saying so on every row.
		"""

		return (
			subroutine.domain.refs.format_ref(self.ref),
			f"[{self.status}]",
			self.type_label or self.type,
			subroutine.domain.text.truncated(self.title),
		)


class Agenda(pydantic.BaseModel):
	"""The sections of a day, and what they were computed against.

	``date`` and ``timezone`` are both reported because "today" is not a fact about the
	server - and a client merging several instances resolves the date *once*,
	in its own zone, then asks every connection for that explicit day. Without that, a person
	whose work profile says ``America/New_York`` and whose personal one says
	``Europe/London`` would get two different days merged into one list.
	"""

	date: datetime.date
	timezone: str

	overdue: list[Task]
	today: list[Task]
	upcoming: list[Task]
	unscheduled: list[Task]

	#: What is waiting on a person — status ``needs_input`` (`#1116`), the only bucket that is
	#: not work the reader could do. Where it comes is :data:`AGENDA_BUCKETS`' to say.
	#:
	#: **Defaulted, so a client can read an instance that predates it** (`#345`, `#482`), for
	#: the reason ``in_progress`` below gives.
	waiting: list[Task] = pydantic.Field(default_factory=list)

	#: What is already started — status category ``in_progress`` (`#853`). An agent could not
	#: see its own half-finished work from a listing at all (`#841`), and a person reading an
	#: agenda could not tell what they had picked up from what they had not.
	#:
	#: **Defaulted, so a client can read an instance that predates it** (`#345`, `#482`): a
	#: required field here makes a newer client refuse an older instance outright rather than
	#: read the rest of what it said.
	in_progress: list[Task] = pydantic.Field(default_factory=list)

	#: What is happening to you today rather than being done by you — the ``occasion`` type
	#: category (decision `#1235` §4). A birthday, a booked fortnight, a code freeze: things
	#: nobody can be offered as work, which is why they are not in ``today``.
	#:
	#: **Defaulted, so a client can read an instance that predates it** (`#345`, `#482`), for
	#: the reason ``in_progress`` above gives.
	occasions: list[Task] = pydantic.Field(default_factory=list)

	#: Work of yours held up by an item somebody else is assigned to (`#1285`, decision `#1267`
	#: §3). The other kind of waiting: :attr:`waiting` is a question parked for you, this is
	#: your work held up by their row — and the two sit next to each other on every surface,
	#: headed *Waiting on you* and *Waiting on somebody else*.
	#:
	#: **The key deliberately does not begin with ``waiting``.** That word already means the
	#: narrower thing on this model, and ``assigned_to_me`` already means *strictly assigned* on
	#: a calendar feed — decision `#1267` §2's naming hazard, met a third time and avoided.
	#:
	#: **Capped, and :attr:`blocked_by_others_total` says by how much.**
	#:
	#: **Defaulted, so a client can read an instance that predates it** (`#345`, `#482`), for
	#: the reason ``in_progress`` above gives.
	blocked_by_others: list[Task] = pydantic.Field(default_factory=list)

	#: How many unscheduled tasks there are in total, which is usually more than are listed:
	#: an agenda that dumped a 400-item backlog would not be an agenda.
	unscheduled_total: int

	#: How many *dated* tasks this agenda does not show, because they fall further out than
	#: the look-ahead (`#997`). The window has an edge and every surface has the same one, so
	#: a deadline three weeks away is in no bucket at all — this is what says so, and it is
	#: :attr:`unscheduled_total`'s job for the other pile.
	#:
	#: **Defaulted, like everything added to this model after it shipped** (`#345`, `#482`):
	#: an instance one release behind sends no such key and must keep working.
	later_total: int = 0

	#: How many milestones this agenda does not show because they have no date (`#3394`,
	#: decision `#3391`). A milestone is never offered as work, so it is never in ``unscheduled``;
	#: it is on the agenda by its date, and one with none has no section. A listing at the same
	#: scope still shows it, so the difference is said rather than left to be noticed.
	#:
	#: **Defaulted for :attr:`later_total`'s reason.**
	undated_milestones_total: int = 0

	#: How much work this agenda holds back because somebody deferred it past the end of the
	#: day being shown (§6.5).
	#:
	#: **Defaulted, so a client can read an instance that predates it** (`#345`, `#482`), for
	#: the reason ``in_progress`` above gives — a required field here makes a newer client refuse
	#: an older instance outright rather than read the rest of what it said.
	deferred_total: int = 0

	#: How much undated work is in a project nobody is running. Putting a project down says
	#: something about *what to work on*, so its undated work leaves the unscheduled bucket while
	#: anything dated stays on the agenda.
	#:
	#: **Defaulted for the reason above.**
	paused_total: int = 0

	#: How many occasions this agenda leaves out because they have already happened (decision
	#: `#1235` §3). A listing at the same scope still shows them — a passed event is not
	#: *completed* — so the difference between the two is said rather than left to be noticed.
	#:
	#: **Defaulted for the reason above.**
	passed_total: int = 0

	#: How much work somebody else is holding up in total, which may be more than
	#: :attr:`blocked_by_others` lists. **A cap must say it is one**, which is Simon's condition
	#: on :attr:`unscheduled_total` and the reason :attr:`passed_total` exists.
	#:
	#: **Defaulted for the reason above.**
	blocked_by_others_total: int = 0

	#: How much readable work this agenda leaves out because somebody else is assigned to it
	#: (`#1265`, decision `#1267` §1). An agenda is one person's; every other view of the same
	#: place answers everybody the same, so a listing beside it still shows every one of these
	#: rows and the difference is said rather than left to be noticed.
	#:
	#: **Defaulted for the reason above.**
	assigned_elsewhere_total: int = 0


#: The agenda's buckets, in the order a day is read (docs/design.md §8.6).
#:
#: **This is :data:`subroutine.domain.agenda.BUCKETS`, not a copy of it** (`#1244`). The order
#: decides two things — how the page reads, and which bucket a row that qualifies for two
#: belongs to, because ``agenda.build`` subtracts each bucket's rows from the next. Those were
#: declared separately until 2026-08-25 and nothing compared them, so moving one produced
#: headings that promised an arrangement the membership did not follow.
#:
#: **It lives in the domain because the domain cannot import this module**, which imports the
#: domain. The name stays here because every surface reaches for it by this one.
AGENDA_BUCKETS: tuple[str, ...] = subroutine.domain.agenda.BUCKETS


#: What a listing calls work that cannot start yet, and work that is holding others up.
#:
#: **Here rather than once per surface** (`#913`). The terminal named them and the agent's
#: listing wrote the same two words out again, so there were two copies with nothing comparing
#: them — this codebase's signature defect, in the module both of those surfaces already import
#: precisely so they cannot disagree.
#:
#: **``blocker`` rather than ``blocks``, because a mark has no object.** *Blocks what?* is the
#: question `#569` settled a listing does not answer — it says *that* an item blocks something
#: and ``show`` says *what* — so a verb here asks something the row is built not to say. A noun
#: naming the item's role is complete standing alone.
#:
#: **It was ``holds up``, and `#569`'s argument for two words still stands**: ``blocker``
#: differs from ``blocked`` by two letters and means the opposite, and a column a reader has to
#: look at twice misinforms at a glance. Simon was shown that and overruled it — one
#: relationship called two things across two surfaces is paid on every reading, where the
#: similarity is paid while scanning. `#764` adds a glyph, and `#102` binds it: neither word may
#: be replaced by one, only joined.
#:
#: The browser capitalises its marks and cannot import this, so it carries the only other copy
#: and ``tests/test_web.py`` compares the two.
BLOCKED_MARK = "blocked"
BLOCKING_MARK = "blocker"

#: What a listing calls a row that is waiting for a person to answer something — `#1383`,
#: Simon's instruction of 2026-08-27: *"If you need input from me before you can continue, you
#: should assign to me, I should clearly be able to see it ASAP."*
#:
#: **The seeded status's own title, not a word invented here.** ``seed`` names it *Needs input*
#: and Simon's sentence uses the same phrase, so this is the vocabulary the product already had
#: rather than a fourth spelling of it.
#:
#: **Deliberately not `waiting`**, which is decision `#1267` §2's naming hazard met a fifth
#: time and avoided rather than walked into. That word is doing two jobs on one page already:
#: the agenda heads one section *Waiting on you* and the next *Waiting on somebody else*, and
#: since `#1287` the second prints ``waiting on #42 @jo`` beneath its rows. A mark reading
#: *waiting* on an ordinary listing row could honestly be either.
#:
#: **The browser capitalises it and carries the only other copy**, exactly as the two above —
#: ``tests/test_web.py`` compares them case-blind.
WAITING_MARK = "needs input"

#: What a listing calls an unfinished parent whose sub-tasks are all done — `#1615`.
#:
#: **The vocabulary the product already has.** Every surface heads that section *Sub-tasks*
#: (`#1282`, `#84`'s own word), so this is that word plus what is true of them rather than a
#: fifth spelling. It states the fact and stops there, which is `#84`'s position exactly: the
#: parent is *unstartable*, never *done*, and the decision is a person's to take.
#:
#: **Deliberately not built on `needs`**, which decision `#1267` §2 has now caught six times.
#: `needs input` two constants above means *a person owes an answer*, and a mark reading *needs
#: a decision* on the next row could honestly be either — a reader would have to learn which
#: was derived and which was set before either meant anything.
#:
#: **And not `finishable` or `ready to close`**, which are judgements rather than facts. What is
#: true is that the sub-tasks are done; whether that finishes the parent is the question, and a
#: mark that answers it has taken the decision `#84` refuses to take.
#:
#: **Its own column rather than `blocked`'s**, and the item's own evidence decides it: a stale
#: parent is usually the thing holding the next milestone up, so it already reads `blocker`
#: there — and *"describes what it does to others, not that it is holding them back for no
#: reason"* is the complaint `#1615` was filed about. One column would lose whichever it did
#: not print.
#:
#: **The browser capitalises it and carries the only other copy**, as the three above do.
SUB_TASKS_DONE_MARK = "sub-tasks done"

#: What a listing calls a milestone whose included work is all done — `#3395`, and the word
#: Simon chose on 2026-09-24.
#:
#: :data:`SUB_TASKS_DONE_MARK`'s reasoning, put for a milestone: the fact rather than the
#: consequence, in the relation's own word, since every surface labels the link *Includes* from
#: one end and *Included in* from the other.
#:
#: **The browser capitalises it and carries the only other copy**, as the four above do.
INCLUDED_DONE_MARK = "included done"


def included_progress (done: int, included: int, *, unseen: bool = False) -> str:
	"""Say how much of what a milestone includes is done, in the words every surface uses.

	**One sentence for a row and for a milestone's own page** (`#3395`, `#3396`), so the terminal
	and an agent cannot come to word one count two ways. The browser carries the only other copy,
	in `grouping.js` and `marks.js`.

	**And that more is included than the reader can see** (`#3597`): the counts are theirs, and
	this is what stops *1 of 1* reading as finished. Where they can see none of it, that is all
	there is to say.
	"""

	if unseen and not included:
		return "includes work you cannot see"

	counted = f"{done} of {included} included done"

	return f"{counted}, and more you cannot see" if unseen else counted


#: What a rendering calls the row a repeat is stored on, as opposed to one of its occurrences.
#:
#: **Here for `BLOCKED_MARK`'s reason**, and it earned that placement immediately: `#921` made a
#: template's ref resolve on every surface, and a series and its occurrence carry the *same
#: title* — so ``show 1`` and ``show 2`` rendered identically and nothing told them apart. Two
#: surfaces inventing their own sentence for that is what `#674` and `#922` were built to catch.
#:
#: **``is_template``'s own comment already promised this** — "the only thing that explains why a
#: row with a ref appears in no listing" — while no rendering read the field. A published field
#: whose stated job is explaining something to a reader, and no reader ever saw it.
#:
#: **No new vocabulary, which is deliberate.** The product says *repeat* everywhere a person
#: meets this — ``--repeat``, ``repeats``, the browser's **Repeats** disclosure — so *series*
#: would be a word somebody has to learn to read one line. *itself* is what separates the rule
#: from the thing it produces, and it needs no glossary.
THE_SERIES = "the repeat itself"

#: What an *occurrence* says about the row that outlives it — `#1247`.
#:
#: **The number was reachable and named nowhere.** ``show`` on the template works and says
#: :data:`THE_SERIES`; nothing anywhere printed which number that was, so the only way to reach
#: the row that persists — the one a reminder has to be set on, and the one a rename has to
#: reach — was to guess an integer.
#:
#: Same vocabulary as its counterpart for the same reason: *repeat* is the word the product uses
#: everywhere a person meets this, and *from* says which way round the two rows stand without
#: asking anybody to learn what a template is.
FROM_THE_REPEAT = "from repeat"


def status_is_news (item: "Task | Project | Document") -> bool:
	"""Report whether an item's status is worth telling a reader about.

	**Silence about the status everything starts in** (`#168`, Simon 2026-08-01). Printing
	``open`` on every row of a shopping list is what §1.4 would not survive; printing
	``blocked`` is most of why the field exists, and before this rule no surface said the word
	at all — ``update 5 --status blocked`` answered *Changed* and a clean-room tester concluded
	it had not saved.

	**And not when it is finished**, because a completion has a better rendering wherever this
	is asked — ``show`` on both surfaces prints the date. A document has no ``completed_at`` to
	ask about, so the category is the question both kinds can answer.

	**That used to say "on every surface" and it was not true** (`#874`). The terminal's
	*listing* row had no completion rendering at all — its marks were ``doing``, ``blocked`` and
	``holds up``, and there was no fourth — so a finished task in a listing said nothing about
	being finished. It went unnoticed while such a row was almost unreachable; `#873` made a
	bare ``search <ref>`` surface finished work by design and the sentence became load-bearing
	and wrong on the same afternoon. ``cli.personal.FINISHED_MARK`` is the rendering now, and
	this claim is narrowed to the callers it is true of.

	Here rather than in each renderer because there are three of them: the terminal's ``show``,
	the agent's ``show``, and the agent's listing row (`#841`). It was written out twice,
	identically, and the third asking for it is one copy short of this codebase's signature
	defect.

	**A listing is a different question from a fact sheet, and only for documents.** Measured
	on this instance before `#841` used it: 2 of 172 open tasks have a status worth saying, and
	**111 of 122 documents do**, because ``draft`` is a document's default and ``active`` is
	not. So the same rule that keeps ``show`` quiet puts a cell on nine documents in ten — see
	``mcp.tools._line``, which asks this of tasks only for that reason.
	"""

	return not item.status_is_default and item.status_category != "done"


def waiting_on_a_person (item: "Task | Project | Document") -> bool:
	"""Report whether this row is waiting for somebody to answer something — `#1383`.

	**Read by key, which is the one place a rendering here does it**, and
	:data:`subroutine.domain.agenda.WAITING_STATUS` is the declaration rather than a literal.
	`#96` refused a fifth status category on the grounds that the distinction that matters is
	*who ends the wait* — a ``blocks`` link resolves itself where this needs a person — so
	there is no category to ask for and the seeded key is what there is.

	**A workspace that renames that key loses this mark and loses the agenda's bucket with
	it**, which is `#1156`'s cost taken once rather than twice: it has renamed the thing both
	are about, and the honest failure is that both go quiet together rather than one of them
	disagreeing with the other.

	Here rather than in each renderer because the terminal and the browser both ask it, and the
	browser cannot import this — so it carries a twin and ``tests/test_web.py`` holds the two
	to one key, exactly as it does for :data:`BLOCKED_MARK`.
	"""

	return (
		isinstance(item, Task)
		and item.status == subroutine.domain.agenda.WAITING_STATUS
	)


def state_is_news_in_a_listing (item: "Task | Project | Document") -> bool:
	"""Report whether a listing row should say what state this item is in — `#874`.

	**A listing asks a wider question than a fact sheet**, and that is the whole difference
	between this and :func:`status_is_news`. ``show`` prints a completion date, so naming the
	status beside it says the same thing twice; a listing row has no date and no room for one,
	so a finished item there is indistinguishable from an open one unless the row says so.

	That mattered little while a finished row was almost unreachable. `#873` made a bare
	``search <ref>`` surface finished work by design — 548 of this instance's 721 tasks — and
	the two surfaces that render listings both went quiet about it on the same afternoon.

	**Both listings ask this; each answers in its own vocabulary**, which is why this returns a
	boolean rather than a word. The agent's row prints the status *key*, because an agent reads
	keys and sends them back. The terminal prints ``doing`` or ``done`` from
	``cli.personal._state_cell``, because it has separate columns for ``blocked`` and
	``holds up`` and a reader meeting a raw key would be meeting the vocabulary §13.5b keeps off
	that path. Sharing the *question* is what stops them drifting; sharing the rendering would
	be wrong.
	"""

	return status_is_news(item) or item.status_category == "done"


def holder (item: "Task", *, now: datetime.datetime) -> str | None:
	"""Return who holds a live lease on this item, or ``None`` if nobody effectively does.

	**The view reports an expired lease deliberately** — who was working on something is worth
	keeping after the lease runs out — so every renderer has to apply the clock itself, and
	this is where that is written down for a *view*.
	:func:`subroutine.domain.claims.held_by` answers it for a database row and
	:func:`subroutine.domain.readiness.held` answers it in SQL. Three readings of one rule, for
	three kinds of object, and they must agree: a disagreement here is two workers on one task.

	**Both columns are tested, which is `#362`.** ``NOT (a AND b)`` is *null* rather than true
	when ``b`` is null, so a row carrying a holder and no expiry once vanished from every
	listing while ``held_by`` said nobody held it. The three readings have to agree about a
	state none of them can produce, because whatever produces it will be something nobody was
	thinking about at the time.

	It earns itself immediately: of the three claim records on this instance when `#841` was
	built, **two had expired**, so a renderer reading ``claimed_by`` without the clock would
	have been wrong about two rows in three.
	"""

	if item.claimed_by is None or item.claim_expires_at is None:
		return None

	return None if item.claim_expires_at <= now else item.claimed_by


def nothing_to_release (
	item: "Task", *, now: datetime.datetime, zone: typing.Callable[[], str]
) -> str | None:
	"""Say why giving this back changes nothing, or ``None`` when somebody holds it — `#2457`.

	**Releasing a lapsed lease answered *Released* and changed nothing.** The domain is right to
	record nothing — under `#726` nobody holds an expired lease — and the command reported an act
	that did not happen, for three items at once, while each row kept its old holder. So both
	surfaces ask this first and say what they found instead.

	**Through :func:`holder`**, so this cannot disagree with the rule every renderer applies.
	``zone`` is asked only for a lease that ran out, because it can cost a request and the time
	is the only thing that needs it.
	"""

	if holder(item, now=now) is not None:
		return None

	if item.claimed_by is None or item.claim_expires_at is None:
		return "nobody was holding it"

	ran_out = item.claim_expires_at.astimezone(subroutine.domain.dates.zone(zone()))

	return f"@{item.claimed_by}'s lease ran out at {ran_out:%d %b %H:%M}"


def _priority_cell (importance: int | None, urgency: int | None) -> str:
	"""Render §6.3's two axes as one cell: ``I4/U5``, or a dash for what was not assessed.

	Absence is distinct from 1 and has to read as absence — an unassessed task showing
	``I1/U1`` would be a lie a client would sort on.
	"""

	if importance is None and urgency is None:
		return "-"

	return f"I{importance or '-'}/U{urgency or '-'}"


class Vocabulary:
	"""The status, type and project names a page of rows needs, fetched once.

	Three queries for a page of fifty rows rather than a hundred and fifty. Built as an
	object rather than passed as three dictionaries because every renderer below needs all
	three, and a signature that takes three lookup tables invites one of them being stale.

	**The clock is read here, once, and deliberately not passed in.** Two of the loads below
	mark rows *blocked* and *blocker*, and what counts as a live blocker became a question about
	the clock when an occasion learned to be over with nobody saying so (decision `#1235` §3).
	The rest of this codebase threads ``now`` from the request, and that is right where the
	caller has one — :func:`subroutine.domain.readiness.ready` and
	:func:`subroutine.domain.agenda.build` both do. **This class has thirty-five call sites and
	not one of them holds a request instant**, so a parameter here would be thirty-five copies of
	``utcnow()`` written at the call rather than one instant threaded through, which is the
	appearance of the property and not the property.

	What is really wanted is that **one page resolves against one instant**, which is what
	reading it here gives. The residue is that a listing's ``?ready=true`` filter and its own
	*Blocked* marks are resolved microseconds apart, so a freeze lapsing between them could show
	a ready row still marked blocked until the next refresh. §6.3a's warning is about a
	*cursor*, where a disagreement skips or repeats rows; nothing here paginates on it.
	"""

	def __init__ (
		self,
		session: sqlalchemy.orm.Session,
		*,
		status_ids: typing.Iterable[uuid.UUID] = (),
		type_ids: typing.Iterable[uuid.UUID] = (),
		project_ids: typing.Iterable[uuid.UUID] = (),
		task_ids: typing.Iterable[uuid.UUID] = (),
		document_ids: typing.Iterable[uuid.UUID] = (),
		parent_ids: typing.Iterable[uuid.UUID] = (),
		#: The documents a page's documents are filed under — `#2201`. Separate from
		#: ``parent_ids`` because they are different tables: one counter numbers both kinds
		#: (§6.2) and the ids do not collide, but the *lookup* has to know which table to ask.
		document_parent_ids: typing.Iterable[uuid.UUID] = (),
		user_ids: typing.Iterable[uuid.UUID] = (),
		#: The workspaces a page's rows are in — `#1932`. Every row already reports
		#: ``workspace_id``, which is a UUID and unreadable; a listing that spans more than
		#: one workspace has to say *which* in a word a person recognises.
		workspace_ids: typing.Iterable[uuid.UUID] = (),
		#: Whether to resolve each project's colour and hidden statuses — `#2765`. On unless a
		#: page says it reads neither: the walk costs statements on any page naming a project,
		#: and the journal names projects on every page and draws no colour.
		project_settings: bool = True,
		#: Who the page is for — `#3597`, since a milestone counts only the work its reader can see.
		#: ``None`` is nobody reading, which counts all of it: right for a page that renders no tasks,
		#: which is every caller that builds one of these directly rather than through
		#: :meth:`for_tasks` or :meth:`for_link_ends`, where it has to be said.
		reader: subroutine.domain.authentication.Principal | None = None,
	) -> None:
		"""Load the vocabulary rows these ids refer to."""

		# Materialised because two loads read it, and a caller passing a generator would give
		# the second one nothing — silently, and only for the field added later.
		wanted = set(task_ids)

		self.statuses = _by_id(
			session,
			subroutine.db.models.vocabulary.Status,
			status_ids,
			# **``label`` is the workspace's own word for this state** (`#1717`). One more
			# column on a query that already runs, rather than a second query or a per-row
			# read — a page of fifty rows would otherwise be fifty lookups for a string that
			# is the same on most of them.
			("key", "category", "is_default", "label"),
		)
		self.types = _by_id(
			session,
			subroutine.db.models.vocabulary.ItemType,
			type_ids,
			# **``label`` for the same reason as a status's** (`SR#2392`): one more column on a
			# query that already runs, rather than a per-row lookup for a string that is the
			# same on most rows of a page.
			("key", "category", "is_default", "label"),
		)
		self.projects = _by_id(
			session, subroutine.db.models.project.Project, project_ids, ("key",)
		)

		# **One column, one query, and usually one row** — `#1932`. A page is nearly always
		# from a single workspace; the merged agenda at `/` is where it is several, and that
		# is exactly the page whose rows could not say which.
		self.workspaces = _by_id(
			session, subroutine.db.models.identity.Workspace, workspace_ids, ("slug",)
		)
		# **The whole address, batch-loaded like everything else here** (`#512`). A key stopped
		# naming one project with `#957`, so a row saying `dist` no longer says where its item
		# lives — and composing an address per row is `#39`'s N+1 on the one column that would
		# be on every line. This class is already the answer to "what does a page of rows need
		# that a row cannot know on its own", and an ancestor's key is exactly that.
		self.project_paths = subroutine.domain.projects.paths_for(session, set(project_ids))
		# **The colour in force for each project, resolved upwards** (`#1026`, design `#1023`).
		# A project's own, or the nearest ancestor's, or its workspace's, or none. Batch-loaded
		# for the same reason the addresses above are: it renders on every line, so a per-row
		# walk is `#39`'s N+1 on a column that is always there.
		#
		# **Resolved here rather than in each client.** A row carries `project_path`, so a
		# browser could walk it — and would then hold a copy of the inheritance rule, in three
		# surfaces. `#925`: when a client would need a copy of a rule to render a field, publish
		# the rendering instead.
		#
		# **Both settings from one walk** (`#1072`). This asked twice, each call running three
		# queries — six per page, on every task, document and agenda listing — beneath a
		# comment saying the walk was *"shared with the colour rather than repeated"*. It was
		# not, and the sentence is what stopped anybody counting. The hidden lists are read
		# only by a page of projects; they are loaded here because now the walk really is
		# shared, and one walk resolves any number of settings (`SR#5147` added the third).
		if project_settings:
			in_force = subroutine.domain.settings.several_for_projects(
				session,
				[
					subroutine.domain.settings.COLOUR,
					subroutine.domain.settings.HIDDEN_STATUSES,
					subroutine.domain.settings.HIDDEN_DOCUMENT_STATUSES,
				],
				set(project_ids),
			)
			self.project_colours = in_force[subroutine.domain.settings.COLOUR.key]
			self.hidden_statuses = in_force[subroutine.domain.settings.HIDDEN_STATUSES.key]
			self.hidden_document_statuses = in_force[
				subroutine.domain.settings.HIDDEN_DOCUMENT_STATUSES.key
			]

		else:
			self.project_colours = {}
			self.hidden_statuses = {}
			self.hidden_document_statuses = {}
		# **Both kinds into one map, because one tag vocabulary serves both** (`#819`). An id is
		# a UUID, so a task's and a document's cannot collide and a renderer asks the same
		# question of either. Two queries rather than one because the join tables are two —
		# and `names_for` returns immediately on an empty set, so a page of one kind pays for
		# one.
		self.tags = {
			**subroutine.domain.tags.names_for(
				session, subroutine.db.models.work.Task, wanted
			),
			**subroutine.domain.tags.names_for(
				session, subroutine.db.models.work.Document, set(document_ids)
			),
		}

		# **One query for the whole page, which is the only reason this is affordable**
		# (`#425`). Readiness is a filter by design (`#69`), so asking it per row is `#39`'s
		# N+1 — and that was the recorded obstacle to marking blocked work for as long as
		# anybody wanted it marked. Loaded here because this class is already the answer to
		# "what does a page of rows need that a row cannot know on its own".
		# **One instant for both marks and for every row on the page** — see the class
		# docstring for why it is read here rather than passed.
		now = subroutine.db.types.utcnow()

		self.blocked = subroutine.domain.readiness.blocked_among(session, wanted, now=now)
		# The mirror, one `EXISTS` scan the same way (`#569`). Two queries rather than one
		# because they are opposite directions over the same edges, and both return
		# immediately on an empty page.
		self.blocking = subroutine.domain.readiness.blocking_among(session, wanted, now=now)
		# **A third scan of the same shape** (`#1615`). Folding the three into one query would
		# be better and is `#2060` rather than this: each returns immediately on an empty page.
		#
		# **`AGENDA_STATEMENTS` is what says whether the count has become a problem — and it
		# could not see these three until `#1764`**, which is why that sentence stood here for
		# three days while being false. The guard measured `agenda.build` and stopped; every one
		# of this constructor's loads was outside it. It counts the render now.
		self.finished_underneath = subroutine.domain.readiness.finished_underneath_among(
			session, wanted, now=now
		)
		# **How much of what each milestone includes is done** (`#3395`, `#3396`), one grouped
		# count that gives a row both its *2 of 5* and its *Included done*.
		#
		# **Asked only when the page holds a milestone**, which is `#2210`'s objection answered. A
		# scan run on every page to decorate the rare row is almost entirely waste, and unlike a
		# parent a milestone is known by its type, which this page has already loaded. So a page
		# with no milestone asks nothing, and every caller that hands over tasks hands over their
		# types from the same rows.
		milestones_here = any(
			kind.get("category") == subroutine.domain.readiness.TARGET
			for kind in self.types.values()
		)
		self.progress = (
			subroutine.domain.milestones.progress_among(session, wanted, reader=reader)
			if milestones_here
			else {}
		)

		# **How many documents each of these holds** — `#2173`. One grouped scan for the page,
		# the same shape as the three above and returning immediately on a page with no
		# documents in it, which is every task listing.
		self.documents_underneath = subroutine.domain.documents.children_among(
			session, document_ids
		)

		# **And whether each binds everyone in its workspace** (`SR#5120`): the instance's answer,
		# from the whole tree, which a narrowed reader cannot see. One statement for the page, the
		# same shape.
		self.binding_everyone = subroutine.domain.documents.binding_among(session, document_ids)

		# **And what each of those is filed under** — `#2201`. The task pair below has existed
		# since `#510` for the reason its own comment gives; a document reported `parent_id`
		# and nothing else, so the browser held a UUID and could not print an address from it.
		# Nothing noticed because until `#2173` nothing could nest a document.
		#
		# **Two columns, not four.** A task's parent rides along with a repeat because a
		# recurring parent is a fact about the row a person sees; a document has no repeat, so
		# what is wanted here is exactly what it takes to write `#7 Instrument specs`.
		self.document_parents = _by_id(
			session,
			subroutine.db.models.work.Document,
			document_parent_ids,
			("ref", "title"),
		)

		# **One query for every parent on the page, not one per row.** A ref is how an item
		# is addressed (§6.2), so a view reporting only `parent_task_id` forces every client
		# to resolve a UUID before it can print anything — which is the second call review
		# dimension 4 exists to prevent, multiplied by the page.
		self.parents = _by_id(
			session,
			subroutine.db.models.work.Task,
			parent_ids,
			# **The whole repeat rides along** (`#94`, `#918`), because an instance is the row
			# a person sees and it carries none of this — so without it "Water the plants"
			# reads as an ordinary task and nothing on any surface says it comes back. The
			# rows are already being fetched; this asks them for more columns.
			#
			# **All four, not the rule alone**, which is `#918`'s read half: the rule fell
			# back and its two qualifiers did not, so an occurrence reported *every three
			# days* and said nothing about whether that counts from the schedule or from the
			# last time somebody finished — half a fact, and the half that decides what the
			# next date will be.
			#
			# **And whether the series is still running** (`#920`), because a stopped one is
			# a finished template rather than a cleared column — so without this the last
			# occurrence of a stopped series goes on advertising a rule that will never fire
			# again, on the one surface somebody would check to see that their *stop* worked.
			(
				"ref",
				"title",
				"completed_at",
				"recurrence_rule",
				"recurrence_text",
				"recurrence_anchor",
				"recurrence_trigger",
				# **And where each is filed** (`SR#5148`), so that only a series filed apart from
				# its occurrence is asked about: see :func:`_unseen_series`.
				"project_id",
			),
		)

		#: The series on this page its reader cannot see, whose number is not said (`SR#5148`).
		#: Filled by :meth:`for_tasks`, the one way a page of tasks is loaded for a reader;
		#: empty elsewhere.
		self.unseen_series: frozenset[uuid.UUID] = frozenset()

		# **One query for every assignee on the page** (`#511`), for the reason the parents load
		# above gives: a username is how a person is addressed, so a view reporting only
		# `assignee_id` makes every surface resolve a UUID before it can print anything.
		self.users = _by_id(
			session,
			subroutine.db.models.identity.User,
			user_ids,
			# **`is_service_account` rides along free** (`#1414`): the row is already being
			# fetched, and *is this a person* is what tells a reader whether the name beside a
			# task is a colleague or something somebody else set running.
			("username", "is_service_account"),
		)

		# **Who answers for each of them**, by level rather than by row (`#1414`). The chain is
		# walked in `domain.accountability` because that module owns the rule; here it is one
		# more statement for a whole page, and none at all when nothing on the page is held by
		# an agent — the loader returns early on an empty set.
		self.answerable = subroutine.domain.accountability.answerable_for_many(session, user_ids)

	@classmethod
	def for_tasks (
		cls,
		session: sqlalchemy.orm.Session,
		reader: subroutine.domain.authentication.Principal | None,
		tasks: typing.Sequence[subroutine.db.models.work.Task],
	) -> "Vocabulary":
		"""Load everything a page of tasks needs to be rendered, for ``reader`` — `#3597`."""

		vocabulary = cls(
			session,
			status_ids={task.status_id for task in tasks},
			type_ids={task.type_id for task in tasks},
			project_ids={task.project_id for task in tasks},
			workspace_ids={task.workspace_id for task in tasks},
			task_ids={task.id for task in tasks},
			# **Templates ride with the parents**, because they are the same question — a task
			# on this page naming another task by id, needing a ref before a client can print
			# anything. A second batch load would be a second query for one extra column.
			parent_ids={task.parent_task_id for task in tasks if task.parent_task_id}
			| {task.recurrence_template_id for task in tasks if task.recurrence_template_id},
			# **The assignee, the lease holder and the assigner, in one query** (`#726`,
			# `#2789`). They are usually the same account or absent, so the set is nearly
			# always the size it was.
			user_ids=(
				{task.assignee_id for task in tasks if task.assignee_id}
				| {task.claimed_by_id for task in tasks if task.claimed_by_id}
				| {task.assigned_by_id for task in tasks if task.assigned_by_id}
			),
			reader=reader,
		)
		vocabulary.unseen_series = _unseen_series(session, reader, tasks, vocabulary.parents)

		return vocabulary

	@classmethod
	def for_documents (
		cls,
		session: sqlalchemy.orm.Session,
		documents: typing.Sequence[subroutine.db.models.work.Document],
	) -> "Vocabulary":
		"""Load everything a page of documents needs to be rendered."""

		return cls(
			session,
			status_ids={document.status_id for document in documents},
			type_ids={document.type_id for document in documents},
			project_ids={document.project_id for document in documents},
			workspace_ids={document.workspace_id for document in documents},
			document_ids={document.id for document in documents},
			document_parent_ids={
				document.parent_id for document in documents if document.parent_id
			},
		)

	@classmethod
	def for_projects (
		cls,
		session: sqlalchemy.orm.Session,
		projects: typing.Sequence[subroutine.db.models.project.Project],
	) -> "Vocabulary":
		"""Load everything a page of projects needs to be rendered.

		``project_ids`` is the page itself, because a project's own address is composed from
		its ancestors' keys exactly as a task's is (`#512`) — the ids differ, the question
		does not.
		"""

		return cls(
			session,
			status_ids={project.status_id for project in projects},
			project_ids={project.id for project in projects},
		)

	@classmethod
	def for_link_ends (
		cls,
		session: sqlalchemy.orm.Session,
		reader: subroutine.domain.authentication.Principal | None,
		ends: typing.Sequence[subroutine.domain.links.End],
	) -> "Vocabulary":
		"""Load everything the far ends of a set of links need to be rendered — `#970`.

		**One vocabulary across both kinds, rather than one per kind.** A ref names a task or
		a document (§6.2) and an item's links routinely hold both — a decision document
		blocking a task is ordinary here — so asking twice would be two rounds of the same
		queries against a set that is bounded anyway (§5.7: an item's links are bounded by how
		many somebody typed).

		The ids are gathered exactly as :meth:`for_tasks` and :meth:`for_documents` gather
		them, and the reasons for each are on those two rather than repeated here.
		"""

		rows = [end.row for end in ends if end.row is not None]
		tasks = [row for row in rows if isinstance(row, subroutine.db.models.work.Task)]
		documents = [
			row for row in rows if isinstance(row, subroutine.db.models.work.Document)
		]

		return cls(
			session,
			status_ids={row.status_id for row in rows},
			type_ids={row.type_id for row in rows},
			project_ids={row.project_id for row in rows},
			# **The far end's workspace, as a row's** (`SR#5143`): without it every end said
			# ``workspace: null``, where the same item's own row names its workspace.
			workspace_ids={row.workspace_id for row in rows},
			task_ids={row.id for row in tasks},
			document_ids={row.id for row in documents},
			document_parent_ids={row.parent_id for row in documents if row.parent_id},
			parent_ids={row.parent_task_id for row in tasks if row.parent_task_id}
			| {
				row.recurrence_template_id
				for row in tasks
				if row.recurrence_template_id
			},
			user_ids=(
				{row.assignee_id for row in tasks if row.assignee_id}
				| {row.claimed_by_id for row in tasks if row.claimed_by_id}
			),
			reader=reader,
		)


def _prose_bytes (text: str | None) -> int:
	"""Return how many bytes this item's prose takes, as a caller will receive it — `#595`.

	UTF-8 rather than characters, because that is what crosses the wire and what a token budget
	is spent on. The two disagree on the punctuation this project writes in — an em dash is
	three bytes and one character — so a character count would understate exactly the documents
	worth warning about.
	"""

	return 0 if text is None else len(text.encode("utf-8"))


def repeats (task: Task) -> bool:
	"""Say whether a rendered task is one of a series, from either end of it.

	**The client-side half of `tasks.repeats`**, which asks the same question of a row. A
	client holds a view and never a model, so a surface deciding whether to put decision
	`#1249`'s question to somebody has nothing else to read.

	Two copies of one rule is this codebase's signature defect, and this pair is deliberate
	and loud rather than silent: getting it wrong in either direction ends in a refusal from
	the domain — *that repeats, say which occurrences* if this is too narrow, *that does not
	repeat* if it is too wide. ``tests/test_recurring_tasks.py`` drives both against one row
	so they cannot drift quietly.

	**And a rule** (`SR#5148`, decision `#5097`): an occurrence of a series its reader cannot see is
	given no number, and is given the series' rule while it runs. One of a stopped series filed out
	of its reader's sight reads as not repeating, so an edit to it is refused once for not saying.
	"""

	return (
		task.is_template
		or task.recurrence_template_ref is not None
		or task.recurrence_rule is not None
	)


def beneath_seen (
	session: sqlalchemy.orm.Session, *, row: subroutine.db.models.work.Task
) -> WorkBeneath | None:
	"""Ask what the work under this task adds up to, and render the answer - `#1356`.

	:func:`revisions_seen`'s shape and for its reason: the domain answers with a record of its
	own because nothing under ``domain`` may know what a surface reports (§8.1), and a copy of
	this three-field translation in each of the API and the local client is the pair this
	codebase keeps finding wrong.

	**A task only.** A document has no estimate to total, so this is not the asymmetry `#2207`
	declines - there is no question here for the other kind to answer.
	"""

	found = subroutine.domain.tasks.estimate_beneath(session, row)

	if found is None:
		return None

	return WorkBeneath(
		estimate_minutes=found.minutes,
		estimate_human=subroutine.domain.durations.humanize(found.minutes),
		estimated=found.estimated,
		tasks=found.tasks,
	)


def revisions_seen (
	session: sqlalchemy.orm.Session,
	*,
	entity_type: str,
	row: subroutine.db.models.work.Task | subroutine.db.models.work.Document,
) -> Revisions | None:
	"""Ask how often this item's body was replaced, and render the answer — `#1768`.

	**One conversion, read by both transports.** The domain answers with a record of its own
	because nothing under ``domain`` may know what a surface reports (§8.1), and a copy of
	this three-field translation in each of the API and the local client is the shape this
	codebase keeps finding wrong — two copies that agree until somebody moves one.

	**Called by the single-item answers and by no listing**, which is the split
	:attr:`Task.revisions` describes: a per-row scan on a page is a cost `#1764` says nothing
	can presently measure.
	"""

	found = subroutine.domain.events.revisions_of(
		session,
		workspace_id=row.workspace_id,
		entity_type=entity_type,
		entity_id=row.id,
	)

	if found is None:
		return None

	return Revisions(count=found.count, last_at=found.last_at, last_by=found.last_by)


def revised_in_words (revisions: Revisions, *, when: str) -> str:
	"""Say that a body has been replaced, in the one wording every surface uses.

	**One renderer for the reason :func:`principal_named` is one** (`#1266`): the terminal,
	an agent and the browser all report this, and three spellings of one fact is how two
	surfaces come to disagree about what a number means.

	``when`` is supplied by the caller rather than formatted here, because the surfaces
	genuinely differ on dates and are meant to — a person reads ``31 Aug`` and an agent is
	given ISO, which is `#151`'s rule that what a caller is shown should be what it can send
	back. The *sentence* is what must not vary.

	**No name where the event records no actor**, rather than a placeholder: *somebody
	revised this* is what is known, and inventing a word for the missing half would be a
	claim nothing supports.

	**More than once, the name and the day are the last revision's, and the sentence says so**
	(`#2709`). *Revised 6 times by @claude-super* read as six revisions by one agent on an item
	three agents had edited, which is wrong in exactly the case the words matter - more than
	one party working on one text. Once, there is only one revision for them to belong to.
	"""

	times = "once" if revisions.count == 1 else f"{revisions.count} times, last"
	who = "" if revisions.last_by is None else f" by @{revisions.last_by}"

	return f"revised {times}{who} on {when}"


def _included (
	vocabulary: Vocabulary, row: subroutine.db.models.work.Task
) -> subroutine.domain.milestones.Progress:
	"""Return how much of what this row includes is done, which is nothing but on a milestone."""

	return vocabulary.progress.get(row.id, subroutine.domain.milestones.NOTHING)


def task (
	row: subroutine.db.models.work.Task,
	vocabulary: Vocabulary,
	*,
	blocked_by: list[LinkEnd] | None = None,
	blocks_others: list[LinkEnd] | None = None,
	revisions: Revisions | None = None,
	beneath: WorkBeneath | None = None,
) -> Task:
	"""Render one task.

	``blocked_by`` is passed by the one caller that resolves it and defaults to ``None``
	everywhere else, which is the honest reading: *nobody asked* rather than *nothing holds
	this up*. :attr:`Task.blocked_by` carries why only one caller may. ``blocks_others`` is its
	other end, passed by the same caller for the same reason (`#1427`).

	``revisions`` is the same arrangement one field along (`#1768`): the single-item reads
	resolve it and every listing leaves it null, because counting it per row is a scan
	nothing can presently measure.
	"""

	status = vocabulary.statuses.get(row.status_id, {})

	return Task(
		id=row.id,
		ref=row.ref,
		title=row.title,
		description=row.description,
		size_bytes=_prose_bytes(row.description),
		workspace_id=row.workspace_id,
		# **The slug beside the id** — `#1932`. Batch-loaded with the status and project
		# names, so a page of fifty rows costs one query for a word that is the same on
		# nearly all of them, and `None` where the workspace was not loaded.
		workspace=vocabulary.workspaces.get(row.workspace_id, {}).get("slug"),
		project_id=row.project_id,
		project_key=str(vocabulary.projects.get(row.project_id, {}).get("key", "")),
		project_path=vocabulary.project_paths.get(row.project_id, ""),
		project_colour=vocabulary.project_colours.get(row.project_id),
		parent_task_id=row.parent_task_id,
		parent_ref=_parent_field(vocabulary.parents, row.parent_task_id, "ref"),
		parent_title=_parent_field(vocabulary.parents, row.parent_task_id, "title"),
		# Whatever the caller resolved, or `None` where it did not ask - `#1356`. The same
		# reading as `revisions` above, and for the same reason: only a single-item answer
		# pays for it.
		beneath=beneath,
		status=str(status.get("key", "")),
		status_label=str(status.get("label", "")),
		status_category=str(status.get("category", "")),
		status_is_default=bool(status.get("is_default", False)),
		status_id=row.status_id,
		type=str(vocabulary.types.get(row.type_id, {}).get("key", "")),
		type_label=str(vocabulary.types.get(row.type_id, {}).get("label", "")),
		type_category=str(vocabulary.types.get(row.type_id, {}).get("category", "")),
		type_is_default=bool(vocabulary.types.get(row.type_id, {}).get("is_default", False)),
		type_id=row.type_id,
		assignee_id=row.assignee_id,
		assignee=_username(vocabulary, row.assignee_id),
		assignee_is_agent=_is_agent(vocabulary, row.assignee_id),
		assignee_answers_to=_answers_to(vocabulary, row.assignee_id),
		assigned_by_id=row.assigned_by_id,
		assigned_by=_username(vocabulary, row.assigned_by_id),
		claimed_by_id=row.claimed_by_id,
		claimed_by=_username(vocabulary, row.claimed_by_id),
		claimed_by_is_agent=_is_agent(vocabulary, row.claimed_by_id),
		claimed_by_answers_to=_answers_to(vocabulary, row.claimed_by_id),
		claimed_at=row.claimed_at,
		claim_expires_at=row.claim_expires_at,
		blocked=row.id in vocabulary.blocked,
		blocking=row.id in vocabulary.blocking,
		sub_tasks_done=row.id in vocabulary.finished_underneath,
		# **A milestone somebody has completed has had the question answered** (`#3395`), so
		# the mark stays off it however its work stands. A milestone is never an occasion, so its
		# completion is the whole of being over.
		included_done=_included(vocabulary, row).all_done and row.completed_at is None,
		included_count=_included(vocabulary, row).included,
		included_done_count=_included(vocabulary, row).done,
		included_unseen=_included(vocabulary, row).unseen,
		blocked_by=blocked_by,
		blocks_others=blocks_others,
		revisions=revisions,
		importance=row.importance,
		urgency=row.urgency,
		# Computed here rather than read from the database: §6.3 calls it derived, and a
		# stored copy would be a second place for the two axes to disagree.
		priority_score=(
			None
			if row.importance is None or row.urgency is None
			else row.importance * row.urgency
		),
		# Whatever the query computed, or `None` where it was not asked to. Read rather than
		# worked out: since `#569` an ordering may consult rows other than this one, so there
		# is nothing here to work it out from.
		rank=row.rank,
		relevance=row.relevance,
		due_at=row.due_at,
		due_is_all_day=row.due_is_all_day,
		starts_at=row.starts_at,
		starts_is_all_day=row.starts_is_all_day,
		ends_at=row.ends_at,
		snoozed_until=row.snoozed_until,
		snoozed_is_all_day=row.snoozed_is_all_day,
		# **All four fall back to the template's**, so an occurrence can say how it repeats.
		# They live on the template and the instance is what anybody looks at; a view
		# reporting only what the row itself holds would make every occurrence read as a
		# one-off.
		#
		# **The rule alone fell back until `#918`**, which is that item's read half: an
		# occurrence answered *every three days* and left `recurrence_anchor` null, so
		# nothing said whether the next one is measured from the schedule or from the last
		# completion — and a caller who had just changed it could not read back what they
		# set. One of three qualifying fields resolving is worse than none, because the two
		# that stay null read as *not set* rather than as *not carried here*.
		#
		# **And only while the series is still running** (`#920`). Stopping a repeat completes
		# the template rather than clearing a column, so a fallback that ignored that left the
		# last occurrence promising *every month, on the 30th* about a series that would never
		# fire again — a claim about the future already known to be false, on the surface
		# somebody checks to see their *stop* worked. An exhausted `COUNT` closes the template
		# by the same path, so one condition covers both routes to *nothing follows this*.
		recurrence_rule=row.recurrence_rule
		or _from_a_live_series(vocabulary, row, "recurrence_rule"),
		recurrence_text=row.recurrence_text
		or _from_a_live_series(vocabulary, row, "recurrence_text"),
		recurrence_anchor=row.recurrence_anchor
		or _from_a_live_series(vocabulary, row, "recurrence_anchor"),
		recurrence_trigger=row.recurrence_trigger
		or _from_a_live_series(vocabulary, row, "recurrence_trigger"),
		# **Derived from the two fields above rather than beside them** (`#925`), so it cannot
		# describe a rule the same response is not reporting — and so a stopped series, which
		# resolves neither, is silent here too rather than announcing a rule that will never
		# fire again.
		recurrence_description=_described_repeat(vocabulary, row),
		occurrence_at=row.occurrence_at,
		# **Not said where the series is out of its reader's sight** (`SR#5148`, decision `#5097`):
		# the rule above is the occurrence's own, and still says that it repeats.
		recurrence_template_ref=(
			None
			if row.recurrence_template_id in vocabulary.unseen_series
			else _parent_field(vocabulary.parents, row.recurrence_template_id, "ref")
		),
		is_template=row.is_template,
		timezone=row.timezone,
		content_updated_at=row.content_updated_at,
		created_by=row.created_by,
		updated_by=row.updated_by,
		estimate_minutes=row.estimate_minutes,
		estimate_human=(
			None
			if row.estimate_minutes is None
			else subroutine.domain.durations.humanize(row.estimate_minutes)
		),
		reminder_minutes=row.reminder_minutes,
		reminder_human=(
			None
			if row.reminder_minutes is None
			else subroutine.domain.durations.humanize(row.reminder_minutes)
		),
		tags=vocabulary.tags.get(row.id, []),
		completed_at=row.completed_at,
		is_complete=row.completed_at is not None,
		archived_at=row.archived_at,
		deleted_at=row.deleted_at,
		created_at=row.created_at,
		updated_at=row.updated_at,
		version=row.version,
	)


def document (
	row: subroutine.db.models.work.Document,
	vocabulary: Vocabulary,
	*,
	revisions: Revisions | None = None,
) -> Document:
	"""Render one document.

	``revisions`` is :func:`task`'s arrangement and its reasoning (`#1768`): resolved by the
	single-item reads, null everywhere else, meaning *nobody asked*.
	"""

	status = vocabulary.statuses.get(row.status_id, {})

	return Document(
		id=row.id,
		ref=row.ref,
		title=row.title,
		body=row.body,
		size_bytes=_prose_bytes(row.body),
		revisions=revisions,
		workspace_id=row.workspace_id,
		# **The slug beside the id** — `#1932`. Batch-loaded with the status and project
		# names, so a page of fifty rows costs one query for a word that is the same on
		# nearly all of them, and `None` where the workspace was not loaded.
		workspace=vocabulary.workspaces.get(row.workspace_id, {}).get("slug"),
		project_id=row.project_id,
		project_key=str(vocabulary.projects.get(row.project_id, {}).get("key", "")),
		project_path=vocabulary.project_paths.get(row.project_id, ""),
		project_colour=vocabulary.project_colours.get(row.project_id),
		parent_id=row.parent_id,
		parent_ref=_parent_field(vocabulary.document_parents, row.parent_id, "ref"),
		parent_title=_parent_field(vocabulary.document_parents, row.parent_id, "title"),
		sub_documents=vocabulary.documents_underneath.get(row.id, 0),
		binds=row.binds,
		binds_everyone=vocabulary.binding_everyone.get(row.id),
		status=str(status.get("key", "")),
		status_label=str(status.get("label", "")),
		status_category=str(status.get("category", "")),
		status_is_default=bool(status.get("is_default", False)),
		status_id=row.status_id,
		type=str(vocabulary.types.get(row.type_id, {}).get("key", "")),
		type_label=str(vocabulary.types.get(row.type_id, {}).get("label", "")),
		type_category=str(vocabulary.types.get(row.type_id, {}).get("category", "")),
		type_is_default=bool(vocabulary.types.get(row.type_id, {}).get("is_default", False)),
		type_id=row.type_id,
		owner_id=row.owner_id,
		tags=vocabulary.tags.get(row.id, []),
		relevance=row.relevance,
		archived_at=row.archived_at,
		deleted_at=row.deleted_at,
		created_at=row.created_at,
		updated_at=row.updated_at,
		content_updated_at=row.content_updated_at,
		created_by=row.created_by,
		updated_by=row.updated_by,
		version=row.version,
	)


def _side_of_a_change (
	value: typing.Any, *, lookup: str | None, vocabulary: Vocabulary
) -> str | None:
	"""Return one side of a change as words, or ``None`` where there is nothing worth saying.

	**An identifier is never rendered, whether or not we can name it** — `#1430`, decision
	`#1429`. A UUID in a journal is noise a reader has to learn to skip, and the phrase alone —
	*changed how it repeats* — is shorter and just as honest. So a column nobody has declared a
	lookup for degrades to silence rather than to sixteen bytes of hex, and a column added
	tomorrow is unhelpful here rather than wrong.

	**Whether it is an id is decided by parsing, not by the column's name.** ``event.changes``
	is JSON, so both backends hand back a string; a name ending ``_id`` is a hint about which
	table to ask and never about what the value is.
	"""

	if value is None:
		return None

	found = subroutine.domain.events.identifier(value)

	if found is None:
		# A date, a number, a flag, a piece of text. What was stored is already the answer —
		# except for an instant, which is stored to the microsecond and reads as machine
		# output: *whether it is done: nothing to 2026-08-27T17:03:27.771155+00:00*.
		#
		# **Truncated rather than converted**, and the offset is kept. This layer has no reader
		# zone — a change's value is not a column any surface passes a timezone for — and
		# inventing one here is the defect `#773` and `#1296` were both filed for. Shorter and
		# still unambiguous is the whole of the improvement being claimed.
		return _to_the_minute(value)

	if lookup == subroutine.domain.journal.USER:
		username = _username(vocabulary, found)

		return None if username is None else principal_named(
			username,
			is_agent=_is_agent(vocabulary, found),
			answers_to=_answers_to(vocabulary, found),
		)

	# **By the label a row shows** (`#2830`, Simon's): *"In progress" to "Done"*, where the
	# key read *"in_progress" to "done"* under a row saying *In progress*.
	if lookup == subroutine.domain.journal.STATUS:
		return _label_of(vocabulary.statuses, found)

	if lookup == subroutine.domain.journal.TYPE:
		return _label_of(vocabulary.types, found)

	if lookup == subroutine.domain.journal.PROJECT:
		# **The path rather than the key**, because a key stopped naming one project with
		# `#957` — `dist` no longer says where an item lives. Falls back to the key for a row
		# whose path could not be composed, which is what `Task` does one field along.
		return vocabulary.project_paths.get(found) or _key_of(vocabulary.projects, found)

	if lookup == subroutine.domain.journal.TASK:
		ref = vocabulary.parents.get(found, {}).get("ref")

		return None if ref is None else f"#{ref}"

	return None


def _to_the_minute (value: typing.Any) -> str:
	"""Return a stored value as text, cutting an instant back to the minute it names.

	Anything that is not an instant comes back untouched, so this is safe to call on every
	value rather than on the ones somebody remembered were dates.
	"""

	text = str(value)

	try:
		moment = datetime.datetime.fromisoformat(text)

	except ValueError:
		return text

	# `isoformat` with a minutes cap keeps the offset and drops the seconds and microseconds,
	# so `2026-08-27T17:03:27.771155+00:00` becomes `2026-08-27 17:03+00:00`.
	return moment.isoformat(sep=" ", timespec="minutes")


def _key_of (loaded: dict[uuid.UUID, dict[str, typing.Any]], which: uuid.UUID) -> str | None:
	"""Return a vocabulary row's key, or ``None`` when it was not in the batch."""

	key = loaded.get(which, {}).get("key")

	return None if key is None else str(key)


def _label_of (loaded: dict[uuid.UUID, dict[str, typing.Any]], which: uuid.UUID) -> str | None:
	"""Return a vocabulary row's label, its key where it has none, or ``None`` when it is absent."""

	label = loaded.get(which, {}).get("label")

	return str(label) if label else _key_of(loaded, which)


def journal_entry (
	row: subroutine.db.models.activity.Event,
	*,
	vocabulary: Vocabulary,
	unseen: typing.Mapping[uuid.UUID, subroutine.domain.events.Unseen],
	described: dict[uuid.UUID, subroutine.domain.events.Described] | None = None,
	bodies: dict[uuid.UUID, subroutine.domain.journal.Said] | None = None,
	zones: typing.Mapping[uuid.UUID, str] | None = None,
) -> JournalEntry | None:
	"""Render one thing that happened — `#1430`, decision `#1429`.

	``zones`` is :func:`subroutine.domain.events.zones_then`: the zone a row's dates were written
	in, where the item's has moved since (`SR#5138`). **``None`` where nothing is left to say**
	(`SR#5318`): each line the row had was a date reading the same on both sides.

	Three joins the audit log deliberately does not carry: what a comment said, who the actor
	was, and what the values inside ``changes`` mean. **All three arrive as batches** loaded
	once for the page, because a renderer that queried per row is `#39`'s N+1 in the one place
	that pages fifty rows at a time — which is the mistake :func:`event` next door records not
	making.

	``described`` and ``bodies`` are optional and absent means null rather than a lookup, for
	that same reason. ``vocabulary`` is required: an actor's name is the one thing every reader
	of a journal wants, and a defaulted argument here would let a call site forget and answer
	null silently — which is `#986`'s rule that passing null when you have not looked is a lie
	rather than an omission.
	"""

	# **Never a reference where a text belongs** (`#4297`).
	subroutine.domain.events.refuse_a_kept_reference(row.changes)

	about = None

	if described is not None:
		about = described.get(row.subject_id or row.entity_id)

	kind = None

	if about is not None and about.type_id is not None:
		kind = vocabulary.types.get(about.type_id)

	written_in = None if zones is None else zones.get(row.id)
	changed = []
	left_out = False

	# **The other end of a link, or a project, parent or series, the reader cannot see, said as
	# unseen** (`SR#4575`, `SR#5148`), and required, so no renderer can forget it: ``unseen`` is
	# :func:`subroutine.domain.events.unseen_ends`.
	changes = subroutine.domain.events.shown(
		row.changes if isinstance(row.changes, dict) else None, unseen.get(row.id)
	)

	if changes is not None:
		moved = {field: sides for field, sides in changes.items() if isinstance(sides, dict)}

		for field in moved:
			# **One line per fact** (decision `#2823`): a flag, who assigned it, a claim's times,
			# a repeat's other columns and the moment something was finished are left out
			# wherever the fact they belong to moved too.
			if any(other in moved for other in _FOLDED_INTO.get(field, ())):
				continue

			shape = {
				"said": field_in_words(field, entity_type=row.entity_type),
				"empty": "never" if field in _NEVER else "nobody" if field in _NOBODY else "nothing",
				"quoted": field in _QUOTED,
				"dated": field in _DATED,
			}

			# **The phrase alone for a whole text** (`#2728`), before either side is read, so no
			# rendering of a value can reach one — and for a column whose values a person does
			# not read (:data:`_SAID_ALONE`).
			if field in subroutine.domain.journal.WHOLE_TEXTS or field in _SAID_ALONE:
				changed.append(Change(field=field, **shape))

				continue

			before = _moved_in_words(
				field, moved, "from", vocabulary=vocabulary, about=about, written_in=written_in
			)
			after = _moved_in_words(
				field, moved, "to", vocabulary=vocabulary, about=about, written_in=written_in
			)

			# **A date reading the same on both sides says nothing** (`SR#5318`, L-2 of the cold
			# review of 2026-11-11): re-dated to the same day in another zone, the stored instant
			# moves with the zone, and the zone's own line beside it says what moved. **Dates
			# only**: two statuses or two people sharing a name are two things, and saying so is
			# true.
			if shape["dated"] and before is not None and before == after:
				left_out = True

				continue

			changed.append(Change(field=field, before=before, after=after, **shape))

	# **Two changes can share a phrase, and then the phrase is the wrong word to use.**
	# `field_in_words` maps `importance` and `urgency` both to *how it is ranked*, which is
	# right for the feed — it prints field names deduped through a set — and wrong here, where
	# the values are shown and *how it is ranked: nothing to 4* twice is a riddle. Found by
	# driving it rather than by any test.
	#
	# **Only where it actually collides**, so the good phrasing survives everywhere else.
	said_twice = {
		change.said
		for change in changed
		if sum(1 for other in changed if other.said == change.said) > 1
	}

	for change in changed:
		if change.said in said_twice:
			change.said = change.field.removesuffix("_id").removesuffix("_at").replace("_", " ")

	# **And an entry with nothing left to say is no entry** (`SR#5318`): every line it had read
	# the same on both sides. One that never had a line - somebody made something - is kept.
	if left_out and not changed:
		return None

	# **Only where this entry *is* somebody writing something.** A body keyed on the entity id
	# would otherwise attach a comment's text to the task event that followed it.
	written = (
		None
		if bodies is None or row.entity_type != "comment" or row.entity_id is None
		else bodies.get(row.entity_id)
	)

	return JournalEntry(
		seq=row.seq,
		id=row.id,
		item_ref=None if about is None else about.ref,
		item_title=None if about is None else about.title,
		item_type=None if kind is None else str(kind["key"]),
		# **Only what the vocabulary was given**, and :func:`journal_entries` gives it only the
		# projects this reader may see, so an absent path here is that narrowing's answer.
		item_project_path=(
			None
			if about is None or about.project_id is None
			else vocabulary.project_paths.get(about.project_id)
		),
		actor=(
			None
			if row.actor_user_id is None
			else _side_of_a_change(
				row.actor_user_id,
				lookup=subroutine.domain.journal.USER,
				vocabulary=vocabulary,
			)
		),
		actor_interface=row.actor_interface,
		action=row.action,
		entity_type=row.entity_type,
		said=None if written is None else written.opening,
		said_truncated=written is not None and written.cut,
		changed=changed,
		created_at=row.created_at,
	)


def journal_entries (
	session: sqlalchemy.orm.Session,
	rows: typing.Sequence[subroutine.db.models.activity.Event],
	*,
	principal: subroutine.domain.authentication.Principal,
	workspace_ids: typing.Sequence[uuid.UUID],
) -> list[JournalEntry]:
	"""Render a page of events as a journal, with all three joins loaded once — `#1430`.

	**The one place the join happens, so two transports cannot answer differently.** This is
	`clients/local` and the HTTP route both, for the reason `subroutine/views.py` sits outside
	the `api` package at all: a journal assembled twice is two renderings of one question, and
	this codebase has already shipped four of those for a link line.

	**Four queries for a page of any size** — the descriptions, the comment bodies, and the
	vocabulary's own batches — rather than one per row per join, which at fifty rows and three
	joins is `#39` arriving three times over.

	**The vocabulary is asked only for what this page names.** A journal of claims and links
	touches no status and no project, and the batches are empty rather than fetching a
	workspace's whole vocabulary to render nothing.

	**And only for what this reader may see named** (`#2726`), which is why the reader is
	required rather than defaulted: a journal that forgot to pass one would name a private
	project to everybody, correctly, from the only argument it was given.

	**An item's type and place come out of the descriptions** (`#2727`), which load the item's
	row to name it anyway, so they join the vocabulary's batches and add nothing per row.
	"""

	described = subroutine.domain.events.descriptions(session, rows)
	bodies = subroutine.domain.journal.said(session, rows)
	wanted = subroutine.domain.journal.wanted(rows, described)

	# **One question per kind for what the page names and what its changes may show** (`SR#5290`,
	# L-6 of the cold review of 2026-11-11): the two were asked separately, of the same rows.
	unseen, seen = subroutine.domain.events.unseen_ends_and_named(
		session,
		principal,
		rows,
		also={
			lookup: wanted[lookup]
			for lookup in (subroutine.domain.journal.PROJECT, subroutine.domain.journal.TASK)
		},
	)
	needed = subroutine.domain.journal.readable_only(
		session, wanted, principal=principal, workspace_ids=workspace_ids, seen=seen
	)

	vocabulary = Vocabulary(
		session,
		user_ids=needed[subroutine.domain.journal.USER],
		status_ids=needed[subroutine.domain.journal.STATUS],
		type_ids=needed[subroutine.domain.journal.TYPE],
		project_ids=needed[subroutine.domain.journal.PROJECT],
		# **Under `parent_ids`, which is the batch that carries a task's ref and title.**
		# `task_ids` is for readiness — it decides what is blocked — and would fetch the rows
		# and answer a different question about them.
		parent_ids=needed[subroutine.domain.journal.TASK],
		# **Names, and never a colour or a hidden status** (`#2765`): an entry names its item's
		# project and draws nothing from its settings, so the walk is left out.
		project_settings=False,
	)

	zones = subroutine.domain.events.zones_then(session, rows, dated=_DATED)

	entries = (
		journal_entry(
			row, vocabulary=vocabulary, unseen=unseen, described=described, bodies=bodies,
			zones=zones
		)
		for row in rows
	)

	return [entry for entry in entries if entry is not None]


def comment (
	row: subroutine.db.models.activity.Comment, vocabulary: Vocabulary
) -> Comment:
	"""Render one comment.

	**The vocabulary is required rather than defaulted**, unlike :func:`event`'s ``described``.
	That one is genuinely optional — an event's description is expensive and several callers
	have nothing useful to say — where an author is one name every reader of a comment wants.
	A defaulted argument here would let a call site forget and answer ``null`` silently, which
	is `#640`'s shape: the rule right, the display right, and no wire between them.
	"""

	return Comment(
		id=row.id,
		body=row.body,
		entity_type=row.entity_type,
		entity_id=row.entity_id,
		workspace_id=row.workspace_id,
		author_id=row.author_id,
		author=_username(vocabulary, row.author_id),
		deleted_at=row.deleted_at,
		created_at=row.created_at,
		updated_at=row.updated_at,
		version=row.version,
	)


def event (
	row: subroutine.db.models.activity.Event,
	described: dict[uuid.UUID, subroutine.domain.events.Described] | None,
	*,
	unseen: typing.Mapping[uuid.UUID, subroutine.domain.events.Unseen],
) -> Event:
	"""Render one event.

	No vocabulary argument: an event's ``action`` is an open string rather than a seeded
	vocabulary row (§5.11), so there is nothing to batch-load and nothing to resolve.

	``described`` is the batch from :func:`subroutine.domain.events.descriptions`, keyed by the
	id each event is about. **Optional, and absent means null rather than a lookup** — a
	renderer that quietly queried per row would be `#39`'s N+1 reintroduced in the one place
	that pages fifty rows at a time.
	"""

	# **Never a reference where a text belongs** (`#4297`).
	subroutine.domain.events.refuse_a_kept_reference(row.changes)

	about = None

	if described is not None:
		about = described.get(row.subject_id or row.entity_id)

	return Event(
		seq=row.seq,
		id=row.id,
		item_ref=None if about is None else about.ref,
		item_title=None if about is None else about.title,
		entity_type=row.entity_type,
		entity_id=row.entity_id,
		workspace_id=row.workspace_id,
		subject_type=row.subject_type,
		subject_id=row.subject_id,
		action=row.action,
		# **The other end of a link, or a project, parent or series, the reader cannot see, said as
		# unseen** (`SR#4575`, `SR#5148`): ``unseen`` is
		# :func:`subroutine.domain.events.unseen_ends`, required so that no renderer can forget it.
		changes=subroutine.domain.events.shown(
			None if row.changes is None else dict(row.changes), unseen.get(row.id)
		),
		actor_user_id=row.actor_user_id,
		actor_token_id=row.actor_token_id,
		actor_interface=row.actor_interface,
		created_at=row.created_at,
	)


def edge (found: subroutine.domain.links.Edge, vocabulary: Vocabulary) -> Edge:
	"""Render one link as a stored fact rather than as somebody's view of it."""

	return Edge(
		id=found.id,
		link_type=found.link_type,
		label=found.label,
		source=Unseen() if found.source is None else _end(found.source, vocabulary),
		target=Unseen() if found.target is None else _end(found.target, vocabulary),
		link_category=found.category,
		created_at=found.created_at,
		created_by=found.created_by,
	)


#: The one field a link's end knows that the item it points at does not: which table the ref is
#: in. Everything else on :class:`LinkEnd` is a field of the item, which is what lets the rest
#: be projected rather than assembled.
#:
#: **``is_complete`` was here too until `#1281`**, on the grounds that "finished" was a link's
#: own question (`#210`). It stopped being one when a task learned to answer it: the two
#: derivations read the same row and the same column, and a document takes the declared default
#: either way. Keeping it would have left the one fact this arc is about — *is it over* —
#: computed in two places on one page.
_ENDS_OWN_FIELDS = ("entity_type",)


def _end (end: subroutine.domain.links.End, vocabulary: Vocabulary) -> LinkEnd:
	"""Render one end of a link, as a projection of that item's own rendering — `#970`.

	**Projected rather than assembled, and that is the whole design.** Every field here except
	the two above is a field of :class:`Task` or :class:`Document`, so taking them off the
	rendering makes a link line's facts *the same facts as a row's* by construction — one
	status lookup, one project address, one username resolution, one description of a repeat.
	Assembling them here would have been a second reading of six things, which is this
	codebase's signature defect and is exactly how the four renderings of a link line came to
	disagree in the first place (`#583`, `#674`).

	**Adding a field to :class:`LinkEnd` needs no change here**, which is the property worth
	having: the guard in ``tests/test_web.py`` says which fields the browser's ``marks`` reads,
	and declaring one is all it takes to carry it.

	**A document takes the declared default for anything only a task has.** A deadline, a
	deferral, a lease and a repeat are task-only, and a document is not silent about them
	because nobody loaded them — it is silent because it cannot have them.
	"""

	if end.row is None:
		return LinkEnd(entity_type=end.entity_type, id=end.id, ref=end.ref, title=end.title)

	rendered: Task | Document = (
		task(end.row, vocabulary)
		if isinstance(end.row, subroutine.db.models.work.Task)
		else document(end.row, vocabulary)
	)

	return _projected(rendered, entity_type=end.entity_type)


def _projected (rendered: "Task | Document", *, entity_type: str) -> LinkEnd:
	"""Take a rendered item down to the fields a link's end publishes.

	**Extracted so there is one projection rather than two** (`#1287`). :func:`_end` reaches
	this from a resolved link; the agenda reaches it from a blocker it resolved itself, and a
	second copy of *which fields an end carries* is the pair that comes to disagree — which is
	the defect :class:`LinkEnd` was built to end rather than to repeat.
	"""

	return LinkEnd(
		entity_type=entity_type,
		**{
			name: getattr(rendered, name, field.default)
			for name, field in LinkEnd.model_fields.items()
			if name not in _ENDS_OWN_FIELDS
		},
	)


def link (related: subroutine.domain.links.Related, vocabulary: Vocabulary) -> Link:
	"""Render one link, from the point of view of the item it was asked about.

	Takes the domain's own :class:`~subroutine.domain.links.Related` rather than the stored
	row, because working out which end is "the other one" and which way round the label reads
	is the domain's job and is already done by the time this is called.
	"""

	return Link(
		id=related.id,
		link_type=related.link_type,
		link_category=related.link_category,
		label=related.label,
		direction=related.direction,
		other=Unseen() if related.other is None else _end(related.other, vocabulary),
		created_at=related.created_at,
		created_by=related.created_by,
	)


def links (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	related: typing.Sequence[subroutine.domain.links.Related],
) -> list[Link]:
	"""Render one item's links, with a single vocabulary across every end they reach.

	**Plural because the vocabulary is**, which is the whole reason this exists rather than a
	comprehension at each call site: a link's end now carries a status, a type, a project
	address and two usernames, and resolving those per link would be `#39`'s N+1 arriving on
	the one surface built to save a reader from opening five items.
	"""

	vocabulary = Vocabulary.for_link_ends(
		session, reader, [one.other for one in related if one.other is not None]
	)

	return [link(one, vocabulary) for one in related]


def beneath (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	found: typing.Sequence[subroutine.domain.links.Beneath],
) -> list[Beneath]:
	"""Render a dependency walk, with one vocabulary across every item in it — `#1358`.

	:func:`links`' rule at a different width: a tree of thirty items resolving its own status,
	project address and usernames per row would be `#39`'s N+1 on the one surface built to save
	a reader from opening thirty items.
	"""

	vocabulary = Vocabulary.for_link_ends(session, reader, [one.end for one in found])

	return [
		Beneath(depth=one.depth, item=_end(one.end, vocabulary), stopped=one.stopped)
		for one in found
	]


def verification (
	row: subroutine.db.models.work.Verification, *, ref: int, recorded_by: str | None
) -> Verification:
	"""Render one record of what was checked."""

	return Verification(
		id=row.id,
		task_ref=ref,
		passed=row.passed,
		summary=row.summary,
		output_excerpt=row.output_excerpt,
		ran_at=row.ran_at,
		tree_hash=row.tree_hash,
		commit_sha=row.commit_sha,
		recorded_by=recorded_by,
		created_at=row.created_at,
	)


def governing (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	found: typing.Sequence[subroutine.domain.links.Governs],
) -> list[Governing]:
	"""Render what governs one item, with a single vocabulary across every end.

	**The ancestors an inherited rule names go into the same vocabulary** (`#1354`), rather
	than being rendered from a second reading of the same three lookups. They are ends of the
	same shape and `#970`'s argument does not weaken for being one field along.
	"""

	vocabulary = Vocabulary.for_link_ends(
		session,
		reader,
		[one.document for one in found]
		+ [one.inherited_from for one in found if one.inherited_from is not None],
	)

	return [
		Governing(
			link_type=one.link_type,
			document=_end(one.document, vocabulary),
			inherited_from=(
				None if one.inherited_from is None else _end(one.inherited_from, vocabulary)
			),
		)
		for one in found
	]


def proposal (
	proposed: subroutine.domain.links.Proposed, vocabulary: Vocabulary
) -> Proposal:
	"""Render one proposed link, from the point of view of the item it was asked about."""

	return Proposal(
		link_type=proposed.link_type,
		label=proposed.label,
		direction=proposed.direction,
		other=_end(proposed.other, vocabulary),
		because=proposed.because,
	)


def proposals (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	found: typing.Sequence[subroutine.domain.links.Proposed],
) -> list[Proposal]:
	"""Render one item's proposed links, with a single vocabulary across every end."""

	vocabulary = Vocabulary.for_link_ends(session, reader, [one.other for one in found])

	return [proposal(one, vocabulary) for one in found]


#: How many of the things referring to an item ``show`` prints, at a terminal and to an agent
#: (`#1232`). **The latest of them**, as ``show`` keeps the latest comments: the list is a
#: record read oldest first, and on a well-connected item the newest references are the live
#: ones. **Measured on 2026-09-17** over 260 items sampled from the served instance: a median
#: of 5, 16 at the 90th percentile, 50 at the 99th and 91 at worst - so 20 cuts about one item
#: in fourteen and leaves the ordinary one as it was. The heading still counts every one.
REFERENCES_SHOWN = 20

#: The most suggested links ``show`` offers (`#1232`). **Above it, none**, and the heading still
#: counts them: a suggestion is an offer, and a list of fifty is not one anybody reads, while the
#: first ten of it would be the ten the order happened to put first. The same sample had a
#: median of 1, none on 104 of the 260, 13 at the 95th percentile and 56 at worst, so this
#: withholds them on about one item in seventeen.
SUGGESTIONS_OFFERED = 10


def references_shown (referring: typing.Sequence[Backlink]) -> list[Backlink]:
	"""Return the references ``show`` prints: the latest :data:`REFERENCES_SHOWN`, oldest first."""

	return list(referring[-REFERENCES_SHOWN:])


def suggestions_offered (proposed: typing.Sequence[Proposal]) -> list[Proposal]:
	"""Return the suggested links ``show`` offers: every one, or none above :data:`SUGGESTIONS_OFFERED`."""

	return list(proposed) if len(proposed) <= SUGGESTIONS_OFFERED else []


def edges (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	found: typing.Sequence[subroutine.domain.links.Edge],
) -> list[Edge]:
	"""Render a page's links, with a single vocabulary across every end they reach.

	``?include=links`` exists to remove an N+1 from the caller (§8.4), so one here would be a
	joke at their expense — which is the comment the two listings that call this already
	carry about the query behind it.
	"""

	vocabulary = Vocabulary.for_link_ends(
		session,
		reader,
		[end for one in found for end in (one.source, one.target) if end is not None],
	)

	return [edge(one, vocabulary) for one in found]


def workspace (
	row: subroutine.db.models.identity.Workspace, *, prioritised: str | None
) -> Workspace:
	"""Render one workspace.

	No vocabulary argument: a workspace has no status or item type to resolve, which is what
	makes it the one entity here that needs no batch loading.
	"""

	return Workspace(
		id=row.id,
		slug=row.slug,
		title=row.title,
		description=row.description,
		timezone=row.timezone,
		prioritised_project=prioritised,
		settings=dict(row.settings or {}),
		deleted_at=row.deleted_at,
		created_at=row.created_at,
		updated_at=row.updated_at,
		version=row.version,
	)


def project (
	row: subroutine.db.models.project.Project, vocabulary: Vocabulary
) -> Project:
	"""Render one project."""

	status = vocabulary.statuses.get(row.status_id, {})

	return Project(
		id=row.id,
		key=row.key,
		path=vocabulary.project_paths.get(row.id, ""),
		title=row.title,
		description=row.description,
		workspace_id=row.workspace_id,
		parent_id=row.parent_id,
		depth=row.depth,
		visibility=row.visibility,
		template=row.template,
		is_inbox=row.is_inbox,
		owner_id=row.owner_id,
		status=str(status.get("key", "")),
		status_label=str(status.get("label", "")),
		status_category=str(status.get("category", "")),
		status_is_default=bool(status.get("is_default", False)),
		status_id=row.status_id,
		settings=dict(row.settings),
		hidden_statuses=list(vocabulary.hidden_statuses.get(row.id, ())),
		hidden_document_statuses=list(vocabulary.hidden_document_statuses.get(row.id, ())),
		archived_at=row.archived_at,
		deleted_at=row.deleted_at,
		created_at=row.created_at,
		updated_at=row.updated_at,
		created_by=row.created_by,
		updated_by=row.updated_by,
		version=row.version,
	)


#: How each kind of event reads, by the **entity** it is about (`#1115`).
#:
#: **The entity decides, not the subject**, and reading it the other way was a defect on every
#: surface at once. Since `#52` a comment's event names the comment and carries the
#: commented-on item as its ``subject`` — so ``subject_type is not None`` looks like a comment
#: marker and is not: ``domain.links`` sets it too, deliberately, so a link event can name the
#: far end and be scoped by it. The predicate means *this event is about something other than
#: the item*, and both readers had it as *this event is a comment*.
#:
#: **Both copies agreed, which is why nothing caught it.** This codebase's signature defect is
#: two copies that disagree; here they were byte-identical and both wrong, so every
#: cross-surface comparison passed. Consistency mistaken for correctness is the one shape a
#: transport-equivalence suite structurally cannot see — hence one function rather than two
#: corrected copies.
_HAPPENED: dict[tuple[str, str], str] = {
	("comment", "created"): "commented",
	("comment", "updated"): "edited a comment",
	("comment", "deleted"): "deleted a comment",
	("link", "created"): "linked it to something",
	("link", "deleted"): "unlinked it from something",
}


#: What a changed column is called by the person reading about it — `#1187`, and since decision
#: `#2823` its plain name.
#:
#: **Moved here from `cli/personal` on 2026-08-24**, where it had served one surface since it was
#: written, so the terminal, the agent tools and the browser all answer from one map.
#:
#: **Plain names since decision `#2823`** (Simon, 2026-09-17). The terminal built this map to
#: satisfy §13.5b — a status change would otherwise have printed one of the words that path
#: never used — and so said *how it is going*, *where it is filed* and *which list it is in*.
#: *"'status' and 'workspace' are core terms for the product, we should use them"*, and project
#: the same day, so the phrases written to avoid them went, with the rest of their family.
#: **A behaviour reads as what it does** (*repeats*, *deferred until*) and a thing by its name.
#:
#: Several columns share a name deliberately: a date and its all-day flag are one fact to a
#: reader and always move together, so listing both says the same thing twice.
#: :data:`_FOLDED_INTO` is which one a line keeps.
_A_CHANGE_TO = {
	"assignee_id": "assignee",
	"assigned_by_id": "assigned by",
	"claimed_by_id": "holder",
	"claim_expires_at": "held until",
	"claimed_at": "held since",
	"completed_at": "completed",
	"due_at": "deadline",
	"due_is_all_day": "deadline",
	"estimate_minutes": "time estimate",
	"importance": "importance",
	"urgency": "urgency",
	"parent_task_id": "parent",
	"project_id": "project",
	# The rule with what qualifies it, as a row repeats by it (`#2825`).
	"recurrence": "repeats",
	"recurrence_anchor": "repeats",
	"recurrence_rule": "repeats",
	"recurrence_text": "repeats",
	# **Joins the family rather than naming the join** (`#1310`). This column moving means the
	# row was attached to a series or taken out of one, which is a change to how it repeats —
	# and *template* is a word this product deliberately never says to a person, since
	# `THE_SERIES` is "the repeat itself" and `FROM_THE_REPEAT` is "from repeat".
	"recurrence_template_id": "repeats",
	"recurrence_trigger": "repeats",
	# Says whether this row is the repeat itself rather than one turn of it, which is the same
	# fact about repeating that the four above carry.
	"is_template": "repeats",
	"reminder_minutes": "reminder",
	"snoozed_until": "deferred until",
	"snoozed_is_all_day": "deferred until",
	"spent_minutes": "time spent",
	"starts_at": "starts",
	"starts_is_all_day": "starts",
	"ends_at": "ends",
	"status_id": "status",
	"type_id": "type",
	"owner_id": "owner",
	# A project's starting shape. Read by nothing today — the column is kept for `#1029` — and
	# it is here because the guard beside this asks every column rather than the ones that have
	# moved so far.
	"template": "setup",
	"timezone": "timezone",
	# Never moves on an item — §5.4 refuses a cross-workspace move outright — and it is here
	# because the guard beside this asks every column rather than the ones that have moved so
	# far. A phrase for something that cannot happen costs a line; a leak costs the rule.
	"workspace_id": "workspace",
}


#: A column a journal line leaves out when another column of the same fact moved in the same
#: change — decision `#2823`'s *one line per fact*.
#:
#: **The flag goes, and what it qualifies stays**: a deadline and whether it is all day are
#: one fact, and the flag's value is how the date is written rather than a line of its own. So
#: are an assignee and who assigned it, a claim and its times, a repeat's rule and the columns
#: beside it, and a status and the moment it was finished — *status: "Blocked" to "Done"* says
#: what *completed: never to 17 Sep* would say again.
#:
#: Left out only where one of the values moved too. A flag alone still says its fact changed,
#: by its name and nothing else.
_FOLDED_INTO: dict[str, tuple[str, ...]] = {
	"due_is_all_day": ("due_at",),
	"starts_is_all_day": ("starts_at", "ends_at"),
	"snoozed_is_all_day": ("snoozed_until",),
	"assigned_by_id": ("assignee_id",),
	"claim_expires_at": ("claimed_by_id",),
	"claimed_at": ("claimed_by_id",),
	"recurrence_text": ("recurrence", "recurrence_rule", "recurrence_template_id"),
	"recurrence_anchor": ("recurrence", "recurrence_rule", "recurrence_template_id"),
	"recurrence_trigger": ("recurrence", "recurrence_rule", "recurrence_template_id"),
	"is_template": ("recurrence", "recurrence_rule", "recurrence_template_id"),
	# Joining a series and taking its rule are one change to how it repeats (`#2825`).
	"recurrence_template_id": ("recurrence",),
	"completed_at": ("status_id",),
}

#: Columns whose values say nothing a person reads, so a line about one is its name alone.
#:
#: **A flag is how a date is written**, not a fact to print as *True to False*, and a repeat's
#: typed words, anchor and trigger are what its rule already describes — `#925`'s rule that a
#: repeat is read back from what was stored, never from what somebody typed.
_SAID_ALONE = frozenset(
	{
		"due_is_all_day",
		"starts_is_all_day",
		"snoozed_is_all_day",
		"is_template",
		"recurrence_text",
		"recurrence_anchor",
		"recurrence_trigger",
	}
)

#: The dated columns, each with the flag that says whether it is a whole day (`None` for an
#: instant, which always has its o'clock).
#:
#: **One flag for both edges of a span** — `#1235`: ``starts_is_all_day`` describes ``ends_at``
#: too, because a field that cannot take two values is not a field.
_DATED: dict[str, str | None] = {
	"due_at": "due_is_all_day",
	"starts_at": "starts_is_all_day",
	"ends_at": "starts_is_all_day",
	"snoozed_until": "snoozed_is_all_day",
	"completed_at": None,
	"claim_expires_at": None,
	"claimed_at": None,
}

#: The columns held in minutes, and how a value is written with its unit — `show`'s words.
_DURATIONS: dict[str, str] = {
	"estimate_minutes": "{}",
	"spent_minutes": "{}",
	"reminder_minutes": "{} before",
}

#: What an empty side reads as (Simon, 2026-09-17: *where the item is a date/time — "nothing"
#: could become "never"*). *Never* suits a repeat as well as a date, and *nobody* is the same
#: idea for a person; every other empty side is *nothing*.
_NEVER = frozenset({*_DATED, "recurrence", "recurrence_rule", "recurrence_template_id"})
_NOBODY = frozenset({"assignee_id", "assigned_by_id", "claimed_by_id", "owner_id"})

#: The values quoted on the way out: a name somebody chose - a status, a type, a project or a
#: workspace - so one containing " to " cannot read as a riddle. Dates, durations, numbers and
#: people are never quoted, and a title never arrives here with a value: an entry says only that
#: it changed (:data:`subroutine.domain.journal.WHOLE_TEXTS`).
_QUOTED = frozenset({"status_id", "type_id", "project_id", "workspace_id"})


#: What a changed column is called on one kind of row, where that differs from the others - `SR#4573`.
#: **A document's owner is its maintainer** (decision `#4523`): attribution with no authority, as a
#: task's assignee is, where a project's owner decides who sees it. The column keeps its name.
_A_CHANGE_TO_ON: dict[tuple[str | None, str], str] = {("document", "owner_id"): "maintainer"}


def field_in_words (name: str, *, entity_type: str | None = None) -> str:
	"""Return what a person calls the thing that changed - on ``entity_type``'s kind of row, if named.

	The internal suffixes come off anything unmapped — ``_id`` names a row nobody can see and
	``_at`` says nothing a reader needs — so a column added tomorrow reads as words rather than
	as a schema. ``title`` and ``description`` are already what they are called, which is why
	most fields are not in the table above.

	Public because three surfaces render an event and none of them may answer this its own way.
	"""

	if (entity_type, name) in _A_CHANGE_TO_ON:
		return _A_CHANGE_TO_ON[(entity_type, name)]

	if name in _A_CHANGE_TO:
		return _A_CHANGE_TO[name]

	for suffix in ("_is_all_day", "_id", "_at"):
		name = name.removesuffix(suffix)

	return name.replace("_", " ")


def fields_in_words (
	names: typing.Iterable[str], *, entity_type: str | None = None
) -> list[str]:
	"""Return what changed as the names a person reads, one per fact — decision `#2823`.

	The feed's half of the rule :func:`journal_entry` applies to values: a column is left out
	when a column of the same fact moved with it (:data:`_FOLDED_INTO`), so marking something
	done reads *changed status* rather than *changed completed, status*.
	"""

	present = set(names)

	return sorted(
		{
			field_in_words(name, entity_type=entity_type)
			for name in present
			if not any(other in present for other in _FOLDED_INTO.get(name, ()))
		}
	)


def change_in_words (
	change: Change, *, day: typing.Callable[[str], str] | None = None
) -> str:
	"""Return one change as the line a person reads — decision `#2823`, in one place.

	*deadline: never to 2026-09-18*, *status: "Open" to "Blocked"*, *assignee: nobody to @si*.
	A change naming neither side is its name alone, which is what a whole text always is here.

	``day`` writes a dated side in a surface's own style. **Absent, the ISO form stands**, which
	is what an agent is sent; the terminal passes the way it writes a date. The browser has the
	same rule in ``journal.js``, and a test drives both over the same changes.
	"""

	if change.before is None and change.after is None:
		return change.said

	before = _side_in_words(change, change.before, day)
	after = _side_in_words(change, change.after, day)

	return f"{change.said}: {before} to {after}"


def _side_in_words (
	change: Change, value: str | None, day: typing.Callable[[str], str] | None
) -> str:
	"""Return one side of a change as it is read: its empty word, a day, quoted, or as it is."""

	if value is None:
		return change.empty

	# **Never quoted** (`SR#5148`): it is not a name somebody chose, and quoted it reads as one.
	if value == subroutine.domain.scoping.UNSEEN:
		return value

	if change.dated and day is not None:
		return day(value)

	return f'"{value}"' if change.quoted else value


def _moved_in_words (
	field: str,
	moved: dict[str, dict[str, typing.Any]],
	side: str,
	*,
	vocabulary: Vocabulary,
	about: subroutine.domain.events.Described | None,
	written_in: str | None = None,
) -> str | None:
	"""Return one side of one change as words, or ``None`` where it is empty — decision `#2823`.

	``moved`` is the whole change, because a date is written by the flag that moved beside it
	and a repeat's rule by the anchor that did. ``side`` is ``"from"`` or ``"to"``. ``written_in``
	is the zone the change was made in where the item's has moved since (`SR#5138`).
	"""

	value = moved[field].get(side)

	if value is None:
		return None

	# **A link's end its reader cannot see is said as unseen** (`SR#5136`), as every other surface
	# says it: the journal's ``after`` for it was the stored marker's own repr,
	# ``{'visible': False}``.
	if value == subroutine.domain.events.UNSEEN_END:
		return subroutine.domain.scoping.UNSEEN

	if field in _DATED:
		return _dated_in_words(field, value, moved, side, about=about, written_in=written_in)

	if field in _DURATIONS:
		try:
			minutes = int(value)

		except (TypeError, ValueError):
			return str(value)

		return _DURATIONS[field].format(subroutine.domain.durations.humanize(minutes))

	if field == "recurrence":
		# **As it was recorded** (`#2825`): the rule with the anchor beside it, so the entry reads
		# the same after the series changes again.
		rule = value.get("rule") if isinstance(value, dict) else None

		return None if rule is None else _repeat_in_words(str(rule), value.get("anchor"))

	if field == "recurrence_rule":
		if "recurrence_anchor" in moved:
			anchor = moved["recurrence_anchor"].get(side)

		else:
			anchor = None if about is None else about.recurrence_anchor

		return _repeat_in_words(str(value), anchor)

	if field == "recurrence_template_id":
		# **The series' rule, never the hidden item holding it** — decision `#2823`. The repeat
		# itself is a row nobody is shown, so its number told a reader nothing, and its rule is
		# what the change was. **Read as the series stands now**, which is the best an entry
		# written before `#2825` can do: every later one records the rule itself, as
		# `recurrence`, and this line folds into it.
		found = subroutine.domain.events.identifier(value)
		series = None if found is None else vocabulary.parents.get(found)

		if series is None or series.get("recurrence_rule") is None:
			return None

		return _repeat_in_words(str(series["recurrence_rule"]), series.get("recurrence_anchor"))

	return _side_of_a_change(
		value, lookup=subroutine.domain.journal.NAMED_BY.get(field), vocabulary=vocabulary
	)


def _dated_in_words (
	field: str,
	value: typing.Any,
	moved: dict[str, dict[str, typing.Any]],
	side: str,
	*,
	about: subroutine.domain.events.Described | None,
	written_in: str | None = None,
) -> str:
	"""Return a dated side as ``2026-09-18`` or ``2026-09-18T17:00``, in the item's own zone.

	**Whole or not is read from the flag, never from the clock** (`#1298`): the flag's own side
	where it moved in this change, and the item's flag as it stands where it did not. §6.5 puts
	an all-day deadline at the last microsecond of its day, so *"is it midnight"* would call
	every one of them timed.

	**In the item's zone**, like every date this product writes (decision `#1088`): converting to
	a reader's clock would move an o'clock, and a whole day to a different day. **The zone it had
	when this was written** (`SR#5138`): its own side where the zone moved in this same change, as
	the flag is read; ``written_in`` where it has moved since; and the item's zone now otherwise.
	"""

	try:
		instant = datetime.datetime.fromisoformat(str(value))

	except ValueError:
		return _to_the_minute(value)

	if instant.tzinfo is None:
		instant = instant.replace(tzinfo=datetime.UTC)

	flag = _DATED[field]
	whole = False

	if flag is not None and flag in moved:
		whole = moved[flag].get(side) in (True, "true", "True")

	elif flag is not None and about is not None:
		whole = bool(getattr(about, flag))

	if "timezone" in moved:
		written = moved["timezone"].get(side)

	elif written_in is not None:
		written = written_in

	else:
		written = None if about is None else about.timezone

	zone = written or subroutine.domain.schedule.DEFAULT_TIMEZONE

	if whole:
		return subroutine.domain.schedule.day_in(instant, zone).isoformat()

	return instant.astimezone(subroutine.domain.dates.zone(zone)).strftime("%Y-%m-%dT%H:%M")


def _repeat_in_words (rule: str, anchor: str | None) -> str:
	"""Return a stored repeat as its sentence, or as stored where it cannot be read."""

	try:
		return subroutine.domain.recurrence.describe(rule, anchor=anchor)

	except (ValueError, subroutine.errors.SubroutineError):
		return rule


def _a_link (event: Event) -> str | None:
	"""Return a link event as the relation and both of its ends — ``#15 documents #7``.

	**Both ends rather than the far one**, because the two readers of this disagree about what
	is already on the page: the change feed prints the subject beside this phrase and an item's
	history does not, so naming only the other end says nothing at all in a history. Naming both
	also removes the direction question without needing the inverse label, which the event does
	not carry.

	**It degrades rather than assuming its own payload** (`#302`). The refs come out of
	``changes``, which is exactly what that item may take away — it weighs omitting the far end
	so a reader who cannot see it is told nothing about it. If either end goes, this falls back
	to the wording it replaced, which is then the honest answer rather than a broken one.

	The relation is named by the **key the event stored**, not by today's vocabulary: a workspace
	that renames a relation has not changed what somebody did last week.
	"""

	changes = event.changes or {}
	# **A deletion's ends are under ``from``** (`#3591`), as every delete's values are since
	# `#3131`. Reading ``to`` alone left every unlink saying *unlinked it from something* on the
	# four readers that come through here - an item's history and the change feed, in the
	# terminal and in the agent tools - while the journal beside them named the far end.
	side = "from" if event.action == "deleted" else "to"
	relation = (changes.get("link_type") or {}).get(side)
	source = (changes.get("source") or {}).get(side)
	target = (changes.get("target") or {}).get(side)

	if relation is None or source is None or target is None:
		return None

	verb = "linked" if event.action == "created" else "unlinked"

	return f"{verb} {_an_end(source)} {relation} {_an_end(target)}"


def _an_end (end: typing.Any) -> str:
	"""Return one end of a link as its ref, or as unseen where its reader cannot see it - `SR#5136`.

	**The end a feed says nothing of** (decision `#4521`) arrives as
	:data:`subroutine.domain.events.UNSEEN_END`, and was printed as the marker's own repr: *linked
	#{'visible': False} blocks #12*.
	"""

	if end == subroutine.domain.events.UNSEEN_END:
		return subroutine.domain.scoping.UNSEEN

	return f"#{end}"


def a_link_from_this_side (entry: JournalEntry) -> str | None:
	"""Return a journal entry's link as a phrase, read from the item whose row it sits under.

	**The journal's phrasing rather than the feed's, and they differ on purpose** (`#1430`,
	decision `#1429`). :func:`_a_link` names *both* ends because a feed's row may not name the
	item; a journal row always does, so this names only the **other** end. That is what
	``journal.js`` has said in the browser since `#2826` - *linked it to #4 (documents)* - and
	this is the terminal and the agent tools catching up (`#3127`).

	**Without it three surfaces printed the bare action**, which for a link row is ``created``:
	the link row really was created, so nothing looked wrong, and a linked document appeared
	twice at the same second by the same person with nothing saying which line was the link.
	:func:`action_in_words` **cannot** fix that - it takes an action and no entity type, so it
	is structurally unable to tell a link's ``created`` from an item's.

	**The other end, whichever end this is.** An entry read through the far item names that one,
	so the side to print is the one that is not ``item_ref``.

	**Null only when the entry is not a link at all.** A link this cannot read falls back to
	:data:`_HAPPENED`'s generic phrase rather than to None, because None sends the caller to
	:func:`action_in_words` - which is the defect: for a link that prints *deleted* beside an
	item which still exists, and a reader's obvious inference is that the item was deleted.

	**An unlink names its far end since `#3131`**, so a deletion now reads like a creation and
	this fallback is no longer where a fresh one lands. **It stays reachable, deliberately**:
	those events were not backfilled (`#52`), because inventing a far end from today's links
	would be a claim about the past the data does not support. So every unlink already in a
	history still degrades to *unlinked it from something* - the degradation `#302` asks of
	:func:`_a_link`, one surface along, which reads a fresh unlink's ends as this does since
	`#3591`.
	"""

	if entry.entity_type != "link":
		return None

	generic = _HAPPENED.get((entry.entity_type, entry.action))
	made = entry.action != "deleted"
	side = {one.field: (one.after if made else one.before) for one in entry.changed}
	relation = side.get("link_type")
	ends: dict[str, int | None] = {}

	for field in ("source", "target"):
		# **An end its reader cannot see is said as unseen** (`SR#5136`). The journal says it in
		# :data:`subroutine.domain.scoping.UNSEEN`, and reading that as no number fell back to
		# *linked it to something*, where the link and its kind were known.
		if side.get(field) == subroutine.domain.scoping.UNSEEN:
			ends[field] = None

			continue

		try:
			ends[field] = int(str(side.get(field)))

		except (TypeError, ValueError):
			return generic or action_in_words(entry.action)

	if relation is None:
		return generic or action_in_words(entry.action)

	far = ends["target"] if ends["source"] == entry.item_ref else ends["source"]
	other = subroutine.domain.scoping.UNSEEN if far is None else f"#{far}"

	# **Spaced, because `journal.js`'s `linkOf` spaces it** and this is the same reading on
	# another surface - `relates_to` reads as *relates to* in the browser, and the two saying
	# different things about one event is what this whole item is about. The *feed* keeps the
	# stored key (:func:`_a_link`), which is a different reading and stays as it is.
	return (
		f"{'linked it to' if made else 'unlinked it from'} "
		f"{other} ({str(relation).replace('_', ' ')})"
	)


#: The actions that cannot stand on their own as a verb, and what they read as instead.
#:
#: **`released` is the whole of it** (Simon, 2026-09-17, `#2862`): *released it* reads as a
#: release of code to anybody who writes any, where this is a lease being given up. Naming the
#: claim settles it and keeps `release`, which is what the command is called - so a record an
#: agent reads still says what to type. *claimed* is left alone: nothing else here claims
#: anything.
#:
#: **The browser holds the same words in `journal.js`'s `HELD`**, and `tests/test_web.py`
#: compares the two in both directions (`#2896`), so one cannot gain an action the other says
#: differently.
_AN_ACTION = {
	"released": "released the claim",
}


def action_in_words (action: str) -> str:
	"""Return one action as the verb a person reads, for a line that names the item beside it.

	**Every surface that prints a bare action goes through this** (`#2862`): the journal and the
	change feed at a terminal, the same two in the agent tools, and :func:`happened` below for an
	item's own history. `journal.js` keeps the one phrase in the browser's own words, as it keeps
	:data:`_HAPPENED`'s.

	An action this does not name reads as itself, with an underscore as a space - which is every
	one but the exception above, and what all four surfaces did for all of them before.
	"""

	return _AN_ACTION.get(action, action.replace("_", " "))


def happened (event: Event) -> str:
	"""Return one event as a phrase somebody can read, in one place for every surface.

	**The field names, not the values**, for an ordinary edit. A history is a list of what
	moved; the values are in the item itself, and a ``from``/``to`` pair per field would make
	the commonest entry the longest one. **The names are the reader's, not the database's** —
	see :func:`field_in_words`.
	"""

	if event.entity_type == "link":
		joined = _a_link(event)

		if joined is not None:
			return joined

	said = _HAPPENED.get((event.entity_type, event.action))

	if said is not None:
		return said

	# A kind this does not name yet, about something other than the item itself. Said as what
	# it is rather than guessed at: an unnamed pair reading as *commented* is the defect this
	# function exists to remove, and reading as the bare action at least cannot mislead.
	if event.subject_type is not None and event.entity_type != event.subject_type:
		return f"{event.action} a {event.entity_type}"

	if event.action != "updated" or not event.changes:
		return action_in_words(event.action)

	# **One name per fact** (decision `#2823`). A defer moves `snoozed_until` and
	# `snoozed_is_all_day` together and they are one fact to a reader.
	return "changed " + ", ".join(fields_in_words(event.changes, entity_type=event.entity_type))


def _holding_up (
	built: subroutine.domain.agenda.Agenda,
	row: subroutine.db.models.work.Task,
	vocabulary: Vocabulary,
) -> list[LinkEnd] | None:
	"""Return what is holding this agenda row up, or ``None`` where nobody asked — `#1287`.

	**The distinction this keeps is between two silences**, and which rows carry which changed
	with `SR#1847`. ``built.blockers`` now holds an entry for **every blocked row on the page**
	that has something nameable, plus every held-up row of *Waiting on somebody else* whether or
	not it has. So a row present with nothing left is one whose blockers the caller may not see
	— the `#1287` case — and a row absent from it either was never blocked or is blocked with
	nothing to name, which read the same way here and did before. **A question the reader parked
	on somebody** sits in that section since `#1432` and is not held up at all, so it is absent
	unless something nameable really is holding it up.

	The first is ``None`` and the second is ``[]``, and a client can still tell them apart.
	"""

	held = built.blockers.get(row.id)

	if held is None:
		return None

	return [_projected(task(one, vocabulary), entity_type="task") for one in held]


def _blocking_others (
	built: subroutine.domain.agenda.Agenda,
	row: subroutine.db.models.work.Task,
	vocabulary: Vocabulary,
) -> list[LinkEnd] | None:
	"""Return somebody else's work this agenda row is holding up, or ``None`` — `#1427`.

	:func:`_holding_up` read from the other end, and simpler for the reason on
	:attr:`Task.blocks_others`: there is only one silence here, so an absent entry and an
	empty one both say nothing.
	"""

	held = built.blocks_others.get(row.id)

	if not held:
		return None

	return [_projected(task(one, vocabulary), entity_type="task") for one in held]


def agenda (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	built: subroutine.domain.agenda.Agenda,
) -> Agenda:
	"""Render a built agenda, loading the vocabulary for every bucket at once.

	One :class:`Vocabulary` across the whole thing rather than one per bucket: the same
	three statuses turn up in every bucket, and six loads would be five too many.

	**The buckets are walked from :data:`AGENDA_BUCKETS` rather than listed here** (`#1236`).
	They were listed, twice in this function — once to gather the rows and once to render them —
	so a bucket added to the dataclass and to the model reached an agent as an empty list, in
	silence, exactly as ``in_progress`` did before `#992` gave the order one home. This is that
	item's argument arriving at the last surface that had its own copy.

	**The counts are derived the same way** (`#1285`), off the fields this model publishes, for
	exactly the reason above: they were written out and a sixth would have been carried as a
	nought with nothing failing.
	"""

	everything = [row for bucket in AGENDA_BUCKETS for row in getattr(built, bucket)]
	# **The blockers are loaded with the page rather than beside it** (`#1287`). They are not
	# rows of the agenda, and they are rendered through the same :func:`task` every row goes
	# through — so their status, project address and assignee have to be in the same
	# vocabulary or a link line would resolve them a second way, which is what
	# :func:`_projected` exists to stop.
	holding = [
		row
		for group in (*built.blockers.values(), *built.blocks_others.values())
		for row in group
	]
	vocabulary = Vocabulary.for_tasks(session, reader, everything + holding)
	rendered: dict[str, typing.Any] = {
		bucket: [
			task(
				row,
				vocabulary,
				blocked_by=_holding_up(built, row, vocabulary),
				blocks_others=_blocking_others(built, row, vocabulary),
			)
			for row in getattr(built, bucket)
		]
		for bucket in AGENDA_BUCKETS
	}

	# **And the counts are read off this model rather than listed** (`#1285`), which is the
	# buckets' own lesson one field along: there were five of them written out here, and a
	# sixth would have reached a client as a nought without anything failing. Every ``_total``
	# the published model declares is asked of the built agenda, so a count that is declared
	# and not computed raises here instead of reporting nothing quietly.
	counts = {
		field: getattr(built, field)
		for field in Agenda.model_fields
		if field.endswith("_total")
	}

	return Agenda(date=built.date, timezone=built.timezone, **counts, **rendered)


def instance (row: subroutine.db.models.system.Instance) -> Instance:
	"""Render this installation's identity."""

	return Instance(id=row.id, name=row.name, timezone=row.timezone)


def user (
	row: subroutine.db.models.identity.User,
	*,
	answers_to: str | None,
	account_parent: str | None,
) -> User:
	"""Render one account, without its email address.

	**``answers_to`` is required rather than defaulted, and that is `#986`'s rule** (`#1420`).
	A caller that had not looked would report *nobody is accountable for this agent* — a
	plausible, complete, wrong answer, and indistinguishable from the true one. Making it
	required means every call site decides, and mypy lists them rather than a reader hoping to
	spot one. ``account_parent`` is required for the same reason (`#2789`).

	**Resolved by the caller, never here**, for the reason :func:`member` gives about the rows
	it is handed: a listing walks every chain in one pass through
	:func:`subroutine.domain.accountability.answerable_for_many`, and a lookup inside this
	function would be §8.4's N+1 wearing a rendering hat.
	"""

	return User(
		id=row.id,
		username=row.username,
		display_name=row.display_name,
		is_service_account=row.is_service_account,
		is_superuser=row.is_superuser,
		is_active=row.is_active,
		responsible_user_id=row.responsible_user_id,
		answers_to=answers_to,
		account_parent=account_parent,
		timezone=row.timezone,
		created_at=row.created_at,
	)


def user_beyond_reach (
	row: subroutine.db.models.identity.User, *, answers_to: str | None
) -> User:
	"""Render an account its reader cannot read: which account, and an agent's person - `SR#5103`.

	**Named and no more** (decision `#5097`, "Who a project is shared with, past the reader's
	reach"): its standing, its kind and its chain past the person are what decision `#4943`'s rule
	2 withholds. Who an agent answers to is kept, which section 7.3a always shows of a project
	shared with an agent. The one renderer for every answer naming such an account.
	"""

	return User(
		id=row.id,
		username=row.username,
		display_name=None,
		is_service_account=None,
		is_superuser=None,
		is_active=None,
		answers_to=answers_to if row.is_service_account else None,
		timezone=None,
		created_at=None,
	)


def me (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	*,
	releases: subroutine.releases.Watch | None,
) -> Me:
	"""Assemble the answer to "who am I, and what may I do here?" — item ``#336``.

	**Here rather than in the router**, because both transports have to answer it identically
	and one of them has no router: ``GET /v1/me`` and ``Client.me()`` are two ways of asking
	the same question and the answer is built once (§13.7).

	It reports the *answer* rather than the inputs to it. Each workspace carries the
	permissions that actually apply there, already intersected with the role, the credential's
	scopes and its project scope, so nothing here asks the caller to reproduce §7.3's
	resolution for itself.

	**``releases`` is the served application's watch, and required** (`#2223`): a transport with
	no server passes ``None`` and says so, rather than a default that would let a call site
	report *not checking* without having looked.
	"""

	reachable = list(subroutine.domain.workspaces.readable(session, principal))

	# **One lookup for every workspace at once** (`#986`). This is the answer a client builds its
	# whole picture from — the CLI's `World`, the browser's masthead — so asking per workspace
	# would be `#39`'s N+1 on the first call of every session.
	focused = subroutine.domain.projects.prioritised_addresses(
		session, principal, workspace_ids=[workspace.id for workspace in reachable]
	)

	return Me(
		api_version=subroutine.API_VERSION,
		# **Read off the connection this answer was assembled over, not off configuration**
		# (`#381`). The whole value of reporting it is that it comes from the database the
		# process is actually using, which on 2026-08-03 was not the one anybody expected.
		# Null-safe: a database with no `alembic_version` table makes alembic answer `None`
		# rather than raise, so this cannot be the call that breaks a diagnostic.
		instance_version=subroutine.installations.program(),
		schema_revision=subroutine.db.migrate.revision_on(session.connection()),
		user=caller(
			principal.user,
			account_parent=subroutine.domain.accountability.account_parent_name(
				session, principal.user
			),
			answers_to=subroutine.domain.accountability.answerable_name(session, principal.user),
		),
		credential=credential(session, principal),
		instance_permissions=sorted(
			subroutine.domain.authorization.instance_permissions(principal)
		),
		reader_timezone=reader_zone(session, principal),
		reader_timezone_set_by=_zone_setter(session, principal.user),
		workspaces=[
			workspace_access(
				session,
				principal,
				workspace,
				prioritised=focused.get(workspace.id),
			)
			for workspace in reachable
		],
		stopped_in=[
			StoppedIn(id=found.id, slug=found.slug, answers_to=person)
			for found, person in subroutine.domain.authorization.stopped_in(session, principal)
		],
		releases=release_news(releases),
	)


def caller (
	row: subroutine.db.models.identity.User,
	*,
	account_parent: str | None,
	answers_to: str | None,
) -> Caller:
	"""Render the account somebody is acting as, without anything that authenticates it.

	Both links of the chain are resolved by the caller, as :func:`user`'s are, and required for
	its reason: a default would let a call site report an agent nobody answers for.
	"""

	return Caller(
		id=row.id,
		username=row.username,
		display_name=row.display_name,
		email=row.email,
		timezone=row.timezone,
		is_superuser=row.is_superuser,
		is_service_account=row.is_service_account,
		account_parent=account_parent,
		answers_to=answers_to,
		last_login_at=row.last_login_at,
	)


def sign_in (row: subroutine.db.models.identity.User) -> SignIn:
	"""Render when one account last signed in, for an administrator of accounts - `SR#5111`."""

	return SignIn(username=row.username, last_login_at=row.last_login_at)


def credential (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
) -> Credential | None:
	"""Describe the credential presented, or ``None`` when there was none.

	``None`` is local mode (§12.1a), where the filesystem permission is the authentication
	and there is no credential to describe — not a caller whose credential failed, who never
	reaches this.

	**A browser session is described too, and answering ``None`` for one would have been a
	false statement rather than a missing feature** (`#248`): every caller of this reads a
	null as "no credential was presented", which for a signed-in browser is exactly wrong.
	"""

	if principal.is_local:
		return None

	if principal.session is not None:
		held = principal.session

		return Credential(
			kind="web_session",
			id=held.id,
			# A session has no title because nobody names one — it is minted by signing in
			# rather than issued for a purpose. This says what it is instead of inventing a
			# field that would only ever hold one value.
			title="Browser session",
			prefix=held.token_prefix,
			# A session narrows nothing: it is its owner acting as themselves (`#364`). Said
			# here as literal empty-and-null rather than reached by omission, because those
			# are the two values that mean "no narrowing" in this model.
			scopes=[],
			project_scope=None,
			project_scope_keys=None,
			project_write_scope=None,
			project_write_scope_keys=None,
			workspace_id=None,
			narrows=False,
			expires_at=held.expires_at,
			last_used_at=held.last_used_at,
			read_only=principal.read_only,
		)

	row = principal.token

	if row is None:
		return None

	return Credential(
		kind="api_token",
		id=row.id,
		title=row.title,
		prefix=row.token_prefix,
		scopes=sorted(row.scopes),
		project_scope=None if row.project_scope is None else list(row.project_scope),
		project_scope_keys=(
			None
			if row.project_scope is None
			else subroutine.domain.projects.keys_for(session, principal, row.project_scope)
		),
		project_write_scope=(
			None if row.project_write_scope is None else list(row.project_write_scope)
		),
		project_write_scope_keys=(
			None
			if row.project_write_scope is None
			else subroutine.domain.projects.keys_for(
				session, principal, row.project_write_scope
			)
		),
		workspace_id=row.workspace_id,
		narrows=subroutine.domain.authentication.narrowing(
			scopes=row.scopes,
			project_scope=row.project_scope,
			project_write_scope=row.project_write_scope,
			workspace_id=row.workspace_id,
		),
		expires_at=row.expires_at,
		last_used_at=row.last_used_at,
		read_only=principal.read_only,
	)


def workspace_access (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	row: subroutine.db.models.identity.Workspace,
	*,
	prioritised: str | None,
) -> WorkspaceAccess:
	"""Describe what one caller may do in one workspace.

	**No project answers for itself** (`#4547`): a project's own role was listed here while nothing
	could write one, and the decision no longer reads one.
	"""

	grant = subroutine.domain.authorization.explain(session, principal, row.id)

	return WorkspaceAccess(
		id=row.id,
		slug=row.slug,
		title=row.title,
		# **What the workspace says it is for takes ``workspace:read``** (`#4553`, S10): the record
		# reading it does, and this answer is about the credential, not a read of the workspace.
		description=(
			row.description
			if subroutine.permissions.WORKSPACE_READ in grant.permissions
			else None
		),
		timezone=row.timezone,
		# **The raw level above, and §6.5 already resolved below it.** ``timezone`` is what this
		# workspace itself says, null where it says nothing; ``reader_timezone`` is the answer
		# — what a day *this caller types here* means (`#1083`, decision `#1088`). Both are
		# published because they answer different questions, and a client that only had the
		# parts would have to hold a copy of the chain to get from one to the other.
		reader_timezone=reader_zone(session, principal, workspace=row),
		prioritised_project=prioritised,
		role=grant.from_role,
		permissions=sorted(grant.permissions),
		narrowed_by_credential=grant.narrowed_by_token,
	)


def writable (credential: Credential | Token) -> list[str]:
	"""Name the projects a credential may *change* things in, as somebody would type them.

	The write half of :func:`reach`, and it follows the same rule for the same reason: keys
	where the instance could resolve them, ids where it could not, and never a shorter list
	than the credential really has.

	Empty means null — its whole reach — which is what every credential issued before ``#371``
	means and is a different statement from a list with nothing in it.
	"""

	if credential.project_write_scope is None:
		return []

	return list(credential.project_write_scope_keys or credential.project_write_scope)


#: **What ``show`` says, on every surface, where an item's comments are left out** (`#4554`,
#: decision `#4511`). A credential without ``comment:read`` was refused the whole item, so the
#: hosting guide's own agent could not show one; the item is shown now, and this line keeps the
#: gap from reading as *no comments*. One sentence, so the terminal and the agent tools cannot
#: come to say it differently.
COMMENTS_LEFT_OUT = (
	"Its comments are left out: reading them takes comment:read, which this credential does not "
	"carry."
)


def comments_saying (recorded: typing.Sequence[Comment], words: str) -> list[Comment]:
	"""Return the comments whose text contains these words — item ``#415``.

	**A comment is named by what it says, because it has no number of its own** (`#400`), and
	that makes the words the whole of the addressing. So the one thing they may not be is
	*nothing*: ``"" in anything`` is true, so an empty search names every comment on the item —
	and the refusal beside this ("more than one says that") is then the only thing standing
	between a caller and a deletion nobody described. On an item with exactly one comment there
	is nothing standing there at all.

	**Measured over the real tool surface** before it was closed:
	``subroutine_comment(ref=1, remove=true)``, with no ``body`` at all, answered
	*"Taken out of #1."* The schema marks ``body`` required and the server does not enforce
	that, so a required field is whatever the client chooses to honour.

	Here rather than in each caller because both surfaces do this filtering themselves, and the
	one that had a person in front of it — the CLI, which prompts for the words — was the one
	that happened to be safe. A rule that holds on one of two surfaces is the shape this
	codebase finds most often.

	Withdrawal is soft but has no restore on any surface, unlike a task, a project or a
	document, so this is as close to a last check as a comment gets.
	"""

	wanted = words.strip()

	if not wanted:
		raise subroutine.errors.ValidationError(
			"Some of the comment's own words are needed to say which one you mean.",
			errors=[
				subroutine.errors.FieldError(
					field="body",
					code="missing_field",
					message="An empty search matches every comment on the item, which names "
					"none of them.",
					hint="Quote a few words from the comment you want taken out.",
				)
			],
		)

	folded = wanted.casefold()

	return [one for one in recorded if folded in one.body.casefold()]


def reach (credential: Credential | Token) -> list[str]:
	"""Name the projects a credential is restricted to, as somebody would type them.

	**Keys where the instance could resolve them, ids where it could not** — never a shorter
	list than the credential actually reaches (`#203`). An id that resolves to nothing visible
	is passed through as it was stored, because a credential's *reported* reach must never be
	smaller than its real one.

	Empty for a credential restricted to nothing at all, which is a different statement from
	``None`` and is the caller's to word.
	"""

	if credential.project_scope is None:
		return []

	return list(credential.project_scope_keys or credential.project_scope)


#: What a credential nothing narrows may do, in the words every surface says it in (decision `#4527`,
#: `SR#4564`). The browser's settings page says it as ``people.js``'s ``UNNARROWED``.
UNNARROWED = "everything its owner can do"


def narrowing (
	credential: Credential | Token,
	*,
	places: typing.Mapping[uuid.UUID, str] | None = None,
	until: str | None = None,
) -> str:
	"""Say what a credential may do, then where, then until when - decision `#4527`, `SR#4564`.

	**One set of words wherever a credential is described**: ``whoami`` and the agent tools,
	``token list`` and its compact row, ``token create``, and ``agent create``'s check. There were
	five renderers (B section 1.3 of the review of 2026-10-05), after this one had been written
	because there were three (`#357`), and they disagreed: ``token create`` named the projects
	alone, and ``token list`` left out a pin it could not name. The browser's settings page keeps a
	twin, ``people.js``'s ``reachOf``, which ``tests/test_narrowing.py`` holds to this word for word.

	**What it may do comes first, and an empty ``scopes`` is everything its owner can do** rather
	than nothing (§12.1a), which is the reversal nobody should have to remember while deciding
	whether to revoke something. Then the pin, the projects it reaches and where it may change
	things - two answers, since a credential reading a tree may write in one project of it
	(`#403`) - and then when it stops working.

	``places`` names workspaces by id; a pin it cannot name is given as its id, because a pin the
	reader cannot resolve is exactly when they need something to go and look up, and leaving it
	out describes a credential as reaching further than it does. ``until`` is the day it stops
	working, as the caller renders days, and is left out where the surface says it elsewhere.
	"""

	# **In one order**, since ``/v1/me`` reports a credential's permissions sorted and ``/v1/tokens``
	# as they were stored, and one credential read in two orders on two surfaces.
	parts = [UNNARROWED if not credential.scopes else ", ".join(sorted(credential.scopes))]

	if credential.workspace_id is not None:
		pinned = (places or {}).get(credential.workspace_id) or (
			credential.workspace if isinstance(credential, Token) else None
		)
		parts.append(f"in {pinned or credential.workspace_id} only")

	if credential.project_scope is not None:
		within = reach(credential)

		parts.append(f"projects {', '.join(within)}" if within else "no project at all")

	# **Where it may change things is the second answer** (`#403`): a credential that reads a tree
	# and writes one project was described by the tree alone, so what `#370` was decided for could
	# not be seen.
	if credential.project_write_scope is not None:
		changing = writable(credential)

		parts.append(
			f"writing only in {', '.join(changing)}" if changing else "writing nowhere at all"
		)

	if until is not None:
		parts.append(f"until {until}")

	return "; ".join(parts)


def credential_in_words (credential: Credential, me: Me) -> str:
	"""Describe the credential ``/v1/me`` was answered for - :func:`narrowing`, `SR#4564`.

	Its pin named through the workspaces the same answer lists, and the day it stops working in
	the reader's zone, as ``token list`` says it - so ``whoami``, the agent tools and ``agent
	create``'s check, which each hold that answer, cannot say it differently.
	"""

	return narrowing(
		credential,
		places={workspace.id: workspace.slug for workspace in me.workspaces},
		until=(
			None
			if credential.expires_at is None
			else moment_day(credential.expires_at, me.reader_timezone)
		),
	)


def _same_clock (one: str, other: str) -> bool:
	"""Report whether two zone names keep the same time as each other all year — `#1089`.

	**Names are compared through their offsets rather than as strings**, because two spellings
	of one zone are ordinary: this machine reports ``Etc/UTC`` where ``init`` records ``UTC``,
	and 466 of the 521 tasks on the instance this project runs on carry the first against 7
	carrying the second. A string comparison told everybody their machine disagreed with their
	account, which is the state a line like this exists to be *quiet* about.

	**Sampled across a year rather than at this instant**, which is the difference that matters:
	``Europe/London`` and ``UTC`` keep the same clock every winter and part company every
	summer, so a check made in January would go silent about a real divergence until March.

	Two genuinely distinct zones that never differ — ``Europe/London`` and ``Europe/Dublin`` —
	are treated as the same, and that is correct rather than a compromise: a day resolved in
	either lands on the same date, so there is nothing for the reader to act on.

	An unknown name cannot be compared and is reported as a difference, which is the safe
	direction: saying so lets somebody fix a zone this program cannot read.
	"""

	try:
		here = subroutine.domain.dates.zone(one)
		there = subroutine.domain.dates.zone(other)

	except subroutine.errors.SubroutineError:
		return False

	at = subroutine.db.types.utcnow()

	# **The two `at`s are different variables and this is correct.** The inner generator is
	# built in *this* scope, so its `at` is the one above; the outer comprehension binds its
	# own, which shadows it only inside itself. Written down because a reader meets it as a
	# variable used in its own definition — a cold review flagged it, checked it against seven
	# zone pairs, and said plainly that the next reviewer would flag it again.
	return all(
		at.astimezone(here).utcoffset() == at.astimezone(there).utcoffset()
		for at in (at + datetime.timedelta(days=days) for days in (0, 91, 182, 273))
	)


def zones (me: Me, *, machine: str | None) -> list[str]:
	"""Say which zone this account's days are read in, and when the machine differs — `#1089`.

	Decision `#1088` makes the **account's** zone the authority for everything: resolving a day
	somebody typed, bucketing an agenda, rendering a moment. The machine's zone is used for one
	thing only, seeding the first account at ``init``.

	**That rule has exactly one failure mode and it is silent.** Somebody who moves country, or
	whose account was made by ``user create`` rather than ``init``, has their days resolved
	somewhere they are not, and nothing says so. They meet it as *the dates are slightly wrong*
	with no thread to pull — which is the shape `#381` built the version lines for, one fact
	along.

	**A plain statement rather than a warning**, per `#1088` §8. Working from a laptop in
	another country is not a mistake, and a warning that fires on an ordinary state is one
	people learn to skip past. This says the two zones and leaves the judgement.

	``machine`` is ``None`` where the caller's own machine is not visible from here, which is
	the MCP surface: since `#539` those tools run *inside* the instance, so reading the process
	zone there would compare an account against the **server** and call it the caller's. That
	is `#564`'s mistake exactly — a three-way check that was inert in the direction that
	reassures — so this says nothing rather than something it cannot know.

	**Silent when they agree**, which is the ordinary case, and silent when the instance is a
	release behind and publishes no resolved zone: the second is *did not say* rather than
	*they match*, and a line either way would be a claim this cannot support.

	**Agreement is per workspace, and it was not** (`#1172`). This asked whether *any* named
	zone matched the machine and went silent if one did — so somebody in London with a London
	workspace and a New York one was told nothing about New York, and they are precisely the
	reader this line exists for. Only the zones that actually differ are named now.
	"""

	said = sorted({
		workspace.reader_timezone
		for workspace in me.workspaces
		if workspace.reader_timezone is not None
	})

	if not said or machine is None:
		return []

	# Named rather than counted: with more than one the reader needs to know which workspace
	# is which, and that is what the block above this already prints. A zone that agrees with
	# the machine is left out rather than listed — it is not what the line is about, and naming
	# it invites the reader to look for a difference that is not there.
	differing = [name for name in said if not _same_clock(name, machine)]

	if not differing:
		return []

	# **The account, never a pronoun** (`#1297`). This said *"Your days are read in …"* and
	# *"Set your account's zone"*, and on a machine whose credential belongs to an agent both
	# sentences are about the agent while the reader takes them as being about themselves.
	# Measured on `hpz2g4`: Simon ran `user timezone Europe/London`, was told his days were read
	# in Europe/London, and his own account still said `Etc/UTC` — the same command reported as
	# succeeding, twice, about an account that was not his. Every step said success about the
	# thing it owned while the person asked about the result.
	#
	# **`user timezone` acting on the authenticated account is right and is not what changes**:
	# you know which zone you are in better than anybody else does, so there is no permission
	# that lets somebody set it for you. What was wrong is a sentence that would not say who it
	# was speaking for.
	# **The command names no zone, and that is the whole of `#1456`.** It carried `machine`,
	# so the only action it offered was *make your account match this machine* — which is the
	# wrong one in every case this line exists for: a person in London reading a UTC server, or
	# anybody working from another country, was handed the value that is wrong for them. An
	# agent acted on it hours after `#1297` was closed by setting the account correctly, and
	# recommended undoing it. `#1088` §8 says this line states the two zones and leaves the
	# judgement; a filled-in value is not leaving the judgement.
	return [
		f"Days for {me.user.username} are read in {', '.join(differing)}; this machine is set "
		f"to {machine}.",
		f"'subroutine user timezone <zone>' sets it for {me.user.username}, which is the "
		f"account this credential is for - and no other.",
	]


def read_in (me: Me) -> list[str]:
	"""Say which zone this account's days are read in, with no machine to compare - `#2983`.

	:func:`zones` answers another question, whether the machine agrees, and says nothing where
	no machine can be seen: every relayed agent, since `#539` runs those tools inside the
	instance. So an agent calling ``subroutine_whoami`` before its first write, as the skill
	tells it to, was never told the one fact that decided `#2972`'s hour. This is that fact
	on its own.

	**Whose it is, when it is not the account's own** (`#2974`): an agent that has set none
	reads days in its account parent's, and naming the parent says where it would change.
	**Per workspace when they differ**, which only an account whose whole chain has set none
	can see, since each workspace's own zone then decides inside it.

	Silent when the instance publishes no resolved zone (`#345`): *did not say* is not an
	answer to state.
	"""

	named = {
		workspace.slug: workspace.reader_timezone
		for workspace in me.workspaces
		if workspace.reader_timezone is not None
	}
	distinct = sorted(set(named.values()))

	if len(distinct) > 1:
		each = ", ".join(f"{zone} in {slug}" for slug, zone in named.items())

		return [f"Days for {me.user.username} are read in each workspace's own zone: {each}."]

	zone = distinct[0] if distinct else me.reader_timezone

	if zone is None:
		return []

	said = f"Days for {me.user.username} are read in {zone}"

	# **The account that set it, named only when it is somebody else** (`#3154`). This named
	# the account parent whenever one existed, whether or not the parent had set a zone - and
	# the zone could be a grandparent's, a workspace's or the instance's.
	if me.user.timezone is None and me.user.account_parent is not None:
		holder = me.reader_timezone_set_by

		if holder is None:
			said += (
				": nobody it answers to has set one, so the workspace's or the instance's "
				"decides"
			)
		elif holder == me.user.account_parent:
			said += f", its account parent {holder}'s: it has set none of its own"
		elif holder != me.user.username:
			said += f", {holder}'s, which is the nearest account above it to have set one"

	return [f"{said}."]


#: How somebody finds out whether what they are running is behind what has been *published*
#: — `#1635`, and it is the third of three questions that all look like *is this out of date*.
#: The other two are answered already and are not this one: whether the pieces on one machine
#: agree is skew, which :func:`versions` is about, and whether the page has outlived the
#: instance serving it is a redeploy (`#785`).
#:
#: **Naming a command is not a check** (§12.4a). Nothing rendered here reaches the network,
#: and the rule that a self-hosted tool must not phone home uninvited governs who makes a
#: request rather than who is told a command exists. The second clause says so out loud,
#: because a pointer that left it ambiguous would read as *this has already been asked*.
#:
#: **One sentence, on every surface that prints a version.** `#499`'s rule is that the
#: guaranteed channel names the one nobody will find, and `subroutine db upgrade --check`
#: is a flag on a *database* command — the last place a reader looks for *am I old*.
HOW_TO_ASK_IF_IT_IS_OLD = (
	"Whether a newer release exists is 'subroutine db upgrade --check', which asks only "
	"when you do."
)


def versions (me: Me, *, program: str | None, plugin: str | None = None) -> list[str]:
	"""Say which installations answered this call, and whether any is behind what was released.

	**Two questions** (`#1635`). Everything below compares the installations that answered
	*this* call against each other — skew, which is local and needs no request. Whether any of
	them is behind what has been published is a different question with a different answer,
	and :func:`release_lines` gives it: :data:`HOW_TO_ASK_IF_IT_IS_OLD` where the instance does
	not check, and what it found where it does (`#2224`). Appended to every one of the returns
	below, which is why they are gathered in :func:`_versions` rather than returned from here.

	Say which installations answered this call, and whether any of them disagree — ``#381``.

	**One renderer for the same reason :func:`narrowing` is one** (`#357`): the CLI's
	``whoami`` and the MCP tool of the same name both need it, and three copies of a sentence
	about versions would be the one place a version claim could itself go stale.

	Three things can be in play and each upgrades separately — the plugin the editor cached,
	the program on the machine, and the instance on the far end. ``plugin`` is ``None`` when
	no plugin started this process, which is every command line.

	**``program`` is ``None`` when the caller's own installation is not visible from where this
	is rendered, and that is a different answer from every other** (`#564`). Since `#539` the
	MCP tools run *server-side*, so on a served instance ``installations.program()`` is the
	instance's own version and ``installations.plugin()`` is null — the caller's environment is
	on another machine. Passing those through produced *"Program X, instance X"* with X the same
	value twice, one of them labelled as the caller's, and no plugin line at all. An agent read
	that and concluded there was no version problem, which is the worst thing a check can do:
	`#381`'s three-way comparison was **inert in the direction that reassures**.

	So this says what it does not know rather than reporting a comparison it did not make.

	**Every installation is named, even when they all agree**, which is the one place this
	module departs from its own rule that a value repeated on every row says nothing. The
	line is asked for as a question — "what am I talking to?" — and an answer that dropped a
	number *because* it matched would make the reader reason about the omission. The *second*
	line is the exception-shaped half, and it appears only when there is something to act on.

	**The plugin and the program are meant to differ, and only one direction is a fault**
	(item ``#417``, decision `#396`). The manifest's version is a *cache key* that has to move
	on any change under ``plugins/``, so it leads between releases — which means a plain
	"these disagree" fired in the designed steady state: always on a development install, and
	on a released one from the first plugin change until the next release. A warning that is
	usually wrong is one nobody reads, and the skill tells an agent to act on this one.

	So the clause speaks only when the plugin is **behind**, which is the failure that has
	actually happened twice (`#380`, and `#393` when `#380`'s guard was too weak): a cached
	copy older than the program, carrying a skill and configuration fields that describe
	something else. When either version cannot be ordered — a development build, which is every
	editable install — it says nothing at all, because
	:func:`subroutine.installations.ordered` declines rather than guesses.

	**The program and the instance has no *direction*, and that part is not an inconsistency.**
	The instance's version arrives over the wire from a machine somebody else may run, and
	neither being ahead is designed, so this clause asks whether they differ rather than which
	leads. `#345` is what it costs — a field one side has and the other does not — and that is
	symmetrical.

	**What it does share with the clause below is the silence** (`#481`). It compared the two
	*strings*, so on an editable install — every development machine — it fired permanently
	against an instance built from the same commit, because a development build's version is
	fixed at whatever tag its last install saw while the code it runs is the working tree. That
	is not evidence about the code, so there is nothing to say. An instance reporting no version
	at all still warns: predating the field is a fact rather than a comparison.
	"""

	return [
		*_versions(me, program=program, plugin=plugin),
		*release_lines(me, program=program, plugin=plugin),
	]


def _versions (me: Me, *, program: str | None, plugin: str | None = None) -> list[str]:
	"""Return the skew half alone: which installations answered, and whether they disagree.

	**Split out so the staleness line has one place to be appended** (`#1635`). There are
	three returns below and each is a different shape of answer; a version of this that added
	the sentence at each of them would be three copies of one decision, and the one that gets
	forgotten is whichever branch nobody was looking at — which here is the remote-plugin
	population, the one `#839` is most for.
	"""

	# **A null here is a fact, not a gap.** An instance that sends no version is one that
	# predates this field, which is itself the answer to "why does the feature I read about
	# not work" — so it is worded as a finding rather than left blank.
	instance = me.instance_version or "too old to say"
	schema = "" if me.schema_revision is None else f", schema {me.schema_revision}"

	# **Nothing to compare, so nothing is claimed** (`#564`). Every clause below asks whether
	# two versions agree, and there is only one version here — so they are skipped rather than
	# fed the instance twice, which is precisely how this reported agreement with itself.
	#
	# **Keyed on knowing nothing about the caller, not on the program alone** (`#839`). Those
	# were the same condition until the reading half shipped, and then they stopped being:
	# `plugins/subroutine-remote/.mcp.json` sends `Subroutine-Plugin` and **no**
	# `Subroutine-Program`, because nothing of ours runs on that machine — the editor posts
	# straight to `/mcp` and the only version that exists is the literal in the manifest. Left
	# keyed on the program, this refusal would have discarded the one version the caller *did*
	# send and told the remote-plugin population exactly what it told them before, which is the
	# population `#839` is most for.
	if program is None and plugin is None:
		return [
			f"Instance {instance}{schema}.",
			"What you are running is not visible from here - these tools answer on the "
			"instance, and your plugin and program are on your own machine. Run 'subroutine "
			"whoami' in a terminal there to compare all three.",
		]

	if program is None:
		# **A plugin and no program is a whole answer rather than half of one**, and saying the
		# program is not visible would be false: on this shape there is no program, so there is
		# nothing to see. The comparison that survives is the plugin against the *instance* —
		# `scripts/release.py` sets every manifest and the package to one number at a release,
		# so a plugin behind the instance is a stale cached copy, which is the same fault the
		# clause below names against the program and the only form of it this caller can have.
		lines = [f"Plugin {plugin}, instance {instance}{schema}."]
		cached = None if plugin is None else subroutine.installations.ordered(plugin)
		serving = (
			None
			if me.instance_version is None
			else subroutine.installations.ordered(me.instance_version)
		)

		if cached is not None and serving is not None and cached < serving:
			lines.append(
				"The plugin is older than the instance, so its skill and its configuration "
				"describe an earlier version of these tools. Refreshing the plugin is the fix."
			)

		elif cached is None or serving is None:
			# `#1617`'s rule, and it applies here for the same reason: silence has two causes
			# and only one of them is agreement. A development build cannot be ranked at all.
			lines.append(
				"A development build's version is fixed at install time rather than "
				"describing the code it runs, so it cannot be ranked."
			)

		return lines

	seen = [] if plugin is None else [f"plugin {plugin}"]

	seen.extend([f"program {program}", f"instance {instance}"])

	where = ", ".join(seen)
	lines = [f"{where[0].upper()}{where[1:]}{schema}."]

	# Each disagreement names the failure it actually produced, on 2026-08-03, rather than
	# advising a refresh in general terms: `#345` was a field one side had and the other did
	# not, and `#379` was an argument a tool offered that its program had never heard of.
	running = subroutine.installations.ordered(program)
	served = (
		None
		if me.instance_version is None
		else subroutine.installations.ordered(me.instance_version)
	)

	# **Only when both can actually be compared** (`#481`), which is the half of `#417` the
	# clause below learned and this one did not — eight lines apart, one rule applied to one
	# side of a pair. An editable install's version string is fixed at whatever tag its last
	# `pip install -e .` saw while the code it runs is the working tree, so a plain `!=` fired
	# permanently on every development machine, including the one the skill points an agent at,
	# and said nothing true. Measured against an instance built from the same commit, with
	# `doctor` reporting the machine coherent in the same minute.
	#
	# An instance reporting *no* version still warns: that is a fact rather than a comparison —
	# it predates the field, so it is genuinely older than anything asking.
	comparable = running is not None and served is not None

	if me.instance_version is None or (comparable and running != served):
		lines.append(
			"The program and the instance disagree, so a call may be refused for a field "
			"one of them does not have."
		)

	# **Behind, not merely different** (`#417`). Ahead is what `#396` designs for, so warning
	# about it trains the reader — and the agent the skill points here — to ignore the line.
	# Either version being unorderable means no answer rather than a guessed one.
	carried = None if plugin is None else subroutine.installations.ordered(plugin)

	if carried is not None and running is not None and carried < running:
		lines.append(
			"The plugin is older than the program, so its skill and its configuration "
			"describe an earlier version of these tools. Refreshing the plugin is the fix."
		)

	# **Not compared is a third state, and it used to look exactly like compared and agreed**
	# (`SR#1617`, Simon's decision of 2026-08-31). ``installations.ordered`` declines anything
	# but three plain numbers — `#417`'s deliberate refusal to guess without ``packaging`` — so
	# on a development build **neither** clause above is reached, and both then say nothing,
	# which is what agreement also says. Measured on Simon's machine: program
	# ``0.8.3.dev60+gb22d6a98a`` driving instance ``0.8.8.dev6+g65d708f66``, five minor versions
	# apart, reported as a clean bill of health.
	#
	# **Both pairs, because the program is the version that is usually unrankable** — so the
	# plugin check is skipped on the same machines, and `#499` records what a silently stale
	# skill costs: a session ran `0.7.1` while `0.7.6` existed and lost a whole section of
	# conventions. Naming one pair and not the other would be this codebase's signature defect.
	#
	# **Identity is evidence and difference is not**, which is the sound half of what `#481`
	# established. Two identical strings are the same install, so there is nothing to say;
	# two *different* ones prove nothing either way, because an editable install's version is
	# fixed at whatever tag its last install saw while the code it runs is the working tree.
	# That is why this reports a comparison it did not make rather than a disagreement — the
	# plain ``!=`` `#481` removed claimed the second thing from the first.
	#
	# **It cannot reach anybody on a released install**, which is what makes the permanence
	# affordable: plain versions rank, so they take the clauses above. It appears only on
	# development machines, on the one command whose whole purpose is to answer *are my
	# versions right* — `views.versions` is reached from ``whoami`` and ``subroutine_whoami``
	# and from nowhere else.
	unranked = []

	if (
		me.instance_version is not None
		and me.instance_version != program
		and not comparable
	):
		unranked.append("the instance")

	if plugin is not None and plugin != program and (carried is None or running is None):
		unranked.append("the plugin")

	if unranked:
		lines.append(
			"A development build's version is fixed at install time rather than describing "
			"the code it runs, so it cannot be ranked - the program has not been compared "
			f"with {' or '.join(unranked)}."
		)

	return lines

#: Which installation a release notice is about (`#2224`). Three, because each is moved by
#: somebody different: the program and the plugin by whoever sits at that machine, and the
#: instance by whoever administers it.
PROGRAM = "program"
PLUGIN = "plugin"
INSTANCE = "instance"

#: **Every surface that says an installation is behind, and which installations it names** -
#: `#2224`, with Simon's answers of 2026-09-17. ``whoami`` is both commands of that name, which
#: share :func:`versions`; ``subroutine`` is the bare invocation, and only it, so ``agenda``,
#: ``list`` and the rest print nothing a script or an agent reading them has to step around.
#:
#: **The list is what ``tests/test_release_notices.py`` is derived from.** Every entry is driven
#: through the same cases, so a rule one surface keeps and another does not fails there - the
#: family `#1403` paid for four times - and a notice rendered from a place this does not name
#: fails it too.
NOTICE_SURFACES: dict[str, tuple[str, ...]] = {
	"whoami": (PROGRAM, PLUGIN, INSTANCE),
	"subroutine": (PROGRAM,),
	"browser": (INSTANCE,),
	"log": (INSTANCE,),
}

#: The marketplace both plugins are installed from, which is what a refresh names.
MARKETPLACE = "subroutine"


def _releases_behind (count: int) -> str:
	"""Say how many releases behind, as a reader would."""

	return "one release behind" if count == 1 else f"{count} releases behind"


def program_behind_in_words (running: str, lag: subroutine.releases.Lag) -> str:
	"""Say that the program is behind, and what to type.

	**``uv tool upgrade subroutine``, "or however you installed it"** (Simon, 2026-09-17): the
	install the README documents, and the program cannot tell how it was installed.
	"""

	return (
		f"The program is {running} and {lag.newest} is out, {_releases_behind(lag.count)}. "
		"Upgrade it with 'uv tool upgrade subroutine', or however you installed it."
	)


def plugin_behind_in_words (name: str, running: str, newest: str) -> str:
	"""Say that a plugin is behind, and the two commands no editor exposes.

	**No count**, because a plugin is not released: its version is a cache key that moves with
	any change under ``plugins/`` (`#2221`), so the record holds its present number and nothing
	to count back through.
	"""

	return (
		f"The plugin is {running} and {newest} is out. Refresh it with 'claude plugin "
		f"marketplace update {MARKETPLACE}', then 'claude plugin update {name}@{MARKETPLACE}'."
	)


def instance_behind_in_words (
	running: str, lag: subroutine.releases.Lag, *, upgrade: str = "subroutine db upgrade"
) -> str:
	"""Say that the instance is behind, and what upgrading it involves.

	**Whether the database moves is the half that matters** (`#321`): it is the difference
	between planning an outage and meeting one halfway through an install. The steps are
	``docs/hosting.md``'s, in its order - stop, install, migrate, start - so nothing new serves an
	old database. The browser writes this same sentence, in ``instanceBehind``.

	**``upgrade`` is bare unless the caller is the instance itself** (`SR#5529`, L-1 of the cold
	review of 2026-11-30). Said to somebody whose connection reaches a served instance, its
	profile is that server's, which this process cannot know, so naming this one's sent them to
	another; the server's own log line passes its own.
	"""

	if lag.moves_the_schema:
		how = (
			"Upgrading it changes the database, so plan a short outage: stop it, install the new "
			f"version, run '{upgrade}', then start it."
		)

	else:
		how = "Upgrading it does not change the database: install the new version and restart it."

	return (
		f"The instance is {running} and {lag.newest} is out, "
		f"{_releases_behind(lag.count)}. {how}"
	)


def _published_in (me: Me) -> tuple[subroutine.releases.Release, ...]:
	"""Return the record the instance heard, newest first, or nothing when it has none to give."""

	news = me.releases

	if news is None or not news.checking:
		return ()

	return tuple(
		subroutine.releases.Release(
			version=one.version, schema=one.schema_revision, date=one.date
		)
		for one in news.releases
	)


def _administers (me: Me) -> bool:
	"""Whether the caller may administer the instance, which is who can upgrade it.

	**The instance is named as behind only to them** (Simon, 2026-09-17, for the browser, and
	applied to ``whoami`` for the reason `#2224` opens with): telling somebody their server is
	behind when they cannot upgrade it is worse than noise.

	**Asked of the account, not of this session** (Simon, decision `#4520`, `SR#4563`): through the
	agent tools a session holds no instance permission, and the upgrade is done where that ceiling
	does not reach.
	"""

	return me.user.is_superuser


def program_behind (me: Me, *, program: str | None) -> str | None:
	"""Say that the program is behind what the instance heard was released, or nothing."""

	if program is None:
		return None

	found = subroutine.releases.lag(program, _published_in(me))

	return None if found is None else program_behind_in_words(program, found)


def plugin_behind (me: Me, *, program: str | None, plugin: str | None) -> str | None:
	"""Say that the plugin is behind the one published, or nothing.

	**Which plugin is read off what the caller sent** (`#839`): a plugin with no program beside
	it is ``subroutine-remote``, whose editor posts straight to the instance, and one with a
	program is ``subroutine``, which runs the program. Both numbers are plain, so they rank; a
	plugin *ahead* of the published one is a development copy and is not behind anything.
	"""

	news = me.releases

	if plugin is None or news is None or not news.checking:
		return None

	caller = subroutine.installations.Caller(program=program, plugin=plugin)
	name = "subroutine-remote" if caller.through_remote else "subroutine"
	newest = news.plugins.get(name)
	running = subroutine.installations.ordered(plugin)
	published = None if newest is None else subroutine.installations.ordered(newest)

	if newest is None or running is None or published is None or running >= published:
		return None

	return plugin_behind_in_words(name, plugin, newest)


def instance_behind (me: Me) -> str | None:
	"""Say that the instance is behind, to a caller who may administer it, or nothing."""

	if not _administers(me):
		return None

	found = subroutine.releases.lag(me.instance_version, _published_in(me))

	return (
		None
		if found is None or me.instance_version is None
		else instance_behind_in_words(me.instance_version, found)
	)


def release_lines (me: Me, *, program: str | None, plugin: str | None) -> list[str]:
	"""Answer ``whoami``'s question of whether anything here is behind - `#2224`.

	**The line that named a command becomes the answer whenever the instance checks** (a default
	put to Simon on 2026-09-17). An instance that does not check, or predates the field, keeps
	:data:`HOW_TO_ASK_IF_IT_IS_OLD`, because nothing here knows.

	**Four answers, and `#2223` built three of them to stay apart**: a check that could not be
	made, one not made yet, and one that found something are each said as that, so *could not
	check* never reads as *nothing newer*. When nothing is behind the newest release is named -
	but only where something was compared, since a development build says nothing (Simon,
	2026-09-17).
	"""

	news = me.releases

	if news is None or not news.checking:
		return [HOW_TO_ASK_IF_IT_IS_OLD]

	if news.asked_at is None:
		return ["This instance checks for new releases once a day, and has not heard back yet."]

	behind = [
		said
		for said in (
			program_behind(me, program=program),
			plugin_behind(me, program=program, plugin=plugin),
			instance_behind(me),
		)
		if said is not None
	]

	# **A failure is said beside what is still known, not instead of it** (`#2891`). The record
	# an earlier check heard is still the record, so what it found behind still is; what the
	# failure changes is that nothing newer can be ruled out, which is why it never ends in the
	# all-clear below.
	if news.failure is not None:
		return [f"This instance's last check for new releases failed. {news.failure}", *behind]

	if behind:
		return behind

	published = _published_in(me)
	versions = {release.version for release in published}
	compared = program in versions or (_administers(me) and me.instance_version in versions)

	# **No all-clear where a notice was withheld** (`#2891`). The instance's line is kept from
	# a reader who cannot administer it, by decision; naming the newest release in its place
	# told that reader everything was current about an instance two releases behind.
	withheld = (
		not _administers(me)
		and subroutine.releases.lag(me.instance_version, published) is not None
	)

	return [f"{published[0].version} is the newest release."] if compared and not withheld else []


def instance_log_line (
	asked: subroutine.releases.Asked, *, running: str
) -> tuple[int, str] | None:
	"""Say what the server's log should record about one check, as a level and a line - `#2224`.

	**A warning when the instance is behind, an info line when a check fails, and nothing when
	it is current** (Simon, 2026-09-17). A development build is not behind anything it can
	name, so it says nothing, and a failure is a note rather than a warning: nothing is known to
	be wrong. :class:`subroutine.releases.Watch` writes a line only when it differs from the last.
	"""

	if asked.record is None:
		return (logging.INFO, f"Could not check for new releases. {asked.failure}")

	found = subroutine.releases.lag(running, asked.record.releases)

	if found is None:
		return None

	upgrade = subroutine.db.migrate.command("db", "upgrade")

	return (logging.WARNING, instance_behind_in_words(running, found, upgrade=upgrade))


def token (
	row: subroutine.db.models.identity.ApiToken,
	*,
	owner: subroutine.db.models.identity.User | None,
	now: datetime.datetime | None = None,
	secret: str | None = None,
	account_created: bool = False,
	session: sqlalchemy.orm.Session | None = None,
	principal: subroutine.domain.authentication.Principal | None = None,
) -> Token:
	"""Render one credential, with its secret only when it has just been minted.

	``owner`` may be ``None`` — a credential outlives the account it was issued for by exactly
	as long as it takes somebody to revoke it, and a listing that raised on one of those would
	hide the rest.
	"""

	moment = now or subroutine.db.types.utcnow()
	fields = {
		"id": row.id,
		"title": row.title,
		"prefix": row.token_prefix,
		"user_id": row.user_id,
		"username": "someone since deleted" if owner is None else owner.username,
		"scopes": list(row.scopes),
		"project_scope": None if row.project_scope is None else list(row.project_scope),
		# **Resolved here rather than by whoever prints it** (`#348`). `token list` did it at
		# print time through a session, which the HTTP client has not got — so a credential
		# read over a connection would have reported ids where the same command reported keys.
		"project_scope_keys": (
			None
			if row.project_scope is None or session is None or principal is None
			else subroutine.domain.projects.keys_for(session, principal, row.project_scope)
		),
		"project_write_scope": (
			None if row.project_write_scope is None else list(row.project_write_scope)
		),
		"project_write_scope_keys": (
			None
			if row.project_write_scope is None or session is None or principal is None
			else subroutine.domain.projects.keys_for(
				session, principal, row.project_write_scope
			)
		),
		"workspace_id": row.workspace_id,
		"workspace": (
			None
			if row.workspace_id is None or session is None
			else getattr(
				session.get(subroutine.db.models.identity.Workspace, row.workspace_id), "slug", None
			)
		),
		"narrows": subroutine.domain.authentication.narrowing(
			scopes=row.scopes,
			project_scope=row.project_scope,
			project_write_scope=row.project_write_scope,
			workspace_id=row.workspace_id,
		),
		"usable": row.revoked_at is None
		and (row.expires_at is None or row.expires_at > moment),
		"created_at": row.created_at,
		"expires_at": row.expires_at,
		"last_used_at": row.last_used_at,
		"revoked_at": row.revoked_at,
	}

	if secret is None:
		return Token(**fields)

	return IssuedToken(**fields, token=secret, account_created=account_created)


class CalendarNames(typing.NamedTuple):
	"""What a page of calendar feeds shares: project addresses, item-type keys and owners, by id."""

	projects: dict[str, str]
	types: dict[uuid.UUID, str]
	owners: dict[uuid.UUID, str]


def _named_for (
	rows: typing.Sequence[subroutine.db.models.identity.CalendarFeed],
	session: sqlalchemy.orm.Session | None,
	principal: subroutine.domain.authentication.Principal | None,
) -> CalendarNames:
	"""Resolve every project and item type this page names, in two queries rather than 2N.

	**Batch-loaded like every other listing here** (`#1080`). This was done per row, one query
	each, which is bounded by how many feeds one person has and is therefore small — and is the
	opposite of the rule `#39` and `#856` are about. A small N is why it had not bitten, not why
	it was right, and the shape is what the next reader copies.

	``keys_for`` narrows, so a project the reader cannot see stays a UUID rather than disclosing
	its name; it answers in the order it was asked, which is what lets the pairs be zipped back.
	"""

	projects: dict[str, str] = {}
	types: dict[uuid.UUID, str] = {}

	if session is not None and principal is not None:
		wanted = sorted(
			{str(row.project_id) for row in rows if row.project_id is not None}
		)

		if wanted:
			# `strict=True`, because `keys_for` answering a different length would silently
			# pair a project with another project's address — a plausible, complete, wrong
			# answer, and the one thing a zip can do that a loop cannot.
			projects = dict(
				zip(
					wanted,
					subroutine.domain.projects.keys_for(session, principal, wanted),
					strict=True,
				)
			)

	if session is not None:
		asked = {
			uuid.UUID(one)
			for row in rows
			if row.item_type_ids is not None
			for one in row.item_type_ids
		}

		if asked:
			model = subroutine.db.models.vocabulary.ItemType
			types = {
				one.id: one.key
				for one in session.scalars(
					sqlalchemy.select(model).where(model.id.in_(asked))
				)
			}

	owners: dict[uuid.UUID, str] = {}

	if session is not None and rows:
		account = subroutine.db.models.identity.User
		owners = {
			one.id: one.username
			for one in session.scalars(
				sqlalchemy.select(account).where(account.id.in_({row.owner_id for row in rows}))
			)
		}

	return CalendarNames(projects=projects, types=types, owners=owners)


def calendars (
	rows: typing.Sequence[subroutine.db.models.identity.CalendarFeed],
	*,
	now: datetime.datetime | None = None,
	session: sqlalchemy.orm.Session | None = None,
	principal: subroutine.domain.authentication.Principal | None = None,
) -> list[Calendar]:
	"""Render a page of calendar feeds, resolving what they share once."""

	named = _named_for(rows, session, principal)

	return [
		calendar(row, now=now, session=session, principal=principal, named=named)
		for row in rows
	]


def calendar (
	row: subroutine.db.models.identity.CalendarFeed,
	*,
	url: str | None = None,
	issued: bool = False,
	now: datetime.datetime | None = None,
	session: sqlalchemy.orm.Session | None = None,
	principal: subroutine.domain.authentication.Principal | None = None,
	named: CalendarNames | None = None,
) -> Calendar:
	"""Render one calendar feed, with its URL only where one has just been minted.

	``named`` is what a page resolved once; a caller with a single row leaves it out and this
	resolves for that row through the same function, so there is one path rather than a batched
	one and a per-row one free to disagree (`#1080`).

	``issued`` rather than ``url is not None`` decides which type comes back, and the two are
	genuinely different questions: an instance with no ``public_url`` mints a feed and can
	describe it and *cannot say where it is*, so the URL is absent on a response that must
	still be an :class:`IssuedCalendar`. Keying on the value would silently answer that case
	with the listing type, and a caller reading it would report success with nothing to
	subscribe to and no field to notice was missing.
	"""

	moment = now or subroutine.db.types.utcnow()
	found = named if named is not None else _named_for([row], session, principal)
	ids = None if row.item_type_ids is None else [uuid.UUID(one) for one in row.item_type_ids]
	fields = {
		"id": row.id,
		"title": row.title,
		"prefix": row.token_prefix,
		"owner_id": row.owner_id,
		"owner": found.owners.get(row.owner_id),
		"workspace_id": row.workspace_id,
		"audience": row.audience,
		"project_id": row.project_id,
		# **Resolved here rather than by whoever prints it**, which is `#348`'s finding one
		# credential kind along: doing it at print time through a session is something the
		# HTTP client has not got, so the same command would report ids over a connection and
		# addresses locally. `keys_for` narrows, so a project the reader cannot see stays a
		# UUID rather than disclosing its name.
		"project_key": (
			None
			if row.project_id is None
			else found.projects.get(str(row.project_id))
		),
		"item_type_ids": ids,
		"item_types": (
			None
			if ids is None or session is None
			# **An id that names nothing is dropped rather than passed through**, which is the
			# opposite of what a project gets here. A filter naming a deleted type genuinely
			# matches nothing, so reporting the raw id would read as a type whose key we failed
			# to find — the reach is not being under-reported, it is empty.
			else [found.types[one] for one in ids if one in found.types]
		),
		"usable": row.revoked_at is None
		and (row.expires_at is None or row.expires_at > moment),
		"created_at": row.created_at,
		"last_polled_at": row.last_polled_at,
		"expires_at": row.expires_at,
		"revoked_at": row.revoked_at,
	}

	if not issued:
		return Calendar(**fields)

	return IssuedCalendar(**fields, url=url)


def member (
	row: subroutine.db.models.identity.WorkspaceMember,
	*,
	account: subroutine.db.models.identity.User,
	role: subroutine.db.models.identity.Role,
	within: subroutine.db.models.identity.Workspace,
	prioritised: str | None,
	answers_to: str | None,
	account_parent: str | None,
	stopped: str | None = None,
) -> Member:
	"""Render one membership, with the four things it joins already resolved.

	Handed the rows rather than fetching them, so a listing loads them once and this does not
	become §8.4's N+1 wearing a rendering hat.

	``prioritised`` is asked for even though a membership has nothing to do with a workspace's
	focus, and **the alternative was passing null here, which would have been a lie rather than
	an omission** (`#986`): a client reading ``member.workspace.prioritised_project`` would be
	told *nothing is prioritised* by a renderer that had simply not looked — a plausible,
	complete, wrong answer, which is the shape this codebase keeps finding. One lookup per
	listing is cheaper than a field that means two things depending on which response carried it.
	"""

	return Member(
		user=user(account, answers_to=answers_to, account_parent=account_parent),
		role=role.key,
		workspace=workspace_ref(within, prioritised=prioritised),
		created_at=row.created_at,
		stopped=stopped,
	)


def one_member (
	session: sqlalchemy.orm.Session,
	actor: subroutine.domain.authentication.Principal,
	within: subroutine.db.models.identity.Workspace,
	row: subroutine.db.models.identity.WorkspaceMember,
	*,
	account: subroutine.db.models.identity.User,
	role: subroutine.db.models.identity.Role,
) -> Member:
	"""Render the one membership an act made or changed, as the listing renders each - `#5062`.

	**Here, for both transports** (`SR#5312`, L-1 of the cold review of 2026-11-11): it lived in the
	HTTP router, and the local client rendered its own without asking whether the account is
	stopped, so the terminal answered ``stopped: null`` for an agent the same act over HTTP said was
	stopped.
	"""

	answers_to = subroutine.domain.accountability.answerable_name(session, account)
	outside = subroutine.domain.accountability.outside_in(
		session, within.id, [account], {} if answers_to is None else {account.id: answers_to}
	)

	return member(
		row,
		account=account,
		role=role,
		within=within,
		prioritised=subroutine.domain.projects.prioritised_addresses(
			session, actor, workspace_ids=[within.id]
		).get(within.id),
		answers_to=answers_to,
		account_parent=subroutine.domain.accountability.account_parent_name(session, account),
		stopped=subroutine.domain.accountability.OUTSIDE if outside else None,
	)


def project_member (
	row: subroutine.db.models.project.ProjectMember,
	*,
	account: subroutine.db.models.identity.User,
	within: subroutine.db.models.project.Project,
	answers_to: str | None,
	account_parent: str | None,
	readable: bool,
) -> ProjectMember:
	"""Render one shared-in person, with the account and the project already resolved.

	Handed the rows rather than fetching them, for the reason :func:`member` gives. ``readable``
	says whether the reader may read the account, and is required for ``answers_to``'s reason: a
	caller that had not asked would show the whole row of somebody out of reach (`SR#5103`).

	The project is reported as its **key**, which is the address somebody types, rather than
	as a ref object: this is only ever read from a route that already names the project, so a
	second identity for it would be two spellings of the thing in the URL.
	"""

	return ProjectMember(
		user=(
			user(account, answers_to=answers_to, account_parent=account_parent)
			if readable
			else user_beyond_reach(account, answers_to=answers_to)
		),
		project=within.key,
		project_id=within.id,
		created_at=row.created_at,
	)


class UnreachableProject(pydantic.BaseModel):
	"""A private project nobody who can act here is able to see - what exists, and where.

	**Nothing from inside it**, for :class:`WorkspaceOnInstance`'s reason: the caller is not a
	member, and what this answers is that the project is there and needs somebody let back in.
	Its description, settings and work are still read through membership.
	"""

	id: uuid.UUID
	workspace: str

	#: The project's whole address inside its workspace, which is what letting somebody in names.
	project: str
	title: str
	created_at: datetime.datetime

	#: How many memberships it holds. None of them gives sight: each belongs to somebody who has
	#: left, to an agent whose person has, to somebody no longer in the workspace, or to somebody a
	#: private project above hides it from.
	members: int

	#: Whether you belong to the workspace it is in. Letting somebody back in happens inside that
	#: workspace, so where this is false, joining it comes first.
	member_of_workspace: bool

	#: When it was put in the trash, or null where it is not there (`SR#5313`, decision `#5285`):
	#: one in the trash nobody can see is listed too, and letting somebody in restores it first.
	#: **The trash's name on every other view.** Defaulted, for an instance older than the field.
	deleted_at: datetime.datetime | None = None

	def address (self) -> str:
		"""Return what a caller names this by when letting somebody back in."""

		return f"{self.workspace}/{self.project}"

	def label (self) -> str:
		"""Return its address as a list of them says it, saying where it is in the trash."""

		return self.address() if self.deleted_at is None else f"{self.address()} (in the trash)"

	def columns (self, reader: str | None) -> tuple[str, ...]:
		"""Return one project as the cells of one compact line."""

		return (self.workspace, self.project, self.title, str(self.members))


def unreachable_project (row: subroutine.domain.projects.Unreachable) -> UnreachableProject:
	"""Render one private project nobody can reach."""

	return UnreachableProject(
		id=row.project.id,
		workspace=row.workspace.slug,
		project=row.address,
		title=row.project.title,
		created_at=row.project.created_at,
		members=row.members,
		member_of_workspace=row.member_of_workspace,
		deleted_at=row.project.deleted_at,
	)


def workspace_on_instance (
	row: subroutine.domain.workspaces.OnInstance,
) -> WorkspaceOnInstance:
	"""Render one workspace as the installation sees it."""

	return WorkspaceOnInstance(
		id=row.workspace.id,
		slug=row.workspace.slug,
		title=row.workspace.title,
		created_at=row.workspace.created_at,
		members=row.members,
		joined=row.joined,
	)


def workspace_ref (
	row: subroutine.db.models.identity.Workspace,
	*,
	prioritised: str | None,
	reader_timezone: str | None = None,
) -> WorkspaceRef:
	"""Render one workspace as a client addresses it.

	``reader_timezone`` is left out where the caller has no principal to resolve it for — a
	member listing describes a workspace rather than answering *what does 'friday' mean to me*,
	and a zone reported there would be about whoever happened to be asking.
	"""

	return WorkspaceRef(
		id=row.id,
		slug=row.slug,
		title=row.title,
		reader_timezone=reader_timezone,
		prioritised_project=prioritised,
	)


def _day_cell (instant: datetime.datetime, timezone: str | None) -> str:
	"""Render a stored instant as the calendar day it was written on — `#773`, `#1090`.

	One line, and it exists to be the *only* way this module turns one of the three date
	columns into a day. ``schedule.day_in`` is the same function the terminal, the calendar
	feed and an agent's row already go through, so there is one answer to *which day is this*
	rather than five spellings that agree until one of them is edited.
	"""

	return subroutine.domain.schedule.day_in(instant, timezone).isoformat()


def moment_day (instant: datetime.datetime, timezone: str | None) -> str:
	"""Render a stored moment as the day it fell on **where the reader is** — `#1091`.

	**The mirror of :func:`_day_cell`, and decision `#1088` is why they are two functions.**
	A day is a *label*: it renders in the zone that set it and never converts, so
	:func:`_day_cell` reaches for the value's own stored zone. A moment is a *point in time*
	and has no day until somebody names a zone, so this one is handed the reader's — which is
	the account's per §6.5, never the machine's and never the server's.

	Public because both the terminal and an agent render moments as days and neither may
	answer that question its own way. Do not give ``created_at`` a stored zone to make this
	look like the other: *what day was that?* depends on who is asking rather than on who
	wrote it, and that is the whole distinction.
	"""

	return subroutine.domain.schedule.day_in(instant, timezone).isoformat()


def _zone_setter (
	session: sqlalchemy.orm.Session, user: subroutine.db.models.identity.User
) -> str | None:
	"""Return the username of the account whose zone this one's days are read in - `#3154`."""

	found = subroutine.domain.schedule.zone_set_by(session, user)

	return None if found is None else found.username


def reader_zone (
	session: sqlalchemy.orm.Session,
	principal: subroutine.domain.authentication.Principal,
	*,
	workspace: subroutine.db.models.identity.Workspace | None = None,
) -> str:
	"""Return the zone this caller reads days in — §6.5 resolved for a *reader* (`#1091`).

	**The workspace step is optional because some questions are not about a workspace.** A
	credential's expiry and an instance's own history belong to the installation, so resolving
	them through a workspace would answer with whichever one happened to be in hand. Left out,
	the chain is user → account parent → instance, which is §6.5 with a step that does not
	apply omitted rather than guessed at.

	Here rather than in ``domain/schedule`` because it takes a principal, and here rather than
	written out at each caller because it had two before this existed and a third was about to
	be added — which is how one rule becomes several that agree until one is edited.
	"""

	return subroutine.domain.schedule.zone_for(
		session,
		user=principal.user,
		workspace=workspace,
		instance=subroutine.domain.instances.get(session),
	)


def _unseen_series (
	session: sqlalchemy.orm.Session,
	reader: subroutine.domain.authentication.Principal | None,
	tasks: typing.Sequence[subroutine.db.models.work.Task],
	parents: typing.Mapping[uuid.UUID, dict[str, typing.Any]],
) -> frozenset[uuid.UUID]:
	"""Return the series of a page's occurrences that its reader cannot see - `SR#5148`.

	**Asked only of a series filed in another project than its occurrence.** A task is seen by its
	workspace and its project, the two share a workspace, and the occurrence is on this page because
	its reader can see it: so a series beside it is seen too, and a page of those, which is every
	page but a rare one, costs no statement. ``None`` is nobody reading, who is told every number.
	"""

	elsewhere = {
		task.recurrence_template_id
		for task in tasks
		if task.recurrence_template_id is not None
		and parents.get(task.recurrence_template_id, {}).get("project_id") != task.project_id
	}

	if reader is None or not elsewhere:
		return frozenset()

	statement = subroutine.domain.scoping.readable_among(
		session, reader, kind="task", identifiers=elsewhere
	)

	if statement is None:
		return frozenset(elsewhere)

	return frozenset(elsewhere - set(session.scalars(statement)))


def _parent_field (
	loaded: typing.Mapping[uuid.UUID, dict[str, typing.Any]],
	parent_id: uuid.UUID | None,
	field: str,
) -> typing.Any:
	"""Return one field of an item's parent, or ``None`` when it has none.

	**A missing entry is ``None`` rather than an error**, deliberately. The parent may be
	outside what this caller can see — §7.3a hides a private project's contents — and the
	right answer there is "no parent reported", not a refusal that confirms one exists.

	**Takes the mapping rather than the whole vocabulary, since `#2201`.** It read
	``vocabulary.parents`` by name, which is the *task* table; a document's parents are a
	second load because they are a second table, and a function that hardcodes one of them
	would have to be copied to serve the other — which is the shape this codebase spends most
	of its guards refusing.
	"""

	if parent_id is None:
		return None

	return loaded.get(parent_id, {}).get(field)


def _described_repeat (
	vocabulary: Vocabulary, row: subroutine.db.models.work.Task
) -> str | None:
	"""Return how a task repeats, as a sentence, or ``None`` when it does not.

	**Generated from the stored rule, never from the words somebody typed** — `#925`. That is
	§6.7's whole argument: *every other tuesday* coming back as *every other week, on Tuesday*
	is what tells a reader the phrase was understood the way they meant it, and echoing their
	own input back confirms nothing. Simon met the gap on the item page, where the browser said
	nothing at all and the form showed him his own string.

	Read through the same fallback the rule takes, so an occurrence describes its series and a
	stopped one describes nothing.
	"""

	rule = row.recurrence_rule or _from_a_live_series(vocabulary, row, "recurrence_rule")

	if rule is None:
		return None

	return subroutine.domain.recurrence.describe(
		rule,
		anchor=row.recurrence_anchor or _from_a_live_series(vocabulary, row, "recurrence_anchor"),
	)


def _from_a_live_series (
	vocabulary: Vocabulary, row: subroutine.db.models.work.Task, field: str
) -> typing.Any:
	"""Return one of a template's repeat fields, or ``None`` if the series has stopped.

	**A stopped series is a finished template rather than a cleared column** (§6.7), so the
	occurrence in hand keeps pointing at one — and reading straight through made it advertise
	a rule that would never fire again. `#920`: a row promising *every month, on the 30th*
	about a series somebody had just stopped, on the surface they would check to see that the
	stop had worked.

	``recurrence_template_ref`` deliberately still resolves, because *this came from that
	series* stays true after it ends and is how a client reaches the history.
	"""

	if row.recurrence_template_id is None:
		return None

	series = vocabulary.parents.get(row.recurrence_template_id, {})

	if series.get("completed_at") is not None:
		return None

	return series.get(field)


def username_in (vocabulary: Vocabulary, user_id: uuid.UUID | None) -> str | None:
	"""Return a user's username, for a caller outside this module.

	The published name for :func:`_username`, so a router rendering something this module has
	no renderer for does not reach for a private one. Same answer, same rule.
	"""

	return _username(vocabulary, user_id)


def _username (vocabulary: Vocabulary, user_id: uuid.UUID | None) -> str | None:
	"""Return a user's username, or ``None`` when nobody is named.

	**Nobody assigned and a name that could not be loaded are both ``None``**, on
	``_parent_field``'s reasoning: the id is reported beside this either way, so a caller that
	genuinely needs to tell them apart still can, and a surface printing a name has nothing
	useful to say about the difference.
	"""

	if user_id is None:
		return None

	name = vocabulary.users.get(user_id, {}).get("username")

	return None if name is None else str(name)


def _is_agent (vocabulary: Vocabulary, user_id: uuid.UUID | None) -> bool:
	"""Whether the account named here is something somebody set running rather than a person.

	**False when nobody is named and false when the row could not be loaded**, which is
	:func:`_username`'s rule and for its reason: this is a fact *about* a named account, so an
	absent one has no claim to make either way. A default of true would put *(agent)* beside a
	blank.
	"""

	if user_id is None:
		return False

	return bool(vocabulary.users.get(user_id, {}).get("is_service_account"))


def _answers_to (vocabulary: Vocabulary, user_id: uuid.UUID | None) -> str | None:
	"""Return the person accountable for this account, or ``None`` for a person's own row.

	**Null for a person**, deliberately, rather than their own username: *si (@si)* says nothing
	and would put a parenthesis on every row of an instance that has no agents at all. The
	question this answers is *who is on the hook for this*, and for a person the name beside it
	already is.
	"""

	if not _is_agent(vocabulary, user_id) or user_id is None:
		return None

	return vocabulary.answerable.get(user_id)


def stopped_in_words (me: Me) -> list[str]:
	"""Say where an agent is a member and stopped, and what to do about it - `SR#5299`.

	**Wherever else it reaches** (M-11 of the cold review of 2026-11-11, decided in `#5285`): the
	terminal's ``whoami`` and ``workspace list`` and the agent tools' ``subroutine_whoami`` say it
	in the sentence every refusal gives it (`SR#5105`, decision `#5097`), read off ``stopped_in``.
	Every entry names the same person, the one at the top of the agent's chain. Empty for a person,
	for an agent stopped nowhere, and from an instance older than ``stopped_in``.
	"""

	if not me.stopped_in:
		return []

	detail, hint = subroutine.domain.accountability.stopped_refusal(
		[one.slug for one in me.stopped_in], me.stopped_in[0].answers_to
	)

	return [detail, hint]


def reaching_nothing_in_words (me: Me) -> list[str]:
	"""Say why an account that reaches no workspace reaches none - `SR#5299`.

	**An agent stopped where it is a member is told where, and whose absence stops it**, where
	all three surfaces said no workspace could be read with its credential: that blamed the
	credential for its person's absence, and sent the agent to have the wrong thing fixed.
	Anybody else is told the credential reaches nothing, which is then the whole of it.
	"""

	return stopped_in_words(me) or ["No workspace here can be read with this credential."]


def handed_over_by (username: str) -> str:
	"""Say who assigned a task, in the words both ``show`` renderings use — `#2789`.

	One wording for the terminal and the agent tools, because `#674`'s guard holds the two to
	the same facts and two spellings of one fact is what it cannot see.
	"""

	return f"assigned by {principal_named(username)}"


def accountable_in_words (user: Caller) -> str | None:
	"""Say whom an agent hands work up to, for both ``whoami`` renderings — `#2789`.

	**The account parent first, because it is whom a question goes to** when nobody assigned
	the work (decision `#2700` §3). The person at the end follows only where they are somebody
	else, which is a sub-agent's case. ``None`` for a person, who answers for themselves, and
	for an agent an older instance reported no parent for.
	"""

	if not user.is_service_account or user.account_parent is None:
		return None

	said = f"Account parent: {user.account_parent}."

	if user.answers_to and user.answers_to != user.account_parent:
		said += f" Answers to {user.answers_to}."

	return said


def principal_named (
	username: str | None, *, is_agent: bool = False, answers_to: str | None = None
) -> str:
	"""Return how one principal is written wherever a surface names one — `#1414`.

	**The rule in one place, so the surfaces cannot each invent their own.** Four renderers
	already had to be held to agreement about the bare username (`#1266`), and this adds two
	facts to what each of them draws; a rule spelled at four sites is this codebase's most
	expensive recurring defect.

	    @si                         a person
	    @claude-super (agent, @si)  an agent, and who answers for it
	    @claude-super (agent)       an agent whose chain does not reach a person

	**The word `agent` stays** and is not replaced by a glyph. `#102` is binding — nothing may
	be information only in how it looks — and the browser's roster already made this call in
	writing, choosing *(agent)* over *(bot)* because agent is the word this product uses in the
	specification, the skill and `subroutine agent create`. Simon asked for an icon; an icon may
	be added *beside* this, never instead of it.

	**Empty for nobody**, so §12.2a can drop a column that says nothing on every row — which is
	what keeps a personal to-do list free of a column about delegation nobody does.
	"""

	if not username:
		return ""

	if not is_agent:
		return f"@{username}"

	if answers_to is None:
		return f"@{username} (agent)"

	return f"@{username} (agent, @{answers_to})"


def _by_id (
	session: sqlalchemy.orm.Session,
	model: typing.Any,
	identifiers: typing.Iterable[uuid.UUID],
	fields: typing.Sequence[str],
) -> dict[uuid.UUID, dict[str, typing.Any]]:
	"""Fetch named columns for a set of ids, as one query keyed by id.

	Reads only the columns asked for. A page of tasks needs three strings out of the status
	table and nothing else, and loading whole ORM objects to read one attribute is a cost
	paid on every listing.
	"""

	wanted = {identifier for identifier in identifiers if identifier is not None}

	if not wanted:
		return {}

	columns = [getattr(model, name) for name in fields]
	rows = session.execute(
		sqlalchemy.select(model.id, *columns).where(model.id.in_(wanted))
	).all()

	return {row[0]: dict(zip(fields, row[1:], strict=True)) for row in rows}
# --- What this installation calls things (`/v1/meta`) -----------------------------------
#
# **Moved out of `api/meta.py` for `#486`**, on exactly `views.py`'s founding argument: both
# clients answer `meta()` now, so a model defined inside the transport would be reachable by
# one of them and not the other — the divergence S3-07 removed for tasks, recreated for the
# one response whose entire job is telling a caller what this installation is.
#
# It is also what `tests/test_response_compatibility.py` requires rather than prefers: that
# guard scopes itself to `subroutine.views` because every model `clients/http.py` validates
# comes from here, and it asserts as much. Parsing a `Meta` defined in `api/` would leave the
# new-field-must-be-defaulted rule silently not covering it (`#345`, three times).


class Named(pydantic.BaseModel):
	"""A vocabulary entry, as this workspace has it.

	``label`` rather than ``title``, matching both the column and §13.2's example: it is
	what to show a person, while ``key`` is what to send back.
	"""

	key: str
	label: str
	is_default: bool = False

	#: **What a caller addresses this by to change it** (`#826`). The key is what you *send*
	#: when filing an item; this is what `PATCH /v1/statuses/{id}` takes, and it is here
	#: because without it the curation routes are unreachable — the shape three other
	#: capabilities in this codebase have arrived in.
	#:
	#: Defaulted for `#345`'s reason: added after this model shipped, so an older instance's
	#: body must still parse.
	id: uuid.UUID | None = None


class Status(Named):
	"""A status, with the fixed category a client may branch on."""

	#: The key is renameable; the category is not. Branch on this.
	category: str

	#: **Where it stands among its kind's statuses** (`#4051`). ``PATCH /v1/statuses`` has
	#: taken a position since SR#826, and nothing reported one, so a caller could set a value it
	#: could never read back. Listings already come in this order; this says what the order is.
	#: Defaulted for `#345`.
	position: int | None = None

	#: **Which kind of item it is a status of** - ``task``, ``project`` or ``document`` (`#4067`).
	#: ``/v1/meta`` groups statuses by it, so a reader of that never needed it on the row; an
	#: export's line is read on its own, and a fresh workspace has an *Archived* for projects and
	#: another for documents, so without it the line cannot say which. Defaulted for `#345`.
	entity_type: str | None = None


class ItemType(Named):
	"""An item type, with the fixed category a client may branch on.

	**A sibling of :class:`Status` rather than a field on :class:`Named`**, and for its reason:
	a link type is a ``Named`` too and has no category, so putting one on the base would publish
	a field that is empty for one of the three vocabularies - a column that says nothing,
	one layer up.

	The category exists for exactly one branch: a client draws by key when it
	recognises the key and by category when it does not. It is not a second way of asking what a
	document binds or when it was true.
	"""

	#: The key is renameable; the category is not. Branch on this.
	#:
	#: **Defaulted, and it must be** (`#345`). This model is new but the *position* it occupies
	#: is not: ``Vocabulary.item_types`` was a list of :class:`Named` and is now a list of these,
	#: so an instance one release behind sends exactly this shape without a category. Required,
	#: it made a newer client refuse an older instance outright — measured against the served
	#: one, which answered ``item_types.document.0.category: Field required``.
	category: str = ""

	#: **Where it stands in its kind's list, and which kind that is** (`#4067`), for
	#: :class:`Status`'s reasons: an export's line is read without ``/v1/meta``'s grouping and
	#: order around it. Defaulted for `#345`.
	position: int | None = None
	entity_type: str | None = None


class LinkType(pydantic.BaseModel):
	"""A link type, and how it reads from each end.

	There is no ``inverse_key``, and that is settled rather than missing: **the API names
	the direction, not the inverse type**. A link response carries ``link_type`` (this key),
	``direction`` (``outgoing`` or ``incoming``) and a ``label`` already the right way round.
	Deriving an inverse key by lower-casing ``inverse_title`` works for the five seeded
	types and breaks on the first custom one.
	"""

	key: str
	title: str
	inverse_title: str

	#: What every rule about this relation reads — decision `#1157`. Published so a client can
	#: tell a relation that holds work up from one that only says which came first, without
	#: knowing what this workspace calls either.
	#:
	#: **Defaulted for `#345`'s reason** — added after this model shipped, so an older instance's
	#: body must still parse. `#1155` is the last time that was learned by a client refusing an
	#: instance outright.
	category: str = ""
	is_symmetric: bool

	#: What a caller addresses this by to change it — see :class:`Named`. Defaulted (`#345`).
	id: uuid.UUID | None = None


class Tag(pydantic.BaseModel):
	"""A tag, and how much it is used."""

	name: str
	usage: int


class TagEntry(pydantic.BaseModel):
	"""A tag as something to *curate*, rather than as something being used.

	**A second view of one row, deliberately.** :class:`Tag` answers *what labels are in use
	and how much*, and its usage count is narrowed to the tasks the caller can see, because a
	tag list is a small disclosure. This answers *what labels does this workspace have and what
	do they mean*, which needs an id to change one and a description to read one, and
	needs no count at all. Folding the two together would either put a scoped aggregate on
	every write response or a meaningless zero.
	"""

	id: uuid.UUID
	name: str
	description: str | None = None


def status (row: typing.Any) -> Status:
	"""Render one status row."""

	return Status(
		id=row.id,
		key=row.key,
		label=row.label,
		category=row.category,
		is_default=row.is_default,
		position=row.position,
		entity_type=row.entity_type,
	)


def item_type (row: typing.Any) -> ItemType:
	"""Render one item type row."""

	return ItemType(
		id=row.id,
		key=row.key,
		label=row.label,
		category=row.category,
		is_default=row.is_default,
		position=row.position,
		entity_type=row.entity_type,
	)


def link_type (row: typing.Any) -> LinkType:
	"""Render one link type row."""

	return LinkType(
		id=row.id,
		key=row.key,
		title=row.title,
		inverse_title=row.inverse_title,
		category=row.category,
		is_symmetric=row.is_symmetric,
	)


def tag_entry (row: typing.Any) -> TagEntry:
	"""Render one tag as a thing to curate."""

	return TagEntry(id=row.id, name=row.name, description=row.description)


class Tags(pydantic.BaseModel):
	"""The tag list, and an honest statement of what was left out."""

	items: list[Tag]
	total: int
	truncated: bool


class Listing(pydantic.BaseModel):
	"""What one collection endpoint accepts.

	Reflected from the running application, so it cannot claim a filter that does not
	exist or omit one that does.

	**Each key is named after the parameter that consumes it**, except ``path`` and ``filters``:
	``filters`` is a list of parameter *names* rather than one parameter's values, so there is
	no single parameter to name it after. That rule arrived late - the two lists below were
	originally called ``sortable`` and ``selectable``, after what they *contain*, so a caller
	who read one and reached for ``?select=`` earned a refusal.

	**The old names went with the MVP release candidate**, which is when they were promised
	to go, and the release before it published both and read either. A client of this release
	reads ``order`` and ``fields`` only, so an instance from before the new names, which sends
	only the old pair, is outside the range it reads - by decision (Simon, 2026-09-22), with no
	such instance known to be running.
	"""

	path: str
	filters: list[str]

	#: What ``?order=`` may name. Renamed from ``sortable`` by `#616`, which found the same
	#: mismatch on ``selectable`` and settled that both move together or neither does.
	#: **Defaulted**, as it has been since the rename, so an instance that does not send it is
	#: read as offering nothing rather than refused outright - `#345`'s worst direction.
	order: list[str] = pydantic.Field(default_factory=list)

	#: What ``?fields=`` may name (docs/design.md §14.10). Published for the reason ``order`` is:
	#: an agent that has to discover a field name by being refused has paid for the discovery in
	#: context, which is the cost shaping exists to avoid in the first place.
	fields: list[str] = pydantic.Field(default_factory=list)

	#: What ``?format=`` accepts.
	formats: list[str]


class Grammar(pydantic.BaseModel):
	"""One of the small closed languages this installation parses."""

	description: str
	vocabulary: list[str]
	examples: list[str]


class Limits(pydantic.BaseModel):
	"""The bounds a request is held to."""

	default_page_size: int
	max_page_size: int
	max_title_length: int
	max_hierarchy_depth: int
	max_estimate_minutes: int


class Setting(pydantic.BaseModel):
	"""One thing this installation may be configured with, as a client needs to know it.

	The settings registry, published: each setting's key, where it may be set, the kind of value
	it takes, its default, what it is for and who may change it - so a settings form is assembled
	from this rather than written by hand. A form written by hand would be a second list of what
	settings exist, and the two would agree on the day they were written.
	"""

	key: str

	#: Where it may be set, most specific first.
	scopes: list[str]

	#: What kind of value it takes, by name — what a client chooses a control by.
	kind: str

	#: The same, in words, for a reader rather than a program.
	accepts: str

	#: The closed set a value is drawn from, where it is the same in every workspace. Null where
	#: it is not: a list of statuses draws from the workspace's own ``statuses``.
	choices: list[str] | None = None

	#: What it reads as where nothing is stated.
	default: typing.Any = None

	summary: str

	#: The verb a caller needs to write it **at each scope** — the answer the service enforces,
	#: read from ``settings.permission_for`` so that no client holds a copy of who may change
	#: what.
	permission: dict[str, str]

	#: The section it is drawn in, by key, or null for its page's ordinary list (`#2722`).
	section: str | None = None


class SettingSection(pydantic.BaseModel):
	"""Settings drawn together under a heading that says what they are for.

	For settings most people will never need: the section explains itself, links to more, and
	one drawn apart comes last on its page, after a separator. Published so a page draws it
	without a copy of its words.
	"""

	key: str

	#: What the section is, as its heading.
	title: str

	#: What it is for, in words a person who has never heard of it can follow.
	explains: str

	#: Where to read more - the words of a link and where it goes - or null for both.
	further_label: str | None = None
	further_url: str | None = None

	#: Drawn last on its page, after a separator.
	apart: bool = False

	#: Why nothing set in this section is acted on here, where this installation's operator has
	#: not allowed it, or null where it is acted on (`#3810`). No workspace or project setting
	#: changes it. **Presence is the flag and the value is the sentence** (`#102`), as with
	#: ``vocabulary_not_shown``. Defaulted, like everything added here after this model shipped.
	withheld: str | None = None


class Meta(pydantic.BaseModel):
	"""Everything needed to construct a valid request against *this* installation."""

	#: The contract the API's base path names, as on :class:`Me` (decision `#4076`).
	api_version: str
	server_time: datetime.datetime
	instance: Instance | None

	#: Which release this installation is running — the same value ``/v1/me`` has carried
	#: since `#381`, published here too because **this is the response every client fetches
	#: first** (`#250`). A client that learns it from ``identity()`` can explain a later
	#: failure in terms of versions instead of reporting a shape it did not expect.
	#:
	#: Deliberately the same field name as on :class:`Me`, so a client looks for one key
	#: rather than knowing which endpoint answered.
	#:
	#: **Defaulted, like everything added to a response model after it shipped** (`#345`,
	#: `#482`). An instance older than this field sends no such key and must keep working.
	instance_version: str | None = None

	#: What this is, for the reader who arrived here with a base URL and a token and nothing
	#: else. **Addressed to an agent, because an agent is the caller that has no other way to
	#: find out** — a person has the README. It costs about thirty tokens against §13.1's size
	#: budget and it is the one response every client fetches first, which is the whole
	#: argument for it being here rather than only in the guide it points at.
	purpose: str

	#: Which implementation answers ``q`` here — ``like`` or ``native`` (§9.4, item `#823`).
	#:
	#: **Published because the two find different things, not merely at different speeds.**
	#: ``native`` stems, so ``seed`` finds ``seeded``, and matches a trailing prefix, so
	#: ``curs`` finds ``cursor``; ``like`` matches any substring, so it alone finds ``cursor``
	#: from ``ursor``. A caller that knows which is in force can tell an empty result that
	#: means *there is nothing* from one that means *not with those letters*.
	#:
	#: §9.4 designed this channel for exactly this — *"agents learn which is available from
	#: /v1/meta"* — and it is what lets an operator ask for ``native`` on SQLite and be told
	#: what happened rather than refused: the request is legitimate, the backend is simply not
	#: there (`#871`).
	#:
	#: **Defaulted, like everything added to a response model after it shipped** (`#345`,
	#: `#482`): an instance older than this field sends no such key and must keep working.
	search_backend: str | None = None

	#: Where this instance's source can be obtained. Published as a commitment rather than
	#: because anything compels it: the AGPL's network clause did, FSL-1.1-ALv2 does not, and
	#: it is published anyway (docs/design.md §2.2) because somebody using an instance ought to be
	#: able to find the source of what they are using.
	source_url: str

	#: The address this instance is served on, when a deployment has said (docs/design.md §12.4).
	#: Null on a laptop listening on loopback, which is the ordinary case and is not a gap: a
	#: client that reached this response already knows one address that works. It is here for
	#: the client that must hand out a *durable* one — a webhook target, a shared link, or the
	#: ``subroutine:`` address of an item on this instance — which is not the same as whatever
	#: host happened to be dialled.
	public_url: str | None

	workspace: uuid.UUID | None
	workspaces: list[WorkspaceRef]

	statuses: dict[str, list[Status]]
	item_types: dict[str, list[ItemType]]
	link_types: list[LinkType]
	linkable_types: list[str]
	tags: Tags

	#: Why the four sections above are empty, when they are empty because nobody said which
	#: workspace this is about — `#627`.
	#:
	#: **Nothing related the two facts, and a reader drew the wrong one.** With several
	#: workspaces reachable and none named, this response answers `200` with a populated
	#: ``workspaces`` list and four empty maps — which is deliberate and stays: a client's first
	#: call is often this one, before it knows what workspaces exist, so answering *which
	#: workspace?* to the request that would have told it is a loop. But ``statuses: {}`` is
	#: exactly what a fresh single-workspace installation says, so an agent read it as *this
	#: instance has no custom vocabulary* and acted on it — from the one endpoint whose whole
	#: purpose is preventing a guess.
	#:
	#: **The name is `#496`'s, not a new one.** The MCP resource for the same vocabulary already
	#: meets this and already calls it this, so a caller reading both channels meets one word.
	#: `#345`'s rule is to weigh a field's word against what it already means in the document
	#: somebody reads, and this one is taken.
	#:
	#: **Presence is the flag and the value is the sentence**, which is `#102`'s requirement
	#: rather than a way round it: a client branches on ``is not None`` without parsing prose,
	#: and a person or an agent reading the raw response is told what happened and what to do.
	#: A boolean beside a sentence that is null under identical conditions would be two fields
	#: carrying one bit.
	#:
	#: **Defaulted, like everything added to a response model after it shipped** (`#345`,
	#: `#482`). An instance older than this field sends no such key and must keep working —
	#: which is also why ``mcp.tools._unbound`` goes on deriving the same condition for itself
	#: rather than reading this, and why a guard drives the two against one instance.
	vocabulary_not_shown: str | None = None

	listings: dict[str, Listing]
	grammars: dict[str, Grammar]
	limits: Limits
	error_codes: list[str]
	docs: dict[str, str]

	#: Every setting this installation may be configured with — `#2365`. The registry is the
	#: same in every workspace, so this is published whether or not one was named.
	#:
	#: **Defaulted, like everything added to this model after it shipped** (`#345`, `#482`): an
	#: instance older than this field sends no such key and must keep working.
	settings: list[Setting] = pydantic.Field(default_factory=list)

	#: The sections a setting may be drawn in, which ``settings`` name by key (`#2722`). Defaulted,
	#: for the same reason as everything added here after this model shipped.
	setting_sections: list[SettingSection] = pydantic.Field(default_factory=list)


def published_settings () -> list[Setting]:
	"""Return every setting the registry declares, as ``/v1/meta`` publishes it — `#2365`.

	**Read off :data:`subroutine.domain.settings.SETTINGS` and nothing else**, and each verb off
	:func:`subroutine.domain.settings.permission_for`, which is the function the write asks — so
	this cannot publish a scope the registry does not offer, or a verb the service does not
	check.

	**A default that is a tuple is published as a list**, because the registry keeps defaults
	immutable (one object is shared by every caller that falls back to it) while JSON has only
	the one sequence.
	"""

	return [
		Setting(
			key=found.key,
			scopes=list(found.scopes),
			kind=found.kind.key,
			accepts=found.kind.describes,
			choices=None if found.kind.choices is None else list(found.kind.choices),
			default=list(found.default) if isinstance(found.default, tuple) else found.default,
			summary=found.summary,
			permission={
				scope: subroutine.domain.settings.permission_for(found, scope=scope)
				for scope in found.scopes
			},
			section=found.section,
		)
		for found in subroutine.domain.settings.SETTINGS.values()
	]


def published_sections (*, withheld: typing.Collection[str]) -> list[SettingSection]:
	"""Return every section a setting may be drawn in, as ``/v1/meta`` publishes it - `#2722`.

	``withheld`` holds the keys of the sections this installation does not act on, which
	:func:`subroutine.domain.settings.withheld_sections` answers; each of those says so (`#3810`).
	"""

	return [
		SettingSection(
			key=found.key,
			title=found.title,
			explains=found.explains,
			further_label=None if found.further is None else found.further[0],
			further_url=None if found.further is None else found.further[1],
			apart=found.apart,
			withheld=found.withheld if found.key in withheld else None,
		)
		for found in subroutine.domain.settings.SECTIONS.values()
	]


class Source(pydantic.BaseModel):
	"""Where a value in force was stated, when it was not stated on the entity asked about."""

	#: ``project`` or ``workspace``.
	scope: str

	#: The project's address, or the workspace's short name — what a link to it is made of.
	address: str

	#: What that project or workspace is called. **Empty for a project the reader cannot read**,
	#: which is then named by its address alone (`#2639`).
	title: str


class InForce(pydantic.BaseModel):
	"""One setting as it applies to one workspace or project, and where its value came from.

	**Set here and inherited are different answers and read differently.** A value chosen on this
	entity can be cleared from it; one inherited from further up can only be overridden here or
	changed where it was set. Neither the raw ``settings`` map nor a resolved value can say which,
	so this carries both.
	"""

	key: str

	#: What is in force.
	value: typing.Any = None

	#: What it reads as where nothing states it.
	default: typing.Any = None

	#: Whether this entity states the value itself.
	set_here: bool

	#: Where the value was stated, when it was not stated here. Null when it was, and null when
	#: nothing states it and the default applies — ``set_here`` tells those two apart.
	inherited_from: Source | None = None


class SettingsInForce(pydantic.BaseModel):
	"""Every setting one workspace or project may carry, as it applies there."""

	#: ``project`` or ``workspace``.
	scope: str

	settings: list[InForce]


def settings_in_force (
	session: sqlalchemy.orm.Session,
	stated: typing.Sequence[subroutine.domain.settings.Stated],
	*,
	scope: str,
	reader: subroutine.domain.authentication.Principal,
) -> SettingsInForce:
	"""Render what a settings page reads, naming each source it inherits from — `#2450`.

	**One lookup per kind of source for the whole answer**, never one per setting: the sources
	are at most one project's ancestors and its workspace, so their names come from one
	:func:`subroutine.domain.projects.paths_for` call and one read of each table.

	**A project the reader cannot read is named by its address alone** (`#2639`). A credential
	narrowed below a project still inherits that project's settings, and the project's address
	is already the start of the one the credential asked about. Its title is a column of
	something outside what the credential reaches, so it is left empty, and both the browser
	and the command line fall back to the address. Which projects the reader can read is
	:func:`subroutine.domain.scoping.readable_projects`' answer, archived and deleted ones
	included, because the question is who may see a project and not whether it is current.

	**A default that is a tuple is published as a list**, for :func:`published_settings`'
	reason: the registry keeps defaults immutable and JSON has one sequence.
	"""

	inherited = [one.source for one in stated if one.source is not None and not one.set_here]
	project_ids = {
		source.id for source in inherited if source.scope == subroutine.domain.settings.PROJECT
	}
	workspace_ids = {
		source.id for source in inherited if source.scope == subroutine.domain.settings.WORKSPACE
	}

	project_model = subroutine.db.models.project.Project
	workspace_model = subroutine.db.models.identity.Workspace

	paths = subroutine.domain.projects.paths_for(session, project_ids) if project_ids else {}
	projects = (
		session.execute(
			sqlalchemy.select(
				project_model.id, project_model.title, project_model.workspace_id
			).where(project_model.id.in_(project_ids))
		)
		.all()
		if project_ids
		else []
	)

	readable = (
		{
			row.id
			for row in session.scalars(
				subroutine.domain.scoping.readable_projects(
					session,
					reader,
					workspace_ids=sorted({workspace for _id, _title, workspace in projects}),
					include_deleted=True,
					include_archived=True,
				).where(project_model.id.in_(project_ids))
			)
		}
		if projects
		else set()
	)
	project_titles = {
		identity: title for identity, title, _workspace in projects if identity in readable
	}

	workspaces = {
		identity: (slug, title)
		for identity, slug, title in (
			session.execute(
				sqlalchemy.select(
					workspace_model.id, workspace_model.slug, workspace_model.title
				).where(workspace_model.id.in_(workspace_ids))
			)
			.all()
			if workspace_ids
			else []
		)
	}

	def named (source: subroutine.domain.settings.Holder) -> Source:
		"""Name one source, from the lookups above."""

		if source.scope == subroutine.domain.settings.PROJECT:
			return Source(
				scope=source.scope,
				address=paths.get(source.id, ""),
				title=project_titles.get(source.id, ""),
			)

		slug, title = workspaces.get(source.id, ("", ""))

		return Source(scope=source.scope, address=slug, title=title)

	def plain (value: typing.Any) -> typing.Any:
		"""A tuple as the list JSON has."""

		return list(value) if isinstance(value, tuple) else value

	return SettingsInForce(
		scope=scope,
		settings=[
			InForce(
				key=one.setting.key,
				value=plain(one.value),
				default=plain(one.setting.default),
				set_here=one.set_here,
				inherited_from=(
					named(one.source) if one.source is not None and not one.set_here else None
				),
			)
			for one in stated
		],
	)


#: **The view each kind of an export is written as, by the name its route and its file take**
#: (`#4052`, decision `#4049`). Here rather than beside the queries in ``subroutine.exporting``,
#: so a client reaching an instance over HTTP can read an export without importing them;
#: ``tests/test_export.py`` holds the two to the same kinds.
EXPORTED: dict[str, type[pydantic.BaseModel]] = {
	"workspace": Workspace,
	"projects": Project,
	"tasks": Task,
	"documents": Document,
	"comments": Comment,
	"links": Edge,
	"verifications": Verification,
	"events": Event,
	"tags": TagEntry,
	"statuses": Status,
	"item_types": ItemType,
	"link_types": LinkType,
	"saved_views": SavedView,
	"users": User,
	"users_beyond_reach": User,
	"members": Member,
	"project_members": ProjectMember,
}
