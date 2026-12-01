"""What the terminal help is allowed to say — item ``#170``.

**Help is published output, and it was being written as source.** A clean-room tester found
five leaks; this guard, written from the same class, found thirty-one across fifteen commands
— including two in a docstring written the same morning. That ratio is the argument for the
file: the leaks are individually trivial and collectively the first impression of the product,
and no amount of care catches them one at a time.

Typer renders a command's docstring verbatim into the terminal. So a docstring here is not a
note to the next programmer; it is the page a stranger reads. Reasoning that needs Markdown, a
specification section number or an item reference belongs in a comment above the function,
where it is still beside the code and is not shown to anybody typing ``--help``.
"""

import ast
import inspect
import pathlib
import re
import shlex
import textwrap
import typing
import unittest.mock

import click
import pytest
import typer.main
import typer.testing

import subroutine.cli.main
import subroutine.cli.personal
import subroutine.cli.topics
import subroutine.db.seed
import subroutine.domain.filtering
import subroutine.domain.milestones

#: **Decision `#3728`'s retired names** (`SR#5348`, `SR#5541`): every example is set at MetaCortex,
#: with the film's cast, and these are the names the program had written instead - a workspace, a
#: person, two of the film's characters by their parts rather than their actors, an agent and a
#: project the help invented, and an address. ``secret`` was retired too and cannot be here, being
#: an ordinary word; the allow-list on every example line below is what holds it.
RETIRED = re.compile(
	r"\b(?:acme|sam|morpheus|thomas|scout|service-marketing)\b|tasks\.example\.com", re.I
)

#: What may never appear in a published help string, and why each one matters.
#:
#: ``'ls'`` is the subtle one. It is a *hidden* synonym for ``list`` (§12.2a) — deliberately
#: absent from the command list, because a synonym you can see is a second thing to choose
#: between — so help that names it points at a word the reader has never met.
FORBIDDEN = {
	"Markdown emphasis": re.compile(r"\*\*"),
	"a backtick": re.compile(r"`"),
	"a reference to docs/design.md, which is not published": re.compile(r"SPEC\.md|design\.md"),
	"a specification section sign": re.compile(r"§"),
	"the hidden synonym 'ls' rather than 'list'": re.compile(r"'ls'"),
	"a name decision #3728 retired": RETIRED,
}


def test_a_retired_example_name_is_caught_and_a_word_holding_one_is_not () -> None:
	"""`SR#5348`, `SR#5541`: the pattern above, fed each kind of name it retires."""

	assert RETIRED.search("subroutine user list --workspace acme")
	assert RETIRED.search("subroutine user create Sam --superuser")
	assert RETIRED.search("subroutine agent create scout --project web")
	assert RETIRED.search("subroutine project create service-marketing --parent web")
	assert RETIRED.search("assigned to Morpheus, then to thomas")
	assert RETIRED.search("as in https://tasks.example.com")
	assert not RETIRED.search("the same sample, from Acmeville, at subroutine.example.com")


def _commands () -> typing.Iterator[tuple[str, typing.Any]]:
	"""Yield every command the CLI publishes, by the name a person would type.

	**Walked by asking for the subcommands, not by ``isinstance``.** Typer vendors its own
	click shim, so a ``TyperGroup`` is *not* a ``click.Group`` — an isinstance check silently
	visits the root and nothing else, and this file passed for exactly as long as it took to
	notice it was testing one command. ``list_commands`` is the interface both kinds share.
	"""

	# A stack rather than recursion, so a cycle in a future layout is a hang in one place.
	#
	# **Typed loosely, with the reason written down.** Typer vendors its own click shim, so
	# what `get_command` returns is a `typer._click.core.Command` — a private class that is
	# not a `click.Command` and that Typer exports no name for. Claiming either type here
	# would be a cast asserting something untrue; the walk below only uses the two methods
	# both kinds carry, and the isinstance note above says why it must not test for a class.
	pending: list[tuple[typing.Any, str]] = [
		(typer.main.get_command(subroutine.cli.main.app), "subroutine")
	]

	while pending:
		command, path = pending.pop()

		yield path, command

		if not hasattr(command, "list_commands"):
			continue

		context = click.Context(command, info_name=path)

		for name in command.list_commands(context):
			child = command.get_command(context, name)

			if child is not None:
				pending.append((child, f"{path} {name}"))


def _hidden () -> set[str]:
	"""Return every command hidden from ``--help`` on an installation with one connection.

	**The disclosure switch is read as the commands are registered** (``_worth_showing``), and
	``conftest`` imports the program before it isolates the configuration, so on a machine with two
	connections ``claim`` and its neighbours are shown. The personal commands are therefore
	registered a second time with the switch held off, and both walks are counted.
	"""

	found = {path for path, command in _commands() if getattr(command, "hidden", False)}
	again = typer.Typer()

	with unittest.mock.patch.object(subroutine.cli.personal, "_worth_showing", lambda settings: False):
		subroutine.cli.personal.register(
			again,
			say=subroutine.cli.main._say,
			fail=subroutine.cli.main._fail,
			stop=subroutine.cli.main._stop,
			settings=subroutine.cli.main._settings,
			console=subroutine.cli.main._out,
			warn=subroutine.cli.main._warn,
			refused=subroutine.cli.main._refused,
			mask=subroutine.cli.main.safe_url,
		)

	# Typed loosely for the reason `_commands` gives: Typer's command class is its own shim's.
	command: typing.Any = typer.main.get_command(again)
	context = click.Context(command, info_name="subroutine")

	for name in command.list_commands(context):
		if getattr(command.get_command(context, name), "hidden", False):
			found.add(f"subroutine {name}")

	return found


#: Commands hidden from ``--help`` that no ``explain`` topic needs to name, and why.
#:
#: **Hidden for a reason other than being revealed later.** §1.4 hides ``claim``, ``use`` and their
#: neighbours so that a topic or a tip can reveal them when they are useful, and a topic is the
#: reveal a reader can ask for. These four are hidden because they are not commands anybody should
#: learn. An entry goes when the command does, or when a topic names it.
HIDDEN_FOR_ANOTHER_REASON = {
	"subroutine doc": "the second spelling of 'document' (#1549), which the help shows",
	"subroutine ls": "the synonym for 'list' (docs/design.md §12.2a), which the help shows",
	"subroutine today": "#509's signpost to 'agenda', which reports where it went and cannot succeed",
	"subroutine upgrade": "#509's signpost to 'db upgrade', which reports where it went and cannot "
	"succeed",
}


def _named_by_a_topic (path: str) -> list[str]:
	"""Return the topics that name a command, as somebody would type it."""

	pattern = re.compile(re.escape(path) + r"(?![\w-])")

	return [topic.name for topic in subroutine.cli.topics.TOPICS if pattern.search(topic.body)]


def test_every_command_hidden_until_it_is_useful_is_named_by_a_topic () -> None:
	"""`#4241`: a hidden command nothing mentions is one an agent with a shell never meets.

	Measured on 2026-10-02 for `#3945`: ``explain connecting`` named ``use`` and ``connections`` and
	``explain handing-back`` named ``release``, and nothing named ``claim``, which is the gap `#777`
	traced. Asked of every hidden command rather than of ``claim``, so the next one cannot go
	unmentioned either.
	"""

	hidden = _hidden()

	assert {"subroutine claim", "subroutine release", "subroutine use"} <= hidden, (
		f"the walk found {sorted(hidden)}, which is not the commands held back until they are useful"
	)

	unnamed = sorted(
		path for path in hidden - HIDDEN_FOR_ANOTHER_REASON.keys() if not _named_by_a_topic(path)
	)

	assert not unnamed, f"hidden from --help, and no 'subroutine explain' topic names: {unnamed}"


def test_every_command_excused_from_a_topic_is_still_hidden_and_unnamed () -> None:
	"""The other direction: an excuse goes when the command does, or when a topic names it."""

	everything = {path for path, _command in _commands()}
	stale = sorted(
		path
		for path in HIDDEN_FOR_ANOTHER_REASON
		if path not in everything or path not in _hidden() or _named_by_a_topic(path)
	)

	assert not stale, f"excused from being named, and the reason has gone: {stale}"


def _texts (command: typing.Any) -> typing.Iterator[tuple[str, str]]:
	"""Yield every piece of help text one command publishes, and where it came from."""

	yield "its description", command.help or ""

	for parameter in command.params:
		yield f"the help for {parameter.name}", getattr(parameter, "help", "") or ""


@pytest.mark.parametrize("path,command", list(_commands()), ids=lambda value: str(value))
def test_published_help_is_prose_rather_than_source (
	path: str, command: typing.Any
) -> None:
	"""No command's help may carry markup, a section number or an unpublished name."""

	for where, text in _texts(command):
		for description, pattern in FORBIDDEN.items():
			found = pattern.search(text)

			assert found is None, (
				f"'{path}' has {description} in {where}, around: "
				f"{text[max(found.start() - 40, 0):found.end() + 40]!r}"
			)


