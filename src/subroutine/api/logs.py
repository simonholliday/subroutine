"""Keeping credentials out of the access log — item `#806`.

**A request line is written down by the server, not by the application**, which is what makes
this a logging filter rather than middleware: by the time uvicorn logs a request the response
has already gone, and nothing an ASGI app can do reaches that line.

**A third kind arrives in the *path*** (`#1065`'s neighbour, `#1069`). A calendar feed's
address is ``GET /v1/calendars/<prefix>/<secret>.ics`` — the credential is a path segment, and
:func:`redacted` rebuilt the *query*, returning a path with no ``?`` in it untouched. So the
line was written in full on every poll, every fifteen minutes, for the life of each
subscription: a long-lived bearer credential that does not expire, re-logged indefinitely.

``docs/design.md`` argues that a path segment "is at least conventionally treated as part of
the resource" and that is the counter-example — an access log records paths, and so does every
aggregator an operator ships them to. ``docs/hosting.md``'s nginx advice (``$uri`` rather than
``$request``) keeps the path, so following it does not help with this one.

Two kinds of secret arrive in a query string here, and both were measured rather than assumed:

* **A sign-in link.** ``GET /signin?link=sr_lnk_…`` is how a person trades a link for a session
  (`#248`), and it has to be a ``GET`` because it is opened by clicking. It was tolerable while
  the secret was always *spent* by the time the line was written — and `#803` ended that, because
  a browser already signed in as somebody else is now shown a confirmation and the link is
  deliberately left usable, and `#4393` shows one to a browser signed in as nobody too, so a
  logged link is ordinarily a live one. A live credential, for up to half an hour, on exactly the
  path somebody meets when a link arrives that they did not expect.
* **An API token somebody put in the wrong place.**
  :data:`subroutine.api.security.TOKEN_PARAMETERS` exists because callers do this; the request
  is refused *and the refusal tells them to treat that token as compromised*. Writing it into
  our own log afterwards is the same mistake one layer down, and those tokens are long-lived.

  That second sentence was written here as a settled fact and was true for one caller in four
  until `#899`: an authenticated request carrying a token in its URL was answered `200`, and
  any endpoint refusing unknown query parameters answered ``unknown_field``, which reads as a
  typo. The redaction below was doing its half correctly the whole time — but the reason it
  gives for being enough, that the holder has been told to revoke, is the half that was not
  happening.

**This is half a fix and is labelled as one.** It reaches the log this process writes. An
operator's proxy logs the same request line, on its own retention, and we cannot touch it —
``docs/hosting.md`` carries that half, as advice rather than as code.

**The whole fix is to stop putting the secret in the query string**, which is a redesign of how
a link travels rather than a change to how one is written down.
"""

import copy
import functools
import logging
import posixpath
import re
import urllib.parse

import subroutine.api.app
import subroutine.api.problems
import subroutine.api.routing
import subroutine.api.security
import subroutine.api.sessions

#: What replaces a secret in a logged request line. Obviously deliberate, so that a reader
#: takes it for a decision rather than for a broken client — and **made only of characters a
#: query string leaves alone**, which was measured rather than chosen: the first version was
#: ``<redacted>`` and the line came out reading ``link=%3Credacted%3E``, because the path is
#: rebuilt through :func:`urllib.parse.urlencode` and angle brackets do not survive it.
REDACTED = "REDACTED"

#: Where uvicorn's access logger sends its records. Named because installing on the root logger
#: would filter everything this process ever logs, for the sake of one line.
ACCESS_LOGGER = "uvicorn.access"

#: Where uvicorn records a request whose application raised, with the whole traceback.
ERROR_LOGGER = "uvicorn.error"

#: Which position of that logger's ``args`` holds the path. **Uvicorn's own formatter unpacks
#: five in this order** — client address, method, full path, HTTP version, status — and both
#: its HTTP implementations emit that shape. It is not a documented interface, which is why
#: ``tests/test_api_logs.py`` drives a record through uvicorn's *own* formatter: an upgrade that
#: changes the shape fails the build rather than quietly writing secrets again.
PATH_POSITION = 2


