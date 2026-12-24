"""Connections through the CLI, end to end — docs/design.md §13.7, §12.3a and §12.4.

Two installations in two temporary XDG homes, one of them served over a real socket and
reached by the other as a remote connection. That is more machinery than a unit test wants,
and it is the only arrangement that can answer the questions this file exists to ask: does a
merged agenda name a remote task in a form you can type back, does a write land on the right
instance, and does a server going away leave a person able to see their own list.

The parts that need no server — the bind refusal and issuing a token — are here too, because
they are the same command surface.
"""

import contextlib
import datetime
import errno
import io
import json
import os
import pathlib
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import tomllib
import typing
import uuid
import zoneinfo

import click
import httpx
import pytest
import sqlalchemy
import typer.main
import typer.testing
import uvicorn.config

import instance_templates
import subroutine
import subroutine.api.app
import subroutine.api.schema
import subroutine.auth
import subroutine.claude_code
import subroutine.cli.main
import subroutine.cli.output
import subroutine.cli.personal
import subroutine.clients.http
import subroutine.clients.local
import subroutine.config
import subroutine.connections
import subroutine.credentials
import subroutine.db.migrate
import subroutine.db.models.system
import subroutine.db.session
import subroutine.db.types
import subroutine.directory
import subroutine.domain.authentication
import subroutine.domain.profiles
import subroutine.domain.tokens
import subroutine.errors
import subroutine.installations
import subroutine.mcp.relay
import subroutine.releases
import subroutine.views
import test_directory

#: The zone every instance in this file is created in, named once because a test that asks
#: what day it is has to ask *this* clock rather than the machine's (`#233`). Deliberately
#: not UTC: a zone that is offset from the runner's is what makes a whole-day expiry mean
#: something to assert.
INSTANCE_ZONE = "Europe/London"


#: How long to wait for a freshly started server before giving up on it.
STARTUP_TIMEOUT_SECONDS = 20.0

#: How many ports to try before deciding the machine, rather than a race, is the problem.
PORT_ATTEMPTS = 5

#: What a server prints when something else bound the port between choosing it and starting:
#: ``serve``'s own refusal (`SR#3911`), or uvicorn's where the port went in the moment after it
#: asked. Matched on the words rather than the number, which is errno 98 here and 48 on macOS.
PORT_TAKEN = "already in use"