#: The package this scan reads, found from this file rather than from the working directory.
#:
#: **``conftest`` chdirs every test into a temporary directory**, deliberately, so a relative
#: path here reads an empty tree — which is the failure `#405` names: a scanner that reads
#: nothing makes every check pass, confidently. The first draft of the scan below did exactly
#: that and passed against both defects it was written for.
SOURCE = pathlib.Path(__file__).resolve().parent.parent / "src" / "subroutine"

#: A command named inside a string, as somebody would type it.
#:
#: **Not preceded by a dot or a slash**, which is what keeps ``.subroutine`` — the checkout
#: marker — and an address like ``projects/subroutine`` out of it. Both read as this word
#: followed by ordinary prose, and both are in the tree.
NAMES_A_COMMAND = re.compile(r"(?<![./\w])subroutine((?: [a-z][a-z-]*)+)")

#: How many command mentions the scan below has to find before its silence means anything.
#:
#: 448 when this was written. A floor cannot tell *read less* from *read nothing*, so it is set
#: near the real figure rather than at a token value — and the can-fire test below is what
#: covers the half a floor cannot.
NAMES_AT_LEAST = 400


def _strings_in (source: str, *, shown: bool = False) -> typing.Iterator[tuple[int, str]]:
	"""Yield every string literal in a module, with the line it starts on.

	``shown`` leaves out a string standing alone as a statement - a docstring, or a note under
	an assignment - which nobody running the program reads (`SR#5541`). A command's docstring is
	its help, and :func:`_commands` reads that off the command instead.

	**An f-string is joined with a null**, not with a space, so an interpolation ends a run of
	words rather than silently welding the two sides together. ``'subroutine doc move {ref}
	--project {key}'`` has to read as ``doc move`` and stop there — joining on a space would
	make the next literal's first word look like a third command name.

	**And its literal halves are then not yielded again.** ``ast.walk`` reaches the constants
	inside an f-string as nodes in their own right, so without this every mention in one is read
	twice — which the can-fire test below is what noticed, by counting.
	"""

	tree = ast.parse(source)
	inside = {
		id(part)
		for node in ast.walk(tree)
		if isinstance(node, ast.JoinedStr)
		for part in node.values
	}
	alone = (
		{id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)} if shown else set()
	)

	for node in ast.walk(tree):
		if id(node) in alone:
			continue

		if isinstance(node, ast.JoinedStr):
			# `ast.Constant.value` is typed as anything a literal can hold; inside an f-string
			# a literal part is always text, and mypy has no way to know that.
			yield node.lineno, "\x00".join(
				part.value
				for part in node.values
				if isinstance(part, ast.Constant) and isinstance(part.value, str)
			)

		elif (
			isinstance(node, ast.Constant)
			and isinstance(node.value, str)
			and id(node) not in inside
		):
			yield node.lineno, node.value


def _unresolvable (words: list[str]) -> str | None:
	"""Return the first prefix of ``words`` that names nothing, or ``None`` if they all resolve.

	Walks the real application. A *group* must answer to the next word; a leaf command must
	not, because everything after it is an argument — ``subroutine use work/acme`` names one
	command and then a place, and ``subroutine document edit 42`` names two and then a number.
	"""

	node: typing.Any = typer.main.get_command(subroutine.cli.main.app)

	for reached, word in enumerate(words, start=1):
		if not hasattr(node, "get_command"):
			return None

		child = node.get_command(click.Context(node), word)

		if child is None:
			return " ".join(words[:reached])

		node = child

	return None


def _commands_named_under (tree: pathlib.Path) -> tuple[list[str], int]:
	"""Report every string under ``tree`` naming a command nothing answers to, and how many it read.

	**Takes the tree as an argument** so a synthetic offender can be pushed through the real
	scan rather than through a copy of its rule — `#405`, whose whole point is that the walk is
	the half that fails silently.
	"""

	broken: list[str] = []
	seen = 0

	for module in sorted(tree.rglob("*.py")):
		for line, text in _strings_in(module.read_text(encoding="utf-8")):
			for match in NAMES_A_COMMAND.finditer(text):
				# **A backtick before it, and `#170` is what makes skipping safe.** A backtick
				# may never appear in help a person is shown, so a name in backticks is by
				# construction internal prose *about* a command — including the two sentences
				# in this tree that exist to say a command was deliberately never built.
				if match.start() and text[match.start() - 1] == "`":
					continue

				seen += 1
				missing = _unresolvable(match.group(1).split())

				if missing is not None:
					broken.append(f"{module.name}:{line} says 'subroutine {missing}'")

	return broken, seen


def test_no_message_names_a_command_that_does_not_exist () -> None:
	"""`#1708`, `#1709`. A remedy nobody can run refuses its reader twice.

	Both were live when this was written and both are the same shape: a refusal names a command
	as the thing to do next, and there is no such command. A reader who follows one is answered
	by a message about an unknown command rather than about the thing they were doing, and has
	no reason to think the first answer was wrong.

	    Move it there first, with 'subroutine doc move 42 --project other'
	    Run 'subroutine workspace members projects' to see who is

	**Neither could be caught by reading**, because both name a group that does exist and a verb
	that reads exactly like one of its siblings — and the second is worse, because the API, the
	domain and the client all answer that question and only the terminal does not.

	**Driven against the real application rather than a list of names**, so a command renamed or
	withdrawn fails here on the day it moves. Hidden synonyms count as real: ``doc`` and ``ls``
	still work, so a message naming one is misleading rather than broken, which `#170`'s
	``FORBIDDEN`` already refuses in published help.
	"""

	broken, seen = _commands_named_under(SOURCE)

	assert not broken, "a message names a command that does not exist:\n" + "\n".join(broken)

	assert seen >= NAMES_AT_LEAST, (
		f"the scan read {seen} command mentions and expected at least {NAMES_AT_LEAST}, so its "
		f"silence above says nothing"
	)


def test_that_scan_can_see_a_command_that_does_not_exist (tmp_path: pathlib.Path) -> None:
	"""Fed a defect through its own entry point, because a walk is what fails quietly.

	Three shapes, and the middle one is the defect that was actually shipped: a real group with
	a verb it does not have. The third is an f-string, where the words and the interpolation are
	one node and a naive join would run them together.
	"""

	(tmp_path / "offender.py").write_text(
		'\n'.join(
			[
				'BARE = "Run \'subroutine nonesuch\' to see what there is."',
				'DEEP = "Move it with \'subroutine document nonesuch 42\'."',
				'GROWN = f"Move it with \'subroutine document nonesuch {ref} --project {key}\'."',
			]
		),
		encoding="utf-8",
	)

	broken, seen = _commands_named_under(tmp_path)

	assert seen == 3, seen
	assert [one.split(" says ")[1] for one in broken] == [
		"'subroutine nonesuch'",
		"'subroutine document nonesuch'",
		"'subroutine document nonesuch'",
	], broken


def test_that_scan_leaves_a_command_that_does_exist_alone (tmp_path: pathlib.Path) -> None:
	"""The other half, so the test above cannot be satisfied by a scan that fails everything.

	``use`` is the one that matters: it is a leaf, so the place named after it is an argument
	and not a subcommand nobody has built.
	"""

	(tmp_path / "fine.py").write_text(
		'\n'.join(
			[
				'GROUP = "Write one with \'subroutine document create\'."',
				'HIDDEN = "Or with \'subroutine doc create\', which still works."',
				'LEAF = "Switch with \'subroutine use work/acme\'."',
				'PROSE = "There is deliberately no `subroutine meta` command."',
			]
		),
		encoding="utf-8",
	)

	broken, seen = _commands_named_under(tmp_path)

	assert not broken, broken
	assert seen == 3, "the backticked mention should have been skipped"


#: Help that names *some* of a seeded vocabulary by example rather than offering all of it, and
#: why each is allowed to.
#:
#: The entry goes away when the parameter does, or when its wording stops naming two keys.
_A_STARTING_STATUS = (
	"A status is the most freely edited vocabulary there is, and this sentence is about "
	"which one a decision starts in rather than about what may be typed."
)

BY_EXAMPLE = {
	# **Two spellings of one command, one reason** (`#1549`). The document group is registered
	# under ``document`` and again, hidden, under ``doc``, so ``_commands`` walks both — and a
	# register keyed by the path a person types has to hold both or excuse neither. Written as
	# one string rather than two, because two copies of a reason drift.
	("subroutine document create", "status"): _A_STARTING_STATUS,
	("subroutine doc create", "status"): _A_STARTING_STATUS,
}


#: What may sit between two keys of a vocabulary somebody has written out in prose.
#:
#: **Anything that is not a letter or a digit, plus the one word English joins a last pair
#: with.** Never an arbitrary word, and that restraint is what makes the whole pattern safe: a
#: file has to carry every key in the seeded order with nothing but punctuation between them,
#: which no passage merely *mentioning* two types can do by accident.
#:
#: **Bounded, because this is matched against the whole file rather than a line.** A separator
#: allowed to run on would let a key at the end of one paragraph pair with a key at the start
#: of the next. Sixteen characters is a comfortable ceiling over what a real one costs: two
#: for ``", "``, six for ``"``, ``"``, eight when that same wrap falls across a line.
_BETWEEN_KEYS = r"[^0-9A-Za-z]{1,16}(?:(?:or|and)[^0-9A-Za-z]{1,4})?"


