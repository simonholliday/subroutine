"""Credentials do not reach the access log — item `SR#806`.

**Driven through uvicorn's own formatter rather than through a record this file invented.**
The shape of an access record — five arguments, the path third — is not a documented interface,
so a test asserting on a tuple written here would go on passing after an upgrade changed it,
while the server wrote secrets down again. Formatting with `uvicorn.logging.AccessFormatter` is
what makes a version bump fail the build.
"""

import logging
import pathlib
import typing
import urllib.parse

import pytest
import sqlalchemy.exc
import sqlalchemy.orm
import typer.testing
import uvicorn.logging

import subroutine.api.app
import subroutine.api.logs
import subroutine.api.problems
import subroutine.api.routing
import subroutine.api.schema
import subroutine.api.security
import subroutine.api.sessions
import subroutine.cli.main
import subroutine.domain.authentication
import subroutine.domain.calendars
import subroutine.domain.icalendar
import test_api_tasks
import test_personal_path

#: The personal path's fresh home and its runner, bound here so pytest finds them as fixtures.
home = test_personal_path.home
run = test_personal_path.run

#: A secret shaped like the ones that actually arrive here. Not a real credential, and long
#: enough that a partial redaction would leave something recognisable behind.
SECRET = "sr_lnk_deadbeefcafe.SsSsSsSsSsSsSsSsSsSsSsSsSsSsSsSsSsSs"

#: What uvicorn writes, verbatim from both of its HTTP implementations. Held here so the record
#: below is the one the server makes rather than one shaped to pass.
ACCESS_FORMAT = '%s - "%s %s HTTP/%s" %d'


def _logged (path: str) -> str:
	"""Return the access line uvicorn would print for this path, with the filter installed."""

	record = logging.LogRecord(
		name=subroutine.api.logs.ACCESS_LOGGER,
		level=logging.INFO,
		pathname=__file__,
		lineno=1,
		msg=ACCESS_FORMAT,
		args=("127.0.0.1:54321", "GET", path, "1.1", 200),
		exc_info=None,
	)

	assert subroutine.api.logs.Redacting().filter(record) is True, (
		"the filter dropped a record, which would lose the access log rather than clean it"
	)

	# `format` rather than `formatMessage`, because that is what a handler calls — it sets
	# `record.message` and the level prefix the access formatter's own template needs.
	return uvicorn.logging.AccessFormatter(use_colors=False).format(record)


def test_a_sign_in_link_does_not_reach_the_access_log () -> None:
	"""**The case `SR#803` turned from theoretical into live.**

	The log line is written on response, so until the confirmation page existed the secret was
	always spent by the time it was written. A confirmation deliberately leaves the link usable —
	so this route can now write down a credential that still works, for as long as half an hour,
	on exactly the path somebody meets when a link arrives that they did not expect.
	"""

	line = _logged(f"/signin?{subroutine.api.sessions.LINK_PARAMETER}={SECRET}")

	assert SECRET not in line, f"the access log carries a live sign-in link: {line}"
	assert subroutine.api.logs.REDACTED in line
	assert "/signin" in line, "the path itself is gone, so the log cannot be read"


@pytest.mark.parametrize("name", sorted(subroutine.api.security.TOKEN_PARAMETERS))
def test_a_token_in_the_wrong_place_does_not_reach_the_access_log (name: str) -> None:
	"""**Parametrised over the thing being measured**, so a sixth name is covered by adding it.

	These are refused, and the refusal tells the caller to *treat that token as compromised* —
	which makes writing it into our own log afterwards the same mistake one layer on. Unlike a
	sign-in link these are long-lived, so the logged value stays useful.
	"""

	line = _logged(f"/v1/tasks?{name}=sr_live_looks_real.SsSsSsSsSsSsSsSs")

	assert "sr_live_looks_real" not in line, f"the access log carries an API token: {line}"
	assert subroutine.api.logs.REDACTED in line


def test_everything_beside_a_secret_survives () -> None:
	"""A log nobody can debug with is a log that gets turned off.

	**The path has to carry a secret *and* ordinary parameters**, and the first version of this
	did not. With no secret present the redaction returns early, so a mutation replacing every
	value in the query passed all twelve tests here — the case was exercising the early exit and
	claiming to have checked the rewrite. Found by falsifying, which is the only thing that
	could have found it.
	"""

	line = _logged(
		f"/v1/tasks?status_category=todo&{subroutine.api.sessions.LINK_PARAMETER}={SECRET}"
		f"&order=-priority_score&limit=50"
	)

	assert SECRET not in line

	for kept in ("status_category=todo", "order=-priority_score", "limit=50"):
		assert kept in line, f"{kept} was removed from a line beside a secret: {line}"


