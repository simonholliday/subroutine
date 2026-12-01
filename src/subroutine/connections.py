"""The set of instances a client can reach — docs/design.md §13.7.

A person keeps their own life in one place and their employer's work in another, on
different servers under different ownership, and they must stay that way. But the questions
cross the boundary constantly — "am I free on Thursday?" — so the *client* holds a set of
named connections and asks all of them.

**The local database is a connection like any other, and that is the rule the whole design
rests on.** Local mode began as what happened when nothing was configured, which would have
given one person two different experiences of one command depending on where their tasks
were. Instead this installation's own database is a connection named ``local``, present
without being declared, and ``subroutine agenda`` fans out across it and every remote in
exactly the same way. Declare it only to rename it or to turn it off.

Three names are involved and confusing them is how a merged view starts lying:
``instance_id`` is the server's identity, minted once at ``init`` and never changed;
``instance_name`` is what whoever runs it calls it; and the **connection name** is *your*
nickname for it, the key in your own configuration file. Two colleagues may call the same
server ``work`` and ``acme``, and one person may connect to two servers both calling
themselves "Office". Neither is a problem, because ``instance_id`` settles what is what.

No tokens live here. Where they are is :mod:`subroutine.credentials`, and the split between
the two files is §12.3a's. Said as *tokens* rather than *secrets* because ``config.toml`` does
hold one thing — ``secret_key``, which signs pagination cursors — and this sentence used to be
one of five places implying otherwise (`#831`).
"""

import dataclasses
import os
import re
import typing
import urllib.parse

import subroutine.config
import subroutine.errors

#: The connection that reaches this installation's own database. It exists whether or not
#: anybody declares it, because a person who has never heard of a connection still has one.
LOCAL_NAME = "local"

#: What the local connection is called in output, unless it has been renamed. Capitalised
#: because it is a label a person reads, not a key they type.
LOCAL_LABEL = "Local"

#: How long to wait for one connection before giving up on it and saying so (§13.7). Short
#: on purpose: the cost of waiting is a person staring at a blank terminal, and the cost of
#: giving up early is one line saying which server did not answer.
DEFAULT_TIMEOUT_SECONDS = 5.0

#: The environment variable whose *presence* means the process asking is an agent's rather
#: than the person's, when a connection has not named a different one. Claude Code sets it on
#: every process it starts and on nothing above itself, which is what makes it a discriminator
#: at all: measured on 2026-09-03, it is in the agent's shell and in the MCP server it starts,
#: and absent from the person's integrated terminal, the extension host and a plain login
#: shell. **A claim about somebody else's program** (`#1434`), which is why it is a default a
#: connection can replace rather than a constant nothing can reach.
DEFAULT_AGENT_WHEN = "CLAUDECODE"

#: A connection name, which becomes the first segment of an address — ``work/acme/42``. The
#: shape is a workspace slug's, plus a required leading letter: a name of all digits would
#: read as a ref to every human who saw it, and the point of a name is to be typed.
_NAME = re.compile(r"\A[a-z][a-z0-9_-]*\Z")

#: **The variable a connection's token is read from, by its name**: non-alphanumerics become
#: underscores, so ``[connections.my-work]`` is ``SUBROUTINE_TOKEN_MY_WORK``. A hyphen cannot appear
#: in a shell variable name, and a person who has to discover that by trial is a person who gives
#: up. **Here rather than in** :mod:`subroutine.credentials`, which reads it (`SR#5130`), so that
#: the roster can refuse two names it folds together with the one copy of the rule.
TOKEN_VARIABLE = "SUBROUTINE_TOKEN"
_UNSAFE = re.compile(r"[^A-Za-z0-9]")

#: What may appear inside a ``[connections.x]`` table. Anything else is refused rather than
#: ignored, because the failure mode of a silently-dropped key is the wrong posture: a
#: mistyped ``read_only`` would leave an agent able to write to an employer's instance while
#: the configuration says, to the person reading it, that it cannot.
KNOWN_KEYS = frozenset(
	{
		"url",
		"display_name",
		"read_only",
		"token_env",
		"token_command",
		"agent_when",
		"timeout_seconds",
		"enabled",
	}
)