def _written_out (keys: typing.Sequence[str]) -> re.Pattern[str]:
	"""Return a pattern matching those keys, in that order, however somebody joined them."""

	return re.compile(
		r"(?<![0-9A-Za-z])"
		+ _BETWEEN_KEYS.join(re.escape(key) for key in keys)
		+ r"(?![0-9A-Za-z])"
	)


def test_no_source_file_writes_a_seeded_vocabulary_out_by_hand () -> None:
	"""`#1240`. The list was typed in six places and every one had to be edited by hand.

	**Derived from the seeds, so it cannot be satisfied by editing this test.** The keys come
	off :data:`subroutine.db.seed.SEEDED_ITEM_TYPES` in the seeded order — the order that was
	wrong in all six copies the day decision `#1235` added ``event``.

	``db/seed.py`` is the one place allowed to contain it, because that is where the keys are
	declared and the joining function lives.

	**Two blindnesses, fixed together on 2026-09-11** (`#2405`), and the second was found only
	by falsifying the fix for the first.

	*It looked for a rendering, and a rendering is not the thing.* The pattern was
	``named_types``' own output and one fallback with the commas taken out, so three copies
	joining their last pair with *or* — both ``doc`` ``--type`` texts and
	``subroutine_document``'s schema — sat in front of it reading False. The honest question is
	over the keys and their order, whatever a writer put between them, which is
	:func:`_written_out`.

	*And it read one line at a time, so a copy that wrapped was invisible whatever it was
	joined with.* A fourth copy — in ``clients/base.py``'s docstring, each key in double
	backticks — broke across a line, and restoring it to a tree carrying only the first fix
	**passed**. Prose wraps; that is what prose does. The scan reads the whole file and counts
	newlines to name a line, which is why :data:`_BETWEEN_KEYS` has to be bounded.

	**What this does not catch, and the item says so**: a list that names the seeds correctly is
	still silent about a type a workspace added or renamed itself (`#1129`). Removing the copies
	turns six unknown gaps into one known one; it does not close it.
	"""

	# **An absolute root, because a relative one reads nothing here.** ``pathlib.Path("src")``
	# resolves against pytest's working directory, and the first version of this scan walked an
	# empty match set and passed with a literal restored — a mutation that passed, which is the
	# defect this whole item is about. ``tests/test_references.py`` uses the same anchor for the
	# same reason.
	root = pathlib.Path(__file__).resolve().parent.parent / "src"
	offenders = []
	scanned = 0

	for entity_type in ("task", "document"):
		written_out = _written_out(
			[
				seed.key
				for seed in subroutine.db.seed.SEEDED_ITEM_TYPES
				if seed.entity_type == entity_type
			]
		)

		for path in sorted(root.rglob("*.py")):
			if path.name == "seed.py":
				continue

			scanned += 1
			text = path.read_text(encoding="utf-8")

			for found in written_out.finditer(text):
				number = text.count("\n", 0, found.start()) + 1
				wrote = " ".join(found.group().split())
				offenders.append(f"  {path.name}:{number}: {wrote}")

	# The floor beside the assertion, for the reason above: an empty offender list means
	# nothing to report only if something was read.
	assert scanned > 200, scanned

	assert not offenders, (
		"a source file writes out a vocabulary the seeds already declare, so it goes stale the "
		"next time a seed set lands. Build it with subroutine.db.seed.named_types.\n"
		+ "\n".join(offenders)
	)


def _vocabularies () -> dict[str, frozenset[str]]:
	"""Every vocabulary a workspace is seeded with, by a name a failure can print.

	Read off the seeds rather than listed, because a list of what the seeds contain is the
	second copy this guard exists to refuse.
	"""

	found: dict[str, set[str]] = {
		"link type": {one.key for one in subroutine.db.seed.SEEDED_LINK_TYPES}
	}

	for kind in subroutine.db.seed.SEEDED_ITEM_TYPES:
		found.setdefault(f"{kind.entity_type} type", set()).add(kind.key)

	for status in subroutine.db.seed.SEEDED_STATUSES:
		found.setdefault(f"{status.entity_type} status", set()).add(status.key)

	return {name: frozenset(keys) for name, keys in found.items()}


def _named (text: str, keys: typing.Iterable[str]) -> frozenset[str]:
	"""Which of these keys the text names, in either spelling.

	Hyphens read better at a command line than the underscores the seeds use, and both are
	accepted on input, so both count here.
	"""

	spelled = text.replace("-", "_")

	return frozenset(
		key
		for key in keys
		if re.search(rf"(?<![\w]){re.escape(key)}(?![\w])", spelled) is not None
	)


@pytest.mark.parametrize("path,command", list(_commands()), ids=lambda value: str(value))
def test_an_argument_that_lists_a_vocabulary_lists_all_of_it (
	path: str, command: typing.Any
) -> None:
	"""An offer of *some* of a vocabulary reads as an offer of all of it.

	`#1136`, measured: ``link``'s ``relation`` named four of five link types and left out
	``documents`` — the one that says a decision governs a piece of work, and the one the
	whole *what governs this* feature is built on. The instance held **42 of 1,002** links of
	that type, which reads as indiscipline and is not: an agent or a person reads the help,
	sees four, and picks the nearest of the four.

	**Arguments only, not descriptions.** A description is prose and uses these words as
	words — ``link``'s own says what ``blocks`` and ``documents`` are *for* without offering
	either. An argument's help is where the offer is made, so it is where completeness is a
	promise. `#821` fixed the same defect on the MCP tool, where the answer was to name none
	of them and point at the vocabulary instead; a terminal reader is better served by the
	five they almost certainly have, and the refusal names the real ones when they are not.
	"""

	vocabularies = _vocabularies()

	for parameter in command.params:
		text = getattr(parameter, "help", "") or ""
		named = {name: _named(text, keys) for name, keys in vocabularies.items()}

		if any(found == vocabularies[name] for name, found in named.items()):
			continue

		for name, found in named.items():
			if len(found) < 2 or (path, parameter.name) in BY_EXAMPLE:
				continue

			raise AssertionError(
				f"'{path}' offers {sorted(found)} of the {name} vocabulary in the help for "
				f"{parameter.name}, and leaves out "
				f"{sorted(vocabularies[name] - found)}"
			)


def test_nothing_is_excused_from_that_which_no_longer_needs_it () -> None:
	"""An excuse for a parameter that has stopped naming two keys is a decision about nothing."""

	vocabularies = _vocabularies()
	parameters = {
		(path, parameter.name): getattr(parameter, "help", "") or ""
		for path, command in _commands()
		for parameter in command.params
	}

	for where, reason in BY_EXAMPLE.items():
		assert where in parameters, f"{where} is excused and is not a parameter: {reason}"

		text = parameters[where]

		assert any(
			len(_named(text, keys)) >= 2 and _named(text, keys) != keys
			for keys in vocabularies.values()
		), f"{where} no longer names part of a vocabulary, so its excuse can go"


def test_no_command_advertises_a_sentinel_as_a_default () -> None:
	"""A value that exists to mean "not given" must never be shown as one you may pass.

	``update --help`` said ``How much it matters, 1-5. [default: -1]``, which invites
	``--importance -1`` and answers "Nothing to change."; the string sentinels printed their
	own escape character as ``[default:  not given]``. ``serve`` advertised ``[default: 0]``
	for a port, which is not a port.

	Rendered rather than read off the parameters, because the defect is in what Typer *prints*
	— the declarations were all perfectly sensible.
	"""

	runner = typer.testing.CliRunner()

	for path, _command in _commands():
		arguments = [*path.split()[1:], "--help"]
		rendered = runner.invoke(subroutine.cli.main.app, arguments).output

		assert subroutine.cli.personal.UNGIVEN not in rendered, path
		assert "not given" not in rendered, path
		assert "[default: -1]" not in rendered, path
		assert "[default: 0]" not in rendered, path


def test_the_walk_reaches_every_command_the_app_registers () -> None:
	"""The half a parametrised test cannot assert about itself — item ``#405``.

	**This file's first version walked the tree with ``isinstance(x, click.Group)``.** Typer
	vendors its own click shim, so a ``TyperGroup`` is not one: the walk visited the root,
	yielded a single command, and every check below passed. It was testing one command out of
	forty-eight and reporting a clean run.

	A parametrisation is structurally unable to notice that, because "no cases failed" and "one
	case ran" read the same. So the walk is compared against what the app says it registers —
	derived rather than counted, so a command added tomorrow is covered without anybody
	remembering.
	"""

	walked = {path for path, _ in _commands()}
	registered = {
		command.name or (command.callback.__name__ if command.callback else "")
		for command in subroutine.cli.main.app.registered_commands
	} | {group.name for group in subroutine.cli.main.app.registered_groups if group.name}

	missing = {name for name in registered if f"subroutine {name}" not in walked}

	assert not missing, f"the walk never reached {sorted(missing)}"

	# And a floor, because every name above could be reached while the *groups* went
	# unopened — which is a smaller version of the same defect, and the one that would hide
	# `token create` and `db backup`.
	assert len(walked) > 40, f"the walk reached {len(walked)} commands, which is too few"