def test_a_line_with_nothing_to_hide_is_returned_unchanged () -> None:
	"""The common case, byte for byte — no re-encoding, no marker, no work."""

	ordinary = "/v1/tasks?status_category=todo&order=-priority_score&limit=50"

	assert subroutine.api.logs.redacted(ordinary) == ordinary
	assert subroutine.api.logs.REDACTED not in _logged(ordinary)


def test_a_path_with_no_query_is_untouched () -> None:
	"""The overwhelming majority of requests, and the one this must not slow down or rewrite."""

	assert subroutine.api.logs.redacted("/v1/tasks") == "/v1/tasks"
	assert "/healthz" in _logged("/healthz")


def test_a_calendar_feed_secret_does_not_reach_the_access_log () -> None:
	"""The credential is a *path segment*, and this looked only at the query (`SR#1069`).

	**The one request that carries a credential over and over.** A subscription polls its feed
	roughly every fifteen minutes for as long as somebody keeps it, so this line is written
	tens of thousands of times per feed — and unlike a sign-in link a feed secret does not
	expire, so an old log is a working credential.

	Driven through uvicorn's own formatter, like every other case here, because what matters is
	the line a handler writes rather than what one function returns.
	"""

	secret = "JJFjVTs4jjak_qGOXkucTeZdt3OSwTQkLKQ22GAl9bc"
	line = _logged(f"/v1/calendars/145ed614/{secret}.ics")

	assert secret not in line, f"a feed credential was written to the access log:\n{line}"
	assert subroutine.api.logs.REDACTED in line

	# **The prefix survives, and that is deliberate.** It identifies the feed and is stored in
	# the clear, so an operator can still tell which subscription is polling — which is most of
	# what anybody reads an access log for. Redacting the whole address would make the line
	# useless rather than safe.
	assert "145ed614" in line


def test_a_path_that_merely_resembles_a_feed_is_left_alone () -> None:
	"""A match against the route, not a scan for anything credential-shaped (`SR#1069`).

	The alternative — redact anything that *looks like* a secret — would rewrite whatever an
	item's title happened to resemble, and an access log that quietly edits paths is worse than
	one that prints them: nobody can tell a redaction from a request that was really made.
	"""

	for ordinary in (
		"/v1/calendars",
		"/v1/calendars/145ed614/reset",
		"/v1/tasks/JJFjVTs4jjak_qGOXkucTeZdt3OSwTQkLKQ22GAl9bc.ics",
		# Another route once normalised, as a feed's address is (`SR#5535`): still readable.
		"/v1/x/../calendars/145ed614/reset",
		"http://subroutine.example.com/v1/calendars/145ed614/reset",
	):
		assert subroutine.api.logs.redacted(ordinary) == ordinary, ordinary


@pytest.mark.parametrize(
	"after",
	["{}", "{}/", "{}.ICS", "{}.ics/", "{}.ics/extra", "{}.Ics?refresh=1"],
	ids=["no suffix", "a slash", "capitals", "a slash after", "a segment after", "a query"],
)
def test_a_near_miss_of_a_feed_s_address_does_not_put_its_secret_in_the_log (after: str) -> None:
	"""`SR#5164`, a bullet of L-7 of the cold review of 2026-10-17, decided in `#5097`.

	Only the route's own spelling was redacted, so each of these wrote a real secret whole - a
	client that drops the ``.ics``, or adds a slash, still sends the credential. **Everything after
	the fixed part goes**, the prefix stays, and another route there - ``reset`` - is left as it is.
	"""

	secret = "JJFjVTs4jjak_qGOXkucTeZdt3OSwTQkLKQ22GAl9bc"
	line = _logged("/v1/calendars/145ed614/" + after.format(secret))

	assert secret not in line, f"a feed credential was written to the access log:\n{line}"
	assert subroutine.api.logs.REDACTED in line and "145ed614" in line, line


