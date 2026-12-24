"""A command asks only where something can answer it - `SR#5153`.

M-16 of the cold review of 2026-10-17, with L-7's bullet that a confirmation asked whether anybody
was there of nothing, decided in `#5097`: **a command asks for what it was not given only when its
input is a terminal, a pipe or a file; with any other input - a socket, `/dev/null`, a closed
input - it refuses at once with the usage, saying what it needed.** A socket is what a bare
command's input is under an agent's shell, and asking there waited for ever.

**And a closed input is no terminal** (`SR#5187`): the three places that asked ``sys.stdin``
itself whether it was one raised, where it was ``None``.
"""

import os
import pathlib
import re
import socket
import subprocess
import sys
import threading
import time
import typing

import alembic.script
import pytest
import typer.testing

import subroutine.cli.main
import subroutine.cli.personal
import subroutine.config
import subroutine.db.migrate
import subroutine.db.session
import test_instances
import test_personal_path

#: The personal path's fresh home and its runner, bound here so pytest finds them as fixtures.
home = test_personal_path.home
run = test_personal_path.run

Run = typing.Callable[..., typer.testing.Result]

#: Asked in a child of its own, so the operating system's standard input is what answers.
ASKED = "import subroutine.cli.personal as p; print(p._somebody_can_answer())"


def _said (result: typer.testing.Result) -> str:
	"""Return what a command printed, as one line, with the frame drawn around an error gone."""

	return " ".join(re.sub(r"[│╭╮╰╯─]", " ", result.output).split())


def _answered (stdin: typing.Any, *, closed: bool = False) -> str:
	"""Return what a child given ``stdin`` says about whether anything can answer it."""

	command = [sys.executable, "-c", ASKED]

	if closed:
		command = ["sh", "-c", 'exec "$0" -c "$1" <&-', sys.executable, ASKED]

	answered = subprocess.run(
		command, stdin=stdin, capture_output=True, text=True, timeout=60, check=False
	)

	assert answered.returncode == 0, answered.stderr

	return answered.stdout.strip()


def test_only_a_terminal_or_an_answer_already_waiting_can_answer (tmp_path: pathlib.Path) -> None:
	"""Asked of the operating system: a terminal can, and input a read would return from at once.

	**A closed input is given no stream at all**, and asking it whether it was a terminal raised.
	**A pipe was asked by its kind alone** (`SR#5303`, M-15 of the cold review of 2026-11-11), so
	one held open and idle waited as long as its writer held it; an ended one is asked, and refused
	where the question meets its end. A socket holding something can answer, as a pipe can.
	"""

	ours, theirs = socket.socketpair()

	try:
		assert _answered(theirs.fileno()) == "False", "a socket, which is an agent's shell"

		ours.sendall(b"42\n")

		assert _answered(theirs.fileno()) == "True", "a socket holding an answer"

	finally:
		ours.close()
		theirs.close()

	idle, holding = os.pipe()

	try:
		assert _answered(idle) == "False", "a pipe held open with nothing in it"

	finally:
		os.close(idle)
		os.close(holding)

	ended, closing = os.pipe()
	os.close(closing)

	try:
		assert _answered(ended) == "True", "a pipe that has ended is asked, and refused there"

	finally:
		os.close(ended)

	assert _answered(subprocess.DEVNULL) == "False"
	assert _answered(subprocess.DEVNULL, closed=True) == "False"

	written = tmp_path / "answer.txt"
	written.write_text("42\n", encoding="utf-8")

	with written.open("rb") as handle:
		assert _answered(handle) == "True"

	reading, writing = os.pipe()
	os.write(writing, b"42\n")
	os.close(writing)

	try:
		assert _answered(reading) == "True"

	finally:
		os.close(reading)

	leader, follower = os.openpty()

	try:
		assert _answered(follower) == "True"

	finally:
		os.close(leader)
		os.close(follower)