#: Where the program's own advice is written.
#:
#: `#1004`. ``cli/personal`` holds ``_suggest`` and every caller of it; ``cli/main`` holds the
#: two that go through the public ``suggest``. Read as a directory rather than as two names, so
#: a third module growing a tip is covered without anybody remembering this file.
ADVICE = pathlib.Path(subroutine.cli.main.__file__).parent

#: The functions that print a tip, and which argument carries the command.
#:
#: ``_suggest`` takes a console first because most callers have one; ``suggest`` is the public
#: face for the two that do not. Two positions rather than one is the cost of that, and it is
#: cheaper than a guard that reads the wrong argument in silence.
SUGGESTERS = {"_suggest": 1, "suggest": 0}

#: How few tips would mean this has stopped reading the source.
#:
#: `#405`'s floor, and it does real work here: the scan below reports offenders, so a scan that
#: reads nothing reports none and is indistinguishable from a clean tree. Around forty at the
#: time of writing, measured with ``grep -c '_suggest(' src/subroutine/cli/personal.py``.
FEWEST_TIPS = 30


def _leading_literal (node: ast.expr) -> str | None:
	"""Return the literal head of a command string, or ``None`` where there is not one.

	An f-string is the common case — ``f"subroutine changes --since {last}"`` — and its head is
	a plain constant, which is where the command name always is. Anything else is skipped
	rather than guessed at, and the floor above is what stops skipping everything reading as
	success.
	"""

	if isinstance(node, ast.Constant) and isinstance(node.value, str):
		return node.value

	if isinstance(node, ast.JoinedStr) and node.values:
		first = node.values[0]

		if isinstance(first, ast.Constant) and isinstance(first.value, str):
			return first.value

	return None


def _tips () -> list[tuple[str, int, str]]:
	"""Return every suggested command line, as ``(file, line, text)``.

	Read off the source rather than by running the commands, because a tip is printed on one
	branch of one command and driving all of them is a different and much larger test.
	"""

	found: list[tuple[str, int, str]] = []

	for path in sorted(ADVICE.glob("*.py")):
		tree = ast.parse(path.read_text(encoding="utf-8"))

		for node in ast.walk(tree):
			if not isinstance(node, ast.Call):
				continue

			# `_suggest(...)` and `personal.suggest(...)` are both reached, because the second
			# is how `cli/main` calls it and its two tips are as published as any other.
			name = (
				node.func.id
				if isinstance(node.func, ast.Name)
				else node.func.attr
				if isinstance(node.func, ast.Attribute)
				else None
			)

			if name not in SUGGESTERS:
				continue

			where = SUGGESTERS[name]
			given = node.args[where] if len(node.args) > where else None

			for keyword in node.keywords:
				if keyword.arg == "command":
					given = keyword.value

			if given is None:
				continue

			text = _leading_literal(given)

			if text is not None:
				found.append((path.name, node.lineno, text))

	return found


def _signpost (command: typing.Any) -> bool:
	"""Say whether a command exists only to report that it has moved.

	**Derived from what the function does, not from what it is called.** `#509`'s signposts —
	``subroutine today`` and ``subroutine upgrade`` — print where something went and end in
	``raise typer.Exit(2)``, so they cannot succeed on any path. A body whose last statement is
	a ``raise`` is exactly that and nothing else, measured: it names those two and no others.

	**``hidden`` is the wrong question here**, which is worth writing down because the neighbour
	guard in ``tests/test_packaging.py`` asks it and is right to. There a workflow demonstrates
	the path a stranger is shown, so *offered* is the test. A tip is the opposite — §1.4 hides
	``use``, ``claim`` and ``connections`` from the general help precisely so they can be
	revealed at the moment they are useful, and a tip is that reveal. Refusing hidden commands
	here would fail the mechanism for doing progressive disclosure correctly.
	"""

	callback = getattr(command, "callback", None)

	if callback is None:
		return False

	try:
		source = textwrap.dedent(inspect.getsource(callback))

	except (OSError, TypeError):
		return False

	for node in ast.walk(ast.parse(source)):
		if isinstance(node, ast.FunctionDef) and node.name == callback.__name__:
			return bool(node.body) and isinstance(node.body[-1], ast.Raise)

	return False


def _unreachable (line: str) -> str | None:
	"""Return why a suggested command line names nothing, or ``None`` where it is fine.

	**Walked against the tree rather than matched against a list of names**, because the two
	failures are different: a word that names no subcommand of a group is a broken tip, and a
	word after a leaf command is an argument and is none of this guard's business.
	``subroutine project prioritise web`` is the case that decides it — ``web`` is a project,
	and a flat check either refuses it or stops looking one word too early.
	"""

	words = line.split()

	if not words or words[0] != "subroutine":
		return None

	# **Typed loosely, for the reason `_commands` above writes out**: Typer vendors its own
	# click shim, so what `get_command` returns is a private `typer._click.core.Command` that
	# is not a `click.Command` and that Typer exports no name for. Only `list_commands` and
	# `get_command` are used, which both kinds carry.
	node: typing.Any = typer.main.get_command(subroutine.cli.main.app)
	path = "subroutine"

	for word in words[1:]:
		# A flag, an argument, or an f-string's brace: the command name is over. Anything
		# quoted stops it too, which is what keeps `add "something to do"` out.
		if not re.fullmatch(r"[a-z][a-z0-9-]*", word):
			break

		if not hasattr(node, "list_commands"):
			# A leaf, so this word is an argument to it rather than a subcommand.
			break

		context = click.Context(node, info_name=path)
		child = node.get_command(context, word)

		if child is None:
			return f"{path!r} has no {word!r}"

		node = child
		path = f"{path} {word}"

	if _signpost(node):
		return f"{path!r} is a signpost that always fails"

	return None


def test_every_command_the_program_suggests_is_one_it_can_run () -> None:
	"""`#1004`. The tips are the most-read advice in the product and nothing checked them.

	§12.2a's habit is that a command ends by naming the next one, so somebody following the
	program is following a list of string literals. The same guard already exists twice pointed
	elsewhere — ``tests/test_plugin.py`` over the skill's prose, ``tests/test_documentation.py``
	over the README — both written because a page naming a renamed command is worse than one
	saying less: the reader cannot tell a typo of theirs from a promise of ours (`#134`, `#136`,
	`#138`). The program's own mouth was the surface with no such check.

	**What it must catch, and what it must not.** A tip naming a command that has gone, and a
	tip naming one of `#509`'s signposts — which is what `#1011` found in CI, where a workflow
	ran ``subroutine today`` for five pushes after it stopped working. What it must *not* catch
	is a tip naming a hidden command: ``use``, ``claim`` and ``connections`` are hidden from the
	general help so they can be revealed when they become relevant, and a tip is how that
	reveal happens. **This item's own falsification said to use ``subroutine today`` "which was
	removed" — it was not**, and building the neighbour guard in ``tests/test_packaging.py``
	found that out the expensive way, by passing against the live defect.

	Arguments are deliberately not checked. Flags used not to be either, on the grounds that
	the false-positive rate was unknown — it was measured for `#1264` and is eleven, all
	nameable, so :func:`test_every_flag_this_program_prints_is_one_it_accepts` below does that
	half now.
	"""

	tips = _tips()

	assert len(tips) >= FEWEST_TIPS, (
		f"only {len(tips)} tips were found, which is fewer than the {FEWEST_TIPS} that exist "
		f"— this has stopped reading the source, and no offenders reads exactly like a clean "
		f"tree"
	)

	broken = [
		f"{name}:{line} suggests {text!r} — {why}"
		for name, line, text in tips
		if (why := _unreachable(text)) is not None
	]

	assert not broken, "the program suggests commands it cannot run:\n  " + "\n  ".join(broken)


#: The ``--flag`` spellings in this source that are not options of ours, and why each is there.
#:
#: `#1264`. Every entry is a flag *named in a string* that no command declares, and the rule is
#: that a legitimate one is not addressed to somebody at a terminal here — it belongs to another
#: program, or it is a word about a colour, or it is a spelling being discussed rather than
#: offered. Keyed by the file as well as the flag, because ``--quiet`` and ``--file`` are
#: ordinary words: excusing them everywhere would wave through the next real mistake.
NOT_OUR_OPTIONS = {
	"claude_code.py::--cached": "git's, in the hint for taking a file back out of a repository",
	"claude_code.py::--error-unmatch": "git's, passed to it",
	"claude_code.py::--show-toplevel": "git's, passed to it",
	"claude_code.py::--stdin": "git's, passed to it with -z, so the ignore rule's source is not quoted",
	"db/backup.py::--data-only": "pg_restore's, passed to it",
	"db/backup.py::--dbname": "psql's, passed to it",
	"db/backup.py::--exclude-schema": "pg_dump's, passed to it",
	"db/backup.py::--exit-on-error": "pg_restore's, passed to it",
	"db/backup.py::--file": "psql's, passed to it",
	"db/backup.py::--list": "pg_restore's, passed to it",
	# Named in prose rather than passed: `SR#1554` records why the plain format is the vector
	# and what replaces it, and a docstring that could not name the flag would be arguing
	# about something it may not spell.
	"db/backup.py::--format": "pg_dump's, named in the argument for changing to it",
	"db/backup.py::--no-owner": "pg_dump's, passed to it",
	"db/backup.py::--no-privileges": "pg_dump's, passed to it",
	"db/backup.py::--no-psqlrc": "psql's, passed to it",
	"db/backup.py::--quiet": "psql's, passed to it",
	"db/backup.py::--schema-only": "pg_restore's, passed to it",
	"db/backup.py::--set": "psql's, passed to it",
	"db/backup.py::--table": "pg_restore's, passed to it",
	"db/backup.py::--single-transaction": "psql's, passed to it",
	"domain/palette.py::--accent": "the name of a colour role, not an option",
	"domain/palette.py::--warn": "the name of a colour role, not an option",
	"cli/personal.py::--show-status": "a spelling weighed in a comment and not taken",
	"domain/capture.py::--projects": "the record of a flag that never existed, which is the "
	"defect this guard is for",
}