def test_a_feed_secret_is_removed_even_when_the_line_also_carries_a_query () -> None:
	"""Both halves, because the path half was added to a function that returned early.

	``redacted`` looked for a ``?``, and gave back anything without one untouched. Adding the
	path half in front of that early return is the whole fix — and a version that redacted the
	path *instead* of the query, or handed back a re-encoded query when there was nothing to
	hide, would pass every other test in this file.
	"""

	secret = "JJFjVTs4jjak_qGOXkuc"
	both = f"/v1/calendars/145ed614/{secret}.ics?refresh=1&link=sr_lnk_something"
	answer = subroutine.api.logs.redacted(both)

	assert secret not in answer, answer
	assert "sr_lnk_something" not in answer, answer
	assert "refresh=1" in answer, f"an unrelated parameter was lost: {answer}"


def test_every_route_carrying_a_secret_in_its_path_is_redacted () -> None:
	"""Derived from the routes, so a second such route is covered by declaring the parameter.

	**Both directions, because either alone is satisfiable by an empty scan.** A route naming a
	secret parameter that no pattern matches is a credential reaching the log; a name in the
	register that no route uses is an entry nobody can tell has stopped being needed, which is
	the shape every excuse list here has a test for (`SR#405`).

	The reach is what makes this worth having: the query half of this module is derived from the
	two sources that declare those parameters, and until now the path half was derived from
	nothing because there was no path half.
	"""

	carried = {
		path: name
		for path, _methods, _route in subroutine.api.routing.mounted(
			subroutine.api.app.ROUTERS
		)
		for name in subroutine.api.logs.SECRET_PATH_PARAMETERS
		if f"{{{name}}}" in path
	}

	assert carried, (
		"no mounted route carries a path parameter named in SECRET_PATH_PARAMETERS, so this "
		"scan is reading nothing and every assertion below it is vacuous"
	)

	assert set(subroutine.api.logs.SECRET_PATH_PARAMETERS) == set(carried.values()), (
		f"SECRET_PATH_PARAMETERS names {sorted(subroutine.api.logs.SECRET_PATH_PARAMETERS)} "
		f"and the routes use {sorted(set(carried.values()))} — an entry nothing uses cannot be "
		f"told from one that is doing its job"
	)

	patterns = subroutine.api.logs.secret_path_patterns()

	for template in carried:
		filled = template
		for name in ("prefix", "secret", "id_or_prefix", "id_or_key", "ref", "workspace"):
			filled = filled.replace(f"{{{name}}}", f"value-for-{name}")

		assert any(pattern.match(filled) for pattern in patterns), (
			f"{template} carries a secret in its path and matches no redaction pattern; "
			f"filled in, it reads {filled}"
		)


def test_the_link_parameter_is_one_the_route_really_declares () -> None:
	"""**The redaction list is checked against the route rather than against itself.**

	Three places have to agree on this name — the query parameter, the confirmation form's field,
	and what is kept out of the log — and only the third is a security control. A constant naming
	a parameter `/signin` had stopped using would go on passing while the secret went on being
	written down, which is `SR#412`'s *reach against write set* shape on a logging filter.
	"""

	declared = {
		field.name
		for path, _methods, route in subroutine.api.routing.mounted(
			subroutine.api.app.ROUTERS
		)
		if path == "/signin"
		for field in route.dependant.query_params
	}

	assert declared, "no /signin route was found, so this is checking nothing"
	assert subroutine.api.sessions.LINK_PARAMETER in declared, (
		f"/signin takes {sorted(declared)} and the redaction protects "
		f"{subroutine.api.sessions.LINK_PARAMETER!r}"
	)


def test_every_secret_parameter_is_one_of_the_two_sources () -> None:
	"""What makes an entry go away: the set is derived, so it cannot grow a name of its own.

	**Folded, and the fold is asserted rather than assumed** (`#946`): comparing against the raw
	union would pass today by luck, because every name in both sources happens to be lower case
	already — so a name added in mixed case would silently stop being redacted.
	"""

	assert subroutine.api.logs.secret_parameters() == frozenset(
		name.lower()
		for name in (
			*subroutine.api.security.TOKEN_PARAMETERS,
			subroutine.api.sessions.LINK_PARAMETER,
		)
	)

	assert all(name == name.lower() for name in subroutine.api.logs.secret_parameters())