#: Schemes a connection may use. Anything else is a mistake worth naming — a ``url`` of
#: ``subroutine.example.com`` with no scheme parses as a *path* and would otherwise be attempted
#: and fail with something about a relative URL.
SCHEMES = frozenset({"http", "https"})


@dataclasses.dataclass(frozen=True)
class Connection:
	"""One instance this client can reach, and how to reach it.

	``url`` is ``None`` for exactly one connection — the local database, opened directly
	rather than over a socket. Every other field means the same thing either way, which is
	what lets the fan-out code below never ask which kind it has.
	"""

	name: str

	#: Where the instance is, or ``None`` for this installation's own database.
	url: str | None = None

	#: What to print when results are grouped, for anyone who wants "Acme" in the output and
	#: ``work`` on the command line.
	display_name: str | None = None

	#: Refuse writes on this connection: it says so with every request, and the instance refuses
	#: that session everything but a read (decision `#4510`). Pointing an agent at a company
	#: instance for context while forbidding it to write there is a reasonable posture and a
	#: common one (§13.7).
	read_only: bool = False

	token_env: str | None = None
	token_command: str | None = None

	#: The environment variable whose presence means this process is the agent's, overriding
	#: :data:`DEFAULT_AGENT_WHEN`. **Not a second ``token_env``**, and the parallel name was
	#: refused for that reason: ``token_env`` names a variable holding a token's *value*, and
	#: this one is never read for its contents — only for whether it is there at all.
	agent_when: str | None = None

	timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

	#: Turned off without being deleted, which is the only reason to declare ``local``
	#: besides renaming it.
	enabled: bool = True

	@property
	def is_local (self) -> bool:
		"""Report whether this connection is this installation's own database."""

		return self.url is None

	@property
	def agent_variable (self) -> str:
		"""Return the variable whose presence means the agent is asking, not the person.

		The default lives here rather than in the field so that a connection written before this
		existed behaves like one written after it. It costs nothing where nobody has stored a
		second token, because the whole mechanism is inert until somebody does.
		"""

		return self.agent_when or DEFAULT_AGENT_WHEN

	@property
	def label (self) -> str:
		"""Return what to print for this connection when results are grouped."""

		if self.display_name:
			return self.display_name

		return LOCAL_LABEL if self.is_local else self.name


@dataclasses.dataclass(frozen=True)
class Roster:
	"""Every connection configured, and which one is asked when nothing has said.

	``default`` is the *fallback*, not the answer: a write goes to the current context
	(§13.7), and this only decides matters when no flag, environment variable, marker or
	stored context has chosen one. Saying otherwise here is what made ``subroutine
	connections`` read as an answer to "where do my writes go" (`#278`).
	"""

	connections: tuple[Connection, ...]
	default: str

	def __len__ (self) -> int:
		"""Return how many connections there are."""

		return len(self.connections)

	def __iter__ (self) -> typing.Iterator[Connection]:
		"""Iterate the connections, in the order output should group them."""

		return iter(self.connections)

	@property
	def names (self) -> tuple[str, ...]:
		"""Return every connection name, in roster order."""

		return tuple(connection.name for connection in self.connections)

	@property
	def qualifies (self) -> bool:
		"""Report whether an address here needs to name its connection.

		With one connection there is nothing to disambiguate and no label appears anywhere,
		which is the overwhelmingly common case and the whole of §13.5b's output.
		"""

		return len(self.connections) > 1

	def default_connection (self) -> Connection:
		"""Return the connection a write goes to when nothing said which."""

		return self.require(self.default)

	def find (self, name: str) -> Connection | None:
		"""Return the connection with this name, or ``None``."""

		wanted = name.strip().lower()

		for connection in self.connections:
			if connection.name == wanted:
				return connection

		return None

	def require (self, name: str) -> Connection:
		"""Return the connection with this name, or refuse with the ones that exist."""

		found = self.find(name)

		if found is not None:
			return found

		raise subroutine.errors.NotFound(
			f"There is no connection called {name!r}.",
			hint=self.alternatives(),
		)

	def alternatives (self) -> str:
		"""Describe the connections that do exist, for a refusal."""

		listed = ", ".join(self.names)

		return f"Connections you have configured: {listed}."