@pytest.mark.parametrize(
	"arguments",
	[
		("done",),
		("add",),
		("show",),
		("comment", "1"),
		("defer", "1"),
		("search",),
		("link",),
		("view", "save"),
	],
	ids=lambda arguments: " ".join(arguments),
)
def test_a_question_nothing_can_answer_is_refused_with_the_usage (
	run: Run, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...]
) -> None:
	"""Refused at once, below the command's usage, saying what it needed - where it waited."""

	run("init")
	run("add", "Collect the package from reception")
	monkeypatch.setattr(subroutine.cli.personal, "_somebody_can_answer", lambda: False)

	refused = run(*arguments, expect=2)
	said = _said(refused)

	assert "Usage:" in said, said
	assert subroutine.cli.personal.NOTHING_CAN_ANSWER in said, said


def test_a_piped_answer_is_still_read (run: Run, piped: None) -> None:
	"""``echo 1 | subroutine done`` finishes the first item, as it did before."""

	run("init")
	run("add", "Collect the package from reception")

	assert "Done:" in run("done", input="1\n").output


def test_a_piped_answer_says_which_occurrences_an_edit_is_for (run: Run, piped: None) -> None:
	"""Which occurrences an edit of a repeating item is for was asked only at a terminal, and a
	pipe answers it now, as it answers every other question."""

	run("init")
	run("add", "Stand-up", "--repeat", "every tuesday")
	run("update", "2", "--title", "Morning stand-up", input="e\n")

	assert "Morning stand-up" in run("show", "1").output, "the piped answer was not taken"