@pytest.mark.parametrize("spelling", ["TOKEN", "Token", "ApiKey", "AUTH", "Access_Token", "Link"])
def test_a_capitalised_credential_does_not_reach_the_access_log (spelling: str) -> None:
	"""`#946`, cold review `#927`'s L-13 — a query parameter name is case-sensitive and a
	credential is a credential.

	Whether this server would *honour* ``?TOKEN=`` is a different question from whether the
	value reached a log file, and it did: written out verbatim, on the one line an operator
	keeps for ever, about the one value they would want to have caught.

	**Capitalised by hand rather than by transforming the constants**, so this cannot agree with
	the code by construction.
	"""

	line = _logged(f"/v1/tasks?{spelling}=sr_live_looks_real.SsSsSsSsSsSsSsSs")

	assert "sr_live_looks_real" not in line, (
		f"?{spelling}= put a credential in the access log: {line}"
	)
	assert subroutine.api.logs.REDACTED in line


def test_installing_it_twice_leaves_one_filter () -> None:
	"""``serve`` is one call today, and a second entry point would be the ordinary way to get two."""

	logger = logging.getLogger("subroutine.test.access")
	logger.filters.clear()

	subroutine.api.logs.redact_access_logs(logger)
	subroutine.api.logs.redact_access_logs(logger)

	try:
		assert len(logger.filters) == 1
	finally:
		logger.filters.clear()


def test_it_is_installed_on_the_logger_the_server_uses () -> None:
	"""A filter on a logger nothing writes to is `SR#303`'s inert control wearing a new hat.

	Falsified by pointing ``ACCESS_LOGGER`` at a name of its own: this passes, which is why the
	name is compared against uvicorn's rather than merely used.
	"""

	assert subroutine.api.logs.ACCESS_LOGGER == "uvicorn.access"

	logger = logging.getLogger(subroutine.api.logs.ACCESS_LOGGER)
	had = list(logger.filters)

	try:
		logger.filters.clear()
		subroutine.api.logs.redact_access_logs()

		assert any(
			isinstance(one, subroutine.api.logs.Redacting) for one in logger.filters
		)
	finally:
		logger.filters[:] = had


@pytest.mark.parametrize(
	"before",
	[
		"/V1/calendars/",
		"/v1/Calendars/",
		"//v1/calendars/",
		"/v1//calendars/",
		"/v1/calendars//",
		"/v1/./calendars/",
		"/v1/x/../calendars/",
		"http://subroutine.example.com/v1/calendars/",
		"//subroutine.example.com/v1/calendars/",
	],
	ids=[
		"capital v", "capital c", "a slash first", "a slash doubled", "a slash after", "a dot",
		"a segment and two dots", "an absolute form", "a host after two slashes",
	],
)
def test_a_feed_s_address_spelled_another_way_does_not_put_its_secret_in_the_log (
	before: str,
) -> None:
	"""`SR#5294`, M-6 of the cold review of 2026-11-11: the fixed part was matched only as the
	router spells it, so a proxy's or a person's other spelling wrote the secret whole. **And a
	``..`` segment and the absolute form** (`SR#5535`, L-2 of the cold review of 2026-11-30), which
	uvicorn logs as sent: matched once normalised."""

	secret = "JJFjVTs4jjak_qGOXkucTeZdt3OSwTQkLKQ22GAl9bc"
	line = _logged(before + "145ed614/" + secret + ".ics")

	assert secret not in line, f"a feed credential was written to the access log:\n{line}"
	assert subroutine.api.logs.REDACTED in line and "145ed614" in line, line


@pytest.mark.parametrize(
	"address",
	[
		"/v1/%63alendars/145ed614/{}.ics",
		"/v1/calendars/145ed614%2F{}.ics",
		"/v1/calendars/145ed614%2f{}/extra",
		"/v1/calendars/145ed614%2F{}.ics/reset",
		"/v1/x/%2e%2e/calendars/145ed614/{}.ics",
		"/v1/%2563alendars/145ed614/{}.ics",
		"http://subroutine.example.com/v1/%63alendars/145ed614/{}.ics?refresh=1",
	],
	ids=[
		"a letter", "a slash", "a slash, and a segment after", "a slash, and another route's end",
		"two dots", "encoded twice", "an absolute form",
	],
)
def test_a_feed_s_address_percent_encoded_does_not_put_its_secret_in_the_log (
	address: str,
) -> None:
	"""`SR#5959`, L-1 of the cold review of 2026-12-23: the server routes on the decoded path and
	logs the one it was sent, so the first two were served and written down whole.

	**The decoded path is matched first**, not last: matched as sent, the third keeps the secret in
	what reads as the feed's prefix and redacts only what comes after it.
	"""

	secret = "JJFjVTs4jjak_qGOXkucTeZdt3OSwTQkLKQ22GAl9bc"
	line = _logged(address.format(secret))

	assert secret not in line, f"a feed credential was written to the access log:\n{line}"
	assert subroutine.api.logs.REDACTED in line and "145ed614" in line, line