#: What a flag looks like in prose. Lower case with interior hyphens, which is every option
#: this program has; a ``--`` on its own or followed by anything else is not one.
FLAG = re.compile(r"--[a-z][a-z0-9-]*")


def _declared_options () -> set[str]:
	"""Return every long option any command accepts, by walking the app.

	Derived from the same walk the rest of this file uses, so a command added tomorrow brings
	its flags with it. ``--help`` is added by hand: Typer attaches it when a command is
	rendered rather than declaring it as a parameter, so it is real everywhere and appears in
	no ``params`` list.
	"""

	found = {"--help"}

	for _path, command in _commands():
		for parameter in command.params:
			for spelling in (
				*getattr(parameter, "opts", ()),
				*getattr(parameter, "secondary_opts", ()),
			):
				if spelling.startswith("--"):
					found.add(spelling)

	return found


def _flags_named_in_source () -> dict[str, list[tuple[str, int]]]:
	"""Return every ``--flag`` written into a string under ``src``, and where.

	Read from the syntax tree rather than by grepping the text, so a flag in a comment — which
	nobody but a programmer reads — is not mistaken for one the program says out loud.
	"""

	root = pathlib.Path(subroutine.cli.main.__file__).parent.parent
	found: dict[str, list[tuple[str, int]]] = {}

	for path in sorted(root.rglob("*.py")):
		where = path.relative_to(root).as_posix()

		for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
			if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
				continue

			for spelling in FLAG.findall(node.value):
				found.setdefault(spelling, []).append((where, node.lineno))

	return found


def test_every_flag_this_program_prints_is_one_it_accepts () -> None:
	"""`#1264`. Three of these have shipped and only somebody typing one has ever found them.

	``require_secret_key`` offered ``--dev-mode``, which was never built; ``restore``'s help
	said ``subroutine list --deleted``, where the flag is ``--trash`` and Typer's *did you
	mean* then pointed at ``--deferred``; and ``domain/capture.py`` carries a comment about a
	third, ``subroutine list --projects``, *"caught by running it"*.

	That is the whole detection history: running it. A message naming a flag that does not
	exist fires at the moment somebody has no other information, and what they reasonably
	conclude from *no such option* is that the rest of the message is stale too.
	"""

	declared = _declared_options()

	assert len(declared) > 50, (
		f"only {len(declared)} options were found, which is too few — the walk has stopped "
		f"reading the app, and every flag would then look wrong rather than none"
	)

	named = _flags_named_in_source()

	assert named, "no flags were found in any string, so this asserts nothing"

	broken = [
		f"{where}:{line} names {spelling!r}, which no command accepts"
		for spelling, sites in sorted(named.items())
		if spelling not in declared
		for where, line in sites
		if f"{where}::{spelling}" not in NOT_OUR_OPTIONS
	]

	assert not broken, "the program names flags it does not have:\n  " + "\n  ".join(broken)


def test_no_excused_flag_has_quietly_become_ours_or_gone_away () -> None:
	"""An entry that is no longer needed is a considered decision nobody made.

	Two ways one expires: the string moves or is deleted, and the excuse then describes
	nothing; or we grow a real option by that name in that file, at which point the entry is
	hiding a check rather than explaining one.
	"""

	declared = _declared_options()
	named = _flags_named_in_source()

	stale = []

	for entry, why in sorted(NOT_OUR_OPTIONS.items()):
		where, spelling = entry.split("::")

		if not any(site == where for site, _line in named.get(spelling, [])):
			stale.append(f"{entry} is excused as {why!r} and is not written there any more")

		elif spelling in declared:
			stale.append(f"{entry} is excused as {why!r} and is now an option this program has")

	assert not stale, "excuses that have expired:\n  " + "\n  ".join(stale)


#: The fewest example lines the help pages carry between them, as a floor under the walk below.
#:
#: Measured at 158 across 69 pages on 2026-08-29. Set well beneath that, because the job is to
#: catch a reader that has stopped reading — which reports the same clean result as a tree with
#: nothing wrong with it — rather than to pin a number that moves whenever somebody writes a
#: better page.
FEWEST_EXAMPLES = 120


#: An example somebody is meant to type: an indented line opening with the program's own name.
#: One definition, because two surfaces read it — a command's help page and an `explain` topic.
_EXAMPLE_LINE = re.compile(r"^\s*(subroutine .+)$", re.M)


def _examples (command: typing.Any) -> list[str]:
	"""Return the command lines one help page offers as examples.

	**Read off the command object, never out of rendered help.** ``typer.rich_utils`` styles an
	option name in parts when it believes it is writing to a terminal, so a scan of the rendered
	page finds ``--project`` on a laptop and not on a CI runner — `#1537`, which cost four wrong
	hypotheses before anybody measured it.
	"""

	return [line.strip() for line in _EXAMPLE_LINE.findall(command.help or "")]


def _options_of (command: typing.Any) -> dict[str, bool]:
	"""Return every option one command accepts, saying of each whether it stands alone.

	``--help`` is added by hand: Typer attaches it when a command is rendered rather than
	declaring it as a parameter, so it is real everywhere and appears in no ``params`` list.
	"""

	found = {"--help": True}

	for parameter in command.params:
		for spelling in (
			*getattr(parameter, "opts", ()),
			*getattr(parameter, "secondary_opts", ()),
		):
			if spelling.startswith("-"):
				found[spelling] = bool(getattr(parameter, "is_flag", False))

	return found


def _refused (line: str) -> list[str]:
	"""Return what an example line names that the command it names would turn down.

	**Walked the way click reads it — one word at a time, against the command reached so far.**
	An example may carry the root's own options before the subcommand: ``subroutine -w work
	agenda --project acme`` is a real line on the ``agenda`` page, and a walk that stops at the
	first word beginning with a hyphen attributes ``--project`` to ``subroutine`` and reports a
	false offender. An option that takes a value consumes the word after it, or ``work`` is read
	as a subcommand and refused for not being one.

	``_unreachable`` above stops instead, and is right to: its population is the tips, of which
	39 were measured and the only one carrying an option before a subcommand is ``subroutine
	--help``. The two walkers differ because what they read does.
	"""

	try:
		words = shlex.split(line)

	except ValueError:
		return ["cannot be read as a command line at all"]

	# **Typed loosely, for the reason `_commands` above writes out**: Typer vendors its own
	# click shim, so what `get_command` returns is a private `typer._click.core.Command` that is
	# not a `click.Command` and that Typer exports no name for.
	node: typing.Any = typer.main.get_command(subroutine.cli.main.app)
	path = "subroutine"

	faults: list[str] = []
	awaiting_value = False

	for word in words[1:]:
		if awaiting_value:
			awaiting_value = False
			continue

		if word.startswith("-"):
			spelling, joined, _value = word.partition("=")
			accepted = _options_of(node)

			if spelling not in accepted:
				faults.append(f"names {spelling}, which {path!r} does not accept")

			elif not joined and not accepted[spelling]:
				awaiting_value = True

			continue

		if not hasattr(node, "list_commands"):
			# A leaf, so this word is an argument to it rather than a subcommand.
			continue

		child = node.get_command(click.Context(node, info_name=path), word)

		if child is None:
			faults.append(f"names {word!r}, which is not a command of {path!r}")
			break

		node, path = child, f"{path} {word}"

	return faults