def test_a_confirmation_nothing_can_answer_is_refused_naming_yes (
	run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""A rename asks before it goes on, and with nothing to answer it is refused, unchanged."""

	run("init", "--workspace", "metacortex")
	monkeypatch.setattr(subroutine.cli.personal, "_somebody_can_answer", lambda: False)

	refused = run("workspace", "rename", "metacortex", "nebuchadnezzar", expect=2)

	assert subroutine.cli.personal.NOTHING_CAN_CONFIRM in _said(refused), refused.output
	assert "metacortex" in run("workspace", "list").output

	run("workspace", "rename", "metacortex", "nebuchadnezzar", "--yes")


def test_a_token_is_read_only_from_a_pipe_or_a_file (
	run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""``connections add`` read a line from whatever its input was, and a socket never ends one."""

	run("init")
	monkeypatch.setattr(subroutine.cli.personal, "_a_terminal_is_attached", lambda: False)
	monkeypatch.setattr(subroutine.cli.personal, "_something_was_piped", lambda: False)

	refused = run(
		# On this machine, so the code before, which read the line and went on, sends it nowhere.
		"connections", "add", "work", "--url", "https://127.0.0.1:9", input="sr_x\n", expect=1
	)

	assert "Nothing was piped in, so there is no token for 'work'." in refused.output


def test_a_protected_instance_is_not_answered_by_a_pipe (run: Run, piped: None) -> None:
	"""**The one exception** (decision `#5097`, M-16): a protected instance's question is put only
	at a terminal, so nothing unattended replaces that database on a piped ``y``."""

	run("init", "--workspace", "Real")
	run("add", "Collect the package from reception")
	name = test_instances._backup_name(run("db", "backup").output)

	with subroutine.config.config_file_path().open("a", encoding="utf-8") as handle:
		handle.write("\nprotected = true\n")

	run("add", "Feed the cat")
	refused = run("db", "restore", name, "--recover", input="y\n", expect=1)

	assert "is marked protected and this is not an interactive terminal" in _said(refused)
	assert "Feed the cat" in run("list").output, "a piped answer replaced a protected instance"


def test_a_restore_that_could_not_be_asked_about_its_upgrade_is_refused_before_it_begins (
	run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""A backup on an older schema is offered an upgrade once restored, so where nothing could
	answer that, the restore is refused before anything is replaced (decision `#5097`, M-16)."""

	run("init")
	run("add", "Collect the package from reception")
	url = subroutine.config.load_settings().database_url
	head = subroutine.db.migrate.head_revision()

	assert head is not None

	script = alembic.script.ScriptDirectory.from_config(subroutine.db.migrate.build_config(url))
	earlier = script.get_revision(head).down_revision

	assert isinstance(earlier, str), earlier

	subroutine.db.migrate.stamp(url, earlier)

	try:
		taken = run("db", "backup")

	finally:
		subroutine.db.migrate.stamp(url, head)

	name = test_instances._backup_name(taken.output)
	run("add", "Feed the cat")
	monkeypatch.setattr(subroutine.cli.personal, "_somebody_can_answer", lambda: False)

	refused = run("db", "restore", name, "--recover", expect=2)

	assert subroutine.cli.main.UPGRADE_THE_RESTORED in _said(refused), refused.output
	assert subroutine.cli.personal.NOTHING_CAN_CONFIRM in _said(refused), refused.output
	assert "Feed the cat" in run("list").output, "the restore went ahead"


@pytest.mark.parametrize(
	("answered", "upgraded"),
	[("", None), ("\n", True), ("n\n", False)],
	ids=["an empty pipe", "a blank line", "no"],
)
def test_a_restore_asks_about_its_upgrade_before_it_replaces_anything (
	run: Run, piped: None, answered: str, upgraded: bool | None
) -> None:
	"""`SR#5330`, L-3 of the cold review of 2026-11-11: the question came after the restore.

	An empty pipe passed the check that something could answer, and the question, put once the
	backup was restored, ended in *Aborted.*, the database left behind its schema. **Asked before
	anything is replaced**: an empty pipe is refused with nothing restored, a blank line takes the
	default and restores and upgrades, and *n* restores without upgrading.
	"""

	run("init")
	run("add", "Collect the package from reception")
	url = subroutine.config.load_settings().database_url
	head = subroutine.db.migrate.head_revision()

	assert head is not None

	script = alembic.script.ScriptDirectory.from_config(subroutine.db.migrate.build_config(url))
	earlier = script.get_revision(head).down_revision

	assert isinstance(earlier, str), earlier

	subroutine.db.migrate.stamp(url, earlier)

	try:
		name = test_instances._backup_name(run("db", "backup").output)

	finally:
		subroutine.db.migrate.stamp(url, head)

	run("add", "Feed the cat")
	said = run(
		"db", "restore", name, "--recover", input=answered, expect=2 if upgraded is None else 0
	)

	if upgraded is None:
		assert subroutine.cli.personal.NOTHING_CAN_CONFIRM in _said(said), said.output
		assert "Restored" not in said.output, said.output
		assert "Feed the cat" in run("list").output, "the restore went ahead"

		return

	assert "Restored" in said.output, said.output
	assert ("Schema is at" in said.output) is upgraded, said.output
	engine = subroutine.db.session.create_engine(url)

	try:
		assert subroutine.db.migrate.current_revision(engine) == (head if upgraded else earlier)

	finally:
		engine.dispose()


class _Closed:
	"""``sys``, as a program started with its standard input closed has it: ``None`` - `SR#5187`.

	**Patched over each module's own ``sys``**, because ``CliRunner`` replaces ``sys.stdin`` for an
	invocation (``test_personal_path._NoInput`` says so), and over both modules that ask, so the
	code before this is driven into the crash rather than past it.
	"""

	stdin = None

	def __getattr__ (self, name: str) -> typing.Any:
		"""Defer to the real module for everything except standard input."""

		return getattr(sys, name)


def _close_the_input (monkeypatch: pytest.MonkeyPatch) -> None:
	"""Give every command from here on the standard input of a program started with it closed."""

	for module in (subroutine.cli.main, subroutine.cli.personal):
		monkeypatch.setattr(module, "sys", _Closed())


def test_a_document_edit_naming_nothing_with_its_input_closed_says_so (
	run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5187`: ``doc edit`` with nothing named asked a closed input whether it was a terminal."""

	run("init")
	run("doc", "create", "Plan B", "--body", "The original text.")
	_close_the_input(monkeypatch)

	refused = run("doc", "edit", "1", expect=1)

	assert "Nothing was named, so there is nothing to change." in _said(refused), refused.output
	assert "The original text." in run("show", "1").output


def test_a_protected_restore_with_its_input_closed_is_refused (
	run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5187`: a protected instance's question, put only at a terminal, asked a closed input."""

	run("init", "--workspace", "Real")
	name = test_instances._backup_name(run("db", "backup").output)

	with subroutine.config.config_file_path().open("a", encoding="utf-8") as handle:
		handle.write("\nprotected = true\n")

	run("add", "Feed the cat")
	_close_the_input(monkeypatch)

	refused = run("db", "restore", name, "--recover", expect=1)

	assert "is marked protected and this is not an interactive terminal" in _said(refused)
	assert "Feed the cat" in run("list").output, "a protected instance was replaced"


def test_destroying_a_protected_profile_with_its_input_closed_is_refused (
	run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5187`: and the same question before a protected profile is destroyed."""

	run("--profile", "scratch", "init", "--workspace", "Scratch")
	monkeypatch.delenv(subroutine.config.PROFILE_VARIABLE, raising=False)

	configuration = subroutine.config.profile_directories("scratch")[0] / "config.toml"

	with configuration.open("a", encoding="utf-8") as handle:
		handle.write("\nprotected = true\n")

	_close_the_input(monkeypatch)

	refused = run("profile", "destroy", "scratch", "--confirm", "scratch", expect=1)

	assert "is marked protected and this is not an interactive terminal" in _said(refused)
	assert "scratch" in subroutine.config.profile_names()


#: A ``-`` at each kind of place that takes one, all read through the one function the walk in
#: ``test_personal_path`` holds every prose argument to: ``#1`` is a task and ``#2`` a document.
HYPHENS = [
	("doc", "create", "Plan C", "--body", "-"),
	("doc", "edit", "2", "--body", "-"),
	("comment", "1", "-"),
	("add", "Fix the boiler", "--description", "-"),
	("update", "1", "--description", "-"),
	("project", "create", "home", "Home", "--description", "-"),
	("defer", "1", "monday", "--because", "-"),
]


@pytest.mark.parametrize("arguments", HYPHENS, ids=lambda arguments: " ".join(arguments))
def test_a_hyphen_with_nothing_piped_is_refused_at_once (
	run: Run, arguments: tuple[str, ...]
) -> None:
	"""`SR#5188`, decision `#4150`: ``-`` reads only what is handed over, a pipe or a file.

	The stream ``CliRunner`` puts in place of standard input is neither, as a socket, ``/dev/null``
	and a terminal are not, so what it holds is never read.
	"""

	run("init")
	run("add", "Collect the package from reception")
	run("doc", "create", "Plan B", "--body", "The original text.")

	refused = run(*arguments, input="Never read.\n", expect=1)

	assert "means read what is piped in, and nothing is." in _said(refused), refused.output
	assert "Never read." not in run("show", "1").output + run("show", "2").output


def test_a_hyphen_whose_input_is_a_socket_is_refused_rather_than_waiting (run: Run) -> None:
	"""`SR#5188`, driven as it was met: ``--body -`` under a socket whose other end stays open, as
	an agent's shell holds it, read until the end that never came."""

	run("init")
	ours, theirs = socket.socketpair()

	try:
		refused = subprocess.run(
			[sys.executable, "-m", "subroutine", "doc", "create", "Plan C", "--body", "-"],
			stdin=theirs.fileno(), capture_output=True, text=True, timeout=30, check=False,
		)

	finally:
		ours.close()
		theirs.close()

	said = " ".join((refused.stdout + refused.stderr).split())

	assert refused.returncode == 1, said
	assert "'--body -' means read what is piped in, and nothing is." in said, said
	assert "Plan C" not in run("list").output


def _ran (stdin: typing.Any, *arguments: str) -> subprocess.CompletedProcess[str]:
	"""Run the program in a process of its own, given ``stdin``, and return how it ended."""

	return subprocess.run(
		[sys.executable, "-m", "subroutine", *arguments],
		stdin=stdin, capture_output=True, text=True, timeout=60, check=False,
	)


def _both (ran: subprocess.CompletedProcess[str]) -> str:
	"""Return what a process printed, on either stream, as one line without a frame."""

	return " ".join(re.sub(r"[│╭╮╰╯─]", " ", ran.stdout + ran.stderr).split())


def _started () -> float:
	"""Return how long the program takes to start and stop here, asked for its version."""

	began = time.monotonic()
	_ran(subprocess.DEVNULL, "--version")

	return time.monotonic() - began


class _Late:
	"""A writer slower than the program: it writes into a pipe ``seconds`` after it starts."""

	def __init__ (self, writing: int, what: bytes, seconds: float) -> None:
		"""Start waiting to write ``what`` to the descriptor ``writing``, then close it."""

		self.writing = writing
		self.written = False
		self.stopped = threading.Event()
		self.thread = threading.Thread(target=self._write, args=(what, seconds))
		self.thread.start()

	def _write (self, what: bytes, seconds: float) -> None:
		"""Wait, then write and close, unless stopped first."""

		if self.stopped.wait(seconds):
			return

		os.write(self.writing, what)
		self.written = True

	def stop (self) -> bool:
		"""Stop waiting if it still is, close the pipe's writing end, and say whether it wrote."""

		self.stopped.set()
		self.thread.join()
		os.close(self.writing)

		return self.written


def _a_stand_up (run: Run) -> None:
	"""Make an instance whose #2 is an occurrence of a weekly stand-up, in metacortex."""

	run("init", "--workspace", "metacortex")
	run("add", "Stand-up", "--repeat", "every tuesday")


#: Each question, as a pipe held open and idle meets it, and the sentence it is refused in.
IDLE = [
	(("done",), 2, subroutine.cli.personal.NOTHING_CAN_ANSWER),
	(("update", "2", "--title", "Morning stand-up"), 1, subroutine.cli.personal.NOBODY_TO_ASK),
	(
		("workspace", "rename", "metacortex", "nebuchadnezzar"),
		2,
		subroutine.cli.personal.NOTHING_CAN_CONFIRM,
	),
]

#: What a token that is never handed in is refused with.
NO_TOKEN = "Nothing was piped in, so there is no token for 'work'."

#: A token shaped as the program issues them, which no instance holds.
TOKEN = b"sr_0123abcd_notarealsecretatall\n"


@pytest.mark.parametrize(
	("arguments", "status", "said"), IDLE, ids=[" ".join(one[0][:2]) for one in IDLE]
)
def test_a_question_on_a_pipe_held_open_and_idle_is_refused_at_once (
	run: Run, arguments: tuple[str, ...], status: int, said: str
) -> None:
	"""`SR#5303`: a harness's ``stdin=PIPE``, held open without writing, waited for ever.

	**Refused at once** (`SR#5517`, NEW-A-2 of the verification of the cold review of
	2026-11-30): a bounded wait for an answer passed every assertion here but the time it took, and
	reversed what decision `#5285` chose. So the refusal is timed against the program's own start.
	"""

	_a_stand_up(run)
	started = _started()
	idle, holding = os.pipe()

	try:
		began = time.monotonic()
		ran = _ran(idle, *arguments)
		took = time.monotonic() - began

	finally:
		os.close(idle)
		os.close(holding)

	assert ran.returncode == status, _both(ran)
	assert took < started + subroutine.cli.personal.STALL_SECONDS / 2, (took, started)
	assert said in _both(ran), _both(ran)
	assert subroutine.cli.personal.STOPPED_ARRIVING not in _both(ran), "it waited for more"
	assert "Morning stand-up" not in run("list").output
	assert "metacortex" in run("workspace", "list").output


@pytest.mark.parametrize(
	("arguments", "piped", "said"),
	[
		(("done",), b"", subroutine.cli.personal.NOTHING_CAN_ANSWER),
		(("add",), b"", subroutine.cli.personal.NOTHING_CAN_ANSWER),
		(
			("update", "2", "--description", "-"),
			b"new words",
			subroutine.cli.personal.NOBODY_TO_ASK,
		),
	],
	ids=["done", "add", "a description read to its end"],
)
def test_an_input_that_ends_before_an_answer_is_refused_naming_what_answers_it (
	run: Run, arguments: tuple[str, ...], piped: bytes, said: str
) -> None:
	"""`SR#5303`: each ended in a bare *Aborted.*, naming nothing to give."""

	_a_stand_up(run)
	ended, closing = os.pipe()
	os.write(closing, piped)
	os.close(closing)

	try:
		ran = _ran(ended, *arguments)

	finally:
		os.close(ended)

	assert ran.returncode != 0, _both(ran)
	assert said in _both(ran), _both(ran)
	assert _both(ran) != "Aborted!" and "Aborted" not in _both(ran), _both(ran)


def test_an_answer_waiting_in_a_pipe_held_open_is_read (run: Run) -> None:
	"""`SR#5303`: a harness that writes its answer and holds the pipe open is answered."""

	run("init")
	run("add", "Collect the package from reception")
	reading, writing = os.pipe()
	os.write(writing, b"1\n")

	try:
		ran = _ran(reading, "done")

	finally:
		os.close(reading)
		os.close(writing)

	assert ran.returncode == 0, _both(ran)
	assert "Done:" in _both(ran), _both(ran)


def test_answers_waiting_together_answer_each_question_in_turn (run: Run) -> None:
	"""`SR#5303`: the first question reads every answer in, so the next is asked what was read."""

	run("init")
	run("add", "Order the new phones")
	run("add", "Hand out the new phones")
	reading, writing = os.pipe()
	os.write(writing, b"blocks\n1\n2\n")

	try:
		ran = _ran(reading, "link")

	finally:
		os.close(reading)
		os.close(writing)

	assert ran.returncode == 0, _both(ran)
	assert "#2" in run("show", "1").output, run("show", "1").output


def test_an_answer_that_stops_arriving_without_ending_is_refused (run: Run) -> None:
	"""`SR#5303`, decision `#5285`: an answer begun and never finished waited for ever."""

	_a_stand_up(run)
	reading, writing = os.pipe()
	os.write(writing, b"e")

	try:
		ran = _ran(reading, "update", "2", "--title", "Morning stand-up")

	finally:
		os.close(reading)
		os.close(writing)

	assert ran.returncode == 1, _both(ran)
	assert subroutine.cli.personal.STOPPED_ARRIVING in _both(ran), _both(ran)
	assert subroutine.cli.personal.NOBODY_TO_ASK in _both(ran), _both(ran)
	assert "Morning stand-up" not in run("list").output


def test_a_hyphen_reads_a_socket_holding_text (run: Run) -> None:
	"""`SR#5303`: a Node program hands its child a socket, and the text in it was refused."""

	run("init")
	ours, theirs = socket.socketpair()

	try:
		ours.sendall(b"Notes from a socket\r\nand a second line")
		ours.shutdown(socket.SHUT_WR)
		ran = _ran(theirs.fileno(), "add", "Check the socket", "--description", "-")

	finally:
		ours.close()
		theirs.close()

	shown = run("show", "1").output

	assert ran.returncode == 0, _both(ran)
	assert "Notes from a socket" in shown and "and a second line" in shown, shown
	assert "\r" not in shown, "its line endings were not read as text mode reads them"


def test_a_hyphen_reading_a_socket_that_stops_without_ending_is_refused (run: Run) -> None:
	"""`SR#5303`, decision `#5285`: refused, and none of what arrived is used."""

	run("init")
	ours, theirs = socket.socketpair()

	try:
		ours.sendall(b"Notes from a socket")
		ran = _ran(theirs.fileno(), "add", "Check the socket", "--description", "-")

	finally:
		ours.close()
		theirs.close()

	assert ran.returncode == 1, _both(ran)
	assert (
		"The text handed in for '--description -' "
		f"{subroutine.cli.personal.STOPPED_ARRIVING}, so none of it was used."
		in _both(ran)
	), _both(ran)
	assert "Check the socket" not in run("list").output


def test_a_token_from_a_writer_slower_than_the_program_is_read (run: Run) -> None:
	"""`SR#5517`, M-1 of the cold review of 2026-11-30: ``pass show work |`` is slower than the
	program's start while gpg asks for a passphrase, and its token was refused as never piped in.

	Decision `#5515`: a pipe is waited for however slow its writer, as ``-`` waits for text. Once
	read, the token goes on to reach the instance, which nothing listens for here.
	"""

	run("init")
	reading, writing = os.pipe()
	late = _Late(writing, TOKEN, _started() + 2)

	try:
		ran = _ran(reading, "connections", "add", "work", "--url", "https://127.0.0.1:9")

	finally:
		wrote = late.stop()
		os.close(reading)

	assert wrote, f"it ended before the token was written: {_both(ran)}"
	assert NO_TOKEN not in _both(ran), _both(ran)
	assert "work could not be reached at https://127.0.0.1:9" in _both(ran), _both(ran)


def test_a_token_on_an_idle_socket_is_refused_at_once (run: Run) -> None:
	"""`SR#5517`: only a pipe or a file is waited for. A socket, which is an agent's shell, keeps
	the rule for a question, and is read only where something is already waiting in it."""

	run("init")
	started = _started()
	ours, theirs = socket.socketpair()

	try:
		began = time.monotonic()
		ran = _ran(theirs.fileno(), "connections", "add", "work", "--url", "https://127.0.0.1:9")
		took = time.monotonic() - began

	finally:
		ours.close()
		theirs.close()

	assert ran.returncode == 1, _both(ran)
	assert NO_TOKEN in _both(ran), _both(ran)
	assert took < started + subroutine.cli.personal.STALL_SECONDS / 2, (took, started)


def test_an_answer_slower_than_the_question_is_refused_naming_what_answers_it (run: Run) -> None:
	"""Decision `#5285`'s accepted cost, driven (`SR#5517`, NEW-A-2 of the verification of the
	cold review of 2026-11-30): an answer written after the question is asked is refused, so a
	pipe-fed shell's next command is never taken for one. A wait for it, the review's remedy for
	M-1 put where every question would meet it, passed every other test in this file."""

	run("init")
	run("add", "Collect the package from reception")
	reading, writing = os.pipe()
	late = _Late(writing, b"1\n", _started() + 2)

	try:
		ran = _ran(reading, "done")

	finally:
		wrote = late.stop()
		os.close(reading)

	assert not wrote, f"it waited for the answer: {_both(ran)}"
	assert ran.returncode == 2, _both(ran)
	assert subroutine.cli.personal.NOTHING_CAN_ANSWER in _both(ran), _both(ran)
	assert "Collect the package from reception" in run("list").output


def _scripted (tmp_path: pathlib.Path, lines: list[str], *, piped: bool) -> str:
	"""Run ``lines`` as a script a shell reads from standard input, and return what it printed.

	Piped, as ``cat script | bash``, or as a file, as ``bash < script``. ``SUBROUTINE`` in a line is
	this program, run as the test's own interpreter runs it.
	"""

	program = f"{sys.executable} -m subroutine"
	script = tmp_path / "script.sh"
	script.write_text("".join(line.replace("SUBROUTINE", program) + "\n" for line in lines))
	command = f"cat {script} | bash" if piped else f"bash < {script}"
	ran = subprocess.run(
		["sh", "-c", command],
		stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False,
	)

	return ran.stdout + ran.stderr


@pytest.mark.parametrize("piped", [True, False], ids=["cat script | bash", "bash < script"])
def test_a_question_in_a_script_takes_one_line_and_the_script_goes_on (
	run: Run, tmp_path: pathlib.Path, piped: bool
) -> None:
	"""`SR#5522`, decision `#5515` (NEW-A-1 of the verification of the cold review of
	2026-11-30): the question took the script's next line as its answer and read the lines after
	it into a buffer of its own, so they never ran. One line is taken now, and the rest run."""

	run("init")
	run("add", "Collect the package from reception")
	said = _scripted(
		tmp_path, ["SUBROUTINE done", "echo second", "echo third", "echo fourth"], piped=piped
	)

	assert "third" in said and "fourth" in said, said
	assert "second" not in said.replace("echo second", ""), "the line taken ran as well"
	assert "Collect the package from reception" in run("list").output


@pytest.mark.parametrize("piped", [True, False], ids=["cat script | bash", "bash < script"])
def test_a_number_on_the_next_line_answers_and_the_line_after_it_runs (
	run: Run, tmp_path: pathlib.Path, piped: bool
) -> None:
	"""`SR#5522`: the line already waiting is taken as the answer, which decision `#5285` keeps
	for ``echo 42 | subroutine done``, and the script goes on after it."""

	run("init")
	run("add", "Collect the package from reception")
	said = _scripted(tmp_path, ["SUBROUTINE done", "1", "echo after"], piped=piped)

	assert "after" in said, said
	assert "Collect the package from reception" not in run("list").output, said


#: The two questions that offer a choice, as a command in a script asks each, and what answers it.
CHOICES = [
	(["workspace", "delete", "personal"], "pass --yes to go on"),
	(["update", "2", "--title", "'Morning stand-up'"], subroutine.cli.personal.NOBODY_TO_ASK),
]


@pytest.mark.parametrize("piped", [True, False], ids=["cat script | bash", "bash < script"])
@pytest.mark.parametrize(("command", "named"), CHOICES, ids=["yes or no", "which occurrences"])
def test_a_choice_in_a_script_is_refused_at_the_first_line_that_is_not_one (
	run: Run, tmp_path: pathlib.Path, piped: bool, command: list[str], named: str
) -> None:
	"""`SR#5956`, M-1 of the cold review of 2026-12-23: a question with a choice of answers read
	line after line until one of them was one, so a script lost every command after it.

	Decision `#5515`: one line is taken and no more. The line taken is refused naming the option
	that settles the question, and is not printed, since a script's line may hold a secret.
	"""

	_a_stand_up(run)
	run("workspace", "create", "personal", "Personal")
	said = _scripted(
		tmp_path,
		[f"SUBROUTINE {' '.join(command)}", "echo second", "echo third", "echo fourth"],
		piped=piped,
	)

	assert "third" in said and "fourth" in said, said
	assert "second" not in said, "the line taken ran as well, or was printed"
	assert named in " ".join(said.replace("│", " ").split()), said
	assert "personal" in run("workspace", "list").output, "it was deleted"
	assert "Morning stand-up" not in run("list").output, "it was renamed"


def test_a_script_line_taken_for_a_token_is_never_sent (run: Run, tmp_path: pathlib.Path) -> None:
	"""`SR#5522`: ``connections add`` with no pipe of its own, in a script fed to a shell, took the
	script's next line as the token and sent it to the instance as a credential. It is not shaped
	as one, so it is refused before any request, and the script goes on."""

	run("init")
	said = _scripted(
		tmp_path,
		["SUBROUTINE connections add work --url https://127.0.0.1:9", "echo kept", "echo after"],
		piped=True,
	)

	assert "What was handed in for 'work' is not a token, so it was not sent anywhere." in said
	assert "could not be reached" not in said, said
	assert "after" in said, said
	assert "connections.work" not in _configured(), said


def _configured () -> str:
	"""Return what this test's configuration file says, or nothing where there is none."""

	path = subroutine.config.config_file_path()

	return path.read_text() if path.exists() else ""