def secret_parameters () -> frozenset[str]:
	"""Every query parameter whose value is a credential.

	**Derived rather than listed**, so a parameter added to either source is covered here
	without anybody remembering: the token names come from the set that already exists to refuse
	them, and the link name from the route that declares it.

	**Folded, and compared folded** (`#946`, cold review `#927`'s L-13). ``?TOKEN=sr_…`` was
	written to the access log verbatim, because a query parameter name is case-sensitive in HTTP
	and this matched it exactly. Whether the server would *honour* that parameter is a different
	question from whether a credential reached the log, and it had.
	"""

	return frozenset(
		name.lower()
		for name in (
			*subroutine.api.security.TOKEN_PARAMETERS,
			subroutine.api.sessions.LINK_PARAMETER,
		)
	)


#: Which *path* parameters hold a credential rather than an identifier. A route naming one of
#: these has its value replaced in the access log.
#:
#: **A register rather than a list of routes**, so the second route to carry a secret in its
#: path is covered by declaring the parameter, and ``tests/test_api_logs.py`` fails when a
#: mounted route uses a name here that nothing redacts. ``prefix`` is deliberately absent: it
#: identifies the feed and is stored in the clear, which is what makes a revoked one
#: diagnosable from a log at all.
SECRET_PATH_PARAMETERS = frozenset({"secret"})


@functools.cache
def secret_path_patterns () -> tuple[re.Pattern[str], ...]:
	"""Return a matcher for every mounted route whose path carries a credential.

	**Derived from the routes rather than written out**, which is this module's rule for the
	query half too: the names of the token parameters come from the set that exists to refuse
	them, and the link's from the route that declares it. A path spelled here would be a second
	copy of a route, free to stop matching the day somebody moves it — and the failure mode of
	*that* is a credential quietly reappearing in the log.

	Each parameter becomes ``[^/]+``; the one named in :data:`SECRET_PATH_PARAMETERS` becomes a
	capture, and everything between is escaped, so a literal ``.ics`` cannot match a character
	the route did not put there.

	Cached because this runs on every logged line and the routes cannot change inside a process.
	"""

	return tuple(
		re.compile(f"^{_spelled(path, secret='([^/]+)')}$") for path in _carrying_a_secret()
	)


@functools.cache
def secret_path_prefixes () -> tuple[re.Pattern[str], ...]:
	"""Return a matcher for whatever follows the fixed part of each route before its secret.

	**A near miss of the route still carries the credential** (`SR#5164`, a bullet of L-7 of the
	cold review of 2026-10-17, decided in `#5097`): the route's own spelling was the only one
	redacted, so a feed's secret was written whole with no ``.ics``, with a trailing slash, in
	capitals and with a segment after it. What follows ``/v1/calendars/<prefix>/`` is the capture,
	whatever it is, and :func:`_with_its_secret_out` leaves it where it is another route.

	**And the fixed part as a person or a proxy might spell it** (`SR#5294`, M-6 of the cold review
	of 2026-11-11): in capitals, with a slash doubled or with a ``.`` segment, none of which the
	router serves and every one of which carried the secret into the log. Still a match against the
	routes (decision `#5097`), only spelled loosely; the routes it is checked against are not.
	"""

	prefixes = []

	for path in _carrying_a_secret():
		first = min(
			path.index(f"{{{name}}}") for name in SECRET_PATH_PARAMETERS if f"{{{name}}}" in path
		)
		spelled = _spelled(path[:first], secret="", loosely=True)
		prefixes.append(re.compile(f"^{spelled}(.+)$", re.IGNORECASE))

	return tuple(prefixes)


@functools.cache
def _other_routes () -> tuple[re.Pattern[str], ...]:
	"""Return a matcher for every mounted route that carries no secret, whole."""

	carrying = set(_carrying_a_secret())

	return tuple(
		re.compile(f"^{_spelled(path, secret='')}$")
		for path, _methods, _route in subroutine.api.routing.mounted(subroutine.api.app.ROUTERS)
		if path not in carrying
	)


def _carrying_a_secret () -> list[str]:
	"""Return every mounted route whose path names a parameter in :data:`SECRET_PATH_PARAMETERS`."""

	return [
		path
		for path, _methods, _route in subroutine.api.routing.mounted(subroutine.api.app.ROUTERS)
		if any(f"{{{name}}}" in path for name in SECRET_PATH_PARAMETERS)
	]