def test_every_flag_a_help_example_names_is_one_that_command_accepts () -> None:
	"""`#1573`. The guard above checks a flag against the program; this checks it against the
	command it is written under, and both recorded defects lived in the difference.

	``subroutine add "Pay the rent" --due "30 aug"`` was on the ``add`` page until `#1556` — and
	``--due`` *is* an option of this program, of ``plan``, so a program-wide set says it is
	fine. It exited 2 suggesting ``--under``, directly above the paragraph the page exists to
	teach. ``subroutine list --deleted`` was `#1264`'s: the flag is ``--trash``, and Typer's
	*did you mean* then pointed at ``--deferred``.

	**Every example is reachable this way and only six of them can be driven**, which is the
	argument for spending the walk. Most of the 158 delete workspaces, mint credentials, start a
	server or name refs a fresh instance does not have, so driving them needs the register that
	is `#1570`; naming a flag wrongly costs the reader the same either way.
	"""

	pages = {path: _examples(command) for path, command in _commands()}

	offered = sum(len(lines) for lines in pages.values())

	assert offered >= FEWEST_EXAMPLES, (
		f"only {offered} example lines were read off {len(pages)} help pages, which is fewer "
		f"than the {FEWEST_EXAMPLES} that exist — this has stopped reading the pages, and no "
		f"offenders then reads exactly like a tree with nothing wrong with it"
	)

	broken = [
		f"the {path!r} page offers {line!r}, which {fault}"
		for path, lines in sorted(pages.items())
		for line in lines
		for fault in _refused(line)
	]

	assert not broken, "help pages offer lines the program would refuse:\n  " + "\n  ".join(
		broken
	)


def test_the_example_reader_turns_down_the_two_lines_that_shipped () -> None:
	"""A guard is tested by feeding it a defect through its own entry point (`#405`).

	Both lines here were published and both were found by somebody typing them. The accepted
	pair beneath them are the shapes that make a naive reader report a false offender: a global
	option before the subcommand, and an option whose value would otherwise be read as one.
	"""

	assert _refused('subroutine add "Pay the rent" --due "30 aug"'), (
		"'--due' is an option of 'plan' and not of 'add', which is what `#1556` shipped"
	)

	assert _refused("subroutine list --deleted"), (
		"the flag is '--trash', which is what `#1264` shipped"
	)

	assert not _refused("subroutine -w work agenda --project acme"), (
		"'-w' is the root's and '--project' is the agenda's, and this line is on that page"
	)

	assert not _refused("subroutine --profile scratch init"), (
		"'scratch' is the profile's value rather than a command called 'scratch'"
	)


#: A single-quoted run. Stripping these leaves what an interactive shell would still read, and
#: single quotes are the *only* thing that stops history expansion — double quotes do not.
_SINGLE_QUOTED = re.compile(r"'[^']*'")

#: The fewest example lines the `explain` topics carry between them, as a floor of their own.
#: Measured at 31 across 9 topics on 2026-09-21. The whole-population floor cannot stand in for
#: this one: the help pages offer 181 by themselves, so a walk that stopped reading the topics
#: would clear it while reading nothing of the surface `SR#2980` was published on.
FEWEST_TOPIC_EXAMPLES = 15


def _history_expansion_in (line: str) -> bool:
	"""Whether a line offers a ``!`` an interactive shell would try to expand before this program.

	Takes the line rather than a page, so the defect can be driven through it (`#405`).
	"""

	return "!" in _SINGLE_QUOTED.sub("", line)


def _lines_a_reader_would_type () -> list[tuple[str, str]]:
	"""Return every example line this program offers, with where it offers it.

	**Two surfaces, and only one of them is a command.** A command's examples are in its help;
	`explain`'s are in a topic body, which no command object carries — and `explain capture` is
	where `SR#2980` was published.
	"""

	found = [(path, line) for path, command in _commands() for line in _examples(command)]

	for topic in subroutine.cli.topics.TOPICS:
		found.extend(
			(f"explain {topic.name}", line.strip())
			for line in _EXAMPLE_LINE.findall(topic.body)
		)

	return found


def test_no_example_offers_a_line_an_interactive_shell_would_rewrite () -> None:
	"""`SR#2980`: ``!`` is history expansion, and double quotes do not stop it.

	``subroutine add "Call the dentist before Sunday !3 ~15m #health"`` was `explain capture`'s
	one worked example, and it could not be typed the way it was written. An interactive bash or
	zsh either refuses it as *event not found* or — where the history holds a match, which it
	does for anybody who has been using the shell — **pastes an earlier command's text into the
	title and says nothing**. The task is created, so nothing looks wrong. It was found by
	happening, while somebody wrote a guide chapter.

	Single quotes stop it in bash and zsh and mean nothing special in fish, so they are the one
	spelling that is right everywhere. **There is no register of exceptions and there should not
	be**: measured at 212 example lines across both surfaces, of which two carry a ``!`` at all.

	**The published pages are deliberately not walked here, and this is a signpost rather than a
	boundary** (`SR#1542`). Measured 2026-09-21: no command line in ``README.md``,
	``docs/connecting.md`` or ``docs/hosting.md`` carries a ``!`` at all — the README's one
	occurrence is the grammar shown in a table cell, which nobody pastes. If a pasteable one is
	ever written there, ``tests/test_documentation.py``'s ``_invocations()`` is the walk that
	already reads those lines and is where this same question belongs.
	"""

	offered = _lines_a_reader_would_type()
	from_topics = [one for one in offered if one[0].startswith("explain ")]

	assert len(offered) >= FEWEST_EXAMPLES, (
		f"only {len(offered)} example lines were read, fewer than the {FEWEST_EXAMPLES} that "
		f"exist — this has stopped reading, and no offenders then reads exactly like a tree "
		f"with nothing wrong with it"
	)
	assert len(from_topics) >= FEWEST_TOPIC_EXAMPLES, (
		f"only {len(from_topics)} example lines were read from the explain topics, fewer than "
		f"the {FEWEST_TOPIC_EXAMPLES} that exist — the surface this was written for"
	)

	wrong = [
		f"{where} offers {line!r}" for where, line in offered if _history_expansion_in(line)
	]

	assert not wrong, (
		"an interactive bash or zsh would rewrite these before this program ever saw them — "
		"single-quote the line:\n  " + "\n  ".join(wrong)
	)


def test_the_history_expansion_reader_catches_the_line_that_shipped () -> None:
	"""Driven with the published line through the reader itself (`#405`).

	The accepted ones underneath are what stop this being a ban on the character: a line may
	single-quote its title and still want double quotes around an option's value, which is a
	shape the `add` page really uses.
	"""

	assert _history_expansion_in(
		'subroutine add "Call the dentist before Sunday !3 ~15m #health"'
	), "the double-quoted line `SR#2980` was filed about"

	assert _history_expansion_in("subroutine add Call the dentist !3"), (
		"an unquoted '!' expands too; single quotes are what stops it, not quoting as such"
	)

	assert not _history_expansion_in(
		"subroutine add 'Call the dentist before Sunday !3 ~15m #health'"
	)
	assert not _history_expansion_in('subroutine add "Call the dentist before Sunday"')
	assert not _history_expansion_in(
		"subroutine add 'Pay the rent !3' --description \"Due on the 30th.\""
	)


def test_every_filter_the_help_offers_is_one_the_registry_accepts () -> None:
	"""`SR#2131`. The one filter help that is hand-written is the one that drifted.

	It read *"Narrow by date, e.g. 'created_at.gte=yesterday'"* and had done since before
	`SR#1804` widened the registry past dates — so the option accepted ranks, a duration,
	references and `is`/`unset` conditions while the sentence a person reads before typing
	named a quarter of them. **It undersold**, which is the direction nobody files a bug about:
	somebody who wants the urgent ones reads *date* and stops, and the feature is invisible
	rather than broken.

	**The other two surfaces stay honest by construction** — `/v1/meta` publishes
	`filtering.names(entity)` and MCP's schema is built by `_fields_of` from the registry, with
	its own guard failing the build when a field is accepted and unnamed. This one is prose, so
	it gets the other shape of check: **every example in it is driven against the registry**,
	the way `tests/test_api_examples.py` executes the guide's worked calls rather than reading
	them.

	Deriving the whole sentence was the alternative and was rejected: twenty-three field names
	do not fit on a help line, and a sentence naming the four *shapes* is what a reader needs.
	Checking the examples is what makes that safe.
	"""

	offered = re.findall(r"'([a-z_]+)\.([a-z]+)=", subroutine.cli.personal.FILTER_OPTION_HELP)

	assert offered, (
		f"no examples were found in the help, so this is checking nothing: "
		f"{subroutine.cli.personal.FILTER_OPTION_HELP!r}"
	)

	known = subroutine.domain.filtering.filters("task")
	wrong = []

	for name, operator in offered:
		field = known.get(name)

		if field is None:
			wrong.append(f"{name} is not a field a task listing can be asked about")

		elif operator not in field.operators:
			wrong.append(
				f"{name} does not take '{operator}' — it takes {sorted(field.operators)}"
			)

	assert wrong == [], f"the --filter help offers what the registry refuses: {wrong}"

	# **Four shapes, because that is the reason there are four examples.** A future edit that
	# trims them to one would leave the sentence true and useless again — it is the *variety*
	# that says the option is not about dates, not the count.
	assert len({known[name].kind for name, _ in offered}) >= 3, (
		f"the examples no longer show that this option asks about more than one kind of "
		f"thing, which is the whole defect `SR#2131` was: {offered}"
	)