def roster (settings: subroutine.config.Settings | None = None) -> Roster:
	"""Read the configured connections, with ``local`` present whether declared or not.

	Ordered with the **default connection first** and the rest as the file declares them, so
	that the group a write would land in leads the output rather than appearing wherever the
	alphabet put it.

	Every refusal here names the key and the file. A configuration mistake is an ordinary
	one, and the person making it is looking at the file.
	"""

	declared = _declared_tables()
	_refuse_one_variable_for_two(declared)
	built: dict[str, Connection] = {}

	for name, table in declared.items():
		built[name] = _connection(name, table)

	if LOCAL_NAME not in built:
		built[LOCAL_NAME] = Connection(name=LOCAL_NAME)

	live = [connection for connection in built.values() if connection.enabled]
	default = _default_name(settings, live)
	ordered = sorted(live, key=lambda connection: 0 if connection.name == default else 1)

	return Roster(connections=tuple(ordered), default=default)


def machine_default (settings: subroutine.config.Settings) -> str:
	"""Return the connection this machine's configuration names as its default (`#4772`).

	**The file's answer, not the environment's.** A project's own settings name its connection
	in :data:`subroutine.config.DEFAULT_CONNECTION_VARIABLE`, and everything Claude Code starts
	there inherits it - ``agent create --here`` run in that project's own session included. So
	asking the settings would answer with the project's choice, where ``--here`` needs what the
	project falls back to without one.
	"""

	configured = subroutine.config.read_config_file().get("default_connection")
	fallback = subroutine.config.Settings.model_fields["default_connection"].default

	return roster(
		settings.model_copy(update={"default_connection": configured or fallback})
	).default


def _declared_tables () -> dict[str, dict[str, typing.Any]]:
	"""Return the ``[connections.*]`` tables, keyed by validated name."""

	data = subroutine.config.read_config_file().get("connections")

	if data is None:
		return {}

	if not isinstance(data, dict):
		raise _refusal(
			"connections",
			"'connections' must be a table of connections, each written "
			"'[connections.work]'.",
		)

	tables: dict[str, dict[str, typing.Any]] = {}

	for name, table in data.items():
		validated = _valid_name(name)

		if not isinstance(table, dict):
			raise _refusal(
				f"connections.{name}",
				f"'{name}' must be a table - write '[connections.{name}]' and put its "
				"settings under it.",
			)

		tables[validated] = table

	return tables


def declared_names () -> frozenset[str]:
	"""Return every connection the configuration file declares, enabled or not.

	Not the roster, deliberately: :func:`roster` drops anything with ``enabled = false``, so a
	caller asking "is this name taken" would be told no about a table that is right there in
	the file. Adding a second connection under that name would then produce a file whose
	meaning depends on which of two tables TOML kept.
	"""

	return frozenset(_declared_tables())


def token_variable (name: str) -> str:
	"""Return the environment variable that names one connection's token."""

	return f"{TOKEN_VARIABLE}_{_UNSAFE.sub('_', name).upper()}"


def sharing_a_variable (name: str, names: typing.Iterable[str]) -> str | None:
	"""Return one of ``names`` whose token is read from the variable ``name``'s would be, if any.

	**One exported token, two instances** (`SR#5130`, L-4 of the cold review of 2026-10-17): a
	name takes letters, digits, ``_`` and ``-``, and the variable folds both of the last to ``_``,
	so ``my-work`` and ``my_work`` read one variable, and a token exported for one was presented to
	the other - a credential sent to a server it was not issued for.
	"""

	variable = token_variable(name)

	return next((one for one in names if one != name and token_variable(one) == variable), None)


def _refuse_one_variable_for_two (declared: typing.Mapping[str, typing.Any]) -> None:
	"""Refuse a configuration in which two connections read their token from one variable.

	**On load, naming both**, as an unknown key is refused (`SR#5130`): which of the two the token
	was for is the person's to say, by renaming the other, and until then every command that reads
	the file stops rather than present one of them the other's token.
	"""

	names = list(declared)

	for index, name in enumerate(names):
		first = sharing_a_variable(name, names[:index])

		if first is not None:
			raise _refusal(
				f"connections.{name}",
				f"{first!r} and {name!r} would both read their token from "
				f"{token_variable(name)}, so one exported token would be sent to both. Rename one "
				"of them.",
			)