@pytest.fixture
def home (tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
	"""Point every XDG directory at a fresh temporary home, with nothing inherited."""

	root = tmp_path / "here"

	for variable in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
		monkeypatch.setenv(variable, str(root / variable.lower()))

	for name in list(os.environ):
		if name.startswith(("SUBROUTINE_TOKEN", "SUBROUTINE_WORKSPACE", "SUBROUTINE_CONNECTION")):
			monkeypatch.delenv(name, raising=False)

	monkeypatch.setenv("SUBROUTINE_DEFAULT_TIMEZONE", INSTANCE_ZONE)

	return root


@pytest.fixture
def run (
	home: pathlib.Path, instances: instance_templates.Store
) -> typing.Callable[..., typer.testing.Result]:
	"""Return a runner for the real CLI, failing loudly on an unexpected exit code.

	**A plain ``init`` is copied in rather than run** (`SR#1830`). This file calls it 77 times to
	arrange an instance, at 456 ms against 0.5 ms to copy one, and every other command still runs
	for real against the tree that arrives. ``tests/instance_templates.py`` carries what makes
	that safe.

	**The second installation is untouched by it**, and that is what keeps the two distinct:
	:func:`served` copies one built by ``init`` in a *subprocess* with an environment of its own,
	so it never reaches this fixture, and gives each copy an ``instance.id`` nothing else shares.
	"""

	runner = typer.testing.CliRunner()

	def invoke (
		*arguments: str, expect: int = 0, input: str | None = None
	) -> typer.testing.Result:
		"""Run one command and check how it ended."""

		result = runner.invoke(subroutine.cli.main.app, list(arguments), input=input)

		assert result.exit_code == expect, (
			f"'subroutine {' '.join(arguments)}' exited {result.exit_code}\n"
			f"{result.output}\n{result.exception!r}"
		)

		return result

	return instance_templates.caching(instances, invoke)


def declare (home: pathlib.Path, text: str) -> None:
	"""Append to the configuration file."""

	where = home / "xdg_config_home" / "subroutine"
	where.mkdir(parents=True, exist_ok=True)

	with (where / "config.toml").open("a", encoding="utf-8") as handle:
		handle.write(text)


#: The first message an agent's client sends, as one line of standard input.
INITIALIZE = '{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}\n'


def answered (result: typer.testing.Result) -> list[dict[str, typing.Any]]:
	"""Return the JSON-RPC answers ``subroutine mcp`` wrote, one per line."""

	return [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]


def free_port () -> int:
	"""Return a port that was free a moment ago.

	Bound and released rather than picked from a range: a hard-coded port makes a test that
	fails when somebody happens to be running something, which is the worst kind of failure to
	debug because it is about the machine and not the code.

	It is free *a moment ago* and not now, and that is not fixable here — a subprocess binds
	its own socket, so this one has to be released before ``serve`` starts, and the suite runs
	across workers all doing the same thing. Whoever hands the port to a server retries;
	whoever wants an address that refuses uses ``refusing`` below, which keeps the socket.
	"""

	with socket.socket() as probe:
		probe.bind(("127.0.0.1", 0))

		return int(probe.getsockname()[1])


@contextlib.contextmanager
def refusing () -> typing.Iterator[str]:
	"""Yield an address that is refused, and hold it so nothing can start answering there.

	Bound without listening: connecting is refused immediately, which is what a test about an
	unreachable connection wants, and the port cannot be taken while it is held. Choosing one
	and releasing it would leave a test asserting that a connection *cannot* be reached while
	another worker's server was free to bind exactly that port.
	"""

	with socket.socket() as held:
		held.bind(("127.0.0.1", 0))

		yield f"http://127.0.0.1:{held.getsockname()[1]}"


class Remote(typing.NamedTuple):
	"""Another installation, served over a socket."""

	url: str
	token: str
	home: pathlib.Path


class _Template(typing.NamedTuple):
	"""A second installation built once per worker, and the token issued on it."""

	root: pathlib.Path
	token: str


#: The second installation each worker has built, by the temporary root it was built under
#: (`SR#2065`). Keyed rather than one slot, so a copy can never come from another run's tree.
_TEMPLATES: dict[pathlib.Path, _Template] = {}


@contextlib.contextmanager
def served (tmp_path: pathlib.Path, *, name: str = "there") -> typing.Iterator[Remote]:
	"""Set up a second installation, put a task in it, and serve it.

	A real subprocess and a real socket. The in-process ASGI transport is enough for
	``tests/test_transport_equivalence.py``, which is comparing two clients; it is not enough
	here, where the questions are about ``subroutine serve`` and about what happens when a
	server is not there.

	**Copied rather than built, then given an identity of its own** (`SR#2065`). The installation
	is built once per worker by :func:`_second_installation`, exactly as this used to build it for
	every test, and copied in here: three interpreter starts saved per test, about fifty times a
	run. What a fresh ``init`` gave each test for free was an ``instance.id`` nothing else shares,
	so :func:`_its_own_instance` gives the copy one. ``name`` lets one test serve two.
	"""

	template = _second_installation(tmp_path.parent)
	root = tmp_path / name

	shutil.copytree(template.root, root)
	_its_own_instance(root)

	with serving(_environment_at(root)) as url:
		yield Remote(url=url, token=template.token, home=root)


def _environment_at (root: pathlib.Path) -> dict[str, str]:
	"""Return the environment an installation whose files are under ``root`` runs in."""

	environment = {
		**os.environ,
		"XDG_CONFIG_HOME": str(root / "config"),
		"XDG_DATA_HOME": str(root / "data"),
		"XDG_STATE_HOME": str(root / "state"),
		"SUBROUTINE_DEFAULT_TIMEZONE": INSTANCE_ZONE,
	}

	for name in list(environment):
		if name.startswith(("SUBROUTINE_TOKEN", "SUBROUTINE_WORKSPACE", "SUBROUTINE_CONNECTION")):
			del environment[name]

	return environment


def _second_installation (under: pathlib.Path) -> _Template:
	"""Return the second installation this worker copies, building it the first time (`SR#2065`).

	**Built as it always was**, by ``init``, ``add`` and ``token create`` in a subprocess with an
	environment of its own, so what is copied is a real installation rather than one assembled
	here. Only how often changed: every test that served one paid three interpreter starts for
	it, which was most of this file's setup time.
	"""

	if under in _TEMPLATES:
		return _TEMPLATES[under]

	root = under / "second-installation"
	environment = _environment_at(root)

	def there (*arguments: str) -> str:
		"""Run the CLI against the installation being built."""

		done = subprocess.run(
			[sys.executable, "-m", "subroutine", *arguments],
			env=environment,
			capture_output=True,
			text=True,
			check=False,
		)

		assert done.returncode == 0, f"{' '.join(arguments)}\n{done.stdout}\n{done.stderr}"

		return done.stdout

	there("init", "--workspace", "Acme")
	there("add", "Fix the deploy script by friday")

	issued = there("token", "create", "--title", "For the test")
	token = next(
		word for word in issued.split() if word.startswith("sr_")
	)

	_TEMPLATES[under] = _Template(root=root, token=token)

	return _TEMPLATES[under]


def _its_own_instance (root: pathlib.Path) -> None:
	"""Give a copied installation an ``instance.id`` nothing else shares (`SR#2065`).

	**The id is what makes it a second instance.** Every copy of one template carries the
	template's, so two served in one test would trip ``fanout.refuse_duplicate_instances`` - or,
	worse, not trip it and be merged as one - which is what the tests here keep apart. Rewritten
	through the model, so the new value is stored as the program stores one.
	"""

	database = root / "data" / "subroutine" / "subroutine.db"

	assert database.is_file(), f"the copied installation has no database at {database}"

	engine = sqlalchemy.create_engine(f"sqlite:///{database}")

	try:
		with engine.begin() as connection:
			changed = connection.execute(
				sqlalchemy.update(subroutine.db.models.system.Instance).values(
					id=subroutine.db.types.new_uuid()
				)
			).rowcount

	finally:
		engine.dispose()

	assert changed == 1, f"rewrote {changed} instance rows in {database}, where there is one"


def _stored_instance (root: pathlib.Path) -> str:
	"""Return the ``instance.id`` an installation's own database holds, as the API renders it."""

	engine = sqlalchemy.create_engine(f"sqlite:///{root / 'data' / 'subroutine' / 'subroutine.db'}")

	try:
		with engine.connect() as connection:
			stored = connection.execute(
				sqlalchemy.select(subroutine.db.models.system.Instance.id)
			).scalar_one()

	finally:
		engine.dispose()

	return str(stored)


def _served_instance (remote: Remote) -> str:
	"""Return the instance a served installation says it is."""

	said = httpx.get(
		f"{remote.url}/v1/meta",
		headers={"Authorization": f"Bearer {remote.token}"},
		timeout=STARTUP_TIMEOUT_SECONDS,
	)
	said.raise_for_status()

	return str(said.json()["instance"]["id"])


def test_each_second_installation_is_an_instance_of_its_own (tmp_path: pathlib.Path) -> None:
	"""`SR#2065`: copies of one built installation are still separate instances.

	**The property the copy has to keep**, and the one a fresh ``init`` gave each test for free.
	Two copies served in one test and the template they came from must be three instances, or
	every test here about two connections is quietly asking about one. Each copy is asked over
	the API, which is where a client learns what it is talking to.
	"""

	with served(tmp_path, name="one") as one, served(tmp_path, name="other") as other:
		served_as = [_served_instance(one), _served_instance(other)]

	template = _stored_instance(_TEMPLATES[tmp_path.parent].root)

	assert served_as == [_stored_instance(one.home), _stored_instance(other.home)], (
		"a copy serves an instance other than the one its own database holds"
	)
	assert len({*served_as, template}) == 3, (
		f"two copies and their template name {len({*served_as, template})} instances: "
		f"{served_as} from {template}"
	)


@contextlib.contextmanager
def serving (environment: dict[str, str]) -> typing.Iterator[str]:
	"""Serve an installation on a port nothing else took, and stop it afterwards.

	Retried rather than prevented: the gap between choosing a port and the server binding it
	belongs to the whole machine, and cannot be closed from here — see ``free_port``. Losing
	that race is a normal event under parallel workers and reads, unhandled, as the server
	having failed to start.
	"""

	for _attempt in range(PORT_ATTEMPTS):
		port = free_port()

		server = subprocess.Popen(
			[sys.executable, "-m", "subroutine", "serve", "--port", str(port)],
			env=environment,
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			text=True,
		)
		url = f"http://127.0.0.1:{port}"

		said = _await(server, url)

		if said is None:
			try:
				_warm(url)

				yield url

			finally:
				_stop(server)

			return

		if PORT_TAKEN not in said.lower():
			pytest.fail(f"the server exited early:\n{said}")

	pytest.fail(f"{PORT_ATTEMPTS} ports in a row were taken before the server could bind")


def _await (server: subprocess.Popen[str], url: str) -> str | None:
	"""Wait until the server answers, and return what it printed if it gave up instead."""

	deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS

	while time.monotonic() < deadline:
		if server.poll() is not None:
			return server.communicate()[0]

		with contextlib.suppress(httpx.HTTPError):
			if httpx.get(f"{url}/healthz", timeout=1.0).status_code == 200:
				return None

		time.sleep(0.2)

	pytest.fail(f"the server did not answer within {STARTUP_TIMEOUT_SECONDS:g} seconds")


def _warm (url: str) -> None:
	"""Pay a new server's one-time cost before a test's first request has to (`#2616`).

	``/healthz`` answers before FastAPI has built the OpenAPI document, which it builds once, on
	the first request that reads it. ``/v1/meta`` reads it, and a command asks ``/v1/meta`` who a
	connection is, so the first command against a new server was paying for its start-up inside
	the connection's five-second timeout: 0.55 s here against 0.03 s warm. On a CI runner with two
	slow cores shared by four workers it once took longer than five seconds, and a test about
	narrowing a listing failed as *"work did not answer within 5 seconds"*.

	``/v1/openapi.json`` builds the same document and needs no credential. It is given the
	start-up budget, because this is still the server starting; every request a test makes after
	it keeps the product's own timeout. With the connection timeout cut to 0.3 s, 24 of this
	file's tests fail without this and none with it.
	"""

	httpx.get(f"{url}/v1/openapi.json", timeout=STARTUP_TIMEOUT_SECONDS).raise_for_status()


def _stop (server: subprocess.Popen[str]) -> None:
	"""Stop a server and close the pipe it was writing to.

	``communicate`` rather than ``wait``, because it also *closes* the pipe. Leaving it open
	leaks a file object, and this suite runs with ``filterwarnings = ["error"]``, so the
	ResourceWarning arrives as a collection error at teardown — pointing at pytest's internals
	rather than at the fixture that caused it.
	"""

	server.terminate()

	try:
		server.communicate(timeout=10)

	except subprocess.TimeoutExpired:
		server.kill()
		server.communicate()


@pytest.fixture
def two (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> typing.Iterator[Remote]:
	"""One local installation with a task, and one remote one configured as ``work``."""

	run("init", "--workspace", "Personal")
	run("add", "Pay the gas bill")

	with served(tmp_path) as remote:
		declare(home, f'\n[connections.work]\nurl = "{remote.url}"\n')
		subroutine.credentials.store("work", remote.token)

		yield remote


# --- The merged view --------------------------------------------------------------------


def test_the_agenda_merges_both_instances_into_one_day (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The whole point of §13.7: the dentist and the stand-up in one place.

	Merged rather than grouped by connection, because a heading per connection would put a
	person's day in two lists.
	"""

	output = run("agenda").output

	assert "Pay the gas bill" in output
	assert "Fix the deploy script" in output


def _behind_on_this_machine (run: typing.Callable[..., typer.testing.Result]) -> None:
	"""Leave this machine's own list at the schema 0.10.0 left, beside a served one that is current.
	"""

	_schema_recorded_as("6c708db1582c")

	said = run("connections").output

	assert "work" in said, said


@pytest.mark.parametrize(
	"command",
	[("add", "Something new"), ("done", "1"), ("show", "1"), ("use", "local/personal")],
)
def test_an_act_on_a_list_that_is_behind_says_so_beside_another_connection (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	command: tuple[str, ...],
) -> None:
	"""`SR#5060`: with a second connection, a list waiting on ``db upgrade`` was called out
	of reach.

	Found by the upgrade rehearsal of 2026-10-13, on the machine docs/connecting.md describes: a
	list of its own, made by 0.10.0 and not yet upgraded, and a connection to a served instance.
	``add`` said *local could not be reached, so nothing can be changed there* and to try again
	when it was back; ``done`` said there was no connection called 'local', or it could not be
	reached. The program knew the cause, and waiting would never have ended it.
	"""

	_behind_on_this_machine(run)

	refused = run(*command, expect=1).output

	assert "6c708db1582c" in refused, refused
	assert "Run 'subroutine db upgrade'" in refused, refused
	assert "could not be reached" not in refused, refused
	assert "Try again when it is back" not in refused, refused


def test_a_read_across_connections_gives_the_remedy_for_a_list_that_is_behind (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#5060`: the read showed the other connection's work and named the cause without
	the remedy.

	The same read over that connection alone printed it. Beside a dead server a remedy per
	connection is noise (`SR#2954`), and the rule stays for every other refusal: a database behind
	this program is not one waiting will end.
	"""

	_behind_on_this_machine(run)

	said = run("list").output

	assert "Fix the deploy script" in said, "the other connection's work is still shown"
	assert "6c708db1582c" in said, said
	assert "Run 'subroutine db upgrade'" in said, said


def test_adopting_a_checkout_on_a_list_that_is_behind_says_so (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#5299`, M-11 of the cold review of 2026-11-11: adopting a checkout said no such project.

	Its connection had refused, waiting on ``db upgrade``, and was read as reaching nothing - the
	lookup `SR#5060` did not reach. Waiting would never have ended it, and the project was there.
	"""

	_behind_on_this_machine(run)
	monkeypatch.chdir(tmp_path)

	refused = run("-c", "local", "use", "--here", "--project", "inbox", expect=1).output

	assert "6c708db1582c" in refused, refused
	assert "Run 'subroutine db upgrade'" in refused, refused
	assert "There is no project" not in refused, refused
	assert not (tmp_path / ".subroutine").exists(), "and nothing was adopted"


def test_a_remote_row_prints_an_address_that_can_be_typed_back (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""What is printed is what can be typed back, per row rather than in a footer."""

	line = next(
		text for text in run("agenda").output.splitlines() if "Fix the deploy script" in text
	)
	address = line.split()[0]

	assert address.startswith("work/"), f"a remote row names its connection: {line!r}"

	# And the thing it printed resolves — without the sigil, which a shell would eat.
	typed = address.replace("#", "")

	assert "Done: work/" in run("done", typed).output


def test_add_says_which_instance_the_new_item_landed_on (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""``#279``, reported by a Claude Code agent whose own bug report went to the wrong one.

	``add`` confirmed with the title alone, so a capture routed somewhere unexpected — by a
	``use`` context, by a ``.subroutine`` marker, or by ``-c`` — was indistinguishable from
	one that went where the caller meant. That is the ``#273`` hazard's missing safety net:
	nothing was wrong with *where* it went, only with nobody being told.

	The creating command is the one where this costs most. Acting on the wrong item is at
	least visible in the listing you took the number from; creating one in the wrong place
	leaves a row in an instance nobody thinks to look at.
	"""

	landed = run("-c", "work", "add", "Renew the certificate").output

	assert "Renew the certificate" in landed
	assert "work/" in landed, f"add must name the instance it wrote to: {landed!r}"

	# And what it printed is an address, so it resolves — the same property the row test
	# above asserts for a listing. A confirmation naming a place you cannot type back at is
	# only half an answer.
	address = next(
		word for word in landed.split() if word.startswith("work/")
	).replace("#", "")

	assert "Renew the certificate" in run("show", address).output


def test_advice_printed_under_a_flag_still_works_once_the_flag_is_gone (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""``#280``, and the sharpest of the six the agent filed.

	A tip is read *after* the command that printed it has finished, so it is a statement
	about the next invocation — and ``-c``/``-w`` have expired by then. The agenda's closing
	tip is ``subroutine done``, so a bare number justified by a flag is somebody's item
	completed on another instance.

	What makes this one hard to see is that it is the **qualified** invocation that was
	wrong and the bare one that was right, which is backwards from any guess.

	**The flags have to name the place the item is actually in**, or this cannot fail. A
	first attempt used ``-c work -w personal``, which put the context on one connection and
	the agenda's first row on the other — so the address was qualified for the ordinary
	reason and the test passed against the very defect it was written for.
	"""

	tip = next(
		line
		for line in run("-c", "work", "-w", "acme", "agenda").output.splitlines()
		if "subroutine done" in line
	)
	typed = tip.split("subroutine done")[1].split()[0]

	assert "/" in typed, f"a tip printed under a flag has to carry its address: {tip!r}"

	# The property itself, rather than the shape of the string: typed into a shell that
	# carries no flags, it reaches the item the tip was about. `run` fails on a non-zero
	# exit, so a tip naming something unreachable fails here.
	run("done", typed)


def test_a_listing_under_a_flag_says_the_context_came_from_the_flag (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""``#281``. The footer was true of the rows above it and false of the next command.

	It was read exactly that way — as evidence that the stored context had changed — and
	the reader had to run a second, bare listing to find out it had not.
	"""

	assert "from the command line" in run("-c", "work", "list").output

	# And the ordinary case is untouched: with the context settled by something that will
	# still be true next time, there is no provenance to explain.
	assert "from the command line" not in run("list").output


def test_connections_marks_the_one_being_written_to_not_only_the_fallback (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""``#278``. Two meanings of "default" coexisted and the listing named only one.

	``roster.default`` is the fallback — where a write goes when *nothing* has chosen — and
	the current context is where it actually goes. An agent read the column, concluded local
	was the answer, and told Simon so; a bare ``add`` then filed to the other instance.
	"""

	run("use", "work/acme")

	output = run("connections").output
	marked = next(line for line in output.splitlines() if "in use" in line)

	assert marked.startswith("work"), f"the context's connection is the one in use: {output!r}"

	# The column can say which; only prose can say why, and why is the whole question for
	# somebody who has just watched a write land somewhere unexpected.
	assert "Writing to work/" in output
	assert "subroutine use" in output


def test_connections_says_nothing_extra_when_both_answers_agree (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The ordinary case, which must not grow an explanation nobody needs.

	With no ``use`` set the context falls back to the default, so the two questions have one
	answer and there is nothing to disentangle.
	"""

	output = run("connections").output

	assert "in use, default" in output
	assert "Writing to" not in output


def test_doc_create_confirms_with_an_address_that_can_be_typed_back (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""``#289``. It passed a workspace *id* where ``Located.workspace`` wants a slug.

	``refs.format_address`` composes ``connection/workspace/ref`` from it, so the
	confirmation read ``local/019fad98-4313-7e36-b972-f7decf66f8ae/#288`` — an address that
	resolves to nothing and that nobody would type. Every other caller of ``_acted`` passes
	a slug.

	**This needs a qualifying world or it cannot fail.** With one connection and one
	workspace ``_acted`` returns the title alone and the id is never rendered, which is why
	the defect survived: the single-instance path does not simplify the multi-instance one,
	it skips the code. `#273` and `#276` were invisible for the same reason.
	"""

	written = run("doc", "create", "A conclusion", "--body", "Something concluded.").output
	address = next(word for word in written.split() if "/#" in word)

	assert "-" not in address, f"an id where a slug belongs: {written!r}"

	# The property rather than the shape: what it printed reaches the document.
	assert "A conclusion" in run("show", address.replace("#", "")).output


def test_the_listing_groups_by_connection_and_merges_on_request (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""A flat list of open tasks has no ordering a person already holds, so the connection is
	the only structure there is — until they ask for one list."""

	grouped = run("ls").output

	assert "Local" in grouped
	assert "work" in grouped

	merged = run("ls", "--merged").output

	assert "Pay the gas bill" in merged
	assert "Fix the deploy script" in merged
	assert "Local\n" not in merged, "no group headings once it is one list"


def test_a_write_lands_on_the_connection_the_address_named (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""Reads fan out; writes never do."""

	run("done", "work/acme/1")

	after = run("ls").output

	assert "Fix the deploy script" not in after, "the remote task was completed"
	assert "Pay the gas bill" in after, "and the local one was not touched"


def test_delete_and_restore_act_on_the_connection_the_address_named (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#3892`, H-2 of the cold review of 2026-09-28: they acted on this machine's item.

	``delete work/acme/1`` put the local #1 in the trash and said it had deleted the remote one, by
	its address and with the local title, and ``restore`` did the same. **Each acts where the
	address points**, as ``done`` always has.
	"""

	run("delete", "work/acme/1")

	listed = run("ls").output

	assert "Fix the deploy script" not in listed, "the remote task was not deleted"
	assert "Pay the gas bill" in listed, "this machine's task was deleted in its place"

	run("restore", "work/acme/1")

	assert "Fix the deploy script" in run("ls").output, "the remote task was not restored"


def test_a_link_or_a_part_across_two_connections_is_refused_by_name (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#3892`: the far end was sent as its number alone, and read beside the near end.

	So ``link work/acme/1 blocks 1`` joined the remote #1 to the remote item numbered 1 - itself,
	or whatever wore the number - where the person meant this machine's #1. **Refused by name, and
	nothing written**, since a link and a part each join two items in one workspace.
	"""

	for command in (
		("link", "work/acme/1", "blocks", "1"),
		("unlink", "work/acme/1", "1"),
		("move", "work/acme/1", "--under", "1"),
	):
		refused = run(*command, expect=1)

		assert "are in different connections" in refused.output, (command, refused.output)

	assert "Blocked by" not in run("show", "work/acme/1").output


def test_use_here_records_the_connection_it_names_by_that_connection_s_ids (
	two: Remote,
	tmp_path: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3893`, NEW-1 of its verification: ``use work/acme --here`` wrote this machine's ids.

	The workspace's id was looked up on the connection in use rather than the one named, so the
	marker carried another instance's id beside ``connection = "work"``, or none, and the agent's
	tools refused it by id. **Read from the connection the marker names.**
	"""

	checkout = tmp_path / "marked"
	checkout.mkdir()
	monkeypatch.chdir(checkout)

	run("use", "work/acme", "--here")

	marker = subroutine.directory.find(checkout)
	me = httpx.get(
		f"{two.url}/v1/me", headers={"Authorization": f"Bearer {two.token}"}, timeout=5.0
	).json()
	acme = next(one for one in me["workspaces"] if one["slug"] == "acme")

	assert marker is not None and marker.workspace_id == str(acme["id"]), (marker, acme)


def test_a_workspace_given_by_id_takes_a_marker_naming_it_by_name (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#4425`, R2-L26 of the cold review of 2026-10-04: ``-w`` as an id, the marker's by name.

	The two were compared as text, so a marker naming the very workspace being written to was
	ignored - *and this is going to 01a10691-...* - and the work went to the Inbox: for a full
	credential with a marker of keys, and for one that may not list projects with a marker of ids.
	"""

	run("-c", "work", "-w", "acme", "project", "create", "alpha", "Alpha")
	asked = {"Authorization": f"Bearer {two.token}"}
	me = httpx.get(f"{two.url}/v1/me", headers=asked, timeout=5.0).json()
	acme = next(one for one in me["workspaces"] if one["slug"] == "acme")
	projects = httpx.get(
		f"{two.url}/v1/projects", params={"workspace_id": acme["id"]}, headers=asked, timeout=5.0
	).json()["items"]
	alpha = next(one for one in projects if one["key"] == "alpha")
	checkout = tmp_path / "marked"
	checkout.mkdir()
	monkeypatch.chdir(checkout)
	(checkout / ".subroutine").write_text(
		'connection = "work"\nworkspace = "acme"\nproject = "alpha"\n', encoding="utf-8"
	)

	keyed = typer.testing.CliRunner().invoke(
		subroutine.cli.main.app, ["-c", "work", "-w", str(acme["id"]), "add", "--json", "Fix the header"]
	)

	assert keyed.exit_code == 0, (keyed.output, keyed.exception)
	assert json.loads(keyed.stdout)["project_path"] == "alpha", keyed.output

	(checkout / ".subroutine").write_text(
		f'connection = "work"\nworkspace = "acme"\nworkspace_id = "{acme["id"]}"\n'
		f'project = "alpha"\nproject_id = "{alpha["id"]}"\n',
		encoding="utf-8",
	)
	made = run(
		"-c", "work", "-w", "acme", "token", "create", "--title", "narrowed",
		"--scope", "task:read", "--scope", "task:write",
	)
	secret = re.search(r"sr_[A-Za-z0-9_.-]+", made.output)

	assert secret is not None, made.output

	monkeypatch.setenv("SUBROUTINE_TOKEN_WORK", secret.group(0))
	narrowed = typer.testing.CliRunner().invoke(
		subroutine.cli.main.app, ["-c", "work", "-w", str(acme["id"]), "add", "--json", "Fix the footer"]
	)

	assert narrowed.exit_code == 0, (narrowed.output, narrowed.exception)
	assert json.loads(narrowed.stdout)["project_path"] == "alpha", narrowed.output


def test_a_checkout_s_project_is_taken_only_in_the_workspace_it_names (
	tmp_path: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3894`, M-6 (b) of the cold review of 2026-09-28: the terminal took it in any workspace.

	A marker for ``team``'s ``web``, used with ``-w personal``, missed its id in ``personal`` and
	matched ``personal``'s own ``web`` by key, saying the checkout had filed it there. **Taken only
	in the workspace it names**, as the agent's tools already did, and ignored elsewhere, saying so.
	"""

	run("init", "--workspace", "Personal")
	run("workspace", "create", "team", "Team")
	run("-w", "team", "project", "create", "web", "Website")
	run("-w", "personal", "project", "create", "web", "Website")

	checkout = tmp_path / "marked"
	checkout.mkdir()
	monkeypatch.chdir(checkout)

	run("-w", "team", "use", "--here", "--project", "web")

	added = run("-w", "personal", "add", "Fix the header")

	assert "in team, and this is going to personal. Ignoring it." in added.output, added.output
	assert "from .subroutine" not in added.output, added.output


def test_a_checkout_marked_with_a_workspace_in_capitals_names_it_as_it_is (
	tmp_path: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4030`, gap 10 of L-10 of the cold review of 2026-09-30: right, and never asked.

	``-w TEAM use --here`` **writes the workspace's own short name and its id**, as ``-w team``
	does, so a marker never carries a spelling that its id does not back.
	"""

	run("init", "--workspace", "Personal")
	run("workspace", "create", "team", "Team")
	run("-w", "team", "project", "create", "web", "Website")

	written: dict[str, dict[str, typing.Any]] = {}

	for typed in ("team", "TEAM"):
		checkout = tmp_path / f"typed-{len(written)}"
		checkout.mkdir()
		monkeypatch.chdir(checkout)
		run("-w", typed, "use", "--here", "--project", "web")
		written[typed] = tomllib.loads((checkout / ".subroutine").read_text("utf-8"))

	assert written["TEAM"]["workspace"] == "team", written
	assert written["TEAM"].get("workspace_id"), written
	assert written["TEAM"] == written["team"], written


def test_a_checkout_marked_before_workspace_ids_still_files_by_its_project_id (
	tmp_path: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4022`, L-5 (6) of the cold review of 2026-09-30: an old marker stopped filing.

	A marker written before workspace ids names its workspace by name, and one renamed since names
	nothing here: the terminal ignored the whole marker, though its project id names the project
	exactly and could never match one it was not written for. **Filed by the id.**
	"""

	run("init")
	run("project", "create", "web", "Website")

	checkout = tmp_path / "marked"
	checkout.mkdir()
	monkeypatch.chdir(checkout)
	run("use", "--here", "--project", "web")

	marker = checkout / ".subroutine"
	kept = {**tomllib.loads(marker.read_text("utf-8")), "workspace": "oldname"}
	kept.pop("workspace_id", None)
	marker.write_text("".join(f'{name} = "{value}"\n' for name, value in kept.items()), "utf-8")

	added = run("add", "Fix the header")

	# The workspace it names is still said to be missing, which is true; the project is not.
	assert "in web, from .subroutine" in added.output, added.output
	assert "names project" not in added.output, added.output


def test_a_marker_belonging_to_another_account_is_said_and_not_filed_by (
	tmp_path: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4343`, decision `#4361`: the terminal says which marker it passed over, and why.

	Filed where nothing named a project, the item says so as ever; the line above it is what tells
	its writer that a ``.subroutine`` above them was somebody else's and was not read.
	"""

	run("init")
	run("project", "create", "web", "Website")

	checkout = tmp_path / "shared"
	checkout.mkdir()
	monkeypatch.chdir(checkout)
	run("use", "--here", "--project", "web")

	# By the marker's owner rather than by who reads it (`SR#4436`), so it means the same as root.
	mine = os.getuid()
	test_directory._owned_by(monkeypatch, link=mine + 1, target=mine + 1)

	added = run("add", "Collect the package from reception")

	assert "it belongs to another account" in added.output, added.output
	assert ".subroutine" in added.output and "from .subroutine" not in added.output, added.output
	assert "Name the project with +key instead" in added.output, "the line names a remedy"

	# **Nor written over** (`SR#4397`): it wrote into the other account's file in place, said
	# *Wrote*, and the next command skipped it again.
	marker = checkout / subroutine.directory.FILE_NAME
	before = marker.read_bytes()
	rewritten = run("use", "--here", "--project", "web", expect=1)

	assert "will not write over it" in rewritten.output, rewritten.output
	assert "Wrote" not in rewritten.output and marker.read_bytes() == before, rewritten.output


@pytest.mark.parametrize("address", ["http://[::1", "http://[zz]"])
def test_an_address_urlsplit_cannot_split_is_refused_by_name (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path, address: str
) -> None:
	"""`SR#4022`, L-5 (1) of the cold review of 2026-09-30: an unbalanced bracket crashed.

	``connections add v6 --url 'http://[::1'`` ended in a crash report, and once such an address
	was in the file, so did every command. **Refused by name, both where it is written and where
	it is read.**
	"""

	run("init")

	added = run("connections", "add", "v6", "--url", address, expect=1)

	assert isinstance(added.exception, SystemExit), repr(added.exception)

	declare(home, f'\n[connections.v6]\nurl = "{address}"\n')

	listed = run("list", expect=1)

	assert isinstance(listed.exception, SystemExit), repr(listed.exception)
	assert "cannot be used" in listed.output, listed.output


def test_a_configuration_file_that_is_not_utf_8_is_refused_in_a_sentence (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#4022`, L-5 (3) of the cold review of 2026-09-30: one Latin-1 line crashed every command.

	**Refused in a sentence naming where the byte is**, at the terminal and at the agent's handshake.
	"""

	run("init")

	with (home / "xdg_config_home" / "subroutine" / "config.toml").open("ab") as handle:
		handle.write(b"\n# caf\xe9\n")

	listed = run("list", expect=1)

	assert isinstance(listed.exception, SystemExit), repr(listed.exception)
	assert "is not UTF-8" in listed.output, listed.output

	answers = answered(run("mcp", input=INITIALIZE))

	assert "is not UTF-8" in answers[0].get("error", {}).get("message", ""), answers


def test_a_credentials_file_that_is_not_utf_8_is_refused_in_a_sentence (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#5154`, M-17 of the cold review of 2026-10-17: the same line in ``credentials.toml``.

	It crashed ``list``, ``whoami`` and ``connections``, ``doctor`` printed the decoder's own error,
	and ``subroutine mcp`` exited before it answered, so a client saw a dead server. **Refused in
	the sentence the configuration file is**, naming where the byte is, everywhere it is read.
	"""

	run("init")

	credentials = home / "xdg_config_home" / "subroutine" / "credentials.toml"

	with credentials.open("ab") as handle:
		handle.write(b"\n# caf\xe9\n")

	credentials.chmod(0o600)
	said = "cannot be used: the byte at offset 6 is not UTF-8, which the file must be written in."

	for command in ("list", "whoami"):
		refused = run(command, expect=1)

		assert isinstance(refused.exception, SystemExit), (command, repr(refused.exception))
		assert said in " ".join(refused.output.split()), (command, refused.output)

	# **The listing says it against the connection**, as it says any connection it cannot use.
	listed = " ".join(run("connections").output.split())

	assert f"unusable - {credentials} {said}" in listed, listed

	diagnosed = " ".join(run("doctor", expect=1).output.split())

	assert said in diagnosed and "codec" not in diagnosed, diagnosed

	answers = answered(run("mcp", input=INITIALIZE))

	assert said in answers[0].get("error", {}).get("message", ""), answers


def test_the_connections_listing_leaves_out_an_address_s_password (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#4022`, L-5 (4) of the cold review of 2026-09-30: the address was printed whole.

	The local connection's database address has always been masked; a served one's went out with
	its user and password. **Left out, as a refusal quoting it leaves them out.**
	"""

	run("init")
	declare(home, '\n[connections.work]\nurl = "https://ada:hunter2secret@tasks.example.com"\n')

	listed = run("connections").output

	assert "hunter2secret" not in listed and "tasks.example.com" in listed, listed


def test_use_changes_what_a_bare_number_means_and_not_what_can_be_seen (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The load-bearing rule of §13.7.

	Because nothing is ever hidden, forgetting your context cannot cost you a missed item —
	which is what makes a switchable context usable without a banner on every response.
	"""

	run("use", "work/acme")

	assert "Now working in work/acme" in run("use", "work/acme").output

	still_visible = run("ls").output

	assert "Pay the gas bill" in still_visible, "reads still span everything reachable"

	# And a bare number now means the remote one.
	assert "work/acme/#1" in run("done", "1").output


def test_a_calendar_made_over_a_connection_says_whose_address_is_missing (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#3944`: a remote user was told to set ``public_url`` in their own ``config.toml``.

	Over a connection the address is the server's to know, and the reader's file does nothing for
	it. **Said as the instance's operator's to set**, then the command to run.
	"""

	made = " ".join(run("-c", "work", "calendar", "create", "Deploys").output.split())

	assert "Whoever runs the instance sets 'public_url'" in made, made
	assert "Set 'public_url' in config.toml" not in made, made
	# **And the reset is named on the connection it is about** (`SR#4028`, L-8 (1)).
	assert "subroutine -c work calendar reset" in made, made


def test_a_calendar_made_on_this_machine_is_reset_there_wherever_work_goes_next (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#5963`: a machine's own list was left off its reset, which a bare command reaches only
	while nothing else is in force."""

	made = " ".join(run("calendar", "create", "Errands").output.split())

	assert "subroutine -c local calendar reset" in made, made


def test_a_connection_whose_port_nothing_can_use_fails_alone (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#4000`, M-3 of the cold review of 2026-09-30: one such connection refused everything.

	A ``[connections.work]`` whose url names port 99999, never used, made every command refuse the
	whole configuration - in a sentence that never mentioned the port - and ``subroutine mcp`` exit
	before it answered anything, so the agent's tools were gone. **Refused where it is written,
	and otherwise that connection's failure alone.**
	"""

	run("init")
	declare(home, '\n[connections.work]\nurl = "http://127.0.0.1:99999"\n')

	listed = run("list")

	assert "cannot be used" not in listed.output, listed.output

	answers = answered(run("mcp", input=INITIALIZE))

	assert [one["id"] for one in answers] == [1] and "result" in answers[0], answers

	refused = run("connections", "add", "other", "--url", "http://127.0.0.1:99999", expect=1)

	assert "any port a number up to 65535" in refused.output, refused.output


def test_a_setting_that_cannot_be_used_is_answered_at_the_agents_handshake (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4000`, NEW-1 of the verification of the cold review of 2026-09-30.

	``subroutine mcp`` loaded the settings before the relay's refusals began, so a value that could
	not be used ended the process with its one sentence on standard error, which a client does not
	show: the agent's tools were simply absent. **Every message is answered with the sentence.**
	"""

	run("init")
	monkeypatch.setenv("SUBROUTINE_PORT", "eighty")

	answers = answered(run("mcp", input=INITIALIZE))

	assert [one["id"] for one in answers] == [1], answers
	assert "A configuration value could not be used: port" in answers[0]["error"]["message"], answers


def test_a_narrowed_credential_in_a_checkout_marked_for_elsewhere_writes_and_says_why (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""`#4273` (H1 of the cold review of 2026-10-03), at the terminal: a regression from `#4022`.

	With a credential that may not list projects, ``add`` and ``document create`` in a checkout marked
	for another workspace said the marker was being ignored and then sent its project anyway,
	and were refused *there is no project here*. And an old marker naming a project the credential
	cannot find is ignored with a note, as it is for a credential that can list them (`#4303`).
	"""

	run("-c", "work", "workspace", "create", "team", "Team")
	run("-c", "work", "-w", "team", "project", "create", "web", "Team web")
	run("-c", "work", "-w", "acme", "project", "create", "alpha", "Alpha")
	run("-c", "work", "-w", "acme", "project", "create", "beta", "Beta")
	checkout = tmp_path / "marked"
	checkout.mkdir()
	monkeypatch.chdir(checkout)
	run("-c", "work", "-w", "team", "use", "--here", "--project", "web")
	made = run(
		"-c", "work", "token", "create", "--title", "narrowed", "--scope", "task:read", "--scope", "task:write"
	)
	secret = re.search(r"sr_[A-Za-z0-9_.-]+", made.output)

	assert secret is not None, made.output

	monkeypatch.setenv("SUBROUTINE_TOKEN_WORK", secret.group(0))
	said: list[str] = []

	for command in (["add", "Fix the header"], ["document", "create", "Decide the header"]):
		written = typer.testing.CliRunner().invoke(
			subroutine.cli.main.app, ["-c", "work", "-w", "acme", *command]
		)

		assert written.exit_code == 0, (written.output, written.exception)

		said.append(written.output)

	assert all("names project 'web' in team, and this is going to acme. Ignoring it." in one for one in said), said

	(checkout / ".subroutine").write_text('project = "nosuch"\n', encoding="utf-8")
	unfound = typer.testing.CliRunner().invoke(
		subroutine.cli.main.app, ["-c", "work", "-w", "acme", "add", "Fix the footer"]
	)

	assert unfound.exit_code == 0, (unfound.output, unfound.exception)
	assert "names project 'nosuch', which this credential cannot find. Ignoring it." in unfound.output

	# **Where it went, not where the marker pointed** (`SR#4405`, R2-M7 of the cold review of
	# 2026-10-04): the line under the note said *in nosuch, from .subroutine* over an Inbox filing.
	scripted = typer.testing.CliRunner().invoke(
		subroutine.cli.main.app, ["-c", "work", "-w", "acme", "add", "--json", "Fix the sidebar"]
	)

	assert "in nosuch" not in unfound.output, unfound.output
	assert scripted.exit_code == 0, (scripted.output, scripted.exception)
	assert json.loads(scripted.stdout)["project_path"] == "inbox", scripted.stdout
	assert "which this credential cannot find" in scripted.output, scripted.output

	# **And by its key, where its id is stale** (`SR#4405`, R2-L25): it went to the Inbox saying the
	# key could not be found, and a credential pinned to two projects was refused outright.
	(checkout / ".subroutine").write_text(
		f'project_id = "{uuid.uuid4()}"\nproject = "alpha"\n', encoding="utf-8"
	)
	pinned = run(
		"-c", "work", "-w", "acme", "token", "create", "--title", "pinned", "--scope", "task:read",
		"--scope", "task:write", "--project", "alpha", "--project", "beta",
	)
	narrower = re.search(r"sr_[A-Za-z0-9_.-]+", pinned.output)

	assert narrower is not None, pinned.output

	for credential in (secret.group(0), narrower.group(0)):
		monkeypatch.setenv("SUBROUTINE_TOKEN_WORK", credential)
		keyed = typer.testing.CliRunner().invoke(
			subroutine.cli.main.app, ["-c", "work", "-w", "acme", "add", "--json", "Fix the menu"]
		)

		assert keyed.exit_code == 0, (keyed.output, keyed.exception)
		assert json.loads(keyed.stdout)["project_path"] == "alpha", keyed.stdout
		assert "cannot find" not in keyed.output, keyed.output


def test_mcp_serves_the_connection_c_names_before_it_or_after_it (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4014`, M-12 of the cold review of 2026-09-30: a ``-c`` before ``mcp`` was dropped.

	``subroutine -c nope mcp`` answered the handshake from the default connection, where ``list``
	refuses *There is no connection called 'nope'*, so an agent's writes went to another instance
	from the one named, without a word. **Either spelling names it, whatever its case, and two
	different ones are refused by name.**
	"""

	run("init")

	answers = answered(run("-c", "nope", "mcp", input=INITIALIZE))

	assert [one["id"] for one in answers] == [1], answers
	assert "no connection called 'nope'" in answers[0].get("error", {}).get("message", ""), answers

	# **Two different ones are answered at the handshake too** (`SR#4314`): exiting before it put
	# the sentence where a plugin's client never shows it.
	answers = answered(run("-c", "work", "mcp", "--connection", "home", input=INITIALIZE))

	assert [one["id"] for one in answers] == [1], answers
	assert "two different connections" in answers[0].get("error", {}).get("message", ""), answers

	served: list[str | None] = []

	def serving (*_arguments: typing.Any, connection: str | None, **_options: typing.Any) -> None:
		"""Record the connection the relay was started for, and serve nothing."""

		served.append(connection)

	monkeypatch.setattr(subroutine.mcp.relay, "run", serving)

	run("-c", "work", "mcp")
	run("mcp", "--connection", "work")
	run("-c", "Work", "mcp", "--connection", "work")
	run("mcp")

	assert served == ["work", "work", "work", None], served


def test_a_local_agent_session_closes_its_database_when_it_ends (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4038`: ``subroutine mcp`` on a local connection held its database after it ended.

	The relay drives the application in process, and the application disposes of its engine only
	in a lifespan the relay never ran, so each session left a connection for the garbage collector.
	Python 3.13 and later warn as one is collected, which made it an error in whichever test the
	collector happened to run. **Every engine the session built holds no connection once it ends.**
	"""

	run("init")

	built: list[sqlalchemy.engine.Engine] = []
	making = subroutine.db.session.create_engine

	def recording (*arguments: typing.Any, **keywords: typing.Any) -> sqlalchemy.engine.Engine:
		"""Build an engine as the program does, and keep it to be looked at afterwards."""

		engine = making(*arguments, **keywords)
		built.append(engine)

		return engine

	monkeypatch.setattr(subroutine.db.session, "create_engine", recording)

	answers = answered(run("mcp", input=INITIALIZE))

	assert [one["id"] for one in answers] == [1] and "result" in answers[0], answers
	assert built, "the session built no engine, so this proves nothing"
	assert [typing.cast(sqlalchemy.pool.QueuePool, one.pool).checkedin() for one in built] == [
		0
	] * len(built), "the session ended holding a database connection"


def test_the_command_explain_connecting_names_for_moving_writes_is_one_that_works (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#4011`, M-19 of the cold review of 2026-09-30: the topic named a refused command.

	``explain connecting`` said *'subroutine use work' is how you move it*, and ``use work`` is
	refused - *work* is a connection, not a workspace. **Whatever the topic names, run in the
	world its own example draws, is accepted.**
	"""

	# **The world the topic draws** (`SR#5348`): its server's workspace is MetaCortex, where this
	# fixture's served instance names its own otherwise.
	run("-c", "work", "workspace", "create", "metacortex", "MetaCortex")

	said = " ".join(run("explain", "connecting").output.split())
	found = re.search(r"'subroutine use (\S+)' is how you move it", said)

	assert found is not None, said

	moved = run("use", found.group(1))

	assert "Now working in" in moved.output, moved.output


def test_a_narrowed_agents_add_in_a_marked_checkout_files_there (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#4007`, M-11 (a) of the cold review of 2026-09-30, the terminal's half.

	The terminal's ``add`` in a marked checkout listed projects to resolve the marker, so the
	hosting guide's narrowed agent - ``task:read`` and ``task:write`` - was refused
	``project:read`` outright. **Filed where the marker says**, by its id.
	"""

	run("-c", "work", "project", "create", "web", "Website")
	monkeypatch.chdir(tmp_path)
	run("-c", "work", "use", "--here", "--project", "web")

	made = run(
		"-c", "work", "token", "create", "--title", "The guide's agent",
		"--scope", "task:read", "--scope", "task:write",
	)
	secret = re.search(r"sr_[A-Za-z0-9_.-]+", made.output)

	assert secret is not None, made.output

	monkeypatch.setenv("SUBROUTINE_TOKEN_WORK", secret.group(0))

	added = run("-c", "work", "add", "Fix the header")

	assert "in web, from .subroutine" in added.output, added.output


def test_a_document_written_in_a_marked_checkout_files_there (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#4007`, M-11 (b) of the cold review of 2026-09-30: a decision went to the Inbox.

	``document create`` never read the marker, so a decision written in a checkout marked for
	``web`` went to the Inbox, where the agent's ``subroutine_document`` filed it in ``web``.
	**Filed where the checkout says, and said so, as ``add`` is.**
	"""

	run("init")
	run("project", "create", "web", "Website")
	monkeypatch.chdir(tmp_path)
	run("use", "--here", "--project", "web")

	written = run("document", "create", "Why we dropped the queue", "--type", "decision")

	assert "in web, from .subroutine" in written.output, written.output
	assert "Why we dropped the queue" in run("list", "--project", "web").output


def test_use_reports_where_the_context_came_from (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""Provenance, which is the half that earns its keep."""

	run("use", "work/acme")

	assert "from 'subroutine use'" in run("use").output

	run("use", "--reset")

	assert "work/acme" not in run("use").output


def test_an_unreachable_connection_is_named_and_skipped (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""And the command still exits 0 with the results it has.

	An agenda that refuses to print because one of three servers is down is worse than an
	agenda with a line saying which one.
	"""

	run("init", "--workspace", "Personal")
	run("add", "Pay the gas bill")

	with refusing() as nowhere:
		declare(home, f'\n[connections.work]\nurl = "{nowhere}"\n')
		subroutine.credentials.store("work", "sr_not_a_real_token")

		result = run("agenda")

	assert "work" in result.output, "the connection that failed is named"
	assert "Pay the gas bill" in result.output, "and the rest of the list still prints"


def test_when_nothing_can_be_reached_the_reason_is_still_printed (
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""``#127``. The commonest failure there is: the only connection is the broken one.

	Every failure already carries a sentence somebody can act on, and this path threw all of
	them away for "No connection could be reached" plus an instruction to go and check
	configuration that is perfectly fine — a message naming a cause which is not the cause.

	It hid behind the *partial* case reading well: one connection down out of three is named
	properly, because that report happens after the point this returns from.

	The break is a dropped table rather than a schema behind the code, deliberately. A stale
	schema has its own explanation now, and a test that could be satisfied by it would stop
	covering this the moment that landed.
	"""

	run("init", "--workspace", "Personal")

	database = home / "xdg_data_home" / "subroutine" / "subroutine.db"
	engine = sqlalchemy.create_engine(f"sqlite:///{database}")

	try:
		with engine.begin() as connection:
			connection.exec_driver_sql("DROP TABLE workspace")

	finally:
		engine.dispose()

	result = run("agenda", expect=1)

	assert "workspace" in result.output, f"the reason was not printed:\n{result.output}"
	assert "to see what is configured" not in result.output, (
		"the generic hint is for having no connections, not for having a broken one"
	)

	# **And not "could not be reached"**, which asserts a cause as confidently as the hint did.
	# This connection was reached; it is unusable. The original wording is still right for the
	# case it was written for — having nothing to ask in the first place.
	assert "Nothing could be opened." in result.output
	assert "could not be reached" not in result.output


def test_strict_makes_an_unreachable_connection_fatal_and_says_so_plainly (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""For a script that would rather stop than act on a partial view.

	The refusal has to be a sentence. It arrived as a traceback the first time this was run by
	hand, because the failure escaped past the handler that turns one into the other.
	"""

	run("init", "--workspace", "Personal")

	with refusing() as nowhere:
		declare(home, f'\n[connections.work]\nurl = "{nowhere}"\n')
		subroutine.credentials.store("work", "sr_not_a_real_token")

		result = run("agenda", "--strict", expect=1)

	assert "could not be reached" in result.output
	assert "Traceback" not in result.output


def test_the_same_instance_configured_twice_is_refused_by_name (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""Otherwise every task on it is counted, printed and offered for completion twice.

	Named rather than deduplicated: silently dropping one would leave a person with a
	connection that does nothing and no way to find out why.
	"""

	declare(home, f'\n[connections.acme]\nurl = "{two.url}"\n')
	subroutine.credentials.store("acme", two.token)

	result = run("agenda", expect=1)

	assert "same instance" in result.output
	assert "work" in result.output and "acme" in result.output


def test_a_duplicate_stops_only_the_reads_that_combine_connections (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#942`, cold review `#927`'s M-33 — the guard belongs to the merge, not to the command.

	`#327` wrote the rule down — *the check runs unless the command reports each connection
	separately or targets exactly one* — and applied it with a flag on ``opened()``, which asks
	whether a command merges before the command has done anything. Thirty-five of thirty-eight
	call sites took the fail-closed default and were never revisited, so ``subroutine add
	"milk"`` was refused by a guard that protects a merge.

	**Driven per command rather than scanned.** What this replaces read the tree for the
	spelling ``merged=False``, so it could confirm only that spelling — and it went on passing
	while `add`, `update`, `claim`, `comment`, `plan` and thirty others were refused, because
	none of them had the spelling to find.

	**Both halves, because a guard that refused everything would satisfy either alone.**
	"""

	declare(home, f'\n[connections.acme]\nurl = "{two.url}"\n')
	subroutine.credentials.store("acme", two.token)

	# Writes go to one connection; these listings print a heading per connection, which is
	# what makes two names for one instance visible rather than doubled.
	for allowed in (
		("add", "Buy milk"),
		("list",),
		("whoami",),
		("changes",),
	):
		run(*allowed)

	# Every one of these puts rows from more than one connection into a single sequence.
	for refused in (
		("agenda",),
		("agenda", "--json"),
		("list", "--json"),
		("list", "--merged"),
		("changes", "--json"),
	):
		result = run(*refused, expect=1)

		assert "same instance" in result.output, (
			f"'subroutine {' '.join(refused)}' combines connections and must refuse"
		)


def test_the_scripted_path_carries_the_address_and_says_what_it_missed (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""A script merging two connections needs the thing it can type back."""

	agenda = json.loads(run("agenda", "--json").output)
	rows = [*agenda["overdue"], *agenda["today"], *agenda["upcoming"], *agenda["unscheduled"]]
	remote = next(row for row in rows if row["title"].startswith("Fix the deploy"))

	assert remote["connection"] == "work"
	assert remote["address"].startswith("work/")
	assert agenda["unreachable"] == []


def test_connections_reports_where_each_token_came_from_without_printing_one (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""Which of §12.3a's four places supplied it is the useful part."""

	output = run("connections").output

	assert "credentials.toml" in output, "and where it read the token from"
	assert two.token not in output, "but never the token itself"
	assert "default" in output


def test_connections_names_the_token_stored_beside_the_one_in_use (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#2572`. What an agent opened ``credentials.toml`` to find out, answered by the program.

	Driven through the command rather than the function beneath it, because the claim is that
	the listing an agent is told to run says it — and says nothing of either secret.
	"""

	subroutine.credentials.store("work", "sr_the_agents_own", agent=True)

	output = run("connections").output

	assert "also stored: an agent's token" in output, output
	assert "sr_the_agents_own" not in output and two.token not in output


def test_a_token_from_the_environment_is_not_called_unusable_by_a_broken_file (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#2632`: the listing read the file for what else was stored, inside the token's own `try`.

	So a malformed ``credentials.toml`` turned a connection whose token comes from the environment
	- and which answers perfectly well - into *"unusable"*. It says where its token comes from
	now, and that the file cannot be read, beside it. **The local row is not asked about**: its
	token is read from that file, so the file's error is its own.
	"""

	variable = subroutine.credentials.variable_for("work")
	monkeypatch.setenv(variable, two.token)

	broken = home / "xdg_config_home" / "subroutine" / "credentials.toml"
	broken.write_text("[work\ntoken =\n", encoding="utf-8")

	output = run("connections").output
	flat = " ".join(output.split())

	assert re.search(rf"\bwork {re.escape(str(two.url))} {variable}; ", flat), output
	assert not re.search(rf"\bwork {re.escape(str(two.url))} unusable", flat), output
	assert "what else is stored cannot be read" in flat and "not valid TOML" in flat, output
	assert two.token not in output


# --- Adding a connection ----------------------------------------------------------------


def _configured (home: pathlib.Path) -> str:
	"""Return the configuration file's text, or nothing when there is none."""

	path = home / "xdg_config_home" / "subroutine" / "config.toml"

	return path.read_text(encoding="utf-8") if path.is_file() else ""


def test_a_connection_is_added_by_command_and_the_next_listing_spans_both (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""The whole of `#261`: reaching a server is a command, not a file somebody edits.

	Driven end to end rather than by reading what was written, because the thing being claimed
	is that the machine now works — a file with the right keys in it is the *evidence* for
	that, and this project has been wrong about what that evidence proves before.
	"""

	run("init", "--workspace", "Personal")
	run("add", "Pay the gas bill")

	with served(tmp_path) as remote:
		added = run(
			"connections", "add", "work", "--url", remote.url, input=f"{remote.token}\n"
		)

		assert "Reached" in added.output
		assert "Added work" in added.output

		listed = run("list").output

		assert "Fix the deploy script" in listed, "the remote's work"
		assert "Pay the gas bill" in listed, "and this machine's own"


def test_the_token_goes_where_nothing_but_this_reads_it (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""§12.3a's split, which is the reason there are two files rather than one.

	A configuration file is one a person can commit, sync between machines and paste into a
	support thread. The moment this command writes a token into it that stops being true, and
	nothing would report it — the connection would work perfectly.
	"""

	run("init", "--workspace", "Personal")

	with served(tmp_path) as remote:
		run("connections", "add", "work", "--url", remote.url, input=f"{remote.token}\n")

		assert remote.token not in _configured(home)
		assert remote.token in subroutine.credentials.credentials_file_path().read_text(
			encoding="utf-8"
		)


def test_a_token_is_never_asked_for_on_the_command_line () -> None:
	"""§12.3a: an argument lands in shell history and in the process list.

	Asserted against the command's own parameters rather than by reading the source, so that
	adding one for convenience fails the build. The prompt exists precisely because this is
	forbidden, and the two are easy to conflate when somebody is scripting.
	"""

	# **Typed loosely, with the reason written down**, exactly as ``tests/test_cli_help.py``
	# has to be. Typer vendors its own click shim, so what ``get_command`` returns is a
	# ``typer._click.core.Command`` — not a ``click.Command``, and with no exported name to
	# claim. The walk below uses only the methods both kinds carry.
	command: typing.Any = typer.main.get_command(subroutine.cli.main.app)
	group: typing.Any = command.get_command(
		click.Context(command, info_name="subroutine"), "connections"
	)
	add: typing.Any = group.get_command(
		click.Context(group, info_name="connections"), "add"
	)

	for parameter in add.params:
		assert "token" not in parameter.name or parameter.name in (
			"token_env",
			"token_command",
		), f"--{parameter.name.replace('_', '-')} would put a credential in shell history"


def test_nothing_is_written_when_the_instance_cannot_be_reached (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result], piped: None
) -> None:
	"""Checked before it is recorded, so a typo is refused where somebody can fix it.

	The alternative is a connection that parses, is written, and fails on the first listing —
	at which point the failure is one line among the results of every other connection, and
	the person has moved on to something else.
	"""

	run("init", "--workspace", "Personal")

	with refusing() as nowhere:
		refused = run(
			"connections",
			"add",
			"work",
			"--url",
			nowhere,
			input="sr_0123abcd_whatever\n",
			expect=1,
		)

	assert "could not be reached" in refused.output
	assert "connections.work" not in _configured(home)
	assert not subroutine.credentials.credentials_file_path().is_file()


def test_a_credential_the_instance_refuses_leaves_nothing_behind (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""The address being right is half of it, and the other half is the token that was pasted."""

	run("init", "--workspace", "Personal")

	with served(tmp_path) as remote:
		refused = run(
			"connections",
			"add",
			"work",
			"--url",
			remote.url,
			input="sr_0123abcd_notthetokenyouwerelookingfor\n",
			expect=1,
		)

		assert "not accepted" in refused.output
		assert "connections.work" not in _configured(home)
		assert not subroutine.credentials.credentials_file_path().is_file()


def test_the_same_instance_under_a_second_name_is_refused_before_it_lands (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""The sharpest case of "refused where it can be fixed", and it was reachable in one command.

	Two names for one instance make every merged read refuse outright, and the refusal can only
	tell somebody to go and edit a file — which is the friction this command exists to remove.
	So the check happens here, where the remedy is a different word, and the machine is left
	able to list its own work.
	"""

	refused = run(
		"connections", "add", "acme", "--url", two.url, input=f"{two.token}\n", expect=1
	)

	assert "same instance" in refused.output
	assert "work" in refused.output
	assert "connections.acme" not in _configured(home)

	assert "Fix the deploy script" in run("list").output, "and the machine still works"


def test_a_connection_that_is_turned_off_still_holds_its_name (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The roster drops a disabled connection and the file still declares it.

	Asking the roster would report the name as free and append a second table under it, after
	which the file means whichever of the two TOML kept — and this command's whole promise is
	that nobody has to open that file to find out.
	"""

	run("init", "--workspace", "Personal")
	declare(home, '\n[connections.work]\nurl = "https://tasks.example.com"\nenabled = false\n')

	refused = run(
		"connections", "add", "work", "--url", "https://elsewhere.example", expect=1
	)

	assert "already a connection called 'work'" in refused.output
	assert _configured(home).count("[connections.work]") == 1


def test_init_refuses_to_build_a_database_that_local_being_off_would_hide (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#1470`. Every step reported success while the result was unreachable.

	``connections.roster`` drops anything declared ``enabled = false``, so with ``local`` turned
	off there is no route to a local database at all. Driven before the fix, in an isolated
	profile: ``init`` migrated the schema, seeded the workspace, printed *"Ready. Try:
	subroutine add …"*, and the 569 KB it had just created could not be reached — the command in
	its own closing line wrote to the remote instead.

	**Asserted of the database rather than only of the message**, because "it refused" and "it
	refused before creating anything" are different claims and only the second is `SR#587`'s
	lesson: a correct rule firing after the thing it should have prevented leaves somebody with
	no way forward.

	**Refused rather than turned back on**: nothing distinguishes a setting this program wrote
	from one a person wrote by hand with a comment explaining why, and reversing the second
	silently is the larger mistake.
	"""

	declare(
		home,
		'\n[connections.work]\nurl = "https://tasks.example.com"\n'
		"\n[connections.local]\nenabled = false\n",
	)

	refused = run("init", expect=1)

	assert "'local' is turned off" in refused.output
	assert "enabled = true" in refused.output, (
		f"the remedy has to be the line they will type into the file this names:"
		f"\n{refused.output}"
	)

	databases = sorted(path.name for path in tmp_path.rglob("*.db"))

	assert not databases, (
		f"refused after building the thing it was refusing, which is the defect one step "
		f"along: {databases}"
	)


def test_init_is_unaffected_when_local_is_declared_and_left_on (
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The control, and it is not the same as declaring nothing.

	``turned_off`` answers three states and only one refuses — absent, present and on, present
	and off. A check that read the table's presence rather than its flag would fail here, and
	an installation that names ``local`` in order to set something else on it is ordinary.
	"""

	declare(home, "\n[connections.local]\nenabled = true\n")

	assert 'Ready. Try: subroutine add "something to do"' in run("init").output


def test_a_machine_with_no_list_of_its_own_starts_filing_to_the_connection (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""The machine this command was written for: a second laptop, reaching work.

	Leaving the default pointed at a database nobody has created would make the very next
	``add`` fail, on a machine where the person has just said where their work is.
	"""

	with served(tmp_path) as remote:
		added = run(
			"connections", "add", "work", "--url", remote.url, input=f"{remote.token}\n"
		)

		assert "no list of its own" in added.output

		run("add", "Filed from the laptop")

		assert "Filed from the laptop" in run("list").output


def test_a_machine_with_no_list_of_its_own_stops_being_told_to_make_one (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""`SR#1454`. The advice was wrong for exactly the person who was reading it.

	``connections.roster`` puts ``local`` in whether it is declared or not, and the reporter
	prints every failure beside the answers that did arrive — so on a machine that has never run
	``init`` every single command answered *"no Subroutine instance has been set up here yet.
	Run 'subroutine init'"* above the real result. Following that gives somebody a second, empty
	instance beside the one they were just onboarded to.

	**Driven before the fix on the exact path onboarding prints**: the line a colleague is handed
	is ``connections add <name> --url <address>``, and nothing in it or after it mentions
	``local``.

	**Asserted of the rendered answer, not of the file.** A setting written and a sentence
	stopped are different claims, and only the second is what the person experiences — the
	config check below is the mechanism, and this is the outcome.
	"""

	with served(tmp_path) as remote:
		run("connections", "add", "work", "--url", remote.url, input=f"{remote.token}\n")

		listed = run("list").output

		assert "set up here yet" not in listed, listed
		assert "subroutine init" not in listed, (
			f"the one piece of advice this person must not take is still on every read:"
			f"\n{listed}"
		)

	assert "[connections.local]" in _configured(home)


def test_a_connection_made_default_by_hand_leaves_an_existing_list_alone (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""`SR#1454`'s limit, and it is the one that makes the inference safe.

	The rule is *this machine has never had a list of its own*, never *this connection is the
	default*. Somebody with their own database who points ``--default`` at a server has moved
	their writes and said nothing about the list they already keep — turning it off would take
	away work they can still see, on the strength of a flag about something else.

	The comment above the original decision says the same thing one line up: *"never automatic
	when there is a local database, because that is somebody's own list."*
	"""

	run("init")

	with served(tmp_path) as remote:
		run(
			"connections", "add", "work", "--url", remote.url, "--default",
			input=f"{remote.token}\n",
		)

	assert "[connections.local]" not in _configured(home), _configured(home)


def test_a_local_connection_somebody_declared_is_never_rewritten (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""`SR#1454`'s second limit, and it is also what stops a confusing refusal.

	Somebody who wrote the table by hand has said something about it, and `store_table` refuses
	a header that is already there — which would have surfaced through this command's own
	failure path as *"the connection could not be written"*, about a connection that was.

	So the inference asks whether ``local`` is **declared**, not whether it is on. A table
	present and enabled is left exactly as it is.
	"""

	declare(home, "\n[connections.local]\nenabled = true\n")

	with served(tmp_path) as remote:
		added = run(
			"connections", "add", "work", "--url", remote.url, input=f"{remote.token}\n"
		)

	assert added.exit_code == 0, added.output

	written = _configured(home)

	assert written.count("[connections.local]") == 1, written
	assert "enabled = true" in written, written


def test_a_machine_that_has_its_own_list_keeps_writing_to_it (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""Moving somebody's writes off their own to-do list is their call, not this command's."""

	run("init", "--workspace", "Personal")

	with served(tmp_path) as remote:
		added = run(
			"connections", "add", "work", "--url", remote.url, input=f"{remote.token}\n"
		)

		assert "no list of its own" not in added.output
		assert "default_connection" not in _configured(home)


@pytest.mark.parametrize(
	"name,said",
	[("local", "own database"), ("2026", "starts with a letter"), ("a b", "starts with a letter")],
)
def test_a_name_that_could_not_be_an_address_is_refused (
	name: str,
	said: str,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""A connection name is the first segment of every address its items print as."""

	run("init", "--workspace", "Personal")

	refused = run(
		"connections", "add", name, "--url", "https://tasks.example.com", expect=1
	)

	assert said in refused.output
	assert "connections." not in _configured(home)


@pytest.mark.parametrize("port", ["abc", "99999"])
def test_an_address_whose_port_is_not_one_is_refused (
	port: str,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#3907`, M-17 (b): ``connections add --url http://127.0.0.1:abc`` was stored.

	Every command after it then ended in a crash report from the client that could not be built.
	**Refused where it is written**, as an address with no host is; and a connection holding one all
	the same fails alone, so the others in a listing still answer.
	"""

	run("init", "--workspace", "Personal")

	refused = run(
		"connections", "add", "bad", "--url", f"http://127.0.0.1:{port}", "--no-check",
		input="sr_placeholder\n", expect=1,
	)

	assert "not an address this can reach" in refused.output, refused.output
	assert "connections.bad" not in _configured(home)

	held = subroutine.connections.Connection(name="bad", url=f"http://127.0.0.1:{port}")

	if port == "abc":
		with pytest.raises(subroutine.errors.ValidationError, match="no request can be made to"):
			subroutine.clients.http.Client(held, token="sr_placeholder")


def test_a_name_typed_in_capitals_is_the_name_in_lower_case (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""Every lookup already lower-cases, so refusing it here would be the one place that did not.

	``Roster.find`` has always resolved ``Work`` to ``work``, which means a capital was already
	accepted everywhere a connection is *named* — by the flag, by an address, by ``use``. What
	is stored is one form, so that an address is predictable, which is what a project key does
	for the same reason.
	"""

	with served(tmp_path) as remote:
		run("connections", "add", "Work", "--url", remote.url, input=f"{remote.token}\n")

		assert "[connections.work]" in _configured(home)
		assert "work" in run("connections").output


def test_the_listing_is_still_what_a_bare_connections_prints (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""Making room for ``add`` must not rename the command people already have.

	``subroutine connections`` is in other people's notes and is what several refusals offer,
	so the group's bare invocation stays the listing rather than becoming ``connections list``.
	"""

	assert "work" in run("connections").output
	assert "add" in run("connections", "--help").output


# --- Serving, and issuing a credential -------------------------------------------------


def test_an_address_called_unreachable_stays_unreachable_while_it_is_held () -> None:
	"""Both halves, because a test about a connection being down needs both.

	Choosing a port and letting it go proves it was free a moment ago, which is a different
	claim from *nothing will answer there* — and under parallel workers the difference is
	another server in this same file binding it and answering the request that was supposed
	to fail.
	"""

	with refusing() as nowhere:
		port = int(nowhere.rsplit(":", 1)[1])

		with pytest.raises(ConnectionRefusedError), socket.socket() as caller:
			caller.settimeout(5.0)
			caller.connect(("127.0.0.1", port))

		with pytest.raises(OSError), socket.socket() as rival:
			rival.bind(("127.0.0.1", port))


def test_a_head_answered_by_the_get_beside_it_sends_no_body (tmp_path: pathlib.Path) -> None:
	"""`SR#2622`: a ``HEAD`` carries the ``GET``'s headers and none of its bytes - on the wire.

	The rewrite to ``GET`` was made on the server's own scope, and uvicorn reads the method from
	there to decide whether to send a body, so a ``HEAD`` wrote the ``GET``'s whole body onto the
	connection, where a client expecting none reads it as the start of the next response. **Only
	a socket sees it**: an in-process transport has no wire, and httpx drops a ``HEAD``'s body
	itself. ``/v1/openapi.json`` is the control, since FastAPI registers it outside the declared
	routes and it is never rewritten.
	"""

	with served(tmp_path) as remote:
		host, port = remote.url.removeprefix("http://").split(":")

		for path in ("/healthz", "/v1/openapi.json"):
			with socket.create_connection((host, int(port)), timeout=10) as held:
				held.sendall(
					f"HEAD {path} HTTP/1.1\r\nHost: x\r\n\r\n"
					"GET /healthz HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode()
				)
				received = b""

				while chunk := held.recv(65536):
					received += chunk

			following = received[received.index(b"\r\n\r\n") + 4 :]
			stray = following.find(b"HTTP/1.1")

			assert stray == 0, f"HEAD {path} sent {stray} bytes of body before the next response"


def test_a_port_taken_before_the_server_binds_it_is_tried_again (
	tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""Losing the race for a port is a normal event, not a failure to start.

	This file starts thirty-odd servers and the suite runs across workers, so two of them
	choosing the same free port and one of them binding it first is only a matter of time —
	and it arrives as ``the server exited early``, which reads like a broken build. Held here
	by a listener on the port the fixture is handed, which is what losing that race looks like
	from inside.
	"""

	with socket.socket() as held:
		held.bind(("127.0.0.1", 0))
		held.listen(1)

		taken = int(held.getsockname()[1])
		unlucky = [taken]
		choose = free_port

		def once () -> int:
			"""Hand out the port somebody else is on, then real ones."""

			return unlucky.pop() if unlucky else choose()

		monkeypatch.setattr(sys.modules[__name__], "free_port", once)

		with served(tmp_path) as remote:
			assert not unlucky, "the fixture was handed the taken port"
			assert remote.url != f"http://127.0.0.1:{taken}", "and did not serve on it"
			assert httpx.get(f"{remote.url}/healthz", timeout=5.0).status_code == 200


def test_serve_refuses_a_non_loopback_bind_without_tls (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""docs/design.md §12.4. Binding beyond this machine is where bearer tokens start crossing a
	network, and a note in the documentation puts the warning where it will not be read."""

	run("init")

	result = run("serve", "--host", "0.0.0.0", expect=1)

	assert "Refusing to listen on 0.0.0.0" in result.output
	assert "compromised tokens" in result.output
	assert "--insecure" in result.output, "and it says both ways out"
	assert "public_url" in result.output


def test_serve_on_a_port_in_use_says_so_before_anything_is_announced (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#3911`: ``serve`` announced its address, and then printed uvicorn's own error.

	uvicorn meets a taken port only when it binds, after the lines saying the address is serving.
	**Asked before anything is announced**, and refused in this program's words.
	"""

	run("init")

	with socket.socket() as held:
		held.bind(("127.0.0.1", 0))
		held.listen()
		port = held.getsockname()[1]

		refused = run("serve", "--port", str(port), expect=1)

	assert f"Port {port} is already in use" in refused.output, refused.output
	assert "Serving on" not in refused.output, refused.output


@pytest.mark.parametrize(
	("raised", "said"),
	[
		(PermissionError(errno.EACCES, "Permission denied"), "This account may not serve on port 80"),
		(OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address"), "This machine has no address"),
		(
			socket.gaierror(socket.EAI_NONAME, "Name or service not known"),
			"is not a name this machine can look up",
		),
		(OSError(errno.ENETUNREACH, "Network is unreachable"), "(Network is unreachable)"),
	],
	ids=["no-privilege", "no-such-address", "no-such-name", "anything-else"],
)
def test_serve_refuses_an_address_it_cannot_bind_by_name (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	raised: OSError,
	said: str,
) -> None:
	"""`SR#3999`, M-2 of the cold review of 2026-09-30: every refusal but a taken port crashed.

	The probe `SR#3911` added re-raised every error but *address in use*, so ``serve --port 80`` as
	an ordinary user, or ``--host`` with an address or a name this machine does not have, ended in
	*Something went wrong that should not have*. **Refused by name, before anything is announced.**
	Driven by the error rather than the port, since whether port 80 is refused depends on who runs
	the suite.
	"""

	run("init")

	def refuse (self: socket.socket, address: typing.Any) -> None:
		"""Refuse the bind the way the operating system would."""

		raise raised

	monkeypatch.setattr(socket.socket, "bind", refuse)

	refused = run("serve", "--port", "80", expect=1)

	assert said in refused.output, refused.output
	assert "nothing was started" in refused.output, refused.output
	assert "Something went wrong" not in refused.output, refused.output
	assert "Serving on" not in refused.output, refused.output


def test_serve_refuses_a_log_level_before_it_says_it_is_serving (
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5158`, a bullet of L-7 of the cold review of 2026-10-17: the banner, then the crash.

	uvicorn refuses a level it does not take after this has said where it is serving. Refused
	before that, naming the levels, and naming the setting where that is where it came from.
	"""

	run("init")
	reached: list[dict[str, typing.Any]] = []
	monkeypatch.setattr("uvicorn.run", lambda app, **given: reached.append(given))
	# **Nor is the port asked of this machine** (`SR#3911`), whose own instance may hold it, so
	# the code before this stopped there rather than at the banner.
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	flagged = run("serve", "--log-level", "verbose", expect=1)

	assert "'verbose' is not a log level." in flagged.output, flagged.output
	assert "A log level is critical, error, warning, info, debug or trace." in flagged.output
	assert "Serving on" not in flagged.output and "Something went wrong" not in flagged.output

	monkeypatch.setenv("SUBROUTINE_LOG_LEVEL", "verbose")
	set_so = " ".join(run("serve", expect=1).output.split())

	assert "The log_level setting is 'verbose', which is not a log level." in set_so, set_so
	assert reached == [], "serve handed uvicorn a level it does not take"


def test_the_log_levels_serve_names_are_the_ones_uvicorn_takes () -> None:
	"""Written out for the refusal, so held to uvicorn's own here."""

	assert tuple(uvicorn.config.LOG_LEVELS) == subroutine.cli.main.LOG_LEVELS


def test_serve_refuses_a_public_url_that_is_not_an_address (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#1257`. A placeholder pasted as given, which is the ordinary way this is got wrong.

	Bound to loopback on purpose: the TLS refusal a few lines away returns early for that, so
	this asserts the new check runs on its own rather than riding on the old one. On a laptop
	nothing would ever have told the operator, and the calendar subscriptions minted from it
	would simply never work.
	"""

	run("init")
	declare(home, '\npublic_url = "https://desk.<your-tailnet>.ts.net"\n')

	result = run("serve", expect=1)

	assert "public_url is set to" in result.output
	assert "<your-tailnet>" in result.output, "it quotes back what was actually written"
	assert "calendar subscriptions" in result.output, (
		"it says what this breaks, not that a string failed to parse"
	)


def test_serve_refuses_without_a_signing_key (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#1254`. A service whose database arrived without ``init`` has no key and nothing said so.

	Reproduced the way the migration produces it: an instance that exists, and a configuration
	file with no ``secret_key`` in it — which is what ``db copy`` into a new service account's
	directories, a restored backup, or a promoted personal install all leave behind. Before
	this, ``serve`` started, ``/healthz`` and ``/readyz`` were green, ``doctor`` said nothing
	needed attention, and the first listing longer than a page raised a ``RuntimeError``.
	"""

	run("init")

	settings = home / "xdg_config_home" / "subroutine" / "config.toml"
	kept = [
		line
		for line in settings.read_text(encoding="utf-8").splitlines(keepends=True)
		if not line.startswith("secret_key")
	]

	assert len(kept) < len(settings.read_text(encoding="utf-8").splitlines()), (
		"init did not write a secret_key, so removing one proves nothing"
	)

	settings.write_text("".join(kept), encoding="utf-8")

	result = run("serve", expect=1)

	assert "no secret_key" in result.output
	assert "page" in result.output, "it says what breaks, not that a setting is missing"
	assert "SUBROUTINE_SECRET_KEY" in result.output, "and both ways out"
	assert "subroutine init" in result.output


def test_serve_starts_in_dev_mode_with_no_signing_key (
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""The refusal above must not fire on the arrangement that is allowed to have no key.

	Without this the guard passes by refusing everything, which is the shape a refusal fails
	in — and ``tests/api_support.py`` builds every application in this suite with ``dev_mode``,
	so the whole of it would be asserting against a program nobody can start.
	"""

	run("init")
	monkeypatch.setenv("SUBROUTINE_SECRET_KEY", "")
	monkeypatch.setenv("SUBROUTINE_DEV_MODE", "1")

	settings = home / "xdg_config_home" / "subroutine" / "config.toml"
	settings.write_text(
		"".join(
			line
			for line in settings.read_text(encoding="utf-8").splitlines(keepends=True)
			if not line.startswith("secret_key")
		),
		encoding="utf-8",
	)

	started: dict[str, typing.Any] = {}

	def instead_of_listening (app: typing.Any, **given: typing.Any) -> None:
		"""Record that serve got as far as handing the application over."""

		started.update(given)

	monkeypatch.setattr("uvicorn.run", instead_of_listening)
	# **Nor is the port asked of this machine** (`SR#3911`), whose own instance may hold it.
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	run("serve")

	assert started, "serve refused, or never reached uvicorn"


def test_serving_bounds_how_long_a_stopping_server_waits (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#567`. Uvicorn waits for ever by default, so one stuck request means no restart.

	Met twice on 2026-08-07 with `/mcp` wedged by `#565`: `systemctl restart` hung, then
	`systemctl stop` hung, and the service went away only when systemd's 90-second
	`TimeoutStopSec` killed it — on the one occasion an operator is least able to wait.

	`#565` removed today's reason for a request to block for ever and cannot remove every
	future one. What can be guaranteed is that the thing can be restarted.
	"""

	run("init")

	passed: dict[str, typing.Any] = {}

	def instead_of_listening (app: typing.Any, **given: typing.Any) -> None:
		"""Record what `serve` would have bound to, rather than binding to it."""

		passed.update(given)

	monkeypatch.setattr("uvicorn.run", instead_of_listening)
	# **Nor is the port asked of this machine** (`SR#3911`), whose own instance may hold it.
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	run("serve")

	assert passed, "serve did not reach uvicorn at all, so this asserts nothing"

	waiting = passed.get("timeout_graceful_shutdown")

	assert waiting == subroutine.cli.main.SHUTDOWN_GRACE_SECONDS

	assert waiting is not None and 0 < waiting <= 30, (
		"an unbounded or very long graceful shutdown is systemd's SIGKILL timeout wearing "
		"another name, and the operator did not choose that one either"
	)


def test_starting_a_server_says_every_transport_it_just_started (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#780`, and Simon's question is the test: *is that instance also running MCP?*

	It is, on every ``serve``, and the line printed named only the agent guide. An operator
	forms a belief about what they have just started and nothing corrects it — `#515`
	inverted, where a plugin reported success with its server dead.

	**Driven rather than asked.** ``api.app.serving()`` is a pure function and testing it
	alone would prove only that it can answer; what shipped broken here was the wire between
	a correct answer and the thing that prints it, six times over during the browser arc.
	So this runs the real command, with only uvicorn replaced.
	"""

	run("init")

	monkeypatch.setattr("uvicorn.run", lambda app, **given: None)
	# **Nor is the port asked of this machine** (`SR#3911`), whose own instance may hold it.
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	printed = run("serve").output

	assert "Serving on http://127.0.0.1:" in printed

	for surface in subroutine.api.app.serving():
		assert surface.path in printed, f"{surface.path} was started and not mentioned"

	assert "/v1/docs/agent" in printed, "the guide is still the thing to read next"
	assert "nothing installed" in printed, "and MCP's line says what a caller needs"

	# `#538`: two MCP paths reach an instance, and this is the one that needs nothing at the
	# caller's end. Announcing the other would send an operator to install a package.
	assert "subroutine mcp" not in printed, "the stdio server is not what just started"

	# **No second address invented where there is none.** A laptop bound to loopback is reached
	# at loopback, and a line repeating the one above it is noise on the commonest case.
	assert "Reached at" not in printed, printed


def _schema_recorded_as (revision: str) -> None:
	"""Record ``revision`` as what the local database is at, as another build would have left it."""

	settings = subroutine.config.load_settings()
	database = pathlib.Path(str(settings.database_url).removeprefix("sqlite:///"))

	# Assigned and closed rather than ``with``, which commits and does not close (`SR#1272`).
	opened = sqlite3.connect(database)

	try:
		opened.execute("UPDATE alembic_version SET version_num = ?", (revision,))
		opened.commit()

	finally:
		opened.close()


def _served (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> tuple[str, list[typing.Any]]:
	"""Run ``serve`` with only uvicorn replaced, and return what it printed and what it started."""

	started: list[typing.Any] = []

	monkeypatch.setattr("uvicorn.run", lambda app, **given: started.append(app))
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	return run("serve").output, started


def test_starting_a_server_over_a_database_that_is_behind_says_so (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5058`: a mistimed deploy printed exactly what a working service prints.

	An instance whose database is behind its build starts, serves what it can still read and
	refuses writes (`SR#973`). ``/readyz`` said so and ``serve`` did not, so the journal of a
	service in that state read as one that had started normally - which is what its operator
	saw on 2026-10-13, after a ``db upgrade`` that had acted on another database.

	The revision is 0.10.0's, which this build knows and is ahead of.
	"""

	run("init")
	_schema_recorded_as("6c708db1582c")

	printed, started = _served(run, monkeypatch)
	expected = subroutine.db.migrate.head_revision()

	assert expected is not None and expected != "6c708db1582c"
	assert (
		f"database is at schema 6c708db1582c, and this build expects {expected}" in printed
	), printed
	assert "Run 'subroutine db upgrade'" in printed, printed
	assert "refuses every write" in printed, printed
	assert started, "and it still starts: serving what can be read is the decision"

	lines = printed.splitlines()
	said = next(index for index, line in enumerate(lines) if "6c708db1582c" in line)

	assert any(
		"/v1" in line for line in lines[:said]
	), "after what it serves, with the other warnings"


def test_starting_a_server_over_a_database_from_a_newer_build_says_to_update_the_software (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5058`: the other direction has another remedy, and ``db upgrade`` is not it."""

	run("init")
	_schema_recorded_as("not-a-revision-anybody-has")

	printed, started = _served(run, monkeypatch)

	assert "not-a-revision-anybody-has" in printed, printed
	assert "Update the software" in printed, printed
	assert "db upgrade" not in printed, printed
	assert "refuses every write" in printed, printed
	assert started


def test_starting_a_server_over_the_schema_it_expects_says_nothing_of_it (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5058`: the line is for a database that disagrees, and most never do."""

	run("init")

	printed, started = _served(run, monkeypatch)

	assert "Serving on" in printed
	assert "Warning" not in printed, printed
	assert "schema" not in printed, printed
	assert started


def test_starting_a_server_does_not_wait_on_a_database_that_does_not_answer (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5058`: asking is the first thing ``serve`` does that waits on the database, so it
	is bounded.

	A database that is not up yet is why ``/readyz`` exists, and one whose host does not answer
	keeps a connection attempt waiting for as long as the operating system goes on trying. The
	server starts regardless and says nothing of a schema it was not told.
	"""

	run("init")

	released = threading.Event()

	def never_answers (application: typing.Any) -> tuple[str, str] | None:
		"""Wait as a connection to a host that is not there waits."""

		released.wait(20)

		return ("This database is at schema late.", "Too late to say.")

	monkeypatch.setattr(subroutine.api.schema, "disagreement", never_answers)
	monkeypatch.setattr(subroutine.cli.main, "SCHEMA_ASKED_FOR_SECONDS", 0.2)

	began = time.monotonic()

	try:
		printed, started = _served(run, monkeypatch)

	finally:
		released.set()

	assert started, printed
	assert time.monotonic() - began < 10, "it waited on the database"
	assert "schema late" not in printed, printed


def test_starting_a_server_survives_a_database_that_cannot_be_asked (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5058`: a line of advice may not be what stops a server from starting."""

	run("init")

	def fails (application: typing.Any) -> tuple[str, str] | None:
		"""Fail as nothing here is expected to."""

		raise RuntimeError("asked and failed")

	monkeypatch.setattr(subroutine.api.schema, "disagreement", fails)

	printed, started = _served(run, monkeypatch)

	assert started, printed
	assert "Warning" not in printed, printed


def test_a_proxied_instance_names_the_address_that_reaches_it (
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#793`, from review `#789`. The line told an agent to use an address reaching nobody.

	`serve` says, of `/mcp`, *an agent needs the address above and a token* — and on the
	deployment this project actually runs, *above* was `http://127.0.0.1:8471` behind a proxy.
	The operator has already said what the real one is: `public_url` is what
	`_refuse_public_bind` reads four lines earlier to decide whether a public bind is safe, and
	this is the same fact serving the same reader.
	"""

	run("init")
	declare(home, '\npublic_url = "https://tasks.example.com"\n')

	monkeypatch.setattr("uvicorn.run", lambda app, **given: None)
	# **Nor is the port asked of this machine** (`SR#3911`), whose own instance may hold it.
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	printed = run("serve", "--host", "0.0.0.0").output

	assert "Reached at https://tasks.example.com" in printed, printed
	assert "Serving on http://0.0.0.0:" in printed, "the socket it bound is still worth saying"

	# The order matters: *the address above* has to be the reachable one by the time the
	# surfaces are listed, or the sentence points at the wrong line.
	assert printed.index("Reached at") < printed.index("/mcp"), printed


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.1.2.3", "::1", "[::1]"])
def test_a_loopback_bind_is_recognised_however_it_is_written (host: str) -> None:
	"""Including ``localhost``, which is the case the check exists to allow.

	``ipaddress`` cannot parse a name, so refusing to serve on ``localhost`` because it is not
	spelled ``127.0.0.1`` would be the check failing on its own best case.
	"""

	assert subroutine.config.is_loopback(host)


def test_a_wildcard_bind_is_not_loopback_even_though_it_includes_it () -> None:
	"""It accepts a connection from anywhere the machine has an address, which is the point."""

	assert not subroutine.config.is_loopback("0.0.0.0")
	assert not subroutine.config.is_loopback("::")
	assert not subroutine.config.is_loopback("192.168.0.5")


def test_public_url_over_https_is_what_makes_a_public_bind_acceptable (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""The correct production setup: a TLS-terminating proxy in front."""

	run("init")
	declare(home, '\npublic_url = "http://tasks.example.com"\n')

	plain = run("serve", "--host", "0.0.0.0", expect=1)

	assert "not an https:// address" in plain.output, "and it says why this one did not count"


def test_an_ambiguous_workspace_is_refused_in_words_a_terminal_can_act_on (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#1259`. Two refusals for one condition, one command apart, and one was unusable.

	``add`` goes through the personal path and answers with the two spellings a person can
	type. ``agent create`` goes through ``_administering`` and therefore over the wire, so what
	reached the terminal was the API's own refusal unchanged: it named ``workspace_id``, which
	is not something anybody can type here, and offered *"use a token pinned to one"* — advice
	for the person receiving a credential, in front of the person issuing one.

	The routing is right and is not what changed. `#547` already says each surface renders the
	field in its own vocabulary; the terminal was the surface not doing it.
	"""

	with served(tmp_path) as remote:
		subprocess.run(
			[
				sys.executable, "-m", "subroutine", "workspace", "create",
				"second", "Second",
			],
			env={
				**os.environ,
				"XDG_CONFIG_HOME": str(remote.home / "config"),
				"XDG_DATA_HOME": str(remote.home / "data"),
				"XDG_STATE_HOME": str(remote.home / "state"),
			},
			capture_output=True,
			text=True,
			check=True,
		)

		declare(home, f'\n[connections.work]\nurl = "{remote.url}"\n')
		subroutine.credentials.store("work", remote.token)

		result = run("-c", "work", "agent", "create", "claude", expect=1)

	assert "workspace_id" not in result.output, (
		"a field name from a problem document is not something anybody can type at a terminal"
	)
	assert "token pinned to one" not in result.output, (
		"that is advice for whoever receives the credential, not for whoever issues it"
	)
	assert "subroutine -w <workspace> agent create" in result.output
	# **Not `use`, since decision `#3831`**: `agent create` never reads it, so offering it sent
	# `#3248`'s reader round the same refusal twice.
	assert "subroutine use" not in result.output
	assert "second" in result.output, "and it still names the workspaces there are"


def test_a_token_is_printed_once_and_not_stored_by_default (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""Writing a narrow token into ``credentials.toml`` would silently narrow the local CLI."""

	run("init")

	result = run("token", "create", "--title", "My laptop")
	secret = next(word for word in result.output.split() if word.startswith("sr_"))

	assert "only time it is shown" in result.output
	# **The whole rule for the variable** (`SR#4028`, L-8 (4)): half of it names one no shell exports.
	assert "not a letter or a digit as an underscore" in " ".join(result.output.split()), result.output
	assert subroutine.credentials.read_file() == {}
	assert secret not in (
		home / "xdg_config_home" / "subroutine" / "config.toml"
	).read_text(encoding="utf-8")


def test_a_token_can_be_stored_against_a_connection_on_request (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""``--store`` is the opt-in, and it writes to the private file rather than the public one."""

	run("init")

	result = run("token", "create", "--store", "work")
	secret = next(word for word in result.output.split() if word.startswith("sr_"))

	assert subroutine.credentials.read_file() == {
		"work": subroutine.credentials.Stored(token=secret)
	}
	assert subroutine.credentials.permission_warning() is None


def test_a_token_is_stored_only_under_a_name_a_connection_could_have (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#3907`, M-17 (a) of the cold review of 2026-09-28: ``--store "My Laptop"`` broke everything.

	It wrote ``[My Laptop]`` into the credentials file, which no TOML reader accepts, so every
	command after it failed; and ``--store Work`` wrote ``[Work]``, which no connection reads.
	**The name is checked as ``connections add`` checks one, before anything is minted.**
	"""

	run("init")

	refused = run("token", "create", "--store", "My Laptop", expect=1)

	assert "cannot be a connection name" in refused.output, refused.output
	assert "sr_" not in refused.output, "a token was minted before its name was refused"
	assert subroutine.credentials.read_file() == {}

	stored = run("token", "create", "--store", "Work")
	secret = next(word for word in stored.output.split() if word.startswith("sr_"))

	assert subroutine.credentials.read_file() == {"work": subroutine.credentials.Stored(token=secret)}


def test_a_service_account_is_created_with_a_role_it_can_work_with (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""An account with no role authenticates and can do nothing, which reads as a broken token."""

	run("init")

	result = run("token", "create", "--service-account", "claude")

	assert "Created service account claude" in result.output
	assert subroutine.domain.tokens.SERVICE_ACCOUNT_ROLE in result.output


def test_creating_a_service_account_does_not_break_the_local_to_do_list (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""Setting up an agent must not cost you your own list.

	Local mode picks the sole account when there is one (§12.1a). Service accounts were counted
	until 2026-07-30, so the command §12.3a exists for immediately broke ``subroutine add``
	with "this database has more than one account". A machine identity was never a candidate
	for the answer to *whose* to-do list this is.
	"""

	run("init")
	run("add", "Pay the gas bill")
	run("token", "create", "--service-account", "claude")

	assert "Added: Buy milk" in run("add", "Buy milk").output
	assert "Pay the gas bill" in run("ls").output


def test_issuing_a_second_token_for_one_agent_reuses_the_account (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	""""That name is taken" would be a strange thing to say about the account you asked for."""

	run("init")
	run("token", "create", "--service-account", "claude")

	again = run("token", "create", "--service-account", "claude")

	assert "Created service account" not in again.output


def test_a_scoped_token_cannot_mint_itself_a_wider_one (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""The privilege escalation this file exists to prevent recurring.

	`token create` resolved the operator with no token at all, so an agent holding a credential
	scoped to `task:read` could not add a task and *could* mint itself an unrestricted one — it
	was authorised as the sole human, which after `init` is a superuser. Two commands defeated
	§7.4's whole least-privilege model, and §12.1a's promise that "the check runs in local mode
	exactly as it runs over HTTP" was false for the one command that hands out authority.
	"""

	run("init")

	issued = run("token", "create", "--service-account", "claude", "--scope", "task:read")
	narrow = next(word for word in issued.output.split() if word.startswith("sr_"))

	monkeypatch.setenv("SUBROUTINE_TOKEN", narrow)

	# The baseline: this token cannot write, and says so usefully.
	refused = run("add", "agent writing", expect=1)

	assert "task:write" in refused.output

	# And it cannot route around that by issuing itself a better one.
	escalation = run("token", "create", "--title", "escalated", expect=1)

	assert "cannot grant more" in escalation.output
	assert "task:read" in escalation.output, "and it says what the presented token allows"
	assert not re.search(r"sr_[0-9a-f]{8}_", escalation.output), "no credential was printed"

	# The legitimate case still works: same scopes, or fewer.
	narrower = run("token", "create", "--title", "fine", "--scope", "task:read")

	assert re.search(r"sr_[0-9a-f]{8}_", narrower.output)


def test_one_command_sets_an_agent_up_and_what_it_records_works (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#339`, and the whole of `#338` in one test: what the command records is the deliverable.

	Not "a token was issued" — that was already true. The claim is that following this command
	produces a shell that acts as the agent and is bounded to one project, which is what `#346`
	measured was *not* happening.

	**The deliverable was a printed environment line until `#1449`**, and this test followed it
	by setting the variable. It is ``--store`` now, because on the commonest setup — an agent
	inside an editor — nobody launches a session, so there was no environment to set it in.

	**The change makes this test stronger rather than equivalent.** Setting a variable replaced
	the identity for everything in the process, so the old version could assert what the agent
	sees and had nothing to say about the person; the last two assertions below could not have
	been written. That the operator is still themselves, unbounded, in the same directory, is
	half of what `#1449` is for.
	"""

	run("init", "--username", "si", "--workspace", "Projects")
	run("project", "create", "web", "Website")
	run("project", "create", "ops", "Operations")
	run("add", "Fix the header +web")
	run("add", "Rotate the certificates +ops")

	made = run(
		"agent", "create", "claude", "--project", "web", "--scope", "task:read", "--store"
	).output

	assert "Created service account claude" in made
	assert "claude (agent)" in made, "checked by presenting it, not by describing it"
	assert "This credential may do task:read; projects web." in made, made
	assert "as the agent on connection 'local'" in made

	# **Do what it says and see what happens** — the only version of this check worth anything.
	# Both halves of the claim: the agent's shell is the agent, and it is bounded.
	monkeypatch.setenv(subroutine.connections.DEFAULT_AGENT_WHEN, "1")

	assert "claude (agent)" in run("whoami").output
	assert "si (person)" not in run("whoami").output

	listed = run("list").output

	assert "Fix the header" in listed
	assert "Rotate the certificates" not in listed, "the other project is out of reach"

	# And the person, in the same directory, unchanged and unbounded.
	monkeypatch.delenv(subroutine.connections.DEFAULT_AGENT_WHEN)

	assert "si (person)" in run("whoami").output
	assert "Rotate the certificates" in run("list").output


def test_whoami_on_a_read_only_local_connection_says_the_session_only_reads (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#5126`, decision `#5097`: a local connection presents no credential to carry the flag, so
	the line is said from the connection's own setting - beside the installation's
	permissions, which
	are listed as what the session reads with and would otherwise read as what it may change."""

	run("init", "--username", "si", "--workspace", "Projects")

	assert subroutine.domain.authentication.READ_ONLY not in run("whoami").output

	settings = home / "xdg_config_home" / "subroutine" / "config.toml"

	with settings.open("a", encoding="utf-8") as handle:
		handle.write("\n[connections.local]\nread_only = true\n")

	said = run("whoami").output

	assert subroutine.domain.authentication.READ_ONLY in said, said
	assert "instance:admin" in said, said


def test_agent_create_says_whom_the_agent_answers_to (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#3348`. Whoever runs it becomes the agent's parent, and the command says who that is.

	For a person that is the whole of it: the person is the parent and answers for it, so there
	is nothing to hand over and nothing more to say.
	"""

	run("init", "--username", "jo", "--workspace", "Acme")

	made = run("agent", "create", "web").output

	assert "Account parent: jo." in made, made
	assert "Answers to" not in made, "the parent is the person, so saying it twice is noise"
	assert "user transfer" not in made, "there is nothing to hand over"


@pytest.mark.parametrize("several", [False, True], ids=["one connection", "two"])
def test_an_agent_made_by_an_agent_says_how_its_person_takes_it_on (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	home: pathlib.Path,
	several: bool,
) -> None:
	"""`#3348`: the printed command is the remedy, so it is run as printed - by both of them.

	An agent that may make accounts becomes the parent of every agent it makes (decision
	`#473`), so a question the new one hands back reaches it before any person (`#2700` §3).
	Twice on 2026-09-23 a session acting as such an agent gave a project its agent, and only
	``whoami`` afterwards showed it. The output names the parent and the command that makes
	the person at the end of the chain the parent instead. It also says an agent cannot run
	that command, which is a claim too, so it is checked.

	**Naming this machine's own connection where there is another** (`SR#5963`): a bare command
	reaches whichever is in force when it is run, and jo runs this one somewhere else.
	"""

	run("init", "--username", "jo", "--workspace", "Acme")

	if several:
		declare(home, '\n[connections.work]\nurl = "https://127.0.0.1:9"\n')

	issued = run("user", "create", "claude", "--agent", "--superuser", "--terminal").output
	run("user", "add", "claude", "--workspace", "acme", "--role", "member")
	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in issued.split() if word.startswith("sr_"))
	)

	made = run("agent", "create", "web", "--workspace", "acme").output

	assert "Account parent: claude. Answers to jo." in made, made
	assert "A question it hands back goes to claude first." in made

	command = f"subroutine {'-c local ' if several else ''}user transfer web --to jo"

	# **If they may make accounts** (`SR#5345`): handing an agent over asks that of whoever runs it.
	assert (
		f"jo runs '{command}' if they may make accounts, or asks somebody who may - an agent "
		"cannot."
	) in " ".join(made.split()), made

	# As the line says, the agent cannot take this step for the person.
	refused = run(*command.split()[1:], expect=1).output

	assert "handing an agent to somebody else is a person's act" in refused, refused

	# And the person can, exactly as printed.
	web = next(word for word in made.split() if word.startswith("sr_"))
	monkeypatch.delenv("SUBROUTINE_TOKEN")

	run(*command.split()[1:])

	monkeypatch.setenv("SUBROUTINE_TOKEN", web)

	answer = run("whoami").output

	assert "Account parent: jo." in answer, answer
	assert "Answers to" not in answer


def test_agent_create_s_help_names_who_may_hand_an_agent_over (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5525`: the help said only a person may run the command that hands an agent over, where
	it takes a person who may make accounts, as the line above says and the instance refuses."""

	said = " ".join(run("agent", "create", "--help").output.split())

	assert "only a person who may make accounts can run" in said, said
	assert "only a person may run" not in said, said


def test_setting_an_agent_up_reaches_a_served_instance (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The case it exists for: the machine an agent runs on holds no database of its own."""

	made = run("-c", "work", "agent", "create", "claude").output

	assert "Created service account claude" in made
	assert "claude (agent)" in made

	# **Over the wire too** (`#3348`): the parent comes back in `/v1/me`, and a field a body left
	# out would read as nothing to say rather than as a failure. It is checked against the
	# operator the closing line names, which is asked for separately, before anything is minted.
	operator = made.split("its shell acts as ")[1].split(",")[0]

	assert f"Account parent: {operator}." in made, made

	# **This asserted `SUBROUTINE_TOKEN_WORK=` until `#1449`.** The command's answer used to be
	# an environment line for somebody to set by hand, and on the commonest setup — an agent
	# inside an editor — nobody launches the agent, so there was no environment to set it in and
	# the instruction could not be followed. `--store` is the answer now, and the command still
	# has to say that half the job is outstanding when it was not given.
	assert "--store" in made, "the half that is not done is named"
	assert "SUBROUTINE_TOKEN_WORK=" not in made

	assert "claude" in run("-c", "work", "token", "list").output
	assert "claude" not in run("-c", "local", "token", "list").output


def test_an_agents_credential_is_stored_beside_the_operators_and_not_over_it (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#1449`: setting an agent up on a machine somebody works on takes nothing away.

	The objection ``token create --store`` was written around is that a narrow credential written
	under a connection silently narrows the operator's own CLI. **Two slots is what answers it**,
	rather than an argument — and this drives the command rather than the function underneath,
	because which slot is written is decided in the CLI.
	"""

	before = subroutine.credentials.read_file()["work"]

	made = run("-c", "work", "agent", "create", "claude", "--store").output

	assert "as the agent on connection 'work'" in made
	assert "CLAUDECODE" in made, "the condition is named where it is set up, not only in a file"

	after = subroutine.credentials.read_file()["work"]

	assert after.agent_token is not None
	assert after.token == before.token, "the operator's own credential is untouched"
	assert after.agent_token != after.token


def test_the_person_and_the_agent_at_one_machine_each_write_under_their_own_name (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#1449`'s done-when, driven: one machine, one directory, one file, two principals.

	**Both directions or neither.** A test that only sets the marker cannot tell this apart from
	the agent's token having simply replaced the operator's, which is the outcome the second slot
	exists to avoid — and it is what a single-direction test of the old ``SUBROUTINE_TOKEN``
	remedy would have reported as success.
	"""

	run("-c", "work", "agent", "create", "claude", "--store")

	monkeypatch.setenv(subroutine.connections.DEFAULT_AGENT_WHEN, "1")
	as_agent = run("-c", "work", "whoami").output

	monkeypatch.delenv(subroutine.connections.DEFAULT_AGENT_WHEN)
	as_person = run("-c", "work", "whoami").output

	assert "claude (agent)" in as_agent
	assert "claude (agent)" not in as_person

	# **And it says why, on the one surface that will be read.** `subroutine connections`
	# reports the source for every connection and §1.4 hides it until there are two, which is
	# exactly the machine this arrives on — so a credential chosen by an unseen condition would
	# stay unseen. Said only where it happened, because a line true of every run is noise.
	assert subroutine.connections.DEFAULT_AGENT_WHEN in as_agent
	assert subroutine.connections.DEFAULT_AGENT_WHEN not in as_person


def test_credentials_can_be_administered_on_a_machine_that_holds_no_database (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#348`, end to end over a real socket: the case both of our machines are in.

	The three commands that set an agent up opened a local database, because §12.4 requires
	the administrative commands to work when the service will not start. Where the work lives
	on a *served* instance there is no local database to open, so they refused by name — on
	the machine somebody is setting the agent up on.
	"""

	issued = run("-c", "work", "token", "create", "--title", "Minted from here").output
	prefix = re.search(r"sr_([0-9a-f]{8})_", issued)

	assert prefix is not None, "a credential was issued against the remote instance"

	listed = run("-c", "work", "token", "list").output

	assert "Minted from here" in listed
	assert prefix.group(1) in listed

	revoked = run("-c", "work", "token", "revoke", prefix.group(1)).output

	assert "stops working immediately" in revoked

	# And the local instance is untouched by any of it, which is what makes `-c` meaningful.
	assert "Minted from here" not in run("token", "list").output


def test_administering_credentials_goes_where_writes_go (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""No flag decides the route — the connection does, the same one `add` would write to.

	A flag would have left the bare command still failing on every machine whose work is on a
	served instance, which is the complaint this fixes.
	"""

	# The whole address, because `use` names a place to work rather than a server — the remote
	# instance's workspace is `acme`, and a bare connection name leaves the other half unsaid.
	run("use", "work/acme")
	run("token", "create", "--title", "Minted after use")

	assert "Minted after use" in run("token", "list").output
	assert "Minted after use" not in run("-c", "local", "token", "list").output


def test_a_credential_can_be_restricted_to_one_project_from_the_command_line (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#216`: the narrowest credential the CLI could issue was wider than the API's.

	This is the only *enforcement* in the agent-identity milestone. Everything else records
	who did something; this is what stops an agent set up for one project touching another —
	and until now the surface people actually use to set an agent up could not ask for it.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")
	run("project", "create", "ops", "Operations")
	run("add", "Fix the header +web")
	run("add", "Rotate the certificates +ops")

	issued = run("token", "create", "--service-account", "web", "--project", "web")

	assert "This credential may do everything its owner can do; projects web." in issued.output
	assert "Each of its projects includes anything filed underneath it." in issued.output, (
		"the subtree is the part nobody would guess from what they typed"
	)

	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in issued.output.split() if word.startswith("sr_"))
	)

	listed = run("list").output

	assert "Fix the header" in listed
	assert "Rotate the certificates" not in listed, "the other project is not reachable"

	# Not merely absent from a listing: the project itself does not resolve, which is what
	# §7.3a means by a restriction hiding rather than forbidding.
	assert "no project 'ops'" in run("list", "--project", "ops", expect=1).output


def test_a_project_restriction_reaches_everything_under_it (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""A restriction that stopped at one level would be useless on any real tree (§7.3).

	**The sibling is what makes this test able to fail.** Asserting only that the child's work
	is visible passes just as well against a credential restricted to nothing at all — which
	is exactly what it did when the restriction was falsified, while the other three tests
	caught it. A subtree claim needs something outside the subtree.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "SR", "Subroutine")
	run("project", "create", "web", "Web UI", "--parent", "SR")
	run("project", "create", "ops", "Operations")
	run("add", "Build the login page +web")
	run("add", "Rotate the certificates +ops")

	issued = run("token", "create", "--service-account", "core", "--project", "SR")

	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in issued.output.split() if word.startswith("sr_"))
	)

	listed = run("list").output

	assert "Build the login page" in listed, "a sub-project comes with its parent"
	assert "Rotate the certificates" not in listed, "and a sibling of the parent does not"


def test_a_restricted_credential_reads_back_the_key_that_was_typed (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`project_scope` stores ids, and a person who typed `WEB` is owed `WEB` back (`#203`)."""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")

	issued = run("token", "create", "--service-account", "web", "--project", "web")

	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in issued.output.split() if word.startswith("sr_"))
	)

	assert "This credential may do everything its owner can do; projects web." in run("whoami").output

	scoped = json.loads(run("whoami", "--json").output)[0]["credential"]

	# The id is still reported, because it is what is stored and what the API takes.
	assert scoped["project_scope_keys"] == ["web"]
	assert scoped["project_scope"] != ["web"]


def test_a_project_named_in_two_workspaces_is_refused_rather_than_picked (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""A key is unique per workspace, not per instance (§5.2).

	Guessing would hand an agent authority over the wrong tree, and nothing downstream could
	notice — the credential works, against the wrong project.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")
	run("workspace", "create", "acme", "Acme")
	run("-w", "acme", "project", "create", "web", "Acme website")

	refused = run("token", "create", "--username", "si", "--project", "web", expect=1)

	assert "More than one workspace" in refused.output
	assert "acme, personal" in refused.output
	assert "--workspace" in refused.output, "and it says how to settle it"

	# Named, it resolves — and the two are different projects, so this is the whole fix.
	assert "in acme only; projects web" in run(
		"token", "create", "--username", "si", "--workspace", "acme", "--project", "web"
	).output


def test_a_mistyped_project_is_refused_before_a_credential_exists (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The API takes ids it cannot check; a key typed by a person can be checked, so it is.

	A credential naming a project that does not exist is refused everywhere it is presented,
	for a reason nobody can see — and the secret has already been shown once and cannot be
	recovered, so minting it and finding out later is the expensive order.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	refused = run("token", "create", "--username", "si", "--project", "nope", expect=1)

	assert "no project 'nope'" in refused.output
	assert "sr_" not in refused.output, "nothing was minted"
	assert "nope" not in run("token", "list").output


def test_whoami_names_the_account_and_where_its_authority_comes_from (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The plain case: one person, one installation, no credential in sight (`#336`).

	Local mode has no token by design (§12.1a), so "via the local database" is the honest
	answer rather than a missing field — and it is the sentence that tells somebody reading
	this on a machine where an agent also works that *they* are the one asking.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	answer = run("whoami").output

	assert "si (person)" in answer
	assert "via the local database" in answer
	assert "personal" in answer, "and where that authority reaches"


def test_whoami_says_what_each_permission_over_the_installation_covers (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#4568`, decision `#4524`: ``instance:user_create`` gated eight acts and said none of them.

	Its name says *create*, and it lets its holder mark people as having left and act for them, so
	a holder is told that in the line naming it - as ``task:write`` says it covers documents
	(`#703`). Both permissions over the installation say what they cover.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	answer = run("whoami").output
	line = next(one for one in answer.splitlines() if "Over the installation itself" in one)

	assert (
		"instance:user_create (accounts - making them, marking them as having left, and issuing "
		"and revoking their credentials)" in " ".join(answer.split())
	), answer
	assert "instance:admin (this installation - " in line, line


def test_whoami_tells_two_principals_on_one_machine_apart (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""**The question `#338` rests on**: which of the machine's credentials is this command.

	An agent and its operator share a machine, a shell and a connection, and differ only in
	which credential the process holds (`#337`). Until `#336` nothing could be asked — the
	nuc14 agent inferred its own identity by watching a token's ``last_used_at`` move, which
	is ingenious and is a statement about what was missing.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	issued = run("token", "create", "--service-account", "claude", "--title", "the agent")
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))

	assert "si (person)" in run("whoami").output

	monkeypatch.setenv("SUBROUTINE_TOKEN", secret)

	agent = run("whoami").output

	assert "claude (agent)" in agent
	assert "the agent" in agent, "named by the title, which is what `token list` shows"
	assert "si (person)" not in agent


def test_whoami_names_an_agents_account_parent_and_nothing_for_a_person (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#2789`. An agent hands a question nobody assigned to its account parent (`#2700` §3).

	No command named that account, so the rule sent an agent to guess. A person answers for
	themselves and is told nothing, which keeps a personal instance's ``whoami`` as it was.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	issued = run("token", "create", "--service-account", "claude", "--title", "the agent")
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))

	assert "Account parent" not in run("whoami").output

	monkeypatch.setenv("SUBROUTINE_TOKEN", secret)

	agent = run("whoami").output

	assert "Account parent: si." in agent, agent
	assert "Answers to" not in agent, "the parent is the person, so saying it twice is noise"


def test_whoami_says_what_a_narrowed_credential_is_limited_to (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""What a credential *withholds* is the part worth printing (§13.1).

	An agent should not have to discover its own authority by being refused things, and the
	permissions are stated on the row where the credential narrowed them rather than on every
	row — an unnarrowed owner would otherwise be handed twenty keys they already hold.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	issued = run(
		"token",
		"create",
		"--service-account",
		"claude",
		"--workspace",
		"personal",
		"--scope",
		"task:read",
	)

	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in issued.output.split() if word.startswith("sr_"))
	)

	answer = run("whoami").output

	assert "This credential may do task:read; in personal only." in answer, answer
	assert "may: task:read" in answer


def test_whoami_hands_a_script_the_permissions_it_has_to_act_on (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""The scripted path reports the whole answer, including what the printed one condenses."""

	run("init", "--username", "si", "--workspace", "Personal")

	issued = run("token", "create", "--service-account", "claude", "--scope", "task:read")

	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in issued.output.split() if word.startswith("sr_"))
	)

	answer = json.loads(run("whoami", "--json").output)

	assert [entry["user"]["username"] for entry in answer] == ["claude"]
	assert answer[0]["credential"]["scopes"] == ["task:read"]
	assert answer[0]["credential"]["narrows"] is True
	assert answer[0]["workspaces"][0]["permissions"] == ["task:read"]

	# The secret is never in it, in any form.
	assert "sr_" not in run("whoami", "--json").output


def test_a_service_account_token_actually_works_over_http (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The role a service account is given has to grant what the CLI claims it does.

	This was asserted by string-matching the word "contributor" in the command's own output —
	a true assertion that proved nothing. An account with no usable membership authenticates
	and can do nothing, which reads as a broken token rather than a missing role.
	"""

	run("init", "--workspace", "Personal")

	issued = run("token", "create", "--service-account", "claude")
	token = next(word for word in issued.output.split() if word.startswith("sr_"))

	environment = {
		**os.environ,
		"XDG_CONFIG_HOME": str(home / "xdg_config_home"),
		"XDG_DATA_HOME": str(home / "xdg_data_home"),
		"XDG_STATE_HOME": str(home / "xdg_state_home"),
	}

	with serving(environment) as url:
		headers = {"authorization": f"Bearer {token}"}

		created = httpx.post(
			f"{url}/v1/tasks", json={"text": "written by the agent"}, headers=headers
		)

		assert created.status_code == 201, created.text
		assert created.json()["title"] == "written by the agent"

		# And it can read back what it wrote, which needs the read half of the role too.
		assert httpx.get(f"{url}/v1/tasks", headers=headers).status_code == 200


def test_a_token_is_never_issued_against_an_unusable_credentials_file (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`--store` committed the token before it could store or print it.

	With a malformed `credentials.toml`, the command died with a traceback after `commit()` —
	leaving a live, unrevoked credential whose secret was never displayed and cannot be
	recovered, because only a hash is kept (§7.4). Every retry made another orphan.
	"""

	run("init")

	broken = home / "xdg_config_home" / "subroutine" / "credentials.toml"
	broken.parent.mkdir(parents=True, exist_ok=True)
	broken.write_text("[work\ntoken =\n", encoding="utf-8")

	result = run("token", "create", "--store", "work", expect=1)

	assert "not valid TOML" in result.output
	assert not re.search(r"sr_[0-9a-f]{8}_", result.output), "nothing was printed"

	# The refusal happened before anything was issued.
	assert _tokens_in(home) == 0, "a credential was minted and stranded"


def test_a_credential_for_a_person_and_one_for_a_machine_are_different_commands (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#207`. One flag answered two questions and got each of them wrong at an edge.

	``--service-account`` meant both "who is this for" and "make a machine identity if there
	is none", so naming a *person* issued that person's credential and said nothing — under a
	flag whose stated subject is machines. `#196` had no honest command to document because of
	it: both published pages told the operator to type ``--username``, which did not exist.

	Two flags, each answering one question and each true of what it does.
	"""

	run("init")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	issued = run("token", "create", "--username", "thomas", "--title", "Thomas's laptop").output

	assert re.search(r"sr_[0-9a-f]{8}_", issued), "the documented command issues a credential"
	assert "service account" not in issued.lower(), "and does not report making one"

	# Thomas is still a person. The flag that would have said otherwise now refuses.
	refused = run("token", "create", "--service-account", "thomas", expect=1).output

	assert "not a machine identity" in refused
	assert "--username thomas" in refused, "and names the flag that does what they meant"

	# The machine half is untouched: it still creates, and still reuses on a second call.
	created = run("token", "create", "--service-account", "claude").output

	assert "Created service account claude" in created

	again = run("token", "create", "--service-account", "claude").output

	assert "Created service account" not in again, "a second token for one agent is ordinary"


def test_a_credential_is_never_issued_for_an_account_that_could_not_use_it (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#207`, the other half. It minted tokens that were dead on arrival.

	``authenticate`` refuses a token whose owner is inactive, so issuing one for a deactivated
	account produced a credential that was accepted, printed, possibly stored — and then
	refused the first time anybody used it, with a message about the account rather than about
	the command that made it.

	Absent and deactivated get different sentences, because they have different remedies and
	the wrong one sends somebody at a name that is already taken.
	"""

	run("init")
	run("user", "create", "thomas", "--name", "Thomas Anderson")

	_deactivate(home, "thomas")

	stopped = run("token", "create", "--username", "thomas", expect=1).output

	assert "deactivated" in stopped
	assert "Reactivate" in stopped
	assert not re.search(r"sr_[0-9a-f]{8}_", stopped), "and nothing was issued"
	assert _tokens_in(home) == 0

	missing = run("token", "create", "--username", "bob", expect=1).output

	assert "no account called 'bob'" in missing
	assert "user create bob" in missing, "which is the remedy for this one and not the other"


def _deactivate (home: pathlib.Path, username: str) -> None:
	"""Switch an account off, the way an administrator eventually will."""

	engine = sqlalchemy.create_engine(
		f"sqlite:///{home / 'xdg_data_home' / 'subroutine' / 'subroutine.db'}"
	)

	try:
		with engine.begin() as connection:
			connection.execute(
				sqlalchemy.text("update user set is_active = 0 where username = :name"),
				{"name": username},
			)

	finally:
		engine.dispose()


def test_an_administrative_refusal_names_the_file_the_bad_credential_is_in (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#199`. `#175`'s fix reached the item commands and not the ones beside them.

	`domain.local.principal` takes a `token_source` so a refusal can name where the credential
	came from; `clients/local.py` passed it and the administrative path that then served `token
	create`, `token list` and `token revoke` did not (it went with `SR#3936`). So an unusable token in
	`credentials.toml` produced "the token supplied could not be used" and a remedy that goes in
	a circle: issuing another does not remove the one in the file refusing every command.

	Asserted **against the ordinary command as well**, because the defect was invisible from
	either side alone — each message reads perfectly well until they are put side by side, and
	the pair is what says the two paths agree.
	"""

	run("init")

	stored = home / "xdg_config_home" / "subroutine" / "credentials.toml"
	stored.parent.mkdir(parents=True, exist_ok=True)
	stored.write_text('[local]\ntoken = "sr_deadbeef_nonsense"\n', encoding="utf-8")

	for command in (("list",), ("token", "list")):
		output = run(*command, expect=1).output

		assert "credentials.toml" in output, f"'{' '.join(command)}' does not say where it read it"
		assert "Remove it from" in output, f"'{' '.join(command)}' does not say what to do"


def _tokens_in (home: pathlib.Path) -> int:
	"""Count the credentials in the installation under this temporary home."""

	path = home / "xdg_data_home" / "subroutine" / "subroutine.db"

	if not path.exists():
		return 0

	engine = sqlalchemy.create_engine(f"sqlite:///{path}")

	try:
		with engine.connect() as connection:
			return int(
				connection.execute(
					sqlalchemy.text("select count(*) from api_token")
				).scalar_one()
			)

	finally:
		engine.dispose()


def test_a_credential_can_be_listed_and_revoked (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#156`. `revoked_at` was read on every request since M1 and nothing could set it.

	So an instance could issue credentials and never take one back — survivable for a single
	user on their own machine, and the whole safety model for the case Simon described: a
	month's freelancing on somebody else's instance, where access has to end.
	"""

	run("init")

	issued = run("token", "create", "--title", "Acme")
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))
	prefix = secret.split("_")[1]

	listed = run("token", "list")

	assert prefix in listed.output
	assert "Acme" in listed.output
	assert "no expiry" in listed.output

	# It works, and then it does not — immediately, because the column is read on every
	# request rather than cached at issue.
	monkeypatch.setenv("SUBROUTINE_TOKEN", secret)

	assert run("add", "while it works").exit_code == 0

	monkeypatch.delenv("SUBROUTINE_TOKEN")
	run("token", "revoke", prefix)

	monkeypatch.setenv("SUBROUTINE_TOKEN", secret)
	refused = run("add", "after it is revoked", expect=1)

	assert "not accepted" in refused.output


def test_revoking_twice_reports_when_it_actually_stopped (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""The second caller wants the credential dead, which it is.

	Rewriting the instant would lose when it stopped — which is the fact somebody re-running
	this under pressure is trying to establish.
	"""

	run("init")

	issued = run("token", "create", "--title", "Acme")
	prefix = next(word for word in issued.output.split() if word.startswith("sr_")).split("_")[1]

	run("token", "revoke", prefix)
	again = run("token", "revoke", prefix)

	assert "already revoked" in again.output


def test_a_token_can_be_given_an_expiry_and_stops_working_after_it (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#156`: `expires_at` was settable by `issue_token` and by no command.

	Enforced at `authentication.py`'s expiry check, which has also been there since M1 — so
	this is the other half of the same gap, and the one that ends access without anybody
	having to remember on the day.
	"""

	run("init")

	dead = run("token", "create", "--title", "last month", "--expires", "2020-01-01")
	stale = next(word for word in dead.output.split() if word.startswith("sr_"))

	assert "expired" in run("token", "list").output

	monkeypatch.setenv("SUBROUTINE_TOKEN", stale)

	assert "not accepted" in run("add", "too late", expect=1).output


def test_an_expiry_names_a_whole_day_and_the_token_lives_through_it (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""§6.5's reading of a deadline, applied to a credential.

	A token that stopped at the midnight *starting* the day somebody named would be a
	surprise arriving at the worst possible moment — most of a day earlier than they meant.
	"""

	run("init")

	# **The instance's today, not the machine's** (`#233`). The runner is UTC and the instance
	# is an hour ahead of it, so between 23:00 and midnight `date.today()` names a day that
	# ended here an hour ago — and the token issued "through today" is already expired when the
	# listing is read. One hour a night, every night the offset is not zero.
	today = datetime.datetime.now(zoneinfo.ZoneInfo(INSTANCE_ZONE)).date().isoformat()
	issued = run("token", "create", "--title", "through today", "--expires", today)
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))

	assert f"until {today}" in run("token", "list").output

	monkeypatch.setenv("SUBROUTINE_TOKEN", secret)

	assert run("add", "still valid on the named day").exit_code == 0


def test_a_whole_token_is_refused_where_a_prefix_belongs (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""It would work, which is exactly why it must not.

	The prefix is right there in the string, so accepting it costs nothing to implement and
	puts a live credential into shell history and into `ps` output for every process on the
	machine — the one thing §7.4 never lets a secret do.
	"""

	run("init")

	issued = run("token", "create", "--title", "Acme")
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))

	refused = run("token", "revoke", secret, expect=1)

	assert "whole token" in refused.output
	assert secret.split("_")[1] in refused.output, "it says which part to use instead"

	# And the forgiving half: the scheme-prefixed spelling of the *prefix* is taken, because
	# a ref accepts `42` and `#42` for the same reason.
	assert "Revoked" in run("token", "revoke", "_".join(secret.split("_")[:2])).output


def test_an_empty_connection_keeps_its_heading (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#269`. A reachable instance with nothing in it must not read as a broken one.

	Simon wired up a connection, saw it in `subroutine connections`, ran `subroutine list`, and
	saw only `Local` — because the new instance had no items yet and `_grouped` skipped it. He
	went back to check two configuration files and a token, all of which were correct. The
	absence carried a meaning it had not earned.

	The failure line only appears for a connection that *errored*, so before this there was
	nothing anywhere in the output separating "reachable and empty" from "not reachable".
	"""

	run("done", "work/acme/1")

	listed = run("ls").output

	assert "work" in listed, "the connection is still named"
	assert "Nothing here." in listed
	assert "Pay the gas bill" in listed, "and the local side is unaffected"


def test_one_connection_alone_still_prints_no_heading (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""And §13.5b's transcript is untouched, which is what bounds the fix above.

	With a single connection there is no group at all — printing "Local" and "Nothing here." to
	somebody setting up a to-do list would be the whole §1.4 rule broken to solve a problem
	they do not have. Without this the change above would have gone unnoticed until it reached
	the four-command test.
	"""

	run("init")

	assert "Nothing here." not in run("ls").output
	assert "Local" not in run("ls").output


def test_use_says_when_the_name_given_is_a_connection (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#270`. `use` takes `workspace` or `connection/workspace`, and a bare connection name is
	the obvious near-miss — the roster had just printed it.

	It looked for a *workspace* called `work` on the current connection, did not find one, and
	reported about somewhere else entirely. The completion is exact rather than a shape,
	because every connection's workspaces are already loaded when the world opens.
	"""

	refused = run("use", "work", expect=1)

	assert "is a connection, not a workspace" in refused.output
	assert "subroutine use work/acme" in refused.output


def test_a_listing_says_which_place_a_bare_number_means (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#271`. Simon, reading a two-connection listing: "I could mark the wrong item complete."

	He was right about the risk and wrong about the mechanism, and the mechanism is worth
	keeping: `_locate` never guesses. What was missing is that the listing never *said* which
	place a bare number meant — the only signal was which rows happened to print bare, which
	is the shortest-address rule read backwards.

	`subroutine use` answers it exactly and is one command away, which is the wrong place: the
	risk is at the moment of reading a list and typing a number off it.
	"""

	run("use", "work/acme")

	listed = run("ls").output

	assert "A bare number means work/acme" in listed


def test_one_connection_alone_says_nothing_about_context (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""And the bound on it, which is the whole of the argument against a banner.

	§13.7's case for leaving the context unsaid is that forgetting it cannot cost you a missed
	item, because reads span everything reachable. That holds, and is why this appears only
	when there is more than one place to be in — somebody who has never heard of a connection
	sees exactly what §13.5b says they see.
	"""

	run("init")

	assert "A bare number means" not in run("ls").output


def test_a_marker_records_its_connection_even_when_there_is_only_one (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#273`. The marker's completeness must not depend on the day it was written.

	`use --here` wrote the connection only when a second one already existed. So every marker
	written on a one-connection machine became ambiguous the moment a second was configured —
	silently, and for exactly the caller §13.7a says cannot be asked. An agent working in this
	repository had two writes redirected to a different instance within an hour of that
	happening.
	"""

	run("init")

	written = tmp_path / "checkout"
	written.mkdir()

	# **`monkeypatch.chdir`, not `os.chdir`** — it restores afterwards, and a test that leaves
	# the process somewhere else takes the rest of the suite with it.
	monkeypatch.chdir(written)
	run("use", "--here")

	marker = (written / ".subroutine").read_text(encoding="utf-8")

	# The whole point: one connection here, and it is still named. Written with the `two`
	# fixture this passed without testing anything the title claims.
	assert "connection =" in marker


def test_db_migrate_refuses_a_database_that_is_not_there (
	tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#394`. It created one, migrated it to head, and reported a schema as though all was well.

	The empty instance then sat at the default path and shadowed the real one for every command
	run without the right configuration — on the machine this was found on it absorbed four
	backups, each reporting a plausible size and a correct schema.

	**§12.4's blunt-tool licence does not stretch to this.** `db migrate` is deliberately
	without confirmation, a backup or a version report, so that recovery works when everything
	else refuses. That is about skipping ceremony; there is nothing to recover from a database
	that does not exist. The three commands beside it — `db upgrade`, `db backup` and
	`db current` — all refused properly, which is what made this one's silence read as house
	style rather than as a gap.

	It was `db upgrade` when `#394` was filed; `#509` renamed it, and the name it gave up now
	belongs to the safe procedure — so this docstring names the blunt one and nothing else.
	"""

	monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
	monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
	monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

	result = typer.testing.CliRunner().invoke(subroutine.cli.main.app, ["db", "migrate"])

	assert result.exit_code != 0, result.output
	assert "There is no database" in result.output
	assert result.exception is None or isinstance(result.exception, SystemExit), (
		f"a refusal, not a crash: {result.exception!r}"
	)

	# The whole point: nothing was created on the way to refusing.
	assert not list((tmp_path / "data").rglob("*.db")), (
		"db migrate built a database while declining to migrate one"
	)


def test_db_migrate_still_migrates_a_database_that_exists_unstamped (
	tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""The property `#394`'s fix must not take away, and the reason it checks the *file*.

	A restored dump or an old instance has no `alembic_version` row, and migrating it is
	exactly what §12.4 keeps this command blunt for. The distinction is whether the database is
	there, never whether it has been stamped.
	"""

	data = tmp_path / "data" / "subroutine"
	data.mkdir(parents=True)
	sqlite3.connect(data / "subroutine.db").close()

	monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
	monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
	monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

	result = typer.testing.CliRunner().invoke(subroutine.cli.main.app, ["db", "migrate"])

	assert result.exit_code == 0, result.output
	assert "Schema is at" in result.output


def test_whoami_says_which_versions_are_in_play (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""Item ``#381``: the numbers that decide whether a feature exists here yet.

	**A footer rather than a warning**, and that is the point. Somebody debugging a tool that
	behaves oddly has no reason to suspect a version at all until they can see one, so this
	line has to be part of the ordinary answer rather than something that appears when the
	program has already worked out that it is in trouble.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	answer = run("whoami").output

	assert f"Program {subroutine.__version__}" in answer
	assert f"instance {subroutine.__version__}" in answer
	assert "schema " in answer, "the migration this database is actually at"

	# One process reaching its own database cannot disagree with itself, so the advice half
	# stays silent — the rule every listing here keeps about what is true of every row.
	assert "disagree" not in answer


def test_whoami_says_when_this_machine_is_not_where_your_days_are_read (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#1089`, and it is what makes decision `SR#1088` self-correcting.

	That decision makes the **account's** zone the authority for everything — resolving a day
	somebody typed, bucketing an agenda, rendering a moment — and the machine's zone is used
	for one thing only, seeding the first account at `init`. The failure mode is silent:
	somebody who moves country, or whose account was made by `user create`, has their days
	resolved somewhere they are not and meets it as *the dates are slightly wrong*.

	**Both directions, because a line that fires for everybody is not a signal.** `init` seeds
	the account from this machine, so the ordinary state is agreement and says nothing; the
	line appears only once the two have come apart.

	**A statement rather than a warning**, per `SR#1088` §8: working from a laptop in another
	country is not a mistake, and a warning that fires on an ordinary state teaches people to
	skip past it. It names its own remedy, which is a command that already exists.

	**Both zones are pinned rather than taken from the runner**, which the first version of
	this did — and it failed, because this suite runs in `Europe/London` while the machine
	reports `Etc/UTC`, so the *agreeing* half was not agreeing. `SR#532`'s lesson one field
	along: a test whose subject is a timezone must not read the one it is running in.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("user", "timezone", "Europe/London")

	monkeypatch.setattr(subroutine.config, "system_timezone", lambda: "Europe/London")

	assert "this machine is set to" not in run("whoami").output, (
		"an account and a machine keeping the same clock have nothing to say to each other"
	)

	# Two spellings of one zone are ordinary — this machine reports `Etc/UTC` where `init`
	# records `UTC` — so the comparison is on the clock rather than on the name.
	run("user", "timezone", "UTC")
	monkeypatch.setattr(subroutine.config, "system_timezone", lambda: "Etc/UTC")

	assert "this machine is set to" not in run("whoami").output, (
		"'UTC' and 'Etc/UTC' are one zone, and saying they differ is the noise this avoids"
	)

	run("user", "timezone", "Pacific/Auckland")

	answer = run("whoami").output

	assert "Days for si are read in Pacific/Auckland" in answer, answer
	assert "this machine is set to" in answer, answer
	assert "subroutine user timezone" in answer, "the remedy is named rather than implied"

	# **The account, never a pronoun** (`SR#1297`). This read *"Your days are read in …"*, and
	# on a machine whose credential belongs to an agent that sentence is about the agent while
	# the person reading it takes it as being about themselves. Measured on the served
	# instance: `user timezone Europe/London` was run twice, reported as succeeding twice, and
	# set an agent's account both times — the reader's own still said `Etc/UTC`.
	assert "Your days" not in answer, (
		f"a surface saying 'you' on the strength of a credential confirms the wrong "
		f"account:\n{answer}"
	)
	assert "sets it for si" in answer, (
		f"and the remedy has to say whose zone it will set, because that is the half that "
		f"was believed:\n{answer}"
	)

	# **The remedy names no zone** (`SR#1456`). It carried the *machine's*, so the only action
	# it offered was *make your account match this machine* — wrong in every case this line
	# exists for. Driven: an agent read it on a UTC machine hours after `SR#1297` was closed by
	# setting the account to Europe/London, and recommended setting it back to UTC.
	#
	# Asserted of the sentence rather than of a constant, because the defect is which of two
	# real zones is offered and both are present in the output a line above.
	remedy = next(line for line in answer.splitlines() if "user timezone" in line)

	assert "Etc/UTC" not in remedy, (
		f"the remedy offers the machine's zone, which is the value the reader must not "
		f"take:\n{remedy}"
	)
	assert "Pacific/Auckland" not in remedy, (
		f"and it must not offer the account's own either — that is a command that changes "
		f"nothing, presented as a fix:\n{remedy}"
	)


def test_whoami_reports_the_plugin_that_started_it (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""A session launched by a plugin has a third version, and it is the one nothing reported.

	The failure this closes was met twice on 2026-08-03 (`#380`, `#393`): an editor's cached
	copy of the plugin predating the feature it had been installed for, reporting success on
	install and changing nothing a session could see.

	**The fixture used to be ``9.9.9``, which is the opposite of what the docstring says**
	(`#417`). A plugin *ahead* of the program is the state decision `#396` requires, so this
	asserted the warning in the one case that is not a fault — and passed, because the old
	clause fired on any difference at all. Now it is behind, which is what `#380` and `#393`
	actually were.

	``program`` is pinned because a checkout reports a development version, which
	:func:`subroutine.installations.ordered` declines to compare — so on this machine the
	clause could never fire and the assertion would be untestable rather than merely wrong.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	monkeypatch.setattr(subroutine.installations, "program", lambda: "1.0.0")

	manifest = tmp_path / ".claude-plugin" / "plugin.json"
	manifest.parent.mkdir(parents=True)
	manifest.write_text(json.dumps({"version": "0.9.0"}), encoding="utf-8")
	monkeypatch.setenv(subroutine.installations.PLUGIN_ROOT, str(tmp_path))

	answer = run("whoami").output

	assert "Plugin 0.9.0" in answer
	assert "The plugin is older than the program" in answer


def test_whoami_says_nothing_about_a_plugin_that_is_merely_newer (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
) -> None:
	"""Item ``#417``, end to end on the surface a person reads.

	The manifest's version is a cache key and has to move on any change under ``plugins/``, so
	it leads between releases by design. Warning about it put a line on every ``whoami`` in the
	healthy state — and the skill tells an agent to act on that line.

	The versions are still all printed; what is withheld is a claim that something is wrong.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	monkeypatch.setattr(subroutine.installations, "program", lambda: "1.0.0")

	manifest = tmp_path / ".claude-plugin" / "plugin.json"
	manifest.parent.mkdir(parents=True)
	manifest.write_text(json.dumps({"version": "1.1.0"}), encoding="utf-8")
	monkeypatch.setenv(subroutine.installations.PLUGIN_ROOT, str(tmp_path))

	answer = run("whoami").output

	assert "Plugin 1.1.0, program 1.0.0" in answer
	assert "older than" not in answer
	assert "disagree" not in answer


def test_whoami_json_carries_the_versions_of_the_process_that_asked (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""``--json`` is what an agent reads, and it needs both sides of the comparison.

	``instance_version`` arrives inside the response; the program's and the plugin's are
	properties of the process that made the call and exist nowhere in it. A reader handed one
	side of a comparison has been handed nothing.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	answered = json.loads(run("whoami", "--json").output)[0]

	assert answered["program_version"] == subroutine.__version__
	assert answered["plugin_version"] is None, "no plugin started a command line"
	assert answered["instance_version"] == subroutine.__version__
	assert answered["schema_revision"]


def test_a_worker_profile_bounds_an_agent_to_one_project (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""Item ``#372``. The credential is described by presenting it, not by what was asked for.

	`agent create`'s closing line is read back from the instance, so this asserts what the
	instance decided rather than what the command intended — the two differ exactly where the
	interesting failures are.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")

	made = run("agent", "create", "claude", "--profile", "worker", "--project", "web").output

	assert "; projects web." in made, made
	assert "writing only in" not in made, "a worker writes everywhere it reaches"


def test_a_collaborator_reads_a_tree_and_writes_one_part_of_it (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""Decision ``#370``'s whole purpose, and `#403` is why the second half is asserted.

	The reach was reported and the write set was not, so a collaborator read back exactly like
	a worker with two projects — the distinction the credential exists for, invisible on the
	one line somebody reads immediately after minting it.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")
	run("project", "create", "api", "Public API")

	made = run(
		"agent", "create", "sam",
		"--profile", "collaborator",
		"--project", "web", "--project", "api",
		"--write", "api",
	).output

	assert "; projects web, api; writing only in api." in made, made


def test_an_observer_can_read_and_is_refused_a_write (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""The profile is checked by *using* the credential, which is the only version worth having.

	A test asserting that `observer` sets four scopes would pass on a profile whose scopes
	named verbs nothing checks. This presents the credential and asks the instance.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("add", "Something already here")

	issued = run("token", "create", "--service-account", "watcher", "--profile", "observer")
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))
	monkeypatch.setenv("SUBROUTINE_TOKEN_LOCAL", secret)

	assert "Something already here" in run("list").output

	refused = run("add", "This must not be filed", expect=1).output

	assert "task:write" in refused
	assert "scoped to a narrower set" in refused


def test_a_profile_that_means_two_things_is_refused_rather_than_resolved (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""``--profile observer --write WEB`` is not a narrower observer — item ``#372``.

	**The feature is this refusal.** Either half is a reasonable thing to want and the
	combination is not one intention, so a program that quietly picked one would hand somebody
	a credential that does not do what they just said and tell them it had worked.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")

	refused = run(
		"agent", "create", "nosy", "--profile", "observer", "--write", "web", expect=1
	).output

	assert "does not go with the 'observer' profile" in refused
	assert "collaborator" in refused, "and it names the profile that does mean this"
	assert "sr_" not in refused, "nothing was minted"


def test_an_unknown_profile_lists_the_ones_that_exist (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""Four items is a short enough list to print rather than to send somebody looking for."""

	run("init", "--username", "si", "--workspace", "Personal")

	refused = run("agent", "create", "x", "--profile", "supervisor", expect=1).output

	# **An agent's profiles alone, to ``agent create``** (`SR#5324`), which refuses the others.
	for profile in subroutine.domain.profiles.CATALOGUE:
		assert (profile.key in refused) is profile.for_an_agent, (profile.key, refused)


def test_whoami_names_a_credentials_write_set (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""Item ``#403``. A credential narrowed only this way used to say "Narrowed to ."

	`narrows` counts the write scope, so the sentence was printed; `narrowing()` had no clause
	to put in it. A sentence asserting a boundary and naming none is worse than no sentence at
	all — it tells the reader there is something to know and refuses to say what.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "api", "Public API")

	issued = run(
		"token", "create", "--service-account", "narrow", "--title", "probe", "--write", "api"
	)
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))
	monkeypatch.setenv("SUBROUTINE_TOKEN_LOCAL", secret)

	answer = run("whoami").output

	assert "This credential may do everything its owner can do; writing only in api." in answer


#: ``--here`` asks git what a repository ignores, so these need the program; CI always has it.
requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _checkout (
	tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, *, repository: bool = True
) -> pathlib.Path:
	"""Make a project directory to run ``agent create --here`` in, and stand in it.

	**Git runs with nobody's own configuration**, the suite's included. The machine this was
	written on has ``**/.claude/settings.local.json`` in a personal ignore file, which is the rule
	that made Superconductor's check pass for the wrong reason (`#3246`) - and would make every
	test here pass for the same one. ``GIT_DIR`` and its neighbours go too, so an arrangement can
	never reach this repository's own index.
	"""

	for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
		monkeypatch.delenv(name, raising=False)

	monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
	monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

	checkout = tmp_path / "web"
	checkout.mkdir()

	if repository:
		_git(checkout, "init", "--quiet")

	monkeypatch.chdir(checkout)

	return checkout


def _git (directory: pathlib.Path, *arguments: str) -> str:
	"""Run git in ``directory`` to arrange or inspect a test, and return what it printed."""

	return subprocess.run(
		["git", *arguments], cwd=directory, capture_output=True, text=True, check=True
	).stdout


def _ignored (checkout: pathlib.Path, relative: str) -> bool:
	"""Report whether git ignores ``relative`` in ``checkout``, asked the way nothing can mistake.

	``--stdin -z`` so a path is read as it is written, and without ``-v`` so a ``!`` rule answers
	*not ignored* rather than naming itself.
	"""

	asked = subprocess.run(
		["git", "check-ignore", "--stdin", "-z"],
		cwd=checkout, input=f"{relative}\0", capture_output=True, text=True, check=False,
	)

	assert asked.returncode in (0, 1), asked.stderr

	return asked.returncode == 0


def _settings_of (checkout: pathlib.Path) -> dict[str, typing.Any]:
	"""Return what ``--here`` left in a checkout's Claude Code settings."""

	held: dict[str, typing.Any] = json.loads(
		(checkout / ".claude" / "settings.local.json").read_text(encoding="utf-8")
	)

	return held


@requires_git
def test_here_gives_the_directory_its_agent_without_printing_the_credential (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#3286`: one command in the project's directory, and the secret never on screen.

	**Asserted by presenting what was written**, not by reading what was said. The output names
	a variable; only the instance answering as the agent says the variable was the right one,
	with the right value in it.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("project", "create", "web", "Website")
	checkout = _checkout(tmp_path, monkeypatch)

	made = run(
		"agent", "create", "web", "--profile", "worker", "--project", "web", "--here"
	).output
	settings = checkout / ".claude" / "settings.local.json"
	secret = _settings_of(checkout)["env"]["SUBROUTINE_TOKEN_LOCAL"]

	assert secret not in made, "written, never printed"
	assert "sr_" not in made
	assert (
		f"Written to {settings} as SUBROUTINE_TOKEN_LOCAL, readable only by your account on this "
		"machine." in made
	)
	assert "Checked, by presenting it: web (agent)" in made
	assert "before anything else" in made, (
		"a session already open is split until it reloads, so the reload comes first (#3310)"
	)
	assert "Then 'subroutine whoami' names web, and 'subroutine_whoami' does too" in made
	assert "where the 'subroutine' plugin runs the tools. Where 'subroutine-remote' runs" in made, (
		"the tools follow only where a process was started for them, and 'subroutine-remote' "
		"starts none - promising both halves there is #3407"
	)
	assert "both name" not in made
	assert "SUBROUTINE_DEFAULT_CONNECTION" not in _settings_of(checkout)["env"], (
		"one connection, so the settings hold the credential alone, as they always did (#4774)"
	)
	assert "It names" not in made

	# **And the switch that closes the gap, in Claude Code's own words** (`#3454`). '--scope
	# local' is the half that matters: without it, 'enable' and 'disable' change every project
	# on the machine rather than this one.
	assert "  claude plugin enable subroutine@subroutine --scope local" in made
	assert "  claude plugin disable subroutine-remote@subroutine --scope local" in made
	assert stat.S_IMODE(settings.stat().st_mode) == 0o600

	monkeypatch.setenv("SUBROUTINE_TOKEN_LOCAL", secret)

	assert "web (agent), via token 'web agent'" in run("whoami").output, (
		"and the instance answers as it"
	)


@requires_git
def test_here_says_what_to_do_where_the_drive_cannot_keep_the_token_private (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3701`: on a share that ignores file modes the token is readable by anybody there.

	Measured on this project's own CIFS share, where the file came out ``-rw-rw-rw-``. Simon's
	decision of 2026-09-27 is to warn and redesign nothing, so what is held is the warning: the
	directory, and the two ways to keep a token to one account. **Fed through the writer's own
	path**, by making the one file it opens come out as such a share leaves it.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	opened = os.open

	def as_a_share_leaves_it (path: typing.Any, flags: int, mode: int = 0o777, *more: typing.Any) -> int:
		"""Open as asked, then give the settings file the mode a share mounted 0666 shows."""

		descriptor = opened(path, flags, mode, *more)

		if str(path).endswith("settings.local.json"):
			os.fchmod(descriptor, 0o666)

		return descriptor

	monkeypatch.setattr(os, "open", as_a_share_leaves_it)

	made = " ".join(run("agent", "create", "web", "--here").output.split())

	assert "this drive does not keep file permissions" in made, made
	assert f"anybody who can read {checkout} can read the token" in made, made
	assert "a checkout on a local disk" in made and "--store instead of --here" in made, made
	assert "readable only by" not in made, "a loose file was called private"


@requires_git
def test_here_makes_the_repository_ignore_the_settings_file (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""Added rather than asked for (Simon, 2026-09-23), on a line of its own, and checked.

	The existing file ends without a newline, which is the case an append gets wrong.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	gitignore = checkout / ".gitignore"
	gitignore.write_text("node_modules/", encoding="utf-8")

	made = run("agent", "create", "web", "--here").output

	assert gitignore.read_text(encoding="utf-8") == "node_modules/\n.claude/settings.local.json\n"
	assert f"Added .claude/settings.local.json to {gitignore}" in made
	assert _git(checkout, "check-ignore", "-v", "--", ".claude/settings.local.json").startswith(
		".gitignore:2:"
	)


@requires_git
def test_here_leaves_a_repository_that_already_ignores_the_file_alone (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""A rule of the repository's own that covers the file is enough, however it is spelled."""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / ".gitignore").write_text(".claude/\n", encoding="utf-8")

	made = run("agent", "create", "web", "--here").output

	assert (checkout / ".gitignore").read_text(encoding="utf-8") == ".claude/\n"
	assert "Added" not in made


@requires_git
@pytest.mark.parametrize("folder", ["personal", "jos\u00e9"], ids=["plain", "quoted"])
def test_a_personal_ignore_file_does_not_count_for_the_repository (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	folder: str,
) -> None:
	"""`#3246`'s first finding, as a test: the check that passed for the wrong reason.

	A rule in a person's own ignore file protects that machine and no other, and the checkout on
	a shared drive is opened from more than one. So the repository gets a rule of its own even
	though git already reports the file ignored.

	**Wherever that file lives** (`SR#3583`). Git quotes a path holding anything but plain ASCII, and
	a quoted path is not absolute, so a personal ignore file under an accented home directory was
	read as the repository's own and no line was added.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	personal = tmp_path / folder / "ignore"
	personal.parent.mkdir()
	personal.write_text("**/.claude/settings.local.json\n", encoding="utf-8")
	(tmp_path / "gitconfig").write_text(f"[core]\n\texcludesFile = {personal}\n", encoding="utf-8")

	assert _git(checkout, "check-ignore", "--", ".claude/settings.local.json").strip() == (
		".claude/settings.local.json"
	), "the arrangement: git reports the file ignored, and by the personal rule, there being no other"

	made = run("agent", "create", "web", "--here").output

	assert "Added .claude/settings.local.json" in made
	assert _git(checkout, "check-ignore", "-v", "--", ".claude/settings.local.json").startswith(
		".gitignore:"
	)


@requires_git
@pytest.mark.parametrize("committed", [True, False], ids=["committed", "untracked"])
def test_here_writes_through_a_settings_file_that_is_a_link (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	committed: bool,
) -> None:
	"""`SR#3583`: a settings file that is a link stays one, and the token goes where git was asked.

	The checks asked git about the file a link points at, and the write then replaced the link with
	a file of its own, at a path git had not been asked about. A committed link became a plain file
	holding the token, which `git commit -a` took; an untracked one was staged by `git add -A`.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / "local").mkdir()
	(checkout / "local" / "settings.json").write_text("{}\n", encoding="utf-8")
	(checkout / ".claude").mkdir()
	link = checkout / ".claude" / "settings.local.json"
	link.symlink_to(pathlib.Path("..") / "local" / "settings.json")

	if committed:
		(checkout / ".gitignore").write_text("local/\n", encoding="utf-8")
		_git(checkout, "add", ".gitignore", ".claude/settings.local.json")
		_git(
			checkout, "-c", "user.name=t", "-c", "user.email=t@example.com",
			"commit", "--quiet", "-m", "A settings file that is a link",
		)

	run("agent", "create", "web", "--here")

	assert link.is_symlink(), "the link was replaced by a file of its own"
	assert "SUBROUTINE_TOKEN" in (checkout / "local" / "settings.json").read_text(encoding="utf-8")

	_git(checkout, "add", "-A")
	carried = [
		path for path in _git(checkout, "diff", "--cached", "--name-only").split()
		if "sr_" in _git(checkout, "show", f":{path}")
	]

	assert not carried, f"git would commit the token in {carried}"


def _settings_that_do_not_parse (checkout: pathlib.Path) -> None:
	"""Leave a settings file that is not JSON."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text("{ not json", encoding="utf-8")


def _settings_already_in_the_repository (checkout: pathlib.Path) -> None:
	"""Leave a settings file the repository tracks, which no ignore rule can take back."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text("{}\n", encoding="utf-8")
	_git(checkout, "add", ".claude/settings.local.json")


def _a_rule_nearer_the_file_that_un_ignores_it (checkout: pathlib.Path) -> None:
	"""Leave a ``!`` rule that outranks anything the top-level ``.gitignore`` can say."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / ".gitignore").write_text("!settings.local.json\n", encoding="utf-8")


def _settings_in_another_encoding (checkout: pathlib.Path) -> None:
	"""Leave a settings file that is not UTF-8, which read as a traceback (`SR#3585`)."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_bytes(b'{"note": "caf\xe9"}\n')


def _settings_holding_half_a_character (checkout: pathlib.Path) -> None:
	"""Leave valid JSON that no UTF-8 file can hold, found only after minting (`SR#3585`)."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text(
		'{"note": "\\ud800"}\n', encoding="utf-8"
	)


def _settings_that_lead_outside_the_checkout (checkout: pathlib.Path) -> None:
	"""Leave a settings file that is a link out of the repository (`SR#3585`)."""

	elsewhere = checkout.parent / "elsewhere"
	elsewhere.mkdir()
	(elsewhere / "settings.json").write_text("{}\n", encoding="utf-8")
	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").symlink_to(elsewhere / "settings.json")


def _settings_that_are_a_list (checkout: pathlib.Path) -> None:
	"""Leave settings that parse, and are not the object Claude Code reads (`SR#3599`)."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text("[]\n", encoding="utf-8")


def _settings_whose_env_is_not_an_object (checkout: pathlib.Path) -> None:
	"""Leave settings whose ``env`` a variable cannot be added to (`SR#3599`)."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text('{"env": []}\n', encoding="utf-8")


def _nobody_may (path: pathlib.Path, mode: int) -> None:
	"""Take permissions away from ``path``, where taking them away means anything (`SR#3599`)."""

	if os.geteuid() == 0:
		pytest.skip("the superuser reads and writes whatever a mode says")

	path.chmod(mode)


def _settings_nobody_may_read (checkout: pathlib.Path) -> None:
	"""Leave a settings file that cannot be read (`SR#3599`)."""

	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text("{}\n", encoding="utf-8")
	_nobody_may(checkout / ".claude" / "settings.local.json", 0)


def _an_ignore_file_nobody_may_write (checkout: pathlib.Path) -> None:
	"""Leave a ``.gitignore`` the missing rule cannot be added to (`SR#3599`)."""

	(checkout / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
	_nobody_may(checkout / ".gitignore", 0o444)


def _nothing (checkout: pathlib.Path) -> None:
	"""Leave the checkout as it is."""


@requires_git
@pytest.mark.parametrize(
	("arrange", "also", "refused"),
	[
		pytest.param(_settings_that_do_not_parse, (), "is not valid JSON", id="unparseable"),
		pytest.param(
			_settings_already_in_the_repository, (), "is already in the repository", id="tracked"
		),
		pytest.param(
			_a_rule_nearer_the_file_that_un_ignores_it,
			(),
			"another rule un-ignores it",
			id="un-ignored",
		),
		pytest.param(_nothing, ("--store",), "two different places", id="both-hand-overs"),
		pytest.param(_settings_in_another_encoding, (), "is not UTF-8 text", id="not-utf-8"),
		pytest.param(
			_settings_holding_half_a_character,
			(),
			"could not be written back as UTF-8",
			id="half-a-character",
		),
		pytest.param(_settings_that_lead_outside_the_checkout, (), "leads to", id="led-outside"),
		pytest.param(_settings_that_are_a_list, (), "holds a JSON list", id="a-list"),
		pytest.param(
			_settings_whose_env_is_not_an_object, (), "is not an object", id="env-not-an-object"
		),
		pytest.param(_settings_nobody_may_read, (), "could not be read", id="unreadable"),
		pytest.param(
			_an_ignore_file_nobody_may_write, (), "could not be written", id="unwritable-ignore-file"
		),
	],
)
def test_here_refuses_before_minting_what_it_could_not_finish (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	arrange: typing.Callable[[pathlib.Path], None],
	also: tuple[str, ...],
	refused: str,
) -> None:
	"""A credential minted and then stranded is a live secret nobody can recover.

	**And with ``--here`` nobody would even have seen it**, because the secret is printed only
	when the write fails. So each of these is refused while nothing exists: the listing of
	credentials afterwards is the proof, not the wording of the refusal.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	arrange(checkout)

	said = run("agent", "create", "web", "--here", *also, expect=1).output

	assert refused in said, said
	assert "sr_" not in said
	assert "web agent" not in run("token", "list").output, "nothing was minted"


@requires_git
@pytest.mark.parametrize(
	"before", [None, b"", b"node_modules/", b"node_modules/\n"],
	ids=["no file", "empty", "no line end", "a line end"],
)
@pytest.mark.parametrize(
	("arrange", "also", "refused"),
	[
		pytest.param(
			_nothing, ("--workspace", "zion"), "There is no workspace 'zion'", id="by the instance"
		),
		pytest.param(
			_a_rule_nearer_the_file_that_un_ignores_it, (), "another rule un-ignores it", id="by git"
		),
	],
)
def test_a_refused_agent_leaves_the_ignore_file_as_it_was (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	arrange: typing.Callable[[pathlib.Path], None],
	also: tuple[str, ...],
	refused: str,
	before: bytes | None,
) -> None:
	"""`SR#5966`, found running the cold review of 2026-12-23: a refused ``agent create --here``
	had already added its line to ``.gitignore``, and told the reader to commit it.

	The line still goes in before anything is minted (Simon, 2026-09-23), so it is taken out again.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	arrange(checkout)
	gitignore = checkout / ".gitignore"

	if before is not None:
		gitignore.write_bytes(before)

	said = run("agent", "create", "web", "--here", *also, expect=1).output

	assert refused in " ".join(said.split()), said
	assert "Commit that" not in said, said
	assert (gitignore.read_bytes() if gitignore.exists() else None) == before


@requires_git
@pytest.mark.parametrize("before", [None, b"node_modules/\n"], ids=["to nothing", "to a file"])
def test_a_refused_agent_leaves_a_linked_ignore_file_as_it_was (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	before: bytes | None,
) -> None:
	"""`SR#5966`: git reads no ``.gitignore`` that is a link, so one is always refused after the line
	went through it. The link stays, and what it leads to is as it was - nothing, where the line made
	the file."""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	shared = tmp_path / "shared-ignores"

	if before is not None:
		shared.write_bytes(before)

	(checkout / ".gitignore").symlink_to(shared)
	run("agent", "create", "web", "--here", "--workspace", "zion", expect=1)

	assert (checkout / ".gitignore").readlink() == shared
	assert (shared.read_bytes() if shared.exists() else None) == before


@requires_git
def test_a_line_somebody_added_since_is_not_taken_out_with_it (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5966`: the file is the person's, so it is cut back only where it ends as this left it -
	and where it is not, the line is still there, and is said."""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	gitignore = checkout / ".gitignore"
	adding = subroutine.claude_code.ensure_ignored

	def and_another (
		handover: subroutine.claude_code.Handover,
	) -> subroutine.claude_code.Added | None:
		"""Add the rule, then a line as somebody's editor would while the instance is asked."""

		added = adding(handover)

		with gitignore.open("a", encoding="utf-8") as handle:
			handle.write("dist/\n")

		return added

	monkeypatch.setattr(subroutine.claude_code, "ensure_ignored", and_another)
	said = run("agent", "create", "web", "--here", "--workspace", "zion", expect=1).output

	assert gitignore.read_text(encoding="utf-8") == ".claude/settings.local.json\ndist/\n"
	assert f"Added .claude/settings.local.json to {gitignore}" in said, said


@requires_git
def test_here_keeps_what_the_settings_file_already_holds (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""The file is Claude Code's and carries choices of the person's, so one line is added."""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text(
		json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "env": {"EDITOR": "nano"}}),
		encoding="utf-8",
	)

	run("agent", "create", "web", "--here")
	held = _settings_of(checkout)

	assert held["permissions"] == {"allow": ["Bash(ls)"]}
	assert held["env"]["EDITOR"] == "nano"
	assert subroutine.auth.parse_token(held["env"]["SUBROUTINE_TOKEN_LOCAL"]) is not None


@requires_git
def test_here_names_the_credential_it_replaces (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""The one before goes on working until revoked, so the command says which one it was.

	**By prefix, because the two share a title** - Simon's run met exactly that, with two
	credentials called *superconductor agent* and only the prefix to tell them apart (`#3247`).
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	run("agent", "create", "web", "--here")
	first = _settings_of(checkout)["env"]["SUBROUTINE_TOKEN_LOCAL"]
	parsed = subroutine.auth.parse_token(first)

	assert parsed is not None

	again = run("agent", "create", "web", "--here").output

	assert (
		f"It replaces credential {parsed[0]}…, which works until "
		f"'subroutine token revoke {parsed[0]}'."
	) in again
	assert _settings_of(checkout)["env"]["SUBROUTINE_TOKEN_LOCAL"] != first


@requires_git
def test_agent_create_s_revoke_line_stops_the_credential_as_it_is_printed (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5963`, L-5 of the cold review of 2026-12-23: made with ``-c work``, an agent's credential
	was said to be stopped by a bare ``token revoke``, which asked this machine's own list, found
	nothing by that prefix, and left it working. **Run as printed**, since that is what fails."""

	_checkout(tmp_path, monkeypatch)
	run("-c", "work", "agent", "create", "web", "--here")
	said = " ".join(run("-c", "work", "agent", "create", "web", "--here").output.split())
	printed = re.search(r"which works until 'subroutine ([^']+)'", said)

	assert printed is not None, said

	prefix = printed.group(1).split()[-1]

	assert prefix in run("-c", "work", "token", "list").output

	run(*printed.group(1).split())

	left = run("-c", "work", "token", "list").output

	assert re.search(rf"{prefix}[^\n]*(\n[^\n]*)?revoked", left), left


def test_here_outside_a_repository_needs_no_ignore_rule (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""No repository, nothing to commit the file to - so nothing to ignore, and nothing said."""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch, repository=False)

	made = run("agent", "create", "web", "--here").output

	assert (checkout / ".claude" / "settings.local.json").is_file()
	assert not (checkout / ".gitignore").exists()
	assert "Added" not in made


@requires_git
@pytest.mark.parametrize(
	("failure", "reported"),
	[
		pytest.param(PermissionError(13, "Permission denied"), "Permission denied", id="disk"),
		pytest.param(
			UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
			"surrogates not allowed",
			id="text",
		),
	],
)
def test_here_shows_the_credential_when_its_write_fails (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	failure: Exception,
	reported: str,
) -> None:
	"""The one moment ``--here`` prints the secret: it exists, and the file could not take it.

	Without this the credential would be live, unrecorded and unseen, which is the stranding
	every check before the mint exists to prevent - arriving after it. **Whatever stopped the
	write** (`SR#3585`): only a failure of the disk was caught, and one of the text's own left the
	credential exactly that.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	_checkout(tmp_path, monkeypatch)

	def refused (*_arguments: typing.Any, **_keywords: typing.Any) -> typing.NoReturn:
		"""Fail the way a full disk, a read-only mount or the settings' own text would."""

		raise failure

	monkeypatch.setattr(subroutine.claude_code, "write", refused)

	said = run("agent", "create", "web", "--here", expect=1).output

	assert "sr_" in said, "shown this once, since the file could not take it"
	assert reported in said
	assert "as SUBROUTINE_TOKEN_LOCAL" in said
	assert "subroutine token revoke" in said


@requires_git
@pytest.mark.parametrize(
	("relative", "decoy"),
	[
		pytest.param("#notes/.claude/settings.local.json", None, id="comment"),
		pytest.param("!x/.claude/settings.local.json", None, id="negation"),
		pytest.param(
			"[draft]/.claude/settings.local.json", "d/.claude/settings.local.json", id="class"
		),
		pytest.param(
			"a*b?/.claude/settings.local.json", "axby/.claude/settings.local.json", id="wildcards"
		),
		pytest.param(
			"back\\slash/.claude/settings.local.json",
			"backslash/.claude/settings.local.json",
			id="backslash",
		),
		pytest.param("local/settings.json ", "local/settings.json", id="trailing-space"),
	],
)
def test_a_rule_names_its_path_and_nothing_else (
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	relative: str,
	decoy: str | None,
) -> None:
	"""`SR#3585`: the rule was the path as it stood, and a line of ``.gitignore`` is a pattern.

	**Asked of git itself**, which is the only reader whose opinion of a line counts. Each path
	holds something a line reads as more than itself, and where the unescaped line would match a
	neighbour instead of it - or as well - the neighbour is asked about too.
	"""

	checkout = _checkout(tmp_path, monkeypatch)
	rule = subroutine.claude_code._as_rule(relative)
	(checkout / ".gitignore").write_text(f"{rule}\n", encoding="utf-8")

	assert _ignored(checkout, relative), rule

	if decoy is not None:
		assert not _ignored(checkout, decoy), f"{rule!r} also ignores {decoy!r}"


@requires_git
@pytest.mark.parametrize("named", ["#notes", "[draft]", "!x"])
def test_here_works_in_a_directory_whose_name_a_rule_would_read_as_a_pattern (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	named: str,
) -> None:
	"""`SR#3585`: in ``#notes`` the line was a comment, in ``[draft]`` a class, in ``!x`` a negation.

	Each was then refused as un-ignored by another rule, with the line left in ``.gitignore`` and
	nothing minted.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / named).mkdir()
	monkeypatch.chdir(checkout / named)

	made = run("agent", "create", "web", "--here").output

	assert "Written to" in made, made
	assert _ignored(checkout, f"{named}/.claude/settings.local.json")


@requires_git
def test_a_refusal_s_command_runs_as_printed_where_it_was_asked (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3585`: the hint gave the path from the top of the repository, and bare.

	From a directory called ``#notes`` it suggested ``git check-ignore -v #notes/...``, which a
	shell runs as that command with a comment after it - and from anywhere beneath the top, it
	named a file that is not there. **Run as printed, where it was asked**, is the only check.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	inside = checkout / "#notes"
	(inside / ".claude").mkdir(parents=True)
	(inside / ".claude" / ".gitignore").write_text("!settings.local.json\n", encoding="utf-8")
	monkeypatch.chdir(inside)

	said = " ".join(run("agent", "create", "web", "--here", expect=1).output.split())
	suggested = re.search(r"'(git check-ignore -v [^']*)'", said)

	assert suggested is not None, said

	shown = subprocess.run(
		["sh", "-c", suggested.group(1)], cwd=inside, capture_output=True, text=True, check=False
	)

	assert "!settings.local.json" in shown.stdout, (suggested.group(1), shown.stderr)


@requires_git
def test_here_stages_the_credential_where_git_cannot_see_it (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3585`: staged beside the settings under a name no rule covered, and never synced.

	A process killed between the write and the rename left the credential where ``git add -A``
	takes it. **Asked at that moment**, by standing in for the rename: whatever is about to be
	renamed is on the disk already, and git neither lists it nor would add it.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	synced: list[int] = []
	seen: list[tuple[bool, str, bool]] = []
	real_fsync, real_replace = os.fsync, os.replace

	def fsync (descriptor: int) -> None:
		"""Remember that something reached the disk, and let it."""

		synced.append(descriptor)
		real_fsync(descriptor)

	def replace (source: typing.Any, destination: typing.Any) -> None:
		"""Ask what git makes of the staged file, then rename it."""

		staged = pathlib.Path(source)

		if staged.name == "settings.local.json":
			relative = staged.relative_to(checkout).as_posix()
			listed = _git(checkout, "status", "--porcelain", "--untracked-files=all")
			seen.append((bool(synced), listed, _ignored(checkout, relative)))

		real_replace(source, destination)

	monkeypatch.setattr(os, "fsync", fsync)
	monkeypatch.setattr(os, "replace", replace)

	run("agent", "create", "web", "--here")

	assert len(seen) == 1, "the rename was never seen, so nothing here was asked"

	[(on_the_disk, listed, ignored)] = seen

	assert on_the_disk, "renamed before it reached the disk"
	assert ".settings.local." not in listed, listed
	assert ignored, "git would add the staged file"


#: What an agent's client asks the tools first, as one line of standard input: who am I here.
WHOAMI = (
	'{"jsonrpc": "2.0", "id": 2, "method": "tools/call", '
	'"params": {"name": "subroutine_whoami", "arguments": {}}}\n'
)


def _the_tools_answer (
	run: typing.Callable[..., typer.testing.Result],
	environment: dict[str, str],
	monkeypatch: pytest.MonkeyPatch,
) -> str:
	"""Return what ``subroutine_whoami`` says through ``subroutine mcp`` as the plugin starts it.

	**Its options blank, as the plugin passes them**, and ``environment`` set as Claude Code hands
	a project's ``env`` to the process it starts there (`#3407`).
	"""

	for name, value in environment.items():
		monkeypatch.setenv(name, value)

	answers = answered(
		run("mcp", "--connection", "", "--workspace", "", input=INITIALIZE + WHOAMI)
	)
	called = next(answer for answer in answers if answer.get("id") == 2)

	return " ".join(part.get("text", "") for part in called["result"]["content"])


@requires_git
def test_here_names_the_project_s_connection_where_it_is_not_this_machine_s_default (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4772`, decision `#4774`: the tools follow the default, so the project names its own.

	`#3585` found a credential for ``work`` reaching the shell alone: the plugin's server binds the
	default unless the plugin names a connection (`#276`), and the plugin's settings are every
	project's. **Asserted by driving ``subroutine mcp`` as the plugin starts it**, in the
	environment the project's settings give it - and without the new line first, so the line is
	shown to be what moves the tools.
	"""

	checkout = _checkout(tmp_path, monkeypatch)

	made = " ".join(run("-c", "work", "agent", "create", "web", "--here").output.split())
	environment = _settings_of(checkout)["env"]

	assert environment["SUBROUTINE_DEFAULT_CONNECTION"] == "work", environment
	assert "SUBROUTINE_TOKEN_WORK" in environment, environment
	assert (
		"It names 'work' there as this project's connection too, as SUBROUTINE_DEFAULT_CONNECTION, "
		"since this machine's default is 'local'." in made
	), made
	assert "Then 'subroutine whoami' names web, and 'subroutine_whoami' does too" in made, made

	credential_alone = {"SUBROUTINE_TOKEN_WORK": environment["SUBROUTINE_TOKEN_WORK"]}

	assert "web (agent)" not in _the_tools_answer(run, credential_alone, monkeypatch), (
		"without the line the tools reach this machine's default, as #3585 found"
	)
	assert "web (agent)" in _the_tools_answer(run, environment, monkeypatch)


@requires_git
def test_here_on_this_machine_s_default_names_none_and_takes_out_an_old_name (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4772`: on the default the settings hold the credential alone, as they always did.

	**A name an earlier run left is taken out**, since it would keep the tools on an instance this
	credential is not for. **And run where the project's own variable is already set**, as it is in
	a session Claude Code started there: this machine's default is the configuration's, never the
	one the project named.
	"""

	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text(
		json.dumps({"env": {"SUBROUTINE_DEFAULT_CONNECTION": "work"}}), encoding="utf-8"
	)
	monkeypatch.setenv("SUBROUTINE_DEFAULT_CONNECTION", "work")

	made = " ".join(run("-c", "local", "agent", "create", "web", "--here").output.split())
	environment = _settings_of(checkout)["env"]

	assert "SUBROUTINE_TOKEN_LOCAL" in environment, environment
	assert "SUBROUTINE_DEFAULT_CONNECTION" not in environment, environment
	assert (
		"It took out SUBROUTINE_DEFAULT_CONNECTION, which named 'work', so this project's tools now "
		"reach 'local', this machine's default." in made
	), made
	assert "It names" not in made, made


@requires_git
def test_here_run_again_keeps_the_name_and_says_nothing_new_about_it (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4772`: a second run on the same connection names it again, and nothing it replaced."""

	checkout = _checkout(tmp_path, monkeypatch)

	run("-c", "work", "agent", "create", "web", "--here")
	made = " ".join(run("-c", "work", "agent", "create", "web", "--here").output.split())

	assert _settings_of(checkout)["env"]["SUBROUTINE_DEFAULT_CONNECTION"] == "work"
	assert "since this machine's default is 'local'." in made, made
	assert "in place of" not in made, made
	assert "It took out" not in made, made


@requires_git
@pytest.mark.parametrize(
	("before", "said"),
	[
		pytest.param(
			"elsewhere",
			"It names 'work' there as this project's connection too, as "
			"SUBROUTINE_DEFAULT_CONNECTION, in place of 'elsewhere', since this machine's default is "
			"'local'.",
			id="another",
		),
		pytest.param("work", "since this machine's default is 'local'.", id="the-same"),
	],
)
def test_here_says_which_connection_its_name_replaced (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	before: str,
	said: str,
) -> None:
	"""`SR#4772`: where the settings named another connection, that is where the tools were."""

	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text(
		json.dumps({"env": {"SUBROUTINE_DEFAULT_CONNECTION": before}}), encoding="utf-8"
	)

	made = " ".join(run("-c", "work", "agent", "create", "web", "--here").output.split())

	assert _settings_of(checkout)["env"]["SUBROUTINE_DEFAULT_CONNECTION"] == "work"
	assert said in made, made
	assert ("in place of" in made) == (before != "work"), made


@requires_git
def test_here_takes_out_a_name_for_its_own_connection_without_a_word (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4772`: a name for the connection this run is for moves nothing, so nothing is said."""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / ".claude").mkdir()
	(checkout / ".claude" / "settings.local.json").write_text(
		json.dumps({"env": {"SUBROUTINE_DEFAULT_CONNECTION": "local"}}), encoding="utf-8"
	)

	made = " ".join(run("agent", "create", "web", "--here").output.split())

	assert "SUBROUTINE_DEFAULT_CONNECTION" not in _settings_of(checkout)["env"]
	assert "It took out" not in made, made
	assert "It names" not in made, made


def _project_gives (checkout: pathlib.Path, environment: dict[str, str]) -> pathlib.Path:
	"""Write a project's Claude Code settings as ``--here`` leaves them, and return their path."""

	settings = checkout / ".claude" / "settings.local.json"
	settings.parent.mkdir(exist_ok=True)
	settings.write_text(json.dumps({"env": environment}), encoding="utf-8")

	return settings


def _default_is (home: pathlib.Path, name: str) -> None:
	"""Make ``name`` this machine's default connection, ahead of every table in the file."""

	config = home / "xdg_config_home" / "subroutine" / "config.toml"
	config.write_text(
		f'default_connection = "{name}"\n' + config.read_text(encoding="utf-8"), encoding="utf-8"
	)


def _doctor_says (run: typing.Callable[..., typer.testing.Result]) -> list[str]:
	"""Return doctor's lines about this directory's Claude Code settings, whatever else it finds."""

	said = run("doctor", expect=1).output.splitlines()

	return [" ".join(line.split()) for line in said if line.strip().startswith("claude code")]


def test_a_credential_for_a_connection_that_has_gone_is_named (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4775`: a local instance promoted to a service leaves each project's agent unread.

	``--here`` names the variable after the connection, and the documented promotion reaches the
	copy through a new connection with ``local`` turned off. The project's shell and tools then act
	as the person, with nothing saying so.
	"""

	checkout = _checkout(tmp_path, monkeypatch, repository=False)
	settings = _project_gives(checkout, {"SUBROUTINE_TOKEN_LOCAL": "sr_00000000_left"})
	declare(home, "\n[connections.local]\nenabled = false\n")

	said = run("whoami").output

	assert str(settings) in said, said
	assert (
		"gives Claude Code SUBROUTINE_TOKEN_LOCAL here, and no connection is called that, so nothing "
		"uses it." in " ".join(said.split())
	), said
	assert (
		"against the connection that project uses now, and take SUBROUTINE_TOKEN_LOCAL out of the "
		"file." in " ".join(said.split())
	), said
	assert "sr_00000000_left" not in said, "a name, never a value"
	assert _doctor_says(run) == [
		f"claude code {settings} gives SUBROUTINE_TOKEN_LOCAL, which names no connection here - "
		"needs attention"
	]


@pytest.mark.parametrize(
	"moved", [pytest.param(True, id="default-moved"), pytest.param(False, id="named")]
)
def test_a_credential_for_a_connection_the_tools_no_longer_reach_is_named (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	moved: bool,
) -> None:
	"""`SR#4775`, decision `#4774`: a project on the default follows it when the default moves.

	**Or where its own settings name another connection** than the one its credential is for, which
	is where the tools go whatever this machine's default is.
	"""

	checkout = _checkout(tmp_path, monkeypatch, repository=False)
	given = {"SUBROUTINE_TOKEN_LOCAL": "sr_00000000_left"}

	if moved:
		_default_is(home, "work")

	else:
		given["SUBROUTINE_DEFAULT_CONNECTION"] = "work"

	settings = _project_gives(checkout, given)

	said = " ".join(run("whoami").output.split())

	assert (
		f"{settings} gives Claude Code a credential for 'local', while the 'subroutine' plugin's "
		"tools there reach 'work', so they do not use it. Run 'subroutine -c local agent create "
		"<name> --here' there again, and it names 'local' as that project's connection." in said
	), said
	assert _doctor_says(run) == [
		f"claude code {settings} gives a credential for 'local', and the plugin's tools there "
		"reach 'work' - needs attention"
	]


@pytest.mark.parametrize(
	"given",
	[
		pytest.param({}, id="nothing"),
		pytest.param({"SUBROUTINE_TOKEN_LOCAL": "sr_00000000_here"}, id="the-default"),
		pytest.param(
			{
				"SUBROUTINE_TOKEN_WORK": "sr_00000000_here",
				"SUBROUTINE_DEFAULT_CONNECTION": "work",
				"SUBROUTINE_TOKEN_LOCAL": "sr_00000000_also",
			},
			id="named-and-another",
		),
	],
)
def test_a_project_whose_tools_use_its_credential_is_not_named (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	given: dict[str, str],
) -> None:
	"""`SR#4775`: a file giving the reached connection a credential is in order, whatever else.

	**Named-and-another** is a project whose shell writes to a second connection: the tools have
	their credential, so the other is the shell's and says nothing wrong.
	"""

	checkout = _checkout(tmp_path, monkeypatch, repository=False)
	_project_gives(checkout, given)

	assert "gives Claude Code" not in run("whoami").output
	examined = typer.testing.CliRunner().invoke(subroutine.cli.main.app, ["doctor"]).output

	assert "claude code" not in examined, examined


def test_the_home_directory_s_claude_settings_are_never_a_project_s (
	two: Remote,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4775`: ``~/.claude`` holds Claude Code's own settings, which ``--here`` never writes."""

	monkeypatch.setenv("HOME", str(tmp_path))
	_checkout(tmp_path, monkeypatch, repository=False)
	_project_gives(tmp_path, {"SUBROUTINE_TOKEN_GONE": "sr_00000000_left"})

	assert "gives Claude Code" not in run("whoami").output


def test_the_variable_here_writes_is_the_one_the_settings_read (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4772`: the name is the settings' own, read through their prefix rather than by hand."""

	monkeypatch.setenv(subroutine.config.DEFAULT_CONNECTION_VARIABLE, "work")

	assert subroutine.config.load_settings().default_connection == "work"


def test_a_default_connection_the_environment_names_is_refused_by_that_name (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4772`: a project's settings name its connection in the environment.

	So a refusal sending the reader to the configuration file sent them where nothing is wrong.
	**And `local` is not taken as unsaid there**: a file that turned `local` off has said where the
	work is, and a project naming `local` has said the opposite.
	"""

	monkeypatch.setenv("SUBROUTINE_DEFAULT_CONNECTION", "home")
	refused = " ".join(run("list", expect=1).output.split())

	assert "SUBROUTINE_DEFAULT_CONNECTION is set to 'home', which is not a connection here." in (
		refused
	), refused
	assert "config.toml cannot be used" not in refused, refused
	assert "run that again here against the connection this project uses" in refused, refused

	declare(home, "\n[connections.local]\nenabled = false\n")
	monkeypatch.setenv("SUBROUTINE_DEFAULT_CONNECTION", "local")
	refused = " ".join(run("list", expect=1).output.split())

	assert "SUBROUTINE_DEFAULT_CONNECTION is set to 'local', which is not a connection here." in (
		refused
	), refused

	monkeypatch.delenv("SUBROUTINE_DEFAULT_CONNECTION")

	assert "Fix the deploy script" in run("list").output, "the file's own fallback is unchanged"


def test_an_empty_default_connection_variable_leaves_the_file_s_default_standing (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5157`, a bullet of L-7 of the cold review of 2026-10-17: the variable set and empty.

	It overrode the file's ``default_connection``, so ``add`` wrote to the local connection, another
	instance than the one ``config.toml`` names, and ``connections`` and ``doctor`` put it first.
	**An empty variable is unsaid**, so the file's default stands.
	"""

	_default_is(home, "work")

	for empty in ("", "  "):
		monkeypatch.setenv(subroutine.config.DEFAULT_CONNECTION_VARIABLE, empty)

		assert subroutine.config.load_settings().default_connection == "work", repr(empty)

	added = run("add", "Collect the package from reception").output

	assert added.startswith("Added: work/"), added
	assert run("connections").output.split()[0] == "work"

	diagnosed = [
		line.split()[0]
		for line in run("doctor").output.splitlines()
		if line.split()[:1] in (["work"], ["local"])
	]

	assert diagnosed == ["work", "local"], diagnosed


def test_config_show_names_where_a_default_connection_came_from_past_an_empty_variable (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5331`, L-6 of the cold review of 2026-11-11: two readers of one rule disagreed.

	The empty variable is unsaid, so the value is the file's or the default, and ``config show``
	said it came from the environment. **One predicate for both**: it names the default, and then
	the file once the file sets one.
	"""

	monkeypatch.setenv(subroutine.config.DEFAULT_CONNECTION_VARIABLE, "")

	def said () -> str:
		"""Return what ``config show`` says of the default connection."""

		shown = run("config", "show").output.splitlines()

		return next(line for line in shown if line.split()[:1] == ["default_connection"])

	assert said().endswith("[default]"), said()

	_default_is(home, "work")

	assert said().endswith("config.toml]"), said()


def _a_git (directory: pathlib.Path, script: str | None) -> str:
	"""Return a ``PATH`` whose git runs ``script``, or on which there is no git at all."""

	place = directory / "bin"
	place.mkdir()

	if script is None:
		return str(place)

	git = place / "git"
	git.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
	git.chmod(0o755)

	return os.pathsep.join([str(place), "/usr/bin", "/bin"])


@requires_git
@pytest.mark.parametrize(
	("script", "refused"),
	[
		pytest.param(None, "git is not installed here", id="no-git"),
		pytest.param(
			'echo "fatal: detected dubious ownership in repository" >&2; exit 128',
			"detected dubious ownership",
			id="declined",
		),
		pytest.param("sleep 5", "git could not be asked", id="too-slow"),
	],
)
def test_here_refuses_before_minting_when_git_cannot_answer (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	script: str | None,
	refused: str,
) -> None:
	"""`SR#3599`: every way git can fail to answer ends before anything is minted.

	None of these was reached by a test: a checkout on a machine with no git, a repository git
	declines to read - one somebody else owns - and git taking too long to say.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	_checkout(tmp_path, monkeypatch)
	monkeypatch.setattr(subroutine.claude_code, "GIT_TIMEOUT_SECONDS", 0.5)
	monkeypatch.setenv("PATH", _a_git(tmp_path, script))

	said = " ".join(run("agent", "create", "web", "--here", expect=1).output.split())

	assert refused in said, said
	assert "sr_" not in said
	assert "web agent" not in run("token", "list").output, "nothing was minted"


@requires_git
def test_a_rule_in_this_clone_alone_does_not_count_for_the_repository (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3599`: ``.git/info/exclude`` protects one clone, as a person's own ignore file does.

	The rule was written for exactly this and no test reached it, so a checkout whose clone
	excluded the file got no rule of its own, and the next clone had nothing keeping it out.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	(checkout / ".git" / "info").mkdir(exist_ok=True)
	(checkout / ".git" / "info" / "exclude").write_text(
		".claude/settings.local.json\n", encoding="utf-8"
	)

	assert _ignored(checkout, ".claude/settings.local.json"), "the arrangement: this clone ignores it"

	made = run("agent", "create", "web", "--here").output

	assert "Added .claude/settings.local.json" in made, made
	assert _git(checkout, "check-ignore", "-v", "--", ".claude/settings.local.json").startswith(
		".gitignore:"
	)


@requires_git
def test_a_git_dir_left_behind_does_not_answer_for_the_checkout (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3599`: ``GIT_DIR`` and its neighbours are dropped before git is asked anything.

	Left in the environment by a hook or a script, ``GIT_DIR`` answers for another checkout
	entirely - here one that commits the settings file, so this one was refused as though it
	already carried a credential. **Nothing tested the dropping**, because the helper arranging
	these tests drops the same variables itself.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	elsewhere = tmp_path / "elsewhere"
	(elsewhere / ".claude").mkdir(parents=True)
	_git(elsewhere, "init", "--quiet")
	(elsewhere / ".claude" / "settings.local.json").write_text("{}\n", encoding="utf-8")
	_git(elsewhere, "add", ".claude/settings.local.json")
	monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))

	made = run("agent", "create", "web", "--here").output

	monkeypatch.delenv("GIT_DIR")

	assert "Written to" in made, made
	assert _ignored(checkout, ".claude/settings.local.json"), "and the checkout's own rule is in"


@requires_git
def test_a_write_that_fails_leaves_nothing_staged_behind (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3599`: the directory a credential is staged in goes, whatever stopped the write.

	It holds the credential until the rename, so a failure before it would leave a copy nobody
	asked for. Nothing failed with the clean-up taken out.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	checkout = _checkout(tmp_path, monkeypatch)
	renaming = os.replace

	def full (source: typing.Any, destination: typing.Any) -> None:
		"""Fail the rename into place as a full disk would, and let every other through."""

		if ".settings.local." in str(source):
			raise OSError(28, "No space left on device")

		renaming(source, destination)

	monkeypatch.setattr(os, "replace", full)

	said = run("agent", "create", "web", "--here", expect=1).output

	assert "No space left on device" in said, said
	assert "sr_" in said, "the credential exists, so it is shown"
	assert list((checkout / ".claude").iterdir()) == [], "the staged credential was left behind"


def test_agent_create_without_a_hand_over_names_the_variable_to_use (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#3247`'s finding: the page's example was copied in place of its rule.

	The program is the one place that knows what this connection's variable is called, so a
	credential printed for somebody to place by hand comes with the name it goes under.
	"""

	run("init", "--username", "si", "--workspace", "Personal")

	made = run("agent", "create", "plain").output

	assert ".claude/settings.local.json as SUBROUTINE_TOKEN_LOCAL" in made
	assert "For one project on this machine" in made, (
		"the variable is this machine's name for the connection, and an administrator minting "
		"for somebody else must not hand over the server's name as theirs"
	)
	assert "'--here'" in made
	assert "'--store'" in made


def test_every_surface_that_prints_a_version_says_how_to_find_out_if_it_is_old (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#1635`, Simon: *"any new user who installs right now might never know they should
	upgrade, so we should fix that soon."*

	`SR#321` built the check on 2026-08-04 and it works. **The problem was where it lives**: a
	flag on a *database* command, which is the last place somebody looks for *is there a newer
	version*. That placement is a side effect of `SR#509`'s rename rather than a decision
	anybody took — it was `subroutine upgrade --check` when it shipped.

	So the three surfaces that already print a version name it, and each is checked here rather
	than one standing for the others: they are three separate renderings, and the whoami line
	is shared with MCP where the other two are not.

	**Naming a command is not a check** (§12.4a), which is the half this asserts rather than
	promises: the fetch is replaced with something that fails if it is called at all. `SR#97`
	governs who makes a request, not who is told a command exists, and a version of this that
	quietly asked would be the phoning-home that decision refuses.
	"""

	def forbidden (url: str = "", **_kwargs: typing.Any) -> list[subroutine.releases.Release]:
		"""Fail the test rather than answer, so a courtesy check cannot creep in."""

		raise AssertionError("a surface printing a version reached the network to do it")

	monkeypatch.setattr(subroutine.releases, "published", forbidden)

	run("init")

	# **`--version`, which answers *what am I running* — so *is that current* is the reader's
	# very next question.** It is a parameter callback that exits before the app body, so it is
	# the one surface here that answers through a broken profile.
	printed = run("--version").output

	assert "subroutine db upgrade --check" in printed, (
		f"the command that prints a version does not say what would tell you it is old: "
		f"{printed}"
	)

	# **`whoami`, whose version line is shared with MCP** — `views.versions` renders for both,
	# so this reaches an agent as well without a second copy of the sentence.
	answered = run("whoami").output

	assert "subroutine db upgrade --check" in answered, (
		f"whoami reports three versions and says nothing about whether any is behind: "
		f"{answered}"
	)

	# **`doctor`, which names the adjacent question rather than answering it.** Its own
	# docstring already says it talks to the configured instances and to nothing else, so a
	# reader just told their installation is coherent is exactly the one asking this.
	examined = run("doctor").output

	assert "subroutine db upgrade --check" in examined, (
		f"doctor reports on an installation and does not name the one question about it that "
		f"it deliberately does not answer: {examined}"
	)


def test_the_spelling_that_predates_the_rename_reaches_the_signpost (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#2216`. The useful spelling was a parse error and the bare one was signposted.

	`subroutine upgrade` is a hidden stub whose whole purpose is to say where the command went
	— `SR#509` kept it because Typer's nearest match for `upgrade` is `update`, so a bare
	removal pointed an operator migrating a database at the command that edits a task.

	It took no options, so Click refused `subroutine upgrade --check` before the body ran and
	answered *"No such option: --check (Possible options: --help)"*. That is the exact line
	`SR#321` shipped and that every note written before the rename carries, so it is the one a
	reader is most likely to type — and it was the one that never reached the redirect.

	**Still not an alias** (`SR#509`, Simon's). It does nothing, which is what a removed
	command should do; what changed is that it is reached.
	"""

	# **Exit 2 in every case, which is the behaviour that must not change.** A removed command
	# refuses; the parse error refused too, so the exit code alone could never have told these
	# apart — only what was printed can, which is what this reads.
	for spelling in (["upgrade"], ["upgrade", "--check"], ["upgrade", "--yes"]):
		said = run(*spelling, expect=2).output

		assert "subroutine db upgrade" in said, (
			f"'subroutine {' '.join(spelling)}' does not say where the command went: {said}"
		)
		assert "No such option" not in said, (
			f"'subroutine {' '.join(spelling)}' is refused by the parser, so the signpost "
			f"this command exists to print is never reached: {said}"
		)

	# **And it still upgrades nothing**, which is the decision it must not reopen: a real
	# upgrade under this name would make one spelling mean two things depending on when
	# somebody learned it, because `db upgrade` used to be the blunt migrator.
	assert "Upgraded from" not in run("upgrade", "--check", expect=2).output


def test_upgrade_check_asks_nothing_of_the_database (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""Item ``#321``. ``--check`` reports and touches nothing, including on a bare machine.

	Asserted on a machine with **no instance at all**, because that is where somebody deciding
	whether to install stands. The ordinary path refuses there — ``upgrade`` needs a database
	to migrate — and a check that inherited that refusal would be unreachable exactly when it
	is most useful.

	The fetch is replaced, because a test that reached the network would be measuring GitHub.
	"""

	def answer (url: str = "", **_kwargs: typing.Any) -> list[subroutine.releases.Release]:
		"""Stand in for the published record."""

		return [subroutine.releases.Release(version="9.9.9", schema="abc", date="2026-09-01")]

	monkeypatch.setattr(subroutine.releases, "published", answer)

	said = run("db", "upgrade", "--check").output

	assert "9.9.9" in said
	assert subroutine.__version__ in said


def test_upgrade_check_says_when_it_could_not_ask (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""A machine with no route out is the ordinary case for a server, not an exception.

	It has to read as "the check could not be made" rather than as "you are up to date" — the
	second is the answer that would let somebody skip a migration they needed.
	"""

	def refuse (url: str = "", **_kwargs: typing.Any) -> list[subroutine.releases.Release]:
		"""Fail the way an unreachable host does."""

		raise subroutine.errors.ServiceUnavailable(
			"Could not read the list of releases.", hint="Check the machine's network."
		)

	monkeypatch.setattr(subroutine.releases, "published", refuse)

	refused = run("db", "upgrade", "--check", expect=1).output

	assert "Could not read the list of releases" in refused
	assert "up to date" not in refused


def test_upgrade_without_check_reaches_no_network (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""§12.4a, asserted rather than promised: nothing phones home uninvited.

	The rule is that it must be possible to run an instance that never makes an outbound
	request, and the way this would break is somebody adding a courtesy check to the ordinary
	path. So the fetch is replaced with something that fails the test if it is called at all.
	"""

	def forbidden (url: str = "", **_kwargs: typing.Any) -> list[subroutine.releases.Release]:
		"""Fail loudly rather than answering."""

		raise AssertionError("upgrade asked the network without being told to")

	monkeypatch.setattr(subroutine.releases, "published", forbidden)

	run("init", "--username", "si", "--workspace", "Personal")

	assert "Nothing to do" in run("db", "upgrade").output


def test_a_database_command_on_a_connection_only_machine_is_not_told_to_run_init (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#328`: the advice `#264` and `#267` exist to prevent, arriving by a different door.

	A machine whose work is on a served instance holds no database of its own — the ordinary
	arrangement, and the one `docs/connecting.md` now documents. Told to run `init`, somebody
	follows the advice and ends up with a second, empty instance beside a connection that
	works, and nothing reports that they have two.

	**The message already knew how to tell two faults apart and consulted only one fact.** It
	asked where `database_url` came from and never asked whether any connection was configured,
	though the roster sits one module away.
	"""

	declare(home, '\ndefault_connection = "work"\n\n[connections.work]\nurl = "http://127.0.0.1:1"\n')

	refused = run("db", "backup", expect=1).output

	assert "no instance of its own" in refused
	assert "it reaches work" in refused, "name the instance this machine does have"
	assert "run it where that instance lives" in refused

	assert "set an instance up here" not in refused, "the advice `#328` is about"
	assert "would set up a second, empty one here" in refused, (
		"say why the obvious remedy is wrong, rather than only withholding it"
	)


def test_a_machine_with_no_connections_is_still_told_to_run_init (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The case `#328` must not take away: nothing configured at all, so `init` is right.

	This is the half that makes the other half safe. A fix that stopped recommending `init`
	everywhere would leave somebody setting up their first instance with no way in — and it
	would look like an improvement, because the message it replaced was the wrong one *in the
	other situation*.
	"""

	refused = run("db", "backup", expect=1).output

	assert "Run 'subroutine init' to set an instance up here" in refused
	assert "no instance of its own" not in refused


def test_naming_a_database_that_is_absent_is_unchanged_by_having_a_connection (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#328` widens the default branch only, and this is what says so.

	Writing `database_url` states an intention to keep an instance here, so a connection beside
	it says nothing about that fault: the database somebody named is missing, and that is what
	they need to hear. Widening both branches would have been the easy over-reach.
	"""

	declare(
		home,
		'\ndatabase_url = "sqlite:////nonexistent/chosen.db"\n'
		'\n[connections.work]\nurl = "http://127.0.0.1:1"\n',
	)

	refused = run("db", "backup", expect=1).output

	assert "Run 'subroutine init' first." in refused
	assert "no instance of its own" not in refused


def test_a_configuration_the_roster_cannot_read_still_refuses_rather_than_crashing (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""A refusal is the wrong place to raise from, so the new sentence fails soft.

	Reading the connections is new work done *inside* an error path. If the roster refuses —
	a malformed `[connections.x]` table is an ordinary mistake — the person gets the advice
	they got before this existed, rather than a traceback in place of a clear message.
	"""

	declare(home, '\n[connections.work]\nurl = 17\n')

	result = run("db", "backup", expect=1)

	# **Named directly rather than inferred from the output.** `CliRunner` captures what a
	# command raised instead of letting Typer render it, so a crash leaves `output` empty —
	# which every content assertion below would also catch, but as "the sentence is missing"
	# rather than as "it blew up". Falsified both ways by removing the guard.
	assert result.exception is None or isinstance(result.exception, SystemExit), (
		f"a refusal, not a crash: {result.exception!r}"
	)

	assert "There is no database at" in result.output
	assert "Run 'subroutine init' to set an instance up here" in result.output


def test_a_database_with_no_schema_says_which_database (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#1269`. Met by an operator upgrading a real service, and nothing was wrong.

	``db current`` run from a personal shell rather than the service account's opened *their*
	default SQLite path — a file that exists and holds nothing — and answered *"This database
	has no schema yet. Run 'subroutine init'."* True about the database it looked at, useless
	about the one that was asked for, and naming neither.

	**The advice was the worse half.** ``init`` on a machine whose work is on a served instance
	makes a **second** personal one, which is `SR#264`'s family — a refusal naming a cause it
	has not established, arriving where somebody has least patience for one.

	**The branch four lines above already did this**: no file at all names the URL, says where
	the value came from and points at the file to set it in. A file that exists holding nothing
	is the *likelier* state — a retired instance, a path something touched, a copy emptied —
	and it was the branch with no explanation.
	"""

	settings = subroutine.config.load_settings()
	database = pathlib.Path(str(settings.database_url).removeprefix("sqlite:///"))
	database.parent.mkdir(parents=True, exist_ok=True)
	sqlite3.connect(database).close()

	result = run("db", "current")

	assert result.exception is None or isinstance(result.exception, SystemExit), (
		f"a report, not a crash: {result.exception!r}"
	)

	assert str(database) in result.output, (
		f"it does not say which database it looked at:\n{result.output}"
	)
	assert "no schema" in result.output

	# **Where the value came from, which is the sentence that settles it.** The path alone
	# leaves a reader wondering whether it is the one they configured; *nothing has configured
	# database_url, so this is the default* answers that outright.
	assert "database_url" in result.output


def test_a_listing_is_not_refused_for_a_duplicate_it_reports_separately (
	two: Remote, home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#327`: the guard against double-counting refused reads that count nothing.

	`list` groups by connection with a heading each, so one instance configured under two
	names is *shown* twice — which is what the file says — rather than counted twice. Refusing
	it is what made `#288`'s migration verify after cutover instead of before: the one time two
	connections legitimately name one instance is while you are copying between them.
	"""

	declare(home, f'\n[connections.acme]\nurl = "{two.url}"\n')
	subroutine.credentials.store("acme", two.token)

	listed = run("list").output

	assert "work" in listed and "acme" in listed, "both headings, so the two can be compared"
	assert "same instance" not in listed


def test_whoami_answers_on_a_machine_whose_connections_collide (
	two: Remote, home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The sharpest case, because of which command it is.

	`whoami` prints a line per connection and combines nothing, so it cannot double-count. It
	is also the command somebody runs to work out what their machine is talking to — so
	refusing it answered "your configuration is ambiguous" by way of the one question that
	would have shown them the ambiguity.
	"""

	declare(home, f'\n[connections.acme]\nurl = "{two.url}"\n')
	subroutine.credentials.store("acme", two.token)

	said = run("whoami").output

	assert "work" in said and "acme" in said
	assert "same instance" not in said


def test_a_merged_agenda_still_refuses_when_two_connections_are_one_instance (
	two: Remote, home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The half `#327` must not take away, stated beside the halves it changes.

	`today` merges across connections into one set of buckets by design (§13.7), so a
	duplicate genuinely is counted twice there. Keeping this is also what keeps `#337`'s
	conclusion true: identity belongs in the environment rather than in a connection, because
	one connection per identity would leave the operator's own agenda refusing.
	"""

	declare(home, f'\n[connections.acme]\nurl = "{two.url}"\n')
	subroutine.credentials.store("acme", two.token)

	refused = run("agenda", expect=1).output

	assert "same instance" in refused
	assert "work" in refused and "acme" in refused


def test_a_saved_view_run_on_a_named_connection_is_read_there (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`SR#3588`: ``view run KEY --connection work`` asked the connection a write goes to.

	Narrowed to ``work``, the command still read the view from ``local`` - which the narrowing had
	just taken away - and said it could not be reached, while ``-c work view run`` worked. The two
	spellings now read the same view, in the workspace ``-c`` would choose there.
	"""

	run("-c", "work", "-w", "acme", "view", "save", "Deploys", "--q", "deploy")

	ran = run("-w", "acme", "view", "run", "deploys", "--connection", "work").output

	assert "Fix the deploy script" in ran, ran
	assert "Pay the gas bill" not in ran, ran


def test_a_listing_can_be_narrowed_to_one_connection (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#272`. "Show me only what is on the work instance" had no spelling at all.

	`-c` moves the *write* context and deliberately does not narrow a read (§13.7), because
	forgetting which context you are in must never cost you a missed item. That is right, and
	it left the other question — asked while checking one server, or driving one instance
	during a migration — answerable only by disabling the others in `config.toml` and putting
	them back afterwards.

	A filter, spelled after the command like `--project`, changing nothing durable.
	"""

	both = run("list").output

	assert "Fix the deploy script" in both and "Pay the gas bill" in both

	narrowed = run("list", "--connection", "work").output

	assert "Fix the deploy script" in narrowed
	assert "Pay the gas bill" not in narrowed, "the local connection's task is filtered out"

	# Nothing durable changed: the next bare listing is the whole thing again.
	assert "Pay the gas bill" in run("list").output


def test_narrowing_to_one_connection_does_not_shorten_the_addresses (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#280`'s rule, met by a filter rather than by a context flag.

	An address is printed as the shortest form that *resolves*, and with one connection in
	view the shortest form drops its name. But the flag is gone by the command somebody types
	next, so a row printed bare here would be an invitation to act on the wrong instance —
	which is the entire hazard qualifying an address exists to remove.

	Found by running it rather than by reasoning: the first version of this narrowed the
	reached set, `qualifies_connection` counts that set, and the addresses quietly shortened.
	"""

	narrowed = [
		line for line in run("list", "--connection", "work").output.splitlines()
		if "Fix the deploy script" in line
	]

	assert narrowed, "the row is there to be addressed"
	assert "work/" in narrowed[0], (
		f"the address must still name the connection: {narrowed[0]!r}"
	)


def test_narrowing_to_a_connection_that_is_not_configured_names_the_ones_that_are (
	two: Remote, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""A filter naming nothing is a typo, and the remedy is the list of real names."""

	refused = run("list", "--connection", "wrok", expect=1).output

	assert "wrok" in refused
	assert "work" in refused and "local" in refused


def test_a_marker_finds_its_workspace_on_a_connection_called_something_else_here (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#556`, building `#330`'s decision. A connection name is each machine's private alias.

	Two machines mounting one filesystem read one `.subroutine`, so the nickname has to agree —
	and when it does not, the *whole* marker stopped directing rather than just the connection:
	`context.resolve` drops the workspace with it, because a slug means nothing on an instance
	that has never heard of it. The id does, and has been in every marker since `#317`.

	Written by the program and then edited, rather than hand-built, so the shape under test is
	the one `use --here` actually produces.
	"""

	checkout = tmp_path / "checkout"
	checkout.mkdir()
	monkeypatch.chdir(checkout)

	run("-c", "work", "use", "--here")

	written = (checkout / subroutine.directory.FILE_NAME).read_text(encoding="utf-8")

	assert "workspace_id" in written, "the marker carries the durable half"

	(checkout / subroutine.directory.FILE_NAME).write_text(
		written.replace('connection = "work"', 'connection = "their-name-for-it"'),
		encoding="utf-8",
	)

	added = run("add", "Filed by id")

	assert "their-name-for-it" in added.output, "say the file names something we do not have"
	assert "its workspace is on 'work'" in added.output, "and say where it was found"
	assert "Using 'local' instead" not in added.output, "which is what used to happen"

	# The whole point: it landed on the instance the marker meant.
	assert "Filed by id" in run("list", "--connection", "work").output
	assert "Filed by id" not in run("list", "--connection", "local").output


def test_a_marker_whose_workspace_is_nowhere_still_does_not_file_by_project_key (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#414` must survive `#556`, and this is what says the widening is narrow.

	`#414` found a marker whose connection was dropped matching its project by **key** on
	whichever instance answered, and filing work into a same-named project somewhere else. The
	fix was `Marker.speaks_for`, which compares the name the marker wrote.

	`#556` widens that gate — but only on a `workspace_id` match, which is a claim a key cannot
	make. So a marker whose id is held by nothing must be refused exactly as before, *even
	though* a project of its key exists right here. Falsified by widening the gate to any
	dropped marker: the task is then filed in `SR`.
	"""

	run("project", "create", "sr", "Subroutine")

	checkout = tmp_path / "checkout"
	checkout.mkdir()
	monkeypatch.chdir(checkout)

	(checkout / subroutine.directory.FILE_NAME).write_text(
		'connection = "gone"\n'
		'workspace_id = "019f0000-0000-7000-8000-000000000000"\n'
		'project = "sr"\n',
		encoding="utf-8",
	)

	added = run("add", "Filed where this connection says")

	assert "in sr" not in added.output, "no instance holds that workspace, so nothing is honoured"
	assert "Using 'local' instead" in added.output


def test_a_marker_whose_workspace_is_on_two_connections_falls_back_rather_than_guessing (
	two: Remote,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#327` made two connections to one instance readable, so this is a state somebody has.

	Both hold the id, so the question has two answers and the point of resolving by id is that
	it has one. Falling back is today's behaviour and says so out loud, which is the whole of
	what `#330` decided here: it never guesses.
	"""

	checkout = tmp_path / "checkout"
	checkout.mkdir()
	monkeypatch.chdir(checkout)

	# The marker is written before the second alias exists, because `use` is a write and a
	# duplicate instance is refused there — `#327` left that check on the merged path.
	run("-c", "work", "use", "--here")

	written = (checkout / subroutine.directory.FILE_NAME).read_text(encoding="utf-8")

	(checkout / subroutine.directory.FILE_NAME).write_text(
		written.replace('connection = "work"', 'connection = "their-name-for-it"'),
		encoding="utf-8",
	)

	declare(home, f'\n[connections.acme]\nurl = "{two.url}"\n')
	subroutine.credentials.store("acme", two.token)

	said = run("list").output

	assert "Using" in said and "instead" in said, "today's behaviour, unchanged"
	assert "its workspace is on" not in said, "two answers is not an answer"


def test_whoami_lists_permissions_for_a_role_that_does_not_hold_everything (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#717` — an unnarrowed credential learned *less* about itself than a narrowed one.

	The list used to appear only when the credential was narrowed, on the reasoning that an
	unnarrowed owner would be handed twenty keys it already holds. True, and about the wrong
	case: an owner holding everything is where a list says nothing, and a contributor holding
	six of sixteen is where it says the most. So a plain contributor credential got the word
	*Contributor* and no statement of what that meant.

	Driven with a service account holding a role and **no scopes, no project scope and no
	workspace pin** — the shape that was silent.
	"""

	run("init")
	run("user", "create", "colleague")

	# **No `--workspace` and no `--scope`**, which is the whole point: those pin and narrow the
	# credential, and a narrowed one was already being served. This is the shape that was not.
	issued = run("token", "create", "--username", "colleague", "--title", "Probe")
	secret = next(word for word in issued.output.split() if word.startswith("sr_"))

	monkeypatch.setenv("SUBROUTINE_TOKEN", secret)

	answer = run("whoami").output

	assert "Narrowed to" not in answer, "the fixture narrowed the credential, so it proves nothing"
	assert "may: " in answer, "a contributor was told its role and not what the role may do"
	assert "task:read" in answer


def test_a_token_crossing_the_network_in_the_clear_is_said_on_every_surface (
	two: Remote, home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`serve` refuses to *be* the other end of this and the client said nothing.

	An instance declines to listen beyond its own machine without TLS, in as many words —
	"bearer tokens sent over plain HTTP are compromised tokens". A client pointed at exactly
	that address stored the token, sent it on every request and mentioned it nowhere:
	not when the connection was added, not in the listing, not in `doctor`. The README states
	the rule twice.

	Driven on all three, because the finding is that three surfaces were silent rather than
	that one was. Said rather than refused: the server is somebody else's and the reader may
	have no say over it, so what helps is knowing.
	"""

	assert two.url.startswith("http://127.0.0.1"), "the fixture serves over loopback"

	# Loopback is not in the clear — nothing leaves the machine — so the ordinary fixture must
	# say nothing at all, or the warning is one nobody would read twice.
	assert "plain http" not in run("connections").output
	assert "plain http" not in run("doctor").output

	declare(home, '\n[connections.remote]\nurl = "http://tasks.example.com"\n')
	subroutine.credentials.store("remote", "sr_not_a_real_token")

	listed = run("connections").output

	assert "plain http" in listed
	assert "remote" in listed

	# `doctor` exits 1 when something wants acting on, which this does.
	assert "plain http" in run("doctor", expect=1).output


def test_adding_a_connection_over_plain_http_says_so (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result], piped: None,
) -> None:
	"""The moment somebody is choosing, which is the one moment they can ask for an https one."""

	run("init", "--workspace", "Personal")

	with served(tmp_path) as remote:
		added = run(
			"connections",
			"add",
			"work",
			"--url",
			remote.url.replace("127.0.0.1", "localhost"),
			input=f"{remote.token}\n",
		)

		assert "plain http" not in added.output, "localhost is loopback and leaves the machine"


def test_a_credentials_file_anybody_can_read_is_said_by_an_ordinary_command (
	two: Remote, home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""The warning existed, promised every command that reads a token, and reached one.

	`credentials.permission_warning`'s own docstring said it was reported by ``subroutine
	connections`` *and by any command that actually reads a token from the file*. There was
	one caller, and §1.4 hides that command from ``--help`` until a second connection exists —
	so the person most likely to have a loose file, and least likely to go looking for it, was
	told by nothing they would ever run.

	Driven through ``list``, which is what somebody actually types.
	"""

	where = subroutine.credentials.credentials_file_path()

	assert where.is_file(), "the fixture stored a token, so there is a file to loosen"

	where.chmod(0o644)

	listed = run("list")

	assert str(where) in listed.output, "the file is named, because the remedy is on it"
	assert "chmod" in listed.output, "and the command that fixes it"

	where.chmod(0o600)

	assert str(where) not in run("list").output, "and nothing is said when it is not loose"


def test_neither_writing_a_date_nor_reading_the_agenda_consults_this_machine (
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""The seam `SR#995` left, closed by `SR#1083` — and this used to assert the other half.

	**It was the record of a genuine split**: writing a date resolved where you were *typing*
	and reading the agenda resolved where you keep your diary, so ``subroutine agenda today``
	and a bare ``subroutine agenda`` could name different days near midnight with nothing
	saying which. `SR#1001` filed that seam and decision `SR#1088` settled it — **the account's
	zone, always** — so the machine decides neither half now.

	**Asserted through a setting neither can use**, which is what the earlier version got right
	and is kept: comparing days depends on what time the suite runs, and an unusable zone is
	unusable at every hour. So the claim is that a zone this machine could not resolve reaches
	*neither* command, where before it reached exactly one.

	**Not vacuous**, and that is worth stating because a passing pair looks like one: the
	fallback in ``World.account_zone`` is this same setting, for an instance a release behind
	that publishes no ``reader_timezone``. Without the field being read, ``add`` refuses here
	exactly as it used to — which is what the earlier version asserted.
	"""

	run("init", "--workspace", "Personal")
	run("add", "Pay the rent")
	monkeypatch.setenv("SUBROUTINE_DEFAULT_TIMEZONE", "Nowhere/Atall")

	# **Three commands, because the machine reached them by three different routes** and a
	# test on one says nothing about the others. Capture sent the zone as §6.5's `explicit`
	# slot; `plan` and `defer` resolved the word here before sending a date; the agenda had
	# already stopped at `SR#995`.
	for said in (
		run("add", "Pay the gas by friday").output,
		run("plan", "1", "friday").output,
		run("defer", "1", "friday").output,
		run("agenda").output,
		run("agenda", "friday").output,
	):
		assert "Nowhere" not in said, (
			"this machine's zone reached a command that resolves a written day (SR#1083)"
		)


def test_a_terminal_is_refused_a_new_feed_when_the_feature_is_off (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#1068` at the terminal, because the CLI reaches the domain by its own road.

	The check sits in ``domain.calendars`` rather than in either transport for exactly this
	reason: `subroutine calendar create` does not go through the API, so a refusal written on
	the route would leave the command a person is most likely to type unguarded — and this is
	the surface `docs/connecting.md`'s *"if the command is refused outright"* is about.

	**Revoking still works**, driven rather than asserted, because that is the half of the
	decision somebody tidying this later would take out.
	"""

	run("init")
	declare(home, '\npublic_url = "https://tasks.example.com"\n')
	made = run("calendar", "create", "My work")

	prefix = next(
		word.split("/")[-2] for word in made.output.split()
		if word.startswith("https://tasks.example.com/v1/calendars/")
	)

	declare(home, "\ncalendars_enabled = false\n")

	assert "turned off" in run("calendar", "create", "Another", expect=1).output
	assert "turned off" in run("calendar", "reset", prefix, expect=1).output

	assert prefix in run("calendar", "list").output, (
		"a feed nobody can list is a feed nobody can revoke"
	)
	# Not merely "it exits 0": a command that printed a refusal and carried on would too.
	assert "turned off" not in run("calendar", "revoke", prefix).output, (
		"turning the feature off must not trap a credential already in the world"
	)


def test_calendar_list_names_whose_each_feed_is_where_any_is_not_yours (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4566`, decision `#4524` as revised on 2026-10-09: feeds follow tokens.

	An agent's feed is listed to the person it answers to, so the listing names whose each is -
	and only then, since the reader's own name on every row says nothing. Driven through the real
	terminal, as the agent makes its feed and as its person reads both, and revokes the agent's.
	"""

	run("init", "--username", "jo", "--workspace", "Acme")
	run("calendar", "create", "My work")

	alone = run("calendar", "list").output

	assert "jo" not in alone.split(), alone

	made = run("agent", "create", "scribe", "--workspace", "acme").output
	monkeypatch.setenv(
		"SUBROUTINE_TOKEN", next(word for word in made.split() if word.startswith("sr_"))
	)
	run("calendar", "create", "Its agenda")
	monkeypatch.delenv("SUBROUTINE_TOKEN")

	listed = run("calendar", "list").output
	rows = {line.split()[2]: line.split()[1] for line in listed.splitlines() if "polled" in line}

	assert rows == {"My": "jo", "Its": "scribe"}, listed

	theirs = next(line.split()[0] for line in listed.splitlines() if "Its agenda" in line)
	run("calendar", "revoke", theirs)

	assert "revoked" in run("calendar", "list", "--revoked").output


def test_a_reset_says_the_reference_it_leaves (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#3944`, L-12 of the cold review of 2026-09-28: the reference changed and went unsaid.

	A reset replaces the credential, reference and all, and with no ``public_url`` the answer was
	*run this again* - which then said no calendar had the old reference. **The new reference is
	printed on both branches**, with the command to run once the address can be said.
	"""

	run("init")
	made = run("calendar", "create", "My work")
	reference = run("calendar", "list").output.split()[0]

	assert f"subroutine calendar reset {reference}" in made.output, made.output

	again = run("calendar", "reset", reference)
	renewed = run("calendar", "list").output.split()[0]

	assert renewed != reference
	assert f"subroutine calendar reset {renewed}" in again.output, again.output

	declare(home, '\npublic_url = "https://tasks.example.com"\n')
	shown = run("calendar", "reset", renewed)
	latest = run("calendar", "list").output.split()[0]

	assert f"Its reference is now {latest}." in shown.output, shown.output


def test_a_calendar_address_is_printed_once_and_never_again (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""§20.3's four verbs from a terminal, on a self-hosted instance with no token at all.

	**The whole point of the group** is that a person can subscribe their diary to their work
	without a Python session, which was true of nothing before `SR#916`'s last third. So this is
	driven through the real CLI rather than through a client.
	"""

	run("init")
	declare(home, '\npublic_url = "https://tasks.example.com"\n')
	run("add", "Dentist on Monday at 2pm")

	made = run("calendar", "create", "My work")
	address = next(
		word for word in made.output.split() if word.startswith("https://tasks.example.com")
	)

	assert "only time it is shown" in made.output
	assert address.endswith(".ics")

	# **The address is in the response and in nothing on disk**, which is `token create`'s own
	# promise and is what "reset it if it leaks" rests on.
	assert address not in (
		home / "xdg_config_home" / "subroutine" / "config.toml"
	).read_text(encoding="utf-8")

	listed = run("calendar", "list")

	assert "My work" in listed.output
	assert "never polled" in listed.output

	# **Asked of the credential's *shape* rather than of this one address.** Only a hash of the
	# secret is stored, so a listing genuinely cannot print the address it was given — the
	# thing worth guarding is a future field carrying a credential in some other form, and
	# `sr_` is what every one of them begins with.
	assert subroutine.auth.TOKEN_SCHEME + "_" not in listed.output

	reference = listed.output.split()[0]
	again = run("calendar", "reset", reference)

	assert "no longer works" in again.output
	assert address not in again.output, "reset printed the address it had just replaced"

	# **The scheme in front of a reference is read back**, for the reason a ref takes `42` and
	# `#42`: a credential begins `sr_cal_`, so somebody eyeballing one and typing what they see
	# should not be told it means nothing. Driven, because a spelling nothing exercises is a
	# branch that can name the wrong segment and pass.
	spelt = "_".join(
		(
			subroutine.auth.TOKEN_SCHEME,
			subroutine.auth.CALENDAR_KIND,
			# **Re-read, because a reset replaces the whole credential** — the reference the
			# listing printed a moment ago names nothing now, which is `SR#972`'s consequence
			# rather than a defect and is exactly why a feed is addressable by id too.
			run("calendar", "list").output.split()[0],
		)
	)

	assert "no longer works" in run("calendar", "reset", spelt).output

	stopped = run("calendar", "revoke", run("calendar", "list").output.split()[0])

	assert "Stopped My work" in stopped.output
	assert "no calendar subscriptions" in run("calendar", "list").output.lower()
	assert "revoked" in run("calendar", "list", "--revoked").output


def test_a_blank_type_filter_is_refused_at_the_terminal_too (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#1081`. The domain refuses this in those very words, and the command undid it.

	``domain.calendars.create`` turns down an empty type filter because ``None`` means *every
	type*, so collapsing ``[]`` into it answers *show me nothing* with *show me everything*.
	``calendar create`` dropped the blanks and then wrote ``or None`` — so ``--type ''`` became
	exactly that answer, one layer above the refusal, and by the *tidying* step rather than by
	any decision.

	**A refusal the domain states wants a test that drives each surface**, not one that drives
	the domain: the domain's own test passed throughout. Related to `SR#1060`, which is the same
	question asked of delivery.
	"""

	run("init")
	declare(home, '\npublic_url = "https://tasks.example.com"\n')

	refused = run("calendar", "create", "Nothing at all", "--type", "", expect=1)

	assert "would show nothing" in refused.output, refused.output

	# And the ordinary case still means *every type*, which is the half a fix could break by
	# refusing an absent option as though it were a blank one.
	made = run("calendar", "create", "My work")

	assert "only time it is shown" in made.output, made.output


def test_a_whole_calendar_address_is_refused_rather_than_read_for_its_reference (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""The secret must not reach shell history, which is what `_named_prefix` is for.

	**Asked of a feed's credential, which carries a kind where a token does not** — so the
	underscore-counting version of this refusal let a whole `sr_cal_…` through, having been
	written when there were three parts and never asked about four.
	"""

	run("init")
	declare(home, '\npublic_url = "https://tasks.example.com"\n')

	made = run("calendar", "create", "My work")
	address = next(
		word for word in made.output.split() if word.startswith("https://tasks.example.com")
	)
	prefix, secret = address.removesuffix(".ics").split("/v1/calendars/")[1].split("/")
	whole = f"{subroutine.auth.TOKEN_SCHEME}_{subroutine.auth.CALENDAR_KIND}_{prefix}_{secret}"

	refused = run("calendar", "revoke", whole, expect=1)

	assert "not a reference" in refused.output
	assert prefix in refused.output, "the refusal does not say what to pass instead"

	# **And the reference it named really works**, or this refuses correctly and advises
	# something that does not — which reads to a reader exactly like the command being broken.
	assert "Stopped" in run("calendar", "revoke", prefix).output


def test_the_readme_quick_path_produces_a_link_and_says_what_it_assumed (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#1007`. ``subroutine serve`` then ``subroutine login link``, on a fresh local install.

	Reported by a colleague of Simon's who followed the README and was refused at the second
	command. The README gives this pair twice — the opening transcript, and its own TL;DR —
	so the published first-contact path was broken for every new self-hoster on SQLite.

	**The note is said, not asked.** A prompt would ask somebody to confirm a value the
	program holds better evidence about than they do — ``host`` and ``port`` are the settings
	``serve`` binds to — and would break every script and agent that runs this.
	"""

	run("init")

	result = run("login", "link")

	assert "http://127.0.0.1:8471/signin?link=" in result.output, (
		"the address is the one 'serve' listens on, which is the only one that can reach it"
	)
	assert "Nobody has set public_url" in result.output
	assert "works in a browser on this machine" in result.output


def test_a_configured_address_is_not_announced_as_an_assumption (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""An operator who has said where this is reached does not need telling what they said.

	Falsified by printing the note unconditionally, which is the version that would nag every
	properly configured instance on every link it mints.
	"""

	run("init")

	monkeypatch.setenv("SUBROUTINE_PUBLIC_URL", "https://tasks.example.com")

	result = run("login", "link")

	assert "https://tasks.example.com/signin?link=" in result.output
	assert "public_url" not in result.output, (
		"an instance that was told its address was told about it again"
	)


def test_a_wildcard_bind_still_refuses_rather_than_naming_an_address_nobody_can_open (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`serve --insecure` on a LAN is the case the old refusal was right about.

	``0.0.0.0`` accepts connections from anywhere and is not somewhere a browser goes, and the
	reader is on another machine — so nothing here knows which of this machine's addresses
	they will type. Refusing names the host, because *which* address was the unanswerable
	question and the reader is the only one who can settle it.
	"""

	run("init")

	monkeypatch.setenv("SUBROUTINE_HOST", "0.0.0.0")

	result = run("login", "link", expect=1)

	assert "0.0.0.0" in result.output, "the refusal did not say what it looked at"
	assert "public_url" in result.output, "and did not say what would fix it"
	assert "/signin?link=" not in result.output, "it minted a link nobody could open"


def test_a_credential_listing_says_when_its_dates_are_this_machine_s (
	run: typing.Callable[..., typer.testing.Result], monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#1091`'s fallback, and Simon's decision of 2026-08-22 is that it is *said out loud*.

	**The administrative commands are where decision `SR#1088` runs out of chain.** A moment
	renders in the reader's zone and the reader's means the account's per §6.5 — but §12.4
	requires these to work against a local database when the service will not start, and a
	credential listing is not about a workspace. Where the instance cannot answer, this
	machine's zone is used, and the alternative to saying so is a date silently in the wrong
	one on the surface somebody reads when deciding whether to revoke something.

	**Both directions, because a line that fires for everybody is not a signal.** The ordinary
	state is an instance that answers, and it says nothing.

	The absent case is reached by making ``/v1/me`` answer as an instance a release behind
	does — no such key at all (`SR#345`) — which is the only way it is reachable, and is
	exactly the state this fallback exists for.
	"""

	run("init", "--username", "si", "--workspace", "Personal")
	run("token", "create", "--title", "My laptop")

	note = "Days above are this machine's"

	assert note not in run("token", "list").output, (
		"an instance that says which zone the account reads in has nothing to explain"
	)

	answering = subroutine.views.me
	monkeypatch.setattr(
		subroutine.views,
		"me",
		lambda session, principal, *, releases: answering(
			session, principal, releases=releases
		).model_copy(update={"reader_timezone": None}),
	)
	monkeypatch.setattr(subroutine.config, "system_timezone", lambda: "Pacific/Auckland")

	said = run("token", "list").output

	assert note in said, f"the zone was assumed and not named:\n{said}"
	assert "Pacific/Auckland" in said, f"the note does not say which zone it used:\n{said}"


# --- The duplicate-instance check -------------------------------------------------------


def test_a_local_database_a_schema_behind_is_still_recognised (
	home: pathlib.Path, run: typing.Callable[..., typer.testing.Result]
) -> None:
	"""`#1258`: the guard was defeated by the procedure the documentation prescribes.

	The migration has you upgrade the program to match the server and keep the old database
	as the rollback, so the local one is *necessarily* a schema behind at the moment
	``connections add`` runs. It raised like a connection that is switched off, was passed
	over in silence, and the command then said positively that this machine does not already
	reach that instance.
	"""

	run("init", "--workspace", "Personal")

	settings = subroutine.config.load_settings()
	database = pathlib.Path(str(settings.database_url).removeprefix("sqlite:///"))

	# **Assigned and closed rather than `with sqlite3.connect(…)`** (`#1272`). That context
	# manager commits a transaction; it does **not** close the connection, unlike every other
	# `with` a Python programmer meets. The abandoned handle is finalised whenever the collector
	# reaches it, which on 3.13 and later raises — and `filterwarnings = ["error"]` then fails
	# *whichever test was running at the time*, which is never this one.
	opened = sqlite3.connect(database)

	try:
		mine = uuid.UUID(opened.execute("SELECT id FROM instance").fetchone()[0])
		opened.execute("UPDATE alembic_version SET version_num = 'one-behind'")
		opened.commit()

	finally:
		opened.close()

	assert subroutine.clients.local.instance_id(settings) == mine, (
		"the id has to be readable from a database this build will not open, which is the "
		"whole of what makes the check work rather than merely honest"
	)

	roster = subroutine.connections.roster(settings)

	assert subroutine.cli.personal._already_reached(roster, settings, mine) == (
		"local",
		(),
	)


def test_a_connection_that_did_not_answer_is_named_rather_than_passed_over (
	tmp_path: pathlib.Path,
	home: pathlib.Path,
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`#1258`'s second half: a partial check must not report as a whole one.

	Said after the connection is written rather than instead of writing it. A server being
	down is not evidence of a collision, and refusing to add a *different* connection because
	of one would be a worse outcome than the thing being protected against.
	"""

	run("init", "--workspace", "Personal")

	with refusing() as address:
		declare(home, f'\n[connections.down]\nurl = "{address}"\n')
		subroutine.credentials.store("down", "sr_nothing_answers_here")

		with served(tmp_path) as remote:
			subroutine.credentials.store("work", remote.token)

			result = run("connections", "add", "work", "--url", remote.url)

	assert "'down' did not answer" in result.output
	assert "second name for an instance this machine already reaches" in result.output
	assert "Added work to" in result.output, "the caveat is a note, not a refusal"


def _refusal_as_printed (
	error: subroutine.errors.SubroutineError, connection: str | None = None
) -> str:
	"""Return what the terminal writes for a refusal that came back over the wire.

	Driven through :func:`subroutine.cli.main._printed` rather than reconstructed, because the
	thing under test *is* that function's translation — a copy of the lookup here would only
	report that it agrees with itself.
	"""

	buffer = io.StringIO()
	# **The real class rather than a bare Console**, so what is captured has been through the
	# escape-neutralising this project prints everything with (`SR#682`) and this test cannot
	# pass on a rendering nobody sees.
	console = subroutine.cli.output.Terminal(
		file=buffer, soft_wrap=True, no_color=True, width=200
	)
	was = subroutine.cli.main._err
	subroutine.cli.main._err = console

	try:
		subroutine.cli.main._printed(error, connection=connection)

	finally:
		subroutine.cli.main._err = was

	return buffer.getvalue()


@pytest.mark.parametrize("named", ["workspace_id", "query.workspace_id"])
def test_a_refusal_reaches_the_terminal_in_the_terminal_s_own_words (named: str) -> None:
	"""`SR#1404`: the same field, qualified or not, gets the same answer at a terminal.

	A problem document names ``query.workspace_id`` where the endpoint takes a body too, and
	``workspace_id`` where it does not — a difference that matters to somebody building a
	request by hand and to nobody who typed a command. **This reader is one of the three
	`SR#1404` says a widening would cost**, and until now nothing tested it at all.

	**Nothing feeds it a qualified name today**, because `errors.from_problem` takes the
	location off at the client boundary so a fan-out across connections cannot report one
	mistake two ways. That is what this pins: the strip is a decision, and keyed on the
	qualified spelling this reader would break the day it was revisited — silently, on remote
	connections only, and by dropping the one line that says which flag to retype.

	Two things have to survive, and they are looked up separately: the *remedy*, which replaces
	an API hint written for whoever receives a credential with one a person here can act on, and
	the *spelling*, because ``workspace_id`` is not a thing anybody types.
	"""

	printed = _refusal_as_printed(
		subroutine.errors.ValidationError(
			"There is more than one workspace here.",
			code="missing_field",
			errors=[
				subroutine.errors.FieldError(
					field=named, code="missing_field", message="Say which workspace."
				)
			],
		)
	)

	assert "subroutine -w <workspace>" in printed, (
		f"the terminal remedy was dropped for {named!r}:\n{printed}"
	)
	assert "  workspace: " in printed, f"the field kept a name nobody types:\n{printed}"
	assert "workspace_id" not in printed, printed
	assert "query." not in printed, (
		f"a location a terminal reader has no way to act on reached them:\n{printed}"
	)


def test_a_refusal_beside_other_connections_keeps_its_fields_and_leaves_its_hint_out () -> None:
	"""`SR#2954`: what one connection refused, in a read the others answered.

	The field lines stay, because they carry the question's own answer - the values a field
	accepts, which ``list --status`` printed nothing of until this. The refusal's own hint goes,
	because beside a partial result a hint per connection is noise, as ``Program.opened``
	records: a dead server among three is one line, not a remedy under every listing.
	"""

	printed = _refusal_as_printed(
		subroutine.errors.ValidationError(
			"There is no task status called 'x' here.",
			hint="Check that the instance is running.",
			errors=[
				subroutine.errors.FieldError(
					field="status",
					code="not_found",
					message="No task status with key 'x' exists in this workspace.",
					hint="Statuses here: done, open.",
				)
			],
		),
		connection="work",
	)

	assert printed.startswith("work: There is no task status called 'x' here."), printed
	assert "Statuses here: done, open." in printed, printed
	assert "Check that the instance is running." not in printed, printed

	# And a refusal printed on its own keeps its hint, which is the other half of the rule.
	alone = _refusal_as_printed(
		subroutine.errors.ServiceUnavailable(
			"work could not be reached.", hint="Check that the instance is running."
		)
	)

	assert "Check that the instance is running." in alone, alone


def test_a_bad_setting_is_printed_in_one_sentence (home: pathlib.Path) -> None:
	"""`SR#3936`, L-5 of the cold review of 2026-09-28: the sentence was printed twice.

	A setting that cannot be used is refused as *<file> cannot be used: <why>*, and the why is
	its one field's message as well, which only a terminal prints beside the detail. **Said
	once**: a lone field line saying nothing the detail does not is left out, as one equal to
	it already was. Read off the real refusal, so a change to its wording is measured too.
	"""

	declare(home, 'default_connection = "wrok"\n')

	with pytest.raises(subroutine.errors.SubroutineError) as raised:
		subroutine.connections.roster(subroutine.config.load_settings())

	printed = _refusal_as_printed(raised.value)

	assert printed.count("'wrok'") == 1, printed
	assert "default_connection" in printed, f"the setting is not named:\n{printed}"


def test_a_field_the_terminal_has_no_word_for_keeps_the_one_it_was_given () -> None:
	"""And the bound on it, without which the rule above is "print whatever you like".

	A name with no translation is printed as it arrived, minus a location — inventing one
	would be the mistake `SR#547` records at the other transport, and dropping the field
	entirely would leave a refusal naming nothing.
	"""

	printed = _refusal_as_printed(
		subroutine.errors.ValidationError(
			"That is not a day.",
			code="invalid_field_value",
			errors=[
				subroutine.errors.FieldError(
					field="query.due_at",
					code="invalid_field_value",
					message="Write it as 'friday' or '2026-08-01'.",
				)
			],
		)
	)

	assert "  due_at: " in printed, printed