def test_the_filter_help_is_written_once () -> None:
	"""`SR#2131`'s other half: three declarations each carried their own copy of the sentence.

	All three said *date*, which is how one stale string managed to be wrong in triplicate —
	and how a fix applied to the obvious one would have left two behind.
	"""

	source = pathlib.Path(subroutine.cli.personal.__file__).read_text(encoding="utf-8")

	declarations = source.count('"--filter"')
	literals = source.count("Narrow by a field")

	assert declarations >= 3, f"the option is no longer declared where this was written: {declarations}"
	assert literals == 1, (
		f"the sentence is written out {literals} times; it is a constant so that a correction "
		f"cannot reach some of the declarations and not others"
	)


def test_the_project_key_help_teaches_the_rule_the_product_has () -> None:
	"""`SR#1779`. The help described a key rule `SR#508` replaced on 2026-08-06.

	It said *A to Z*, implied no hyphens, and said *sixteen characters*; the product stores
	lower case, allows interior hyphens — `service-marketing` is the case they were raised for
	— and permits 32. Its example key was `WEB`.

	**Nobody met it as a failure**, because input is still case-insensitive: you type `WEB`,
	`web` comes back, and you are left working out which of the two is the truth. The cost is
	not a refusal, it is a help that teaches a rule the product does not have.

	**`SR#508`'s own record is why this needed a guard rather than a correction.** That rule was
	written in eleven places and changing `normalize_key` alone left ten silent disagreements —
	found by the suite, not by reading. This is an eleventh the suite could not reach, because
	a help string is prose no test compared against the pattern it describes. So the check is
	against `domain.projects` rather than against a copy of what it says.
	"""

	rendered = typer.testing.CliRunner().invoke(
		subroutine.cli.main.app, ["project", "create", "--help"]
	).output
	# Typer wraps to the terminal width, so a sentence is read as words rather than lines.
	said = re.sub(r"\s+", " ", rendered)

	# **Every key the help shows must be one the product would store unchanged.** An example is
	# the strongest teaching in a help page — it is what people copy — and `WEB` taught the
	# opposite of the rule the sentence beneath it was getting wrong.
	# The usage line reads `subroutine project create [OPTIONS] {key} {title}`, so the
	# placeholders are excluded by their own punctuation rather than by counting lines.
	shown = re.findall(r"subroutine project create ([^\s\[{]+)", said)

	assert shown, f"the help shows no example key, so this is checking nothing: {said}"

	for key in shown:
		assert key == subroutine.domain.projects.normalize_key(key), (
			f"the help offers '{key}', which the product would store as "
			f"'{subroutine.domain.projects.normalize_key(key)}' — so copying the example "
			f"teaches a spelling that is not the one kept"
		)

	# **The ceiling, read from the module that enforces it.** Written as a numeral in the help
	# because a docstring cannot be an f-string and still be a docstring; this is what stops
	# the numeral drifting the way *sixteen* did.
	assert str(subroutine.domain.projects.MAX_KEY_LENGTH) in said, (
		f"the help does not name the real ceiling of "
		f"{subroutine.domain.projects.MAX_KEY_LENGTH}: {said}"
	)

	# **The two claims that were wrong, refused by name** — an interior hyphen is legal and the
	# stored form is lower case, and the help said neither.
	assert "hyphen" in said.lower(), f"the help does not mention hyphens, which are legal: {said}"
	assert "lower case" in said.lower(), (
		f"the help does not say the key is stored lower case, which is why 'WEB' comes back "
		f"as 'web': {said}"
	)
	assert "sixteen" not in said.lower() and "A to Z" not in said, (
		f"the replaced rule is still being taught: {said}"
	)


def test_no_topic_prints_markdown_a_terminal_shows_as_asterisks () -> None:
	"""`SR#3944`, L-12 of the cold review of 2026-09-28: ``explain dates`` printed ``**``.

	A topic is printed to a terminal as it is written, where ``**`` is two asterisks, while the
	dates topic is inlined into ``/v1/docs/agent`` as well, where it renders - so the emphasis
	read right on one surface and wrong on the other. **No topic carries any**, which reads right
	on both.
	"""

	marked = [topic.name for topic in subroutine.cli.topics.TOPICS if "**" in topic.body]

	assert not marked, f"these topics print asterisks: {marked}"


@pytest.mark.parametrize(
	("path", "said", "unsaid"),
	[
		(("login", "link"), "nothing sends a sign-in link by email yet", "when email is not set up"),
		(("user", "transfer"), "or to an agent whose own chain ends at one", "Only a person can take"),
	],
	ids=["login-link", "user-transfer"],
)
def test_the_help_says_what_the_program_does (
	path: tuple[str, ...], said: str, unsaid: str
) -> None:
	"""`SR#3944`: three commands' help described a program that is not this one.

	``login link`` spoke of signing in by email, which nothing sends, and ``user transfer`` said
	only a person could take an agent on, where one whose chain ends at a person may (`SR#476`).
	The third was ``init --password-stdin``, which stored a password nothing read and has gone
	with it (`SR#2923`). Read off the command objects, the options' help included, since a
	rendered option wraps inside a table's borders.
	"""

	command: typing.Any = typer.main.get_command(subroutine.cli.main.app)

	for name in path:
		command = command.commands[name]

	written = " ".join(
		[command.help or "", *(getattr(one, "help", None) or "" for one in command.params)]
	)
	written = re.sub(r"\s+", " ", written)

	assert said in written, written
	assert unsaid not in written, written


def test_show_help_says_its_tree_walks_what_a_milestone_includes () -> None:
	"""`SR#3540`. The help described a milestone by `SR#84`'s model after `SR#3391` replaced it.

	It said a milestone is *an item whose blockers are its parts*, so a reader who took it at its
	word would link work to a milestone with `blocks` and hold that work up - the thing `SR#3391`
	exists to stop. `SR#3397` taught the new model on a list of surfaces and this one was not on
	it, while the walk underneath (`links.beneath`) already followed what a milestone includes.

	**The relation is read from the seed rather than written here**, as the milestones topic's
	own test reads it, so the help is held to whatever a workspace is given to count toward one.
	"""

	rendered = typer.testing.CliRunner().invoke(subroutine.cli.main.app, ["show", "--help"]).output
	# Typer wraps to the terminal width, so a sentence is read as words rather than lines.
	said = re.sub(r"\s+", " ", rendered)
	counting = [
		one.key
		for one in subroutine.db.seed.SEEDED_LINK_TYPES
		if one.category == subroutine.domain.milestones.COUNTING
	]

	assert counting, "nothing seeded counts toward a milestone, so the seed has changed under this"

	missing = [key for key in counting if not re.search(rf"\b{key}\b", said)]

	assert not missing, f"show --help does not say its tree walks {missing}: {said}"


def test_list_help_shows_how_to_narrow_by_status_category () -> None:
	"""`SR#713`: the filter narrowed tasks and documents alike, and nothing showed it.

	Simon decided on 2026-09-24 to show it rather than add a flag: ``--filter status_category.eq=``
	already reaches both kinds, so a ``--status-category`` would be a second spelling to keep in
	step with the first. **The example is asked of the registry for both kinds**, because reaching
	both is the reason it answers the item. The option's own help is checked by
	:func:`test_every_filter_the_help_offers_is_one_the_registry_accepts`, and a command's
	examples by nothing else.
	"""

	rendered = typer.testing.CliRunner().invoke(subroutine.cli.main.app, ["list", "--help"]).output
	said = re.sub(r"\s+", " ", rendered)
	shown = re.search(r"subroutine list --filter (status_category)\.([a-z]+)=[a-z]+", said)

	assert shown is not None, f"list --help does not show how to narrow by status category: {said}"

	name, operator = shown.groups()

	for kind in ("task", "document"):
		field = subroutine.domain.filtering.filters(kind).get(name)

		assert field is not None and operator in field.operators, (
			f"list --help offers '{name}.{operator}=', which a {kind} listing does not accept"
		)


#: How many strings the scan below reads under ``src`` before its silence means anything - 16,643
#: when it was written, so a scan that has stopped reading fails rather than passing.
SHOWN_AT_LEAST = 15_000


def _shown_texts (root: pathlib.Path) -> list[tuple[str, str]]:
	"""Return every text the program shows that is written under ``root``, with where it is.

	**Three sources** (`SR#5541`, L-5 of the cold review of 2026-11-30): every command's help,
	every ``explain`` topic, and every string literal under ``root`` that is not a docstring -
	hints, refusals and what the instance publishes, which the help walk alone never reached.
	"""

	found = [
		(f"'{path}' {where}", text)
		for path, command in _commands()
		for where, text in _texts(command)
	]
	found.extend(
		(f"explain {topic.name}", topic.body) for topic in subroutine.cli.topics.TOPICS
	)

	for module in sorted(root.rglob("*.py")):
		found.extend(
			(f"{module.relative_to(root)}:{line}", text)
			for line, text in _strings_in(module.read_text(encoding="utf-8"), shown=True)
		)

	return found


def _retired (texts: typing.Iterable[tuple[str, str]]) -> list[str]:
	"""Return each retired name in ``texts``, with where it was written."""

	return [
		f"{where}: {text[max(found.start() - 40, 0):found.end() + 40]!r}"
		for where, text in texts
		if (found := RETIRED.search(text)) is not None
	]