def turned_off (name: str) -> bool:
	"""Report whether the file declares this connection and turns it off — `#1470`.

	**Three states, and only this one is interesting**: not declared at all, declared and on,
	declared and off. :func:`roster` cannot answer it, because it drops the third and the first
	is indistinguishable from it there — which is exactly how ``init`` came to build a database
	nothing on the machine could reach and report *"Ready"*.

	Beside :func:`declared_names` for its reason: both exist because the roster deliberately
	hides a turned-off connection, and both are for callers who need to see one anyway.
	"""

	table = _declared_tables().get(name)

	if table is None:
		return False

	return not _flag(name, table, "enabled", default=True)


def _valid_name (name: str) -> str:
	"""Return a connection name, refusing one that could not be typed in an address."""

	if _NAME.match(name):
		return name

	raise _refusal(
		f"connections.{name}",
		f"{name!r} cannot be a connection name. A name starts with a letter and uses "
		"letters, numbers, hyphens and underscores - it becomes the first part of an "
		"address, as in 'work/metacortex/42'.",
	)


def check_name (name: str) -> str:
	"""Return a connection name somebody typed, or refuse it in the terms they typed it in.

	The same rule as :func:`_valid_name` and a different refusal, which is the point rather
	than a duplication: that one is read by somebody looking at a file and names the key and
	the line, and this one is read by somebody who has just pressed return. Both match
	``_NAME``, so the rule itself exists once.

	**Lower-cased rather than refused**, because :meth:`Roster.find` already lower-cases
	everything it looks up — so ``Work`` has always resolved to ``work`` everywhere a
	connection is named, and refusing it here would be the one place that did not. It is what a
	project key does with the same reasoning (§5.4): input is case-insensitive, and what is
	stored and printed is one form, so an address is predictable.
	"""

	wanted = name.strip().lower()

	if _NAME.match(wanted):
		return wanted

	raise subroutine.errors.ValidationError(
		f"{name!r} cannot be a connection name.",
		code="invalid_field_value",
		hint="A name starts with a letter and uses letters, numbers, hyphens and "
		"underscores. It becomes the first part of an address, as in 'work/metacortex/42'.",
	)


def check_url (value: str) -> str:
	"""Return an instance's address as it will be stored, or refuse what was typed."""

	text = _trimmed_url(value)

	if text is not None and _a_port_that_reaches(text):
		return text

	raise subroutine.errors.ValidationError(
		f"{value!r} is not an address this can reach.",
		code="invalid_field_value",
		hint="It needs a scheme and a host, and any port a number up to 65535, as in "
		"'https://subroutine.example.com'.",
	)


def in_the_clear (connection: Connection) -> bool:
	"""Report whether reaching this connection puts its token on the network unprotected.

	**The rule ``serve`` already enforces, asked from the other end.** An instance refuses to
	listen beyond its own machine without TLS, in as many words — *"bearer tokens sent over
	plain HTTP are compromised tokens"* — and a *client* would happily be pointed at exactly
	that address, store the token and send it on every request, saying nothing. The README
	states the rule twice; nothing on this side of it ever did.

	Loopback is not in the clear: nothing leaves the machine, which is the same exception
	``serve`` makes and for the same reason. A URL that cannot be parsed is treated as
	exposed, because guessing wrong in that direction only costs a line of output.
	"""

	if connection.url is None:
		return False

	parsed = urllib.parse.urlparse(connection.url)

	if parsed.scheme != "http":
		return False

	return not subroutine.config.is_loopback(parsed.hostname or "")