def _spelled (template: str, *, secret: str, loosely: bool = False) -> str:
	"""Return a route's path as a pattern: each parameter one segment, a secret ``secret``, and
	everything between escaped, so a literal ``.ics`` cannot match a character the route did not
	put there. ``loosely`` lets each slash be several, with ``./`` among them."""

	built = ""

	for piece in re.split(r"(\{[^{}]+\})", template):
		if not piece.startswith("{") or not piece.endswith("}"):
			literal = re.escape(piece)
			built += literal.replace("/", r"/(?:\.?/)*") if loosely else literal

		elif piece[1:-1] in SECRET_PATH_PARAMETERS:
			built += secret

		else:
			built += "[^/]+"

	return built


#: How many times an address is decoded in looking for a secret (`SR#5959`): the server's own once,
#: and two for the proxies in front of it. Each takes one layer off, so with no limit an address of
#: nothing but layers would be read as many times as it is long.
DECODINGS = 3


def _without_a_secret_segment (path: str) -> str:
	"""Return a request path with any credential in it replaced, percent-encoded or not.

	**Decoded first** (`SR#5959`, L-1 of the cold review of 2026-12-23). The server routes on the
	decoded path and logs the one it was sent, so ``/v1/%63alendars/...`` was served and written
	down whole. Matched as sent, ``<prefix>%2F<secret>/extra`` redacts ``extra`` and keeps the
	secret in what reads as the prefix, so what it decodes to is asked about before it is.

	**And encoded again where something was redacted**: what it decodes to is the sender's to
	choose, and a line end among it would write lines of their own into the log. An address with no
	secret in it is logged as it was sent.
	"""

	decoded = path

	for _layer in range(DECODINGS):
		decoded = urllib.parse.unquote(decoded)

	if decoded != path:
		cleaned = _with_its_secret_out(decoded)

		if cleaned != decoded:
			return urllib.parse.quote(cleaned, safe="/:@!$&'()*+,;=")

	return _with_its_secret_out(path)


def _with_its_secret_out (path: str) -> str:
	"""Return a path with any credential in it replaced, read as it is written.

	A path either names one of the routes that carry a secret or it does not, so this is a
	match rather than a substitution — a scan for anything *shaped* like a credential would
	redact whatever an item's title happened to look like.
	"""

	for pattern in secret_path_patterns():
		found = pattern.match(path)

		if found is None:
			continue

		start, end = found.span(1)

		return path[:start] + REDACTED + path[end:]

	# **And a near miss of one, unless it is another route** (`SR#5164`, decision `#5097`): what
	# follows the fixed part goes whole, while ``/v1/calendars/<prefix>/reset`` stays readable.
	for pattern in secret_path_prefixes():
		found = pattern.match(path)

		if found is not None and not any(route.match(path) for route in _other_routes()):
			return path[: found.start(1)] + REDACTED

	# **And a spelling the router never serves, once normalised** (`SR#5535`, L-2 of the cold review
	# of 2026-11-30): a ``..`` segment, which uvicorn logs as sent, and the absolute form its h11
	# parser logs whole, ``http://host/v1/...`` or ``//host/v1/...``. Matched against the same
	# routes, never a scan (decision `#5097`), and logged as normalised, its secret redacted. After
	# the two loops above, so ``//v1/...`` is read there as a doubled slash rather than as a host.
	normal = _normalised(path)

	if normal != path:
		again = _with_its_secret_out(normal)

		if again != normal:
			return again

	return path


#: An absolute form's ``scheme://authority``, or a leading ``//authority``.
_AUTHORITY = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:)?//[^/]*")


def _normalised (path: str) -> str:
	"""Return a request path as a router reads it: an absolute form's authority dropped, then
	``.``, ``..`` and doubled slashes resolved. ``normpath`` keeps two leading slashes, which is why
	the authority goes first."""

	return posixpath.normpath(_AUTHORITY.sub("", path, count=1) or "/")