def test_an_address_decoded_to_redact_it_is_logged_encoded () -> None:
	"""`SR#5959`: whoever sends an address chooses what it decodes to, and a line end in it would
	let them write lines of their own into the log."""

	line = _logged("/v1/%63alendars/145%0AINFO: forged/secret.ics")

	assert "secret" not in line and subroutine.api.logs.REDACTED in line, line
	assert "\n" not in line and "%0A" in line, line


def test_an_encoded_address_with_no_secret_is_logged_as_it_was_sent () -> None:
	"""`SR#5959`: decoded only to look for a secret, and never on the way to the log."""

	for ordinary in (
		"/v1/%63alendars/145ed614/reset",
		"/v1/tasks/a%2Fb",
		"/metacortex/caf%C3%A9",
		"/v1/tasks/100%",
	):
		assert subroutine.api.logs.redacted(ordinary) == ordinary, ordinary


def test_an_address_encoded_over_and_over_is_decoded_only_so_far (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5959`: each decoding takes one layer off, so an address made of layers would hold the
	server for as many passes as it is long."""

	passes: list[str] = []
	unquote = urllib.parse.unquote

	def counted (text: str) -> str:
		"""Decode one layer, and record that it was asked to."""

		passes.append(text)

		return unquote(text)

	monkeypatch.setattr(urllib.parse, "unquote", counted)
	layered = "/v1/%" + "25" * 200 + "63alendars"

	assert subroutine.api.logs.redacted(layered) == layered
	assert len(passes) == subroutine.api.logs.DECODINGS, len(passes)


def _fails (*_given: object, **_named: object) -> str:
	"""Fail as a bug would."""

	raise RuntimeError("an unexpected failure")


def _a_failing_feed (
	session: sqlalchemy.orm.Session, monkeypatch: pytest.MonkeyPatch, raised: BaseException
) -> tuple[test_api_tasks.World, str]:
	"""Return a world and a calendar feed's path whose serving raises ``raised``."""

	world = test_api_tasks._world(session, instance={"calendars_enabled": True})
	_row, minted = subroutine.domain.calendars.create(
		session,
		subroutine.domain.authentication.Principal(user=world.user),
		workspace_id=world.workspace.id,
		title="Errands",
	)
	session.flush()
	address = subroutine.domain.calendars.address("https://example.test", minted)

	def failing (*_given: object, **_named: object) -> str:
		"""Fail with the exception given."""

		raise raised

	monkeypatch.setattr(subroutine.domain.icalendar, "render", failing)

	return world, str(urllib.parse.urlsplit(address).path)


def test_an_unexpected_failure_is_logged_with_one_traceback (
	session: sqlalchemy.orm.Session,
	monkeypatch: pytest.MonkeyPatch,
	caplog: pytest.LogCaptureFixture,
) -> None:
	"""`SR#5335`, L-4 of the cold review of 2026-11-11: every unexpected 500 logged two tracebacks.

	Starlette re-raises an exception once its handler has answered, and uvicorn logs it again with
	the whole traceback, after the schema warning the handler's record is meant to end on. **The
	handler marks what it reported, and the server's record of a marked exception is dropped**;
	one it never reported is kept.
	"""

	raised = RuntimeError("an unexpected failure")
	world, path = _a_failing_feed(session, monkeypatch, raised)

	assert world.call("GET", path).status_code == 500
	assert getattr(raised, subroutine.api.problems.REPORTED, False), "the handler did not mark it"

	logger = logging.getLogger("subroutine.test.error")
	logger.filters.clear()
	subroutine.api.logs.report_each_error_once(logger)
	unreported = RuntimeError("never reported")

	try:
		with caplog.at_level(logging.ERROR, logger=logger.name):
			for failure in (raised, unreported):
				logger.error("Exception in ASGI application\n", exc_info=failure)

	finally:
		logger.filters.clear()

	kept = [
		record.exc_info[1]
		for record in caplog.records
		if record.name == logger.name and record.exc_info
	]

	assert kept == [unreported], kept
	assert subroutine.api.logs.ERROR_LOGGER == "uvicorn.error"


@pytest.mark.parametrize(
	("failure", "asked_once"),
	[
		(sqlalchemy.exc.TimeoutError("QueuePool limit of size 5 overflow 10 reached"), False),
		(sqlalchemy.exc.DisconnectionError("the connection was lost"), False),
		(sqlalchemy.exc.OperationalError(None, None, Exception("Connection refused")), False),
		(
			sqlalchemy.exc.OperationalError(
				"SELECT instance.events_archived_through FROM instance",
				{},
				Exception("no such column: instance.events_archived_through"),
			),
			True,
		),
		(RuntimeError("an unexpected failure"), True),
	],
	ids=[
		"a pool timeout",
		"a lost connection",
		"a refused connection",
		"a column the database has yet to gain",
		"anything else",
	],
)
def test_a_database_that_could_not_be_reached_is_not_asked_its_schema (
	session: sqlalchemy.orm.Session,
	monkeypatch: pytest.MonkeyPatch,
	failure: Exception,
	asked_once: bool,
) -> None:
	"""`SR#5335`, L-4 of the cold review of 2026-11-11: a failing pool was waited on twice.

	The handler asks whether the database is at this build's schema once something has failed, and
	a pool that had timed out then waited out a second timeout. **Not asked where reaching the
	database is what failed**; asked for anything else. **Nor where the database refused a
	connection** (`SR#5531`, L-3 of the cold review of 2026-11-30), an error raised before any
	statement was sent - while a missing column, raised with its statement, is still asked about.
	"""

	asked: list[object] = []
	monkeypatch.setattr(subroutine.api.schema, "disagreement", lambda application: asked.append(1))
	world, path = _a_failing_feed(session, monkeypatch, failure)

	assert world.call("GET", path).status_code == 500
	assert len(asked) == (1 if asked_once else 0), asked


def test_serve_installs_both_filters_on_uvicorn_s_loggers (
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5531`, L-6 of the cold review of 2026-11-30: each filter was tested on a logger handed to
	it, and nothing held that ``serve`` installs them on uvicorn's own. Without the first a calendar
	feed's secret reaches the access log whole; without the second each failure is logged twice.
	The real command, with only the server replaced: each logger carries its filter as it starts.
	"""

	access = logging.getLogger(subroutine.api.logs.ACCESS_LOGGER)
	errors = logging.getLogger(subroutine.api.logs.ERROR_LOGGER)
	seen: dict[str, list[typing.Any]] = {}

	def instead_of_listening (_app: typing.Any, **_given: typing.Any) -> None:
		"""Note what each logger carries at the moment the server would start."""

		seen["access"] = list(access.filters)
		seen["errors"] = list(errors.filters)

	run("init")
	monkeypatch.setattr(access, "filters", [])
	monkeypatch.setattr(errors, "filters", [])
	monkeypatch.setattr("uvicorn.run", instead_of_listening)
	monkeypatch.setattr(subroutine.cli.main, "_refuse_a_port_in_use", lambda host, port: None)

	run("serve")

	assert any(isinstance(one, subroutine.api.logs.Redacting) for one in seen["access"]), seen
	assert any(isinstance(one, subroutine.api.logs.ReportedOnce) for one in seen["errors"]), seen


def test_a_feed_that_fails_unexpectedly_keeps_its_secret_out_of_the_application_log (
	session: sqlalchemy.orm.Session,
	monkeypatch: pytest.MonkeyPatch,
	caplog: pytest.LogCaptureFixture,
) -> None:
	"""`SR#5294`, M-6: the handler for an unexpected failure logged the request's path whole, and
	only the access log is filtered, so every poll of a failing feed wrote its secret down."""

	world = test_api_tasks._world(session, instance={"calendars_enabled": True})
	_row, minted = subroutine.domain.calendars.create(
		session,
		subroutine.domain.authentication.Principal(user=world.user),
		workspace_id=world.workspace.id,
		title="Mine",
	)
	session.flush()
	address = subroutine.domain.calendars.address("https://example.test", minted)
	path = str(urllib.parse.urlsplit(address).path)
	secret = path.rsplit("/", 1)[1].removesuffix(".ics")

	assert world.call("GET", path).status_code == 200, "the feed works before it is broken"

	monkeypatch.setattr(subroutine.domain.icalendar, "render", _fails)

	with caplog.at_level(logging.WARNING):
		answered = world.call("GET", path)

	assert answered.status_code == 500, answered.text
	assert "Unhandled error serving GET" in caplog.text, caplog.text
	assert secret not in caplog.text, f"the feed's secret is in the application log:\n{caplog.text}"
	assert subroutine.api.logs.REDACTED in caplog.text, caplog.text