def _connection (name: str, table: dict[str, typing.Any]) -> Connection:
	"""Build one connection from its configuration table."""

	unknown = sorted(set(table) - KNOWN_KEYS)

	if unknown:
		raise _refusal(
			f"connections.{name}.{unknown[0]}",
			f"{unknown[0]!r} is not something a connection has. A connection takes: "
			f"{', '.join(sorted(KNOWN_KEYS))}.",
		)

	url = _url(name, table.get("url"))

	if name == LOCAL_NAME and url is not None:
		# Silently accepting this would take the person's own database out of the roster
		# while leaving a connection named after it, so their own tasks would stop appearing
		# and the configuration would look like the reason they should.
		raise _refusal(
			"connections.local.url",
			"'local' always means this installation's own database, so it cannot have a "
			"url. Give the remote instance a name of its own - '[connections.work]'.",
		)

	if name != LOCAL_NAME and url is None:
		raise _refusal(
			f"connections.{name}.url",
			f"{name!r} needs a url saying where that instance is, as in "
			"'url = \"https://subroutine.example.com\"'.",
		)

	return Connection(
		name=name,
		url=url,
		display_name=_text(name, table, "display_name"),
		read_only=_flag(name, table, "read_only", default=False),
		token_env=_text(name, table, "token_env"),
		token_command=_text(name, table, "token_command"),
		agent_when=_text(name, table, "agent_when"),
		timeout_seconds=_timeout(name, table),
		enabled=_flag(name, table, "enabled", default=True),
	)


def _url (name: str, value: typing.Any) -> str | None:
	"""Return a connection's base URL, or ``None`` when it has none."""

	if value is None:
		return None

	if not isinstance(value, str) or not value.strip():
		raise _refusal(
			f"connections.{name}.url",
			"A url is text, as in 'url = \"https://subroutine.example.com\"'.",
		)

	text = _trimmed_url(value)

	if text is None:
		raise _refusal(
			f"connections.{name}.url",
			f"{value!r} is not an address this can reach. It needs a scheme and a host, as "
			"in 'https://subroutine.example.com'.",
		)

	return text


def _trimmed_url (value: str) -> str | None:
	"""Return an address in the form a connection stores it, or ``None`` if it is not one.

	The rule itself, with no message attached, because two callers need the same answer and
	different refusals — the file's names a key, the command line's names what was typed.
	"""

	text = value.strip().rstrip("/")

	# **An address ``urlsplit`` cannot split is not one either** (`#4022`, L-5 (1) of the cold review
	# of 2026-09-30): ``http://[::1`` raised through ``connections add``, and once it was in the file,
	# through every command.
	try:
		parsed = urllib.parse.urlsplit(text)

	except ValueError:
		return None

	if parsed.scheme not in SCHEMES or not parsed.netloc:
		return None

	return text


def _a_port_that_reaches (text: str) -> bool:
	"""Report whether an address's port, where it names one, is a number up to 65535 - `#3907`.

	``urlsplit`` checks nothing about a port until it is asked, so ``http://127.0.0.1:abc`` was
	stored, and every command after it ended in a crash report. **Asked where an address is
	written, and not where the file is read** (`#4000`, M-3 of the cold review of 2026-09-30):
	asked of the file as well, one such connection, never used, refused the whole configuration and
	silenced the agent's tools, where the client refuses a connection it cannot reach as that
	connection's failure alone.
	"""

	try:
		_ = urllib.parse.urlsplit(text).port

	except ValueError:
		return False

	return True


def unusable_address (connection: Connection) -> subroutine.errors.ValidationError:
	"""Return the refusal for a connection whose address no request can be made to - `#4000`.

	**One sentence for both clients that build a request from the address**, the HTTP client and
	the stdio relay, so a connection's failure reads the same wherever it is met, and each fails
	alone rather than taking a listing or the agent's tools with it (`#3907`).
	"""

	return subroutine.errors.ValidationError(
		f"Connection {connection.name!r} has an address no request can be made to: "
		f"{shown(connection.url)}.",
		code="invalid_field_value",
		hint=f"Put its url right in the [connections.{connection.name}] table of config.toml.",
	)


def _text (name: str, table: dict[str, typing.Any], key: str) -> str | None:
	"""Return one text setting from a connection's table, or ``None``."""

	value = table.get(key)

	if value is None:
		return None

	if not isinstance(value, str) or not value.strip():
		raise _refusal(f"connections.{name}.{key}", f"{key!r} must be some text.")

	return value.strip()


def _flag (name: str, table: dict[str, typing.Any], key: str, *, default: bool) -> bool:
	"""Return one true-or-false setting from a connection's table."""

	value = table.get(key)

	if value is None:
		return default

	if not isinstance(value, bool):
		raise _refusal(
			f"connections.{name}.{key}", f"{key!r} is either true or false, without quotes."
		)

	return value