def redacted (path: str) -> str:
	"""Return a request path with any credential in it replaced, wherever it sits.

	**The query is rebuilt from its parsed parts rather than patched by a substitution**, so a
	secret containing something that looks like a separator cannot leave a fragment of itself
	behind. Everything not a secret is preserved, because an access log with the parameters
	removed is an access log nobody can debug with.

	**Both halves, and the path half is why this is not an early return any more** (`#1069`).
	This began by looking for a ``?`` and giving back anything without one untouched, which was
	the whole truth while every credential arrived as a parameter. A calendar feed's secret is a
	path segment, so the request that carries a credential most often — every fifteen minutes,
	for months — was the one shape this could not see.

	Still cheap on the ordinary request: a path with no query and no match against the one route
	that carries a secret comes back as itself.
	"""

	split = path.find("?")
	address = path if split < 0 else path[:split]
	address = _without_a_secret_segment(address)

	if split < 0:
		return address

	secrets = secret_parameters()
	query = urllib.parse.parse_qsl(path[split + 1:], keep_blank_values=True)

	if not any(name.lower() in secrets for name, _value in query):
		return f"{address}?{path[split + 1:]}"

	kept = [
		(name, REDACTED if name.lower() in secrets else value) for name, value in query
	]

	return f"{address}?{urllib.parse.urlencode(kept)}"


class Redacting (logging.Filter):
	"""Rewrite an access record's path before anything formats it.

	**A copy of the arguments, not the record's own tuple.** A ``logging.Filter`` is handed the
	record every handler will format, and mutating its ``args`` in place would be editing an
	object the caller still owns — which is fine today and is the sort of thing that stops being
	fine when a second handler appears.

	**An unexpected shape is passed through rather than dropped**, and that direction is a
	decision: a log line is a mitigation here and not a boundary, so losing the whole access log
	to a uvicorn upgrade would be the worse failure. What stops that from being silent is the
	test, which drives a record through uvicorn's own formatter.
	"""

	def filter (self, record: logging.LogRecord) -> bool:
		"""Redact the request line, and always keep the record."""

		args = record.args

		if not isinstance(args, tuple) or len(args) <= PATH_POSITION:
			return True

		path = args[PATH_POSITION]

		if not isinstance(path, str):
			return True

		changed = redacted(path)

		if changed != path:
			replaced = list(copy.copy(args))
			replaced[PATH_POSITION] = changed
			record.args = tuple(replaced)

		return True


def redact_access_logs (logger: logging.Logger | None = None) -> None:
	"""Install the filter on the server's access log, once.

	**Installed where the server is started**, because that is the only place that can: the
	filter belongs to a logger in this process, and an operator running the app under their own
	uvicorn or gunicorn gets it only by calling this. ``docs/hosting.md`` says so rather than
	leaving them to find out.

	``logger`` is an argument so a test can hand in its own and watch this take effect — a
	scanner that cannot be given its subject can only confirm the arrangement it was written
	from (`#405`).

	Adding it twice would redact an already-redacted path, which is harmless, and would still be
	an accumulating list of identical filters — so it checks.
	"""

	target = logger if logger is not None else logging.getLogger(ACCESS_LOGGER)

	if any(isinstance(one, Redacting) for one in target.filters):
		return

	target.addFilter(Redacting())


class ReportedOnce (logging.Filter):
	"""Drop the server's record of a failure the application has already reported - `SR#5335`.

	**One traceback for each unexpected failure** (L-4 of the cold review of 2026-11-11).
	Starlette's ``ServerErrorMiddleware`` re-raises once the handler has answered, and uvicorn
	logged *Exception in ASGI application* with the whole traceback again, after the schema warning
	the handler's record is meant to end on. Only an exception the handler marked is dropped;
	anything else the server reports is kept.
	"""

	def filter (self, record: logging.LogRecord) -> bool:
		"""Keep every record but the second report of an exception already reported."""

		raised = record.exc_info[1] if record.exc_info else None

		return not getattr(raised, subroutine.api.problems.REPORTED, False)


def report_each_error_once (logger: logging.Logger | None = None) -> None:
	"""Install :class:`ReportedOnce` on the server's error log, once.

	**Where the server is started**, as :func:`redact_access_logs` is and for its reason, so an
	operator's own uvicorn logs both unless they call this. ``logger`` is an argument so a test can
	hand in its own.
	"""

	target = logger if logger is not None else logging.getLogger(ERROR_LOGGER)

	if any(isinstance(one, ReportedOnce) for one in target.filters):
		return

	target.addFilter(ReportedOnce())