def test_nothing_the_program_shows_names_a_retired_example () -> None:
	"""`SR#5541`: the guard of `SR#5348` read the help alone, and about thirty examples elsewhere
	were outside the film's cast - ``tasks.example.com`` in six hints, ``work/acme/42`` in two
	refusals, ``@alice`` in what ``/v1/meta`` publishes."""

	texts = _shown_texts(SOURCE)

	assert len(texts) >= SHOWN_AT_LEAST, f"only {len(texts)} texts were read"

	offenders = _retired(texts)

	assert not offenders, "retired example names:\n  " + "\n  ".join(offenders)


def test_that_scan_reads_a_hint_and_passes_over_a_docstring (tmp_path: pathlib.Path) -> None:
	"""Fed through its own entry point (`#405`): a refusal naming ``acme`` is found, and the same
	word in a docstring and in a note under an assignment, which nobody running it reads, is not."""

	(tmp_path / "hints.py").write_text(
		'"""How to reach work/acme/42."""\n\n'
		"ADDRESS = 'work/metacortex/42'\n"
		'"""Not work/acme/42, which is retired."""\n\n\n'
		"def refuse (name):\n"
		'\t"""Refuse a name like acme."""\n\n'
		"\treturn f\"Try 'acme' rather than {name}.\"\n",
		encoding="utf-8",
	)

	found = [one for one in _retired(_shown_texts(tmp_path)) if one.startswith("hints.py")]

	assert found == ["hints.py:10: \"Try 'acme' rather than \\x00.\""], found


#: The names decision `#3728` gives an example, by what each names. **An agent is ``claude``, or
#: named after the project it works on**, which #5515 kept.
WORKSPACES = frozenset({"metacortex", "personal"})
PROJECTS = frozenset({"web", "ops"})
PEOPLE = frozenset({"laurence", "keanu", "carrieanne", "hugo", "gloria", "me"})
AGENTS = frozenset({"claude"}) | PROJECTS

#: Every parameter an example fills that names a workspace, a project or an account, keyed by the
#: command it is on (`SR#5541`). **Keyed on the pair rather than on a parameter's name**, which is
#: what keeps a saved view's ``key`` and a rename's new name out of it.
NAMED: dict[tuple[str, str], frozenset[str]] = {
	("subroutine", "workspace"): WORKSPACES,
	**{
		(f"subroutine {command}", "workspace"): WORKSPACES
		for command in (
			"agent create", "mcp", "token create", "user add", "user create", "user list",
			"user role",
		)
	},
	**{
		(f"subroutine workspace {command}", "slug"): WORKSPACES
		for command in ("create", "delete", "rename", "restore", "settings", "update")
	},
	("subroutine use", "where"): WORKSPACES,
	**{
		(f"subroutine {command}", "project"): PROJECTS
		for command in (
			"agenda", "agent create", "calendar create", "list", "search", "token create", "use",
		)
	},
	("subroutine agent create", "write"): PROJECTS,
	**{
		(f"subroutine project {command}", "key"): PROJECTS
		for command in (
			"create", "move", "prioritise", "rename", "settings", "share", "sharing", "unshare",
			"update",
		)
	},
	("subroutine project create", "parent"): PROJECTS,
	("subroutine project move", "under"): PROJECTS,
	("subroutine agent create", "name"): AGENTS,
	("subroutine token create", "service_account"): AGENTS,
	("subroutine user transfer", "username"): AGENTS,
	**{
		(f"subroutine {command}", parameter): PEOPLE | AGENTS
		for command, parameter in (
			("changes", "by"), ("journal", "by"), ("list", "assignee"), ("list", "claimed_by"),
			("update", "assignee"),
		)
	},
	**{
		(f"subroutine {command}", "username"): PEOPLE
		for command in (
			"login link", "login revoke", "project share", "project unshare", "token create",
			"user add", "user create", "user deactivate", "user reactivate", "user remove",
			"user role",
		)
	},
	("subroutine user transfer", "to"): PEOPLE,
}

#: A parameter whose name usually names one of those, and on this command does not - each with
#: what it names instead. **Deleting an entry is what closes it**, and a stale one fails below.
NOT_NAMED: dict[tuple[str, str], str] = {
	("subroutine view edit", "key"): "a saved view's own key, which decision #3728 does not set",
	("subroutine view forget", "key"): "a saved view's own key",
	("subroutine view run", "key"): "a saved view's own key",
	("subroutine db copy", "to"): "a database's address",
	("subroutine project rename", "to"): "the new key a rename gives, new by definition",
	("subroutine workspace rename", "to"): "the new short name a rename gives",
	("subroutine move", "under"): "an item's number",
	("subroutine connections add", "name"): "a connection's name on this machine",
	("subroutine instance update", "name"): "the installation's own name",
}

#: The parameter names that name a workspace, a project or an account somewhere, so a pair the
#: two registers above do not hold is a question rather than a pass.
NAMING = frozenset(
	{
		"workspace", "slug", "where", "project", "write", "key", "parent", "under", "name",
		"service_account", "username", "to", "by", "assignee", "claimed_by",
	}
)


def _filled (line: str) -> typing.Iterator[tuple[str, str, str]]:
	"""Yield each value an example line gives a parameter, with the command it is on.

	**Parsed the way click parses it**, a command at a time, so a global option before the
	subcommand is the root's and a value is never read as a word. A multiple option yields each of
	its values, and a value the help writes as an address yields its last segment, which is what
	names the place: ``work/metacortex`` is the workspace ``metacortex``, and ``web/ops`` the
	project ``ops``.
	"""

	# Typed loosely for :func:`_commands`'s reason: Typer's command classes are its own click's.
	node: typing.Any = typer.main.get_command(subroutine.cli.main.app)
	path = "subroutine"
	words = shlex.split(line)[1:]
	context = node.make_context(path, words, resilient_parsing=True)

	while True:
		for parameter, value in context.params.items():
			for one in value if isinstance(value, (list, tuple)) else (value,):
				if isinstance(one, str) and one and not one.startswith("\x00"):
					yield path, parameter, one.rsplit("/", 1)[-1]

		rest = [*getattr(context, "_protected_args", ()), *context.args]

		if not rest or not hasattr(node, "list_commands"):
			return

		child = node.get_command(context, rest[0])

		if child is None:
			return

		node, path = child, f"{path} {rest[0]}"
		context = child.make_context(rest[0], rest[1:], parent=context, resilient_parsing=True)


def _misnamed (
	lines: typing.Iterable[tuple[str, str]],
	named: typing.Mapping[tuple[str, str], frozenset[str]] = NAMED,
	not_named: typing.Mapping[tuple[str, str], str] = NOT_NAMED,
) -> list[str]:
	"""Return each example value outside decision `#3728`'s names, or on a pair nobody classified."""

	faults = []

	for where, line in lines:
		for command, parameter, value in _filled(line):
			allowed = named.get((command, parameter))

			if allowed is not None and value not in allowed:
				faults.append(f"{where}: {line!r} names {value!r} as {parameter}")

			elif allowed is None and parameter in NAMING and (command, parameter) not in not_named:
				faults.append(
					f"{where}: {line!r} fills {parameter} on {command!r}, which neither "
					"register classifies"
				)

	return faults


def test_every_example_names_the_film_s_cast () -> None:
	"""`SR#5541`: every example line, of every command's help and every topic, names a workspace,
	a project and an account from decision `#3728` - the only check that finds a name nobody had
	thought to retire, as ``si``, ``projects``, ``ST``, ``ui`` and ``work`` were."""

	faults = _misnamed(_lines_a_reader_would_type())

	assert not faults, "examples outside the cast:\n  " + "\n  ".join(faults)


def test_no_register_entry_outlives_every_example_that_needed_it () -> None:
	"""Each pair in either register is filled by some example line, or it is stale."""

	filled = {
		(command, parameter)
		for _where, line in _lines_a_reader_would_type()
		for command, parameter, _value in _filled(line)
	}
	stale = sorted({*NAMED, *NOT_NAMED} - filled)

	assert not stale, f"no example fills these any more: {stale}"


def test_the_example_check_finds_a_name_outside_the_cast () -> None:
	"""Fed through its own entry point (`#405`): each shape the review found is refused, a line
	in the cast passes, and an unclassified pair is a question rather than a pass."""

	lines = [
		("a", "subroutine -w work agenda --project web"),
		("b", "subroutine project share secret carrieanne"),
		("c", "subroutine agent create scout --project web --project ui"),
		("d", "subroutine user add si --workspace metacortex"),
		("e", "subroutine use work/metacortex --project web/ops"),
		("f", "subroutine view run my-bugs"),
	]

	assert _misnamed(lines) == [
		"a: 'subroutine -w work agenda --project web' names 'work' as workspace",
		"b: 'subroutine project share secret carrieanne' names 'secret' as key",
		"c: 'subroutine agent create scout --project web --project ui' names 'ui' as project",
		"c: 'subroutine agent create scout --project web --project ui' names 'scout' as name",
		"d: 'subroutine user add si --workspace metacortex' names 'si' as username",
	]
	assert _misnamed(lines[5:], not_named={}) == [
		"f: 'subroutine view run my-bugs' fills key on 'subroutine view run', which neither "
		"register classifies"
	]