def _timeout (name: str, table: dict[str, typing.Any]) -> float:
	"""Return how long to wait for this connection before giving up on it."""

	value = table.get("timeout_seconds")

	if value is None:
		return DEFAULT_TIMEOUT_SECONDS

	if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
		raise _refusal(
			f"connections.{name}.timeout_seconds",
			"'timeout_seconds' is how many seconds to wait, and must be more than zero.",
		)

	return float(value)


def _default_name (
	settings: subroutine.config.Settings | None, live: typing.Sequence[Connection]
) -> str:
	"""Return which connection a write goes to, refusing a name that is not there.

	A ``default_connection`` naming something absent — a typo, or a connection turned off
	and forgotten — would otherwise send the next ``subroutine add`` somewhere the person
	did not mean, which is the failure this whole module's noisiness exists to prevent.
	"""

	names = {connection.name for connection in live}

	if not names:
		raise _refusal(
			"connections",
			"Every connection is turned off, so there is nowhere to keep anything. Set "
			"'enabled = true' on at least one.",
		)

	wanted = (settings.default_connection if settings is not None else None) or LOCAL_NAME

	# **Named where it was set** (`#4772`): a project's own settings name its connection in the
	# environment, and a refusal sending the reader to the file would send them where nothing is
	# wrong. **And `local` is not taken as unsaid there**: below, a file that turned `local` off
	# and named nothing else has said where the work is, while a project naming `local` has said
	# the opposite, and its credential is for that one instance.
	variable = subroutine.config.DEFAULT_CONNECTION_VARIABLE
	said = os.environ.get(variable)

	if (
		settings is not None
		and said is not None
		and said.strip()
		and settings.default_connection == said
		and said.strip().lower() not in names
	):
		raise subroutine.errors.ValidationError(
			f"{variable} is set to {said.strip()!r}, which is not a connection here. Configured: "
			f"{', '.join(sorted(names))}.",
			code="invalid_field_value",
			errors=[
				subroutine.errors.FieldError(
					field=variable,
					code="invalid_field_value",
					message=f"{said.strip()!r} is not a connection here.",
				)
			],
			hint="If 'subroutine agent create --here' wrote it into this project's "
			".claude/settings.local.json, run that again here against the connection this "
			"project uses. Otherwise unset it.",
		)

	# **Folded as every other connection name is** (`#3936`), which `find` and `check_name`
	# already do: ``default_connection = "Work"`` beside ``[connections.work]`` was refused.
	if wanted.strip().lower() in names:
		return wanted.strip().lower()

	if wanted != LOCAL_NAME:
		raise _refusal(
			"default_connection",
			f"'default_connection' is set to {wanted!r}, which is not a connection here. "
			f"Configured: {', '.join(sorted(names))}.",
		)

	# `local` was turned off and nothing named a replacement. Rather than refuse, take the
	# first one the file declares: somebody who disabled their own database has said where
	# their work is, and a hard failure here would make that configuration unusable.
	return live[0].name


def shown (url: str | None) -> str:
	"""Return a connection's address fit to print, with any user and password left out (`#3936`).

	**An address can carry credentials** - ``https://keanu:red-pill@host`` - and a refusal quoting
	it put them in a terminal, a log and an agent's context. The rest is kept as written, since
	which instance could not be reached is the point of the sentence.
	"""

	if not url or "@" not in url:
		return url or ""

	try:
		parts = urllib.parse.urlsplit(url)

	except ValueError:
		scheme, _, rest = url.partition("://")

		return f"{scheme}://{rest.rpartition('@')[2]}" if rest else url.rpartition("@")[2]

	return urllib.parse.urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))


def _refusal (field: str, message: str) -> subroutine.errors.SubroutineError:
	"""Return the refusal for a bad connection setting, naming the key and the file."""

	return subroutine.errors.ValidationError(
		f"{subroutine.config.config_file_path()} cannot be used: {message}",
		code="invalid_field_value",
		errors=[
			subroutine.errors.FieldError(
				field=field, code="invalid_field_value", message=message
			)
		],
		hint="Fix the file, or run 'subroutine connections' once it parses to see what "
		"this reads.",
	)
