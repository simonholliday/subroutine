"""Where Subroutine keeps its files, and how its settings are resolved.

Two precedence chains exist and are deliberately kept apart (docs/design.md §12.3):

* **Process configuration** — where the database is, what port to listen on, which key
  signs things. Resolved here, in the order: command-line flag, then environment
  variable, then the configuration file, then the built-in default.
* **Behavioural settings** that a workspace or a project may choose - its colour, the statuses
  it hides, where OSC messages go - are a separate registry, ``domain/settings.py``, with its
  own defaults. Nothing here is overridden by a workspace or a project.
"""

import contextlib
import difflib
import ipaddress
import os
import pathlib
import re
import secrets
import sqlite3
import tempfile
import tomllib
import typing
import urllib.parse

import pydantic
import pydantic.fields
import pydantic_settings
import sqlalchemy.engine

import subroutine.errors

APPLICATION_NAME = "subroutine"

#: Filesystems on which SQLite cannot reliably take a lock. WAL mode needs a shared
#: memory region that these do not provide, and the failure reads as `database is
#: locked` on the first write, which looks like a concurrency bug rather than a storage
#: one. The list is a courtesy for a better error message; `probe_sqlite_locking` is the
#: definitive check.
NETWORK_FILESYSTEMS = frozenset(
	{"cifs", "smbfs", "smb3", "nfs", "nfs4", "ncpfs", "afs", "fuse.sshfs", "fuse.davfs"}
)


#: What a claim's lease lasts when nobody says (docs/design.md §14.11). Long enough that an agent
#: doing real work is not renewing constantly, short enough that a dead one frees its task
#: within a coffee break.
DEFAULT_LEASE_MINUTES = 30

#: The longest lease anybody may ask for, or configure. A lease is a promise that the work
#: comes back if the worker does not, so an unbounded one is a lock wearing a lease's clothes.
#:
#: **Here rather than in `domain.claims`, which is where it was written** (`#358`). That module
#: imports this one, so a bound declared there could not narrow the setting — and the two had
#: to be the same bound, or the argument and the configuration would refuse different things.
#: `claims.DEFAULT_LEASE_MINUTES` was a second copy of the default beside it, unreachable in
#: production because every real caller passes a `Settings`: two numbers free to disagree,
#: where the one that read as authoritative was the one that never applied.
MAX_LEASE_MINUTES = 60 * 24

#: The environment variable naming the active instance (docs/design.md §12.5). Read on every path
#: lookup rather than captured once, so a test or a subprocess can change instance without
#: reloading the module.
PROFILE_VARIABLE = "SUBROUTINE_PROFILE"

#: The environment variable that names the default connection, read as ``default_connection``
#: through the settings' prefix (`#4772`, decision `#4774`). ``agent create --here`` writes it
#: into a project's own Claude Code settings where the project's instance is not this machine's
#: default, so the ``subroutine`` plugin's tools reach the instance the project's credential is
#: for, with the plugin's own settings left as they are.
DEFAULT_CONNECTION_VARIABLE = "SUBROUTINE_DEFAULT_CONNECTION"

#: The directory level a profile inserts under each XDG root. A literal rather than part of
#: the name, so the default instance's paths are untouched and nobody is migrated.
PROFILES_DIRECTORY = "profiles"

#: A profile name must be a safe single path segment: a letter first, then letters, digits,
#: hyphens and underscores. Same shape as a workspace short name (docs/design.md §13.7) and for the
#: same reason — a name that is all digits, or that carries a separator, stops being a name
#: and becomes a path.
_PROFILE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

#: Long enough for any sensible name, short enough that the resulting paths stay printable.
MAX_PROFILE_NAME_LENGTH = 32


def _application_directory (variable: str, *fallback: str) -> pathlib.Path:
	"""Return this application's directory under one XDG root, ignoring any profile.

	The unprofiled form, which is what enumerating and deleting profiles needs: asking a
	profiled path where the profiles live would nest one inside another.
	"""

	base = os.environ.get(variable) or pathlib.Path.home().joinpath(*fallback)

	return pathlib.Path(base) / APPLICATION_NAME


def check_profile_name (name: str) -> str:
	"""Return ``name`` if it is a usable profile name, and explain the rule if it is not."""

	cleaned = name.strip()

	if not _PROFILE_NAME.match(cleaned) or len(cleaned) > MAX_PROFILE_NAME_LENGTH:
		raise ValueError(
			f"'{name}' is not a usable instance name. Start with a letter, then use "
			f"letters, digits, hyphens or underscores, up to {MAX_PROFILE_NAME_LENGTH} "
			f"characters."
		)

	return cleaned


def profile () -> str | None:
	"""Return the name of the instance this process is acting on, or ``None`` for the default.

	``None`` is not a fallback for a broken value — a name that cannot be used raises, because
	continuing would silently act on the *default* instance, which is the one holding real
	work (docs/design.md §12.5).
	"""

	name = os.environ.get(PROFILE_VARIABLE, "").strip()

	if not name:
		return None

	return check_profile_name(name)


def use_profile (name: str | None) -> None:
	"""Make every path lookup in this process refer to ``name``, or to the default instance.

	Called once, early, by the ``--profile`` option. Set through the environment rather than a
	module global so that anything this process starts inherits the same instance.
	"""

	if name is None:
		os.environ.pop(PROFILE_VARIABLE, None)

		return

	os.environ[PROFILE_VARIABLE] = check_profile_name(name)


def _within_profile (root: pathlib.Path) -> pathlib.Path:
	"""Return ``root`` itself for the default instance, or its profile subdirectory."""

	name = profile()

	return root if name is None else root / PROFILES_DIRECTORY / name


def profile_directories (name: str) -> tuple[pathlib.Path, ...]:
	"""Return every directory one profile owns, across the three XDG roots.

	The whole of an instance, which is what creating and destroying one has to act on. The
	tuple is ordered configuration, data, state — deleting the database last means an
	interrupted removal leaves something recognisable rather than orphaned data.
	"""

	checked = check_profile_name(name)

	return tuple(
		root / PROFILES_DIRECTORY / checked
		for root in (
			_application_directory("XDG_CONFIG_HOME", ".config"),
			_application_directory("XDG_STATE_HOME", ".local", "state"),
			_application_directory("XDG_DATA_HOME", ".local", "share"),
		)
	)


def profile_names () -> list[str]:
	"""Return every profile that has a configuration directory, alphabetically.

	Read from the configuration root rather than the data root: a profile is created by
	``init`` writing a `config.toml`, so that is the directory whose presence means the
	instance exists at all.
	"""

	directory = _application_directory("XDG_CONFIG_HOME", ".config") / PROFILES_DIRECTORY

	if not directory.is_dir():
		return []

	return sorted(
		entry.name
		for entry in directory.iterdir()
		if entry.is_dir() and _PROFILE_NAME.match(entry.name)
	)


#: Names that mean this machine and are not IP addresses, so ``ipaddress`` cannot answer for
#: them. ``localhost.localdomain`` and ``ip6-localhost`` are what some distributions put in
#: ``/etc/hosts``, and somebody who typed one meant loopback. Refusing to serve on ``localhost``
#: because it is not spelled ``127.0.0.1`` would be a check failing on the one case it exists to
#: allow.
LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})


def without_credentials (origins: typing.Sequence[str]) -> list[str]:
	"""Return each origin named beside ``*`` in ``cors_origins``, which is answered without
	credentials as every other origin is - `SR#5342`, decided in `#5285`.

	**Named, so the operator is told what they lost**: ``serve`` and ``doctor`` said only that the
	list held ``*``, and a sibling subdomain the operator had named lost its signed-in readers'
	replies without a word. Empty where the list holds no ``*``.
	"""

	if "*" not in origins:
		return []

	return [one.strip() for one in origins if one.strip() not in ("", "*")]


#: What ``serve`` and ``doctor`` say of an origin named beside ``*`` (`SR#5342`): decision `#5285`'s
#: words.
LOST_CREDENTIALS = (
	"cors_origins holds '*', so {origin} is answered without credentials too - remove '*' if a "
	"signed-in page there must read replies."
)


def is_loopback (host: str) -> bool:
	"""Report whether binding to this host keeps the socket on one machine.

	A wildcard — ``0.0.0.0`` or ``::`` — is *not* loopback even though it includes it: it
	accepts a connection from anywhere the machine has an address, which is the whole of what
	docs/design.md §12.4 is about. An unparseable name is treated as non-loopback, because guessing
	the safe answer wrong in that direction only costs one flag.

	**Here rather than in ``cli/main.py``, where it was written**, because two callers now ask
	it: the bind refusal (§12.4) and whether rate limiting is on by default (§7.7). Nothing in
	``api`` may depend on the CLI — a served instance need not have been started through it —
	and a second copy of this rule is the defect this codebase has found nine times.
	"""

	name = host.strip().lower().strip("[]")

	if name in LOOPBACK_NAMES:
		return True

	try:
		address = ipaddress.ip_address(name)

	except ValueError:
		return False

	return address.is_loopback


#: What a hostname may be made of. Letters, digits, hyphens and dots are the whole of a DNS
#: name; underscores appear in real internal zones and are allowed rather than argued with;
#: colons are how :func:`urllib.parse.urlsplit` hands back an IPv6 literal, having taken the
#: brackets off. **Deliberately permissive**: this is here to catch a value that cannot be an
#: address at all, and refusing at startup means anything it turns down stops an instance that
#: may have been serving perfectly well yesterday.
HOSTNAME_CHARACTERS = re.compile(r"^[A-Za-z0-9._:-]+$")


def public_url_fault (value: str) -> str | None:
	"""Say why this cannot be the address an instance is reached at, or ``None`` if it can be.

	**`#1257`: nothing checked that it was a URL at all**, which is a different question from
	whether it is the *right* one. A placeholder pasted verbatim — ``https://host.<your-
	tailnet>.ts.net`` — was accepted, and the service announced it as fact.

	What it silently breaks is everything built from it and nothing at the moment it is set:
	the address a person subscribes a calendar with, the origin allow-list an MCP client is
	matched against, and the login links for the web interface. Each fails later, elsewhere,
	and looks like a different problem.

	**Reachability is deliberately not checked**, and could not be from here: ``public_url`` is
	routinely an address only a proxy knows about, which is the arrangement the documentation
	recommends. The scheme is not judged either — :func:`is_loopback`'s caller does that, where
	the question is whether tokens are about to cross a network in the clear.
	"""

	address = value.strip()

	if not address:
		return None

	parsed = urllib.parse.urlsplit(address)

	if parsed.scheme not in ("http", "https"):
		return "it does not begin with http:// or https://"

	try:
		host = parsed.hostname
		# Read for its side effect: ``urlsplit`` parses lazily, so a port that is not a number
		# raises here rather than when something tries to connect.
		_port = parsed.port

	except ValueError:
		return "its port is not a number"

	if not host:
		return "it names no host"

	if not HOSTNAME_CHARACTERS.match(host):
		return "its host is not something a name or an address can be spelled with"

	return None


def browsable_url (settings: "Settings") -> str | None:
	"""Report where a browser reaches this instance, or ``None`` if only the operator knows.

	`#1007`. Three answers, and the middle one is the whole point:

	* ``public_url`` wherever it is set — the operator has said, and behind a proxy their
	  answer is the *only* right one, because the socket names an internal address.
	* Otherwise the bind, **when the bind is loopback**. Nothing off this machine can reach a
	  loopback socket, so the address it listens on is not a guess about where somebody
	  browses — it is the entire set of places they can.
	* Otherwise ``None``. That is ``serve --insecure`` on a LAN, where ``host`` may be
	  ``0.0.0.0``: an address that accepts connections and that nobody types into a browser.

	**The second branch is safe because :func:`subroutine.cli.main._refuse_public_bind` already
	holds the invariant.** A non-loopback bind refuses to start unless ``public_url`` is an
	``https://`` address — in which case the first branch answered — or unless ``--insecure``
	said out loud that this is a trusted network, which is the third. So there is no reachable
	state where this returns a loopback address for an instance somebody reaches another way.

	**A wrong answer here cannot cost authority.** The host in a sign-in link is navigation,
	not authorisation: the secret is minted and checked identically whatever string is wrapped
	around it, so an address that is wrong yields a link that does not resolve rather than one
	that grants too widely.
	"""

	told = (settings.public_url or "").strip()

	if told:
		return told.rstrip("/")

	if not is_loopback(settings.host):
		return None

	# An IPv6 literal is bracketed in a URL, and ``::1`` is a loopback address somebody may
	# genuinely have bound to. Unbracketed it reads as a host of ``:`` and a port of ``:1``,
	# which is a malformed address that would look plausible in a message.
	host = settings.host.strip().strip("[]")
	shown = f"[{host}]" if ":" in host else host

	return f"http://{shown}:{settings.port}"


def reachable_by_strangers (settings: "Settings", *, host: str) -> bool:
	"""Report whether somebody other than this machine's owner can reach this instance.

	Two signals, and the first is the stronger one. ``public_url`` is the operator saying *a
	proxy serves this to other people*, which is the fact that matters and is invisible from
	the socket: the arrangement ``docs/hosting.md`` recommends terminates TLS at a proxy and
	binds the application to ``127.0.0.1``, so asking the bind alone answers "private" about
	an instance on the public internet. `#286` established that ordering for rate limiting.

	**Lifted out of :func:`subroutine.api.limits.wanted` rather than called through it**
	(`#832`). That function answers *should this instance rate limit*, which folds in an
	explicit ``rate_limit`` override — and an operator turning limiting off has said nothing
	whatever about who can reach them. Reusing it would have tied what ``/readyz`` discloses to
	a setting about throughput, which is two questions sharing one answer: the shape this
	codebase keeps finding.
	"""

	if (settings.public_url or "").strip():
		return True

	return not is_loopback(host)


def sends_osc (settings: "Settings") -> bool:
	"""Report whether this instance sends OSC at all - decision `#3804`.

	``osc_enabled`` is obeyed where it is set. **Unset, an instance sends where only its own
	machine can reach it and not where strangers can**, by :func:`reachable_by_strangers`: there a
	workspace's administrator may be somebody the operator does not know, choosing where the
	operator's machine sends. The bind is ``settings.host``, which is the address ``serve`` listens
	on, since it copies its ``--host`` there before building the application.
	"""

	if settings.osc_enabled is not None:
		return settings.osc_enabled

	return not reachable_by_strangers(settings, host=settings.host)


def config_home () -> pathlib.Path:
	"""Return the directory holding the configuration file."""

	return _within_profile(_application_directory("XDG_CONFIG_HOME", ".config"))


def data_home () -> pathlib.Path:
	"""Return the directory holding the database and other durable state."""

	return _within_profile(_application_directory("XDG_DATA_HOME", ".local", "share"))


def state_home () -> pathlib.Path:
	"""Return the directory holding state that is useful to keep but safe to lose.

	The current context lives here — which connection and which workspace a bare number
	means (docs/design.md §13.7). It is deliberately not in the data directory, because XDG's own
	description of ``STATE_HOME`` fits it exactly: state that should persist between
	restarts but is not important enough for the data directory.

	**The test that keeps it safe to lose: losing this file must degrade to a question,
	never to a different outcome.** It holds only which workspace is current, and every ref
	stays absolute within one — so a missing file makes ``subroutine done 42`` ask which
	``42``. That is what distinguishes it from the *other* file that lived here, the
	number-to-item map deleted in §12.2a, whose loss silently changed what an identifier
	meant.
	"""

	return _within_profile(_application_directory("XDG_STATE_HOME", ".local", "state"))


def config_file_path () -> pathlib.Path:
	"""Return the path of the configuration file, whether or not it exists."""

	return config_home() / "config.toml"


def default_database_path () -> pathlib.Path:
	"""Return the default location of the SQLite database.

	This lives under the XDG data directory rather than beside the project, so that it
	survives working-directory changes and is on local storage on a normal installation.
	"""

	return data_home() / f"{APPLICATION_NAME}.db"


def default_database_url () -> str:
	"""Return the default database URL, pointing at local SQLite storage.

	**Built, never interpolated** (`#3605`). SQLAlchemy 2.1 reads `%` and two hex digits in a
	URL's database part as an escape, so a path written in as it stands names another file when
	it holds them - `100%41` is `100A` - where building the URL escapes them.
	"""

	return sqlalchemy.engine.URL.create(
		"sqlite", database=str(default_database_path())
	).render_as_string(hide_password=False)


def system_timezone () -> str:
	"""Return the machine's IANA timezone name, falling back to UTC.

	Python has no portable way to ask for this, so the two usual Linux sources are tried
	in turn: the plain-text ``/etc/timezone``, then the target of the ``/etc/localtime``
	symlink.
	"""

	timezone_file = pathlib.Path("/etc/timezone")

	if timezone_file.is_file():
		name = timezone_file.read_text(encoding="utf-8").strip()

		if name:
			return name

	localtime = pathlib.Path("/etc/localtime")

	if localtime.is_symlink():
		target = str(localtime.resolve())
		marker = "/zoneinfo/"

		if marker in target:
			return target.split(marker, 1)[1]

	return "UTC"


def filesystem_type (path: pathlib.Path) -> str | None:
	"""Report the filesystem type holding ``path``, or ``None`` if it cannot be told.

	Walks up to the nearest existing ancestor, so an as-yet-uncreated database file can
	still be checked.
	"""

	mounts = pathlib.Path("/proc/mounts")

	if not mounts.is_file():
		return None

	target = path.absolute()

	while not target.exists() and target != target.parent:
		target = target.parent

	best_point = ""
	best_type = None

	for line in mounts.read_text(encoding="utf-8").splitlines():
		fields = line.split()

		if len(fields) < 3:
			continue

		point, fs_type = fields[1], fields[2]

		# Longest matching mount point wins, since mounts nest.
		if (str(target) == point or str(target).startswith(point.rstrip("/") + "/")) and len(
			point
		) >= len(best_point):
			best_point, best_type = point, fs_type

	return best_type


def is_network_filesystem (path: pathlib.Path) -> bool:
	"""Report whether ``path`` sits on a filesystem known to break SQLite locking."""

	fs_type = filesystem_type(path)

	return fs_type is not None and fs_type in NETWORK_FILESYSTEMS


def probe_sqlite_locking (directory: pathlib.Path) -> str | None:
	"""Check that SQLite can actually lock and use WAL mode in ``directory``.

	Returns ``None`` when everything works, or a sentence explaining what went wrong that
	is suitable for showing to a user. This is the definitive test — a filesystem we have
	never heard of still gets caught.
	"""

	try:
		directory.mkdir(parents=True, exist_ok=True)
		handle, probe_name = tempfile.mkstemp(
			prefix=".subroutine-probe-", suffix=".db", dir=directory
		)
		os.close(handle)

	except OSError as error:
		fs_type = filesystem_type(directory) or "unknown"

		return (
			f"Cannot create a database file in {directory} ({fs_type} filesystem): "
			f"{error}. Choose a directory you can write to, or use PostgreSQL."
		)

	probe = pathlib.Path(probe_name)

	try:
		connection = sqlite3.connect(probe)

		try:
			connection.execute("PRAGMA journal_mode=WAL")
			connection.execute("CREATE TABLE probe (value INTEGER)")
			connection.execute("INSERT INTO probe VALUES (1)")
			connection.commit()

			mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()

		finally:
			connection.close()

	except sqlite3.Error as error:
		fs_type = filesystem_type(directory) or "unknown"

		return (
			f"SQLite cannot write to {directory} ({fs_type} filesystem): {error}. "
			f"Network filesystems such as SMB and NFS do not support the locking SQLite "
			f"needs. Choose a directory on local disk, or use PostgreSQL."
		)

	finally:
		for suffix in ("", "-wal", "-shm"):
			pathlib.Path(str(probe) + suffix).unlink(missing_ok=True)

	if mode != "wal":
		fs_type = filesystem_type(directory) or "unknown"

		return (
			f"SQLite fell back to '{mode}' journalling in {directory} ({fs_type} "
			f"filesystem) instead of WAL. Concurrent reads will block. Choose a "
			f"directory on local disk, or use PostgreSQL."
		)

	return None


class SettingInsideAConnection (subroutine.errors.ValidationError):
	"""A setting of the instance written anywhere under ``connections``: inside ``[connections]``,
	a ``[connections.<name>]`` table, a table below one or ``[[connections]]`` - `SR#5166`,
	`SR#5295`, `SR#5523`.

	**A type of its own** so that this refusal can be named: :func:`read_config_file` raises it, and
	:func:`inside_a_connection` and :func:`read_past_settings_inside_a_connection` return it to
	``serve``, ``mcp`` and ``doctor``, which say it and read past it. To everybody else it is the
	refusal it reads as, with the code every refusal of a value has.
	"""


#: Whether this process reads past a setting of the instance inside a connection's table rather
#: than refusing the file (`SR#5166`): set once, by :func:`read_past_settings_inside_a_connection`.
_reading_past = False

#: Where a setting of the instance was found under ``connections``: each key and position from the
#: top of the file down to the setting's own name - ``("connections", "local", "protected")``, or
#: ``("connections", 0, "protected")`` below ``[[connections]]``.
Place = tuple[str | int, ...]


def read_config_file () -> dict[str, typing.Any]:
	"""Read the configuration file, returning an empty mapping when there is none.

	**And refusing one with a setting of the instance inside a connection's table** (`SR#5166`,
	decision `#5097`), where every reader meets it, as it meets a file that is not UTF-8. TOML files
	every key after a ``[connections.local]`` header into that table, so ``protected = true``
	written below one protected nothing, and ``db restore`` replaced a database unasked. A process
	that has said so and goes on reads the file as though the line were not there.
	"""

	written = _written()
	inside = _inside_a_connection(written)

	if not inside:
		return written

	if not _reading_past:
		raise _refused_inside(config_file_path(), inside)

	for place in inside:
		table: typing.Any = written

		for part in place[:-1]:
			table = table[part]

		del table[place[-1]]

	return written


def inside_a_connection () -> SettingInsideAConnection | None:
	"""Return the refusal of a setting of the instance inside a connection's table, read from
	the file whether or not this process reads past it, or ``None`` where there is none - or the
	file cannot be read at all, which is refused in its own words."""

	try:
		inside = _inside_a_connection(_written())

	except (tomllib.TOMLDecodeError, subroutine.errors.ValidationError):
		return None

	return _refused_inside(config_file_path(), inside) if inside else None


def read_past_settings_inside_a_connection () -> SettingInsideAConnection | None:
	"""Read this process's configuration as though no setting of the instance were written
	inside a connection's table, and return the refusal that would have been, for the caller to
	say - `SR#5166`. ``None`` where there is none, or where this process already reads past.

	**``serve``'s and ``mcp``'s, and ``doctor``'s**, which names it among its findings:
	``protected`` guards neither of the first two, and refusing there would stop a served instance
	starting after an upgrade, and an agent's tools answering, over a line that protects neither.
	"""

	global _reading_past

	if _reading_past:
		return None

	_reading_past = True

	return inside_a_connection()


def _inside_a_connection (written: dict[str, typing.Any]) -> list[Place]:
	"""Return where each setting of the instance is written under ``connections``, in the order the
	file holds them.

	**Only the instance's**: a key that is neither a connection's nor the instance's is
	:mod:`subroutine.connections`' to refuse, and no name is both.

	**And under ``connections`` itself** (`SR#5295`, M-7 of the cold review of 2026-11-11): a bare
	``[connections]`` header, a dotted ``connections.protected`` and an inline table each file the
	setting there, where it sets nothing, and ``db restore`` replaced a database unasked. Only a
	value that is not a table, so a connection named like a setting is still a connection.

	**And all the way down** (`SR#5523`, L-2 of the cold review of 2026-11-30): ``[[connections]]``
	and ``[connections.x.y]`` each filed ``protected`` deeper than one table, and ``db restore``
	replaced a database unasked again. A connection holds only values, so nothing legitimate is
	below one to be refused.
	"""

	connections = written.get("connections")

	if not isinstance(connections, dict):
		return _settings_in(("connections",), connections)

	found: list[Place] = []

	for name, value in connections.items():
		if not isinstance(value, dict) and name in Settings.model_fields:
			found.append(("connections", name))

		else:
			found.extend(_settings_in(("connections", name), value))

	return found


def _settings_in (place: Place, value: typing.Any) -> list[Place]:
	"""Return where each setting of the instance is in ``value``, which is written at ``place``: a
	table's keys, and each table of an array of them, however deep."""

	if isinstance(value, list):
		return [
			found for index, one in enumerate(value) for found in _settings_in((*place, index), one)
		]

	if not isinstance(value, dict):
		return []

	found: list[Place] = []

	for key, inner in value.items():
		if key in Settings.model_fields:
			found.append((*place, key))

		else:
			found.extend(_settings_in((*place, key), inner))

	return found


def _where (place: Place) -> str:
	"""Return where the setting at ``place`` is written, as a reader would search the file for it:
	``under connections itself``, or inside the header of the table holding it."""

	table = place[:-1]

	if table == ("connections",):
		return "under connections itself"

	header = ".".join(part for part in table if isinstance(part, str))

	return f"inside [[{header}]]" if isinstance(table[-1], int) else f"inside [{header}]"


def _in_a_named_table (place: Place) -> bool:
	"""Whether the setting at ``place`` is in a ``[connections.<name>]`` table, and no deeper."""

	return len(place) == 3 and isinstance(place[1], str)


def _refused_inside (path: pathlib.Path, inside: list[Place]) -> SettingInsideAConnection:
	"""Return the one refusal of every setting of the instance written under ``connections``.

	**The hint `SR#5166` wrote is kept where it can be followed**, every setting in a
	``[connections.<name>]`` table. Anywhere else it could not be (`SR#5523`, L-1 of the cold
	review of 2026-11-30): ``connections.protected`` can be the file's first line already, with no
	such table to move it above, and below a ``[connections]`` header it is often above one
	already. What works for every spelling is the key alone, before any table begins.
	"""

	if len(inside) == 1:
		(place,) = inside
		key = place[-1]

		if place[:-1] == ("connections",):
			said = (
				f"'{key}' is written under connections itself - as connections.{key}, in "
				"connections = {…} or below a [connections] line - where it sets nothing."
			)

		else:
			said = f"'{key}' is written {_where(place)}, where it sets nothing."

	else:
		named = [f"'{place[-1]}' {_where(place)}" for place in inside]
		said = f"{', '.join(named[:-1])} and {named[-1]} are written where they set nothing."

	if all(_in_a_named_table(place) for place in inside):
		hint = f"Move {'it' if len(inside) == 1 else 'them'} above the first [connections.…] table."

	elif len(inside) == 1:
		hint = (
			f"Write it as plain '{inside[0][-1]} = …' at the top of the file, before any line that "
			"begins with '['."
		)

	else:
		hint = (
			"Write each as plain '<setting> = …' at the top of the file, before any line that "
			"begins with '['."
		)

	return SettingInsideAConnection(
		f"{path} cannot be used: {said}",
		errors=[
			subroutine.errors.FieldError(
				field=".".join(str(part) for part in place),
				code="invalid_field_value",
				message=f"'{place[-1]}' is a setting of the instance, and sets nothing "
				f"{_where(place)}.",
			)
			for place in inside
		],
		hint=hint,
	)


def _written () -> dict[str, typing.Any]:
	"""Return the configuration file as TOML reads it, or an empty mapping when there is none."""

	path = config_file_path()

	if not path.is_file():
		return {}

	# **Refused in a sentence where it is not UTF-8** (`#4022`, L-5 (3) of the cold review of
	# 2026-09-30), which TOML must be: one Latin-1 ``# café`` raised through every command. Said where
	# the file is read, since six things read it, with where the first byte that is not text is.
	try:
		with path.open("rb") as handle:
			return tomllib.load(handle)

	except UnicodeDecodeError as error:
		raise subroutine.errors.ValidationError(
			f"{path} cannot be used: the byte at offset {error.start} is not UTF-8, which the file "
			"must be written in.",
			code="invalid_field_value",
			hint="Save it as UTF-8, which any editor can do, or move it aside and run "
			f"'{_command('init')}' to write a new one.",
		) from None


#: Top-level keys the configuration file legitimately carries that are **not** settings, and
#: so are absent from ``Settings.model_fields``. They are read by their own module rather than
#: by the settings object — ``connections`` by :mod:`subroutine.connections`, which does its
#: own strict check of the keys *inside* each table.
#:
#: **Without this the check contradicts itself** (`#259`): the one table a person hand-writes
#: was reported as having no effect while it was working perfectly, and the warning exists
#: precisely so that somebody cannot come to believe they set something they did not. Being
#: told the opposite by the same mechanism is worse than silence, because it is specific.
TABLES = frozenset({"connections"})


def unknown_settings () -> list[tuple[str, str | None]]:
	"""Return every key in the configuration file this program does not read.

	Each is paired with the nearest real setting where there is an obvious one, because the
	whole population of this list is typos: ``backups_directory`` for ``backup_directory``,
	``protectd`` for ``protected``.

	**Reported rather than refused** (`#175`). Silently ignoring one is how somebody comes to
	believe they set something they did not, and the two that matter fail dangerously: a
	misspelled ``protected`` means the destructive commands quietly stop asking, and a
	misspelled ``backup_directory`` means backups are still being written and are not where
	anybody will look for them. **That is the whole of it and it needs no stronger claim**
	(`#504`): backups beside the database are a perfectly good arrangement for one machine, so
	the fault here is the silence, not the destination. ``docs/errors.md`` argues exactly this
	for request bodies and the file was the one place it did not hold.

	Refusing outright was the other candidate and is wrong here: it would make a stray key in
	a file stop ``db restore``, and a recovery path blocked by the thing you are recovering
	from is the defect `#173` was about.

	**Bar one case, which is refused** (`SR#5166`, decision `#5097`): a setting of the instance
	written inside a connection's table, refused by :func:`read_config_file`. There ``db restore``
	going on is what loses the data: ``protected = true`` below ``[connections.local]`` protects
	nothing, and a restore replaced the database unasked.
	"""

	known = set(Settings.model_fields) | TABLES
	found = []
	written = read_config_file()

	for key in written:
		if key in known:
			continue

		nearest = difflib.get_close_matches(key, known, n=1, cutoff=0.7)
		found.append((key, nearest[0] if nearest else None))

	# **And inside ``[releases]``** (`#2222`), the one setting written as a table. A
	# misspelled ``check`` fails safe - the instance never asks - but an operator who believes
	# they turned it on is exactly who this warning exists for.
	table = written.get("releases")

	if isinstance(table, dict):
		inner = set(ReleaseChecking.model_fields)

		for key in table:
			if key in inner:
				continue

			nearest = difflib.get_close_matches(key, inner, n=1, cutoff=0.7)
			found.append((f"releases.{key}", f"releases.{nearest[0]}" if nearest else None))

	return found


def describe_unknown_settings () -> list[str]:
	"""Return one line per unrecognised setting, for a surface to print."""

	lines = []

	for key, nearest in unknown_settings():
		suggestion = f" Did you mean '{nearest}'?" if nearest else ""

		lines.append(
			f"'{key}' in {config_file_path()} is not a setting Subroutine reads, so it is "
			f"having no effect.{suggestion}"
		)

	return lines


class TomlSettingsSource(pydantic_settings.PydanticBaseSettingsSource):
	"""Feed settings from ``config.toml`` into the resolution chain."""

	def get_field_value (
		self, field: pydantic.fields.FieldInfo, field_name: str
	) -> tuple[typing.Any, str, bool]:
		"""Return one field's value as read from the configuration file."""

		return read_config_file().get(field_name), field_name, False

	def __call__ (self) -> dict[str, typing.Any]:
		"""Return every setting present in the configuration file."""

		data = read_config_file()

		return {key: value for key, value in data.items() if value is not None}


#: The signing key a development instance uses, made once per process — `SR#1568`.
_DEVELOPMENT_KEY: str | None = None


def _development_key () -> str:
	"""Return this process's throwaway signing key, generating it on first use.

	**It used to be the literal ``"development-only-key"``** — the same value on every machine,
	in a public repository, and the comment beside it said *"deterministic within a process,
	and never written down"*, which was wrong in both halves: it was deterministic across every
	process everywhere, and it was written down three lines below. ``diagnosis`` understated it
	the same way, reporting *"one is made up per process"* about a constant.

	**Nothing refused the combination**, either: ``_refuse_without_a_signing_key`` returns early
	on ``dev_mode`` and ``_refuse_public_bind`` is satisfied by ``public_url``, so
	``serve --host 0.0.0.0`` with ``dev_mode = true`` and no key started and served, signing
	with a value anybody could read.

	**Made true rather than reworded**, which closed it without refusing anything at the time:
	the key is unguessable. `serve` has since refused ``dev_mode`` beside a ``public_url``
	(`da16acf`), so an instance published that way no longer starts at all. What it costs is that
	cursors do not survive a restart — on a machine whose configuration says ``dev_mode``,
	where that is the smaller price. An instance serving real readers should set ``secret_key``,
	and this is one more thing pushing it to.

	**Per process rather than per :class:`Settings`.** This is called on every request and a
	process may build more than one ``Settings``; a value that differed between them would mean
	a cursor minted by one request was refused by the next.
	"""

	global _DEVELOPMENT_KEY

	if _DEVELOPMENT_KEY is None:
		_DEVELOPMENT_KEY = secrets.token_urlsafe(32)

	return _DEVELOPMENT_KEY


class ReleaseChecking(pydantic.BaseModel):
	"""``[releases]`` in ``config.toml`` — whether this instance may ask what has been released.

	**Absent means no** (Simon, 2026-09-07, `#2222`). §12.4a's promise is that nothing phones
	home uninvited, and that bites exactly here: an operator who writes nothing gets an instance
	that never asks. A table rather than a flat key because it is one subject that will carry
	more than one line.
	"""

	#: Ask at most once a day, while somebody signed in is using the instance.
	check: bool = False


class Settings(pydantic_settings.BaseSettings):
	"""Process configuration, resolved from flags, environment, file, then defaults."""

	model_config = pydantic_settings.SettingsConfigDict(
		env_prefix="SUBROUTINE_",
		extra="ignore",
		validate_default=True,
	)

	database_url: str = pydantic.Field(default_factory=default_database_url)

	# Where this instance's source can be obtained. **A product commitment, and it used to be
	# a legal obligation** (docs/design.md §2.2): under AGPL a served instance owed its source to the
	# people using it, and under FSL-1.1-ALv2 it owes them nothing. The field stays, because
	# somebody using an instance ought to be able to find the source of the thing they are
	# using, and because a promise kept when nothing compels it is the whole of why anybody
	# trusts a self-hosted tool. `/v1/meta` publishes it and the web UI carries it in a
	# footer. It lives in configuration rather than in the database because it describes a
	# deployment — somebody running a modified fork must be able to point at *their* source,
	# and will be wrong to point at this one.
	source_url: str = "https://github.com/simonholliday/subroutine"

	host: str = "127.0.0.1"
# **Bounded for the reason `claim_lease_minutes` is** (`SR#1559`). Nine numeric settings
# took any integer, and zero was the bad one in every case that mattered — the same
# sentence #358 wrote about a lease, one field over. Lower bounds only, deliberately: an
# operator who has already set a large value must not find that upgrading stops every
# command on their machine from reading its own configuration.
	#
	# An upper bound here is the one exception, and it is not a judgement: there is no
	# port above 65535 to be stopped from using.
	port: int = pydantic.Field(default=8471, ge=1, le=65535)

	# Marks this instance as one whose data matters (docs/design.md §12.5). A protected instance
	# refuses `db restore`, `db upgrade` and its own deletion unless the operator confirms or
	# passes `--yes`. It is a property of the *instance* rather than of the command on
	# purpose: the thing worth protecting is a particular database, and a flag on the command
	# only protects whoever remembers to type it.
	protected: bool = False

	# **Rate limiting, docs/design.md §7.7.** Unset is not "off": it means on unless nothing outside
	# this machine can reach the instance, because a limiter is about callers arriving over a
	# network and on a laptop the only caller is the person who owns the machine. Set it
	# either way to say so out loud.
	#
	# **A loopback bind is not by itself evidence of that** (`#286`). A TLS-terminating proxy
	# in front of an application on `127.0.0.1` is what `docs/hosting.md` recommends, and
	# there the socket is loopback while the service is public — so `public_url` being set
	# counts as reachable whatever the bind.
	#
	# **The counters live in this process's memory** (`#247`). Two workers would each enforce
	# their own share of the limit, so an instance served by anything other than `subroutine
	# serve` wants a shared store, and there is none.
	rate_limit: bool | None = None

	# Per *token*, and generous: a backstop against a runaway client rather than a quota.
	# Keyed on the token prefix, which is its public half.
	rate_limit_per_minute: int = pydantic.Field(default=600, ge=1)

	# Per *address*, on requests whose credential did not work, and deliberately much lower.
	# Keyed on where the request came from rather than on the token prefix — a prefix is
	# chosen by the caller, so keying on it would give an attacker a fresh allowance every
	# attempt.
	rate_limit_failures_per_minute: int = pydantic.Field(default=30, ge=1)

	# Per *feed*, on the calendar endpoint, and its own bucket because §20.5 says so: these
	# addresses are hit by pollers rather than by people, so a misconfigured client should be
	# throttled rather than treated as an attack on somebody's token. Keyed on the feed's
	# prefix, which this program mints — the same property that makes `rate_limit_per_minute`
	# safe to key on a token's.
	#
	# **Generous, because a calendar client's schedule is its own.** Google, Apple and Outlook
	# poll on intervals nobody here controls and some of them retry; a limit that a normal
	# client could reach would be a feed that stops working for reasons its owner cannot see.
	# A URL that *does not* resolve is counted against the address by the failure limiter
	# above instead, which is where a guess belongs.
	rate_limit_polls_per_minute: int = pydantic.Field(default=60, ge=1)

	# **Whether this instance serves calendar feeds at all** (§20.6, `#916`). A feed URL is a
	# bearer credential that ends up in a phone's calendar settings and quite possibly in a
	# screenshot, and a leak is undetectable from the server side. An installation that
	# considers that too much turns the feature off here, and the endpoint stops existing
	# rather than refusing — nothing minted, nothing served.
	calendars_enabled: bool = True

	# **Whether this instance sends OSC at all** (decision `#3804`, item `#3810`). A workspace's
	# administrator says where its events go, in its `osc.send_to`; this is the operator's say in
	# whether the server sends anything anywhere, since the datagrams leave from the operator's
	# machine and network.
	#
	# **Unset is not "on"**: it is on where only this machine can reach the instance and off where
	# strangers can, by `reachable_by_strangers` - the test rate limiting takes - because there a
	# workspace's administrator may be somebody the operator does not know. Set it either way to
	# say so out loud. `sends_osc` answers it.
	osc_enabled: bool | None = None

	# The largest request body this instance will read, in bytes. `docs/errors.md` has
	# described `payload_too_large` as *"a field **or the request body** exceeds the
	# **configured** limit"* since the registry was written, and there was no such
	# configuration and no such check — so a caller could stream gigabytes at a route that
	# would then try to parse them (`#927`'s M-2).
	#
	# **Generous, because it is a backstop rather than a policy.** A document's body is prose
	# somebody wrote and §6.10 already bounds each field; what this stops is the request nobody
	# meant to send. Ten megabytes is far more than any legitimate write here and far less than
	# a machine's memory.
	# Zero refused every write with *"larger than this instance reads (0 KB)"*, which is
	# true and unhelpful.
	max_body_bytes: int = pydantic.Field(default=10 * 1024 * 1024, ge=1)

	# How long the database work behind one request may spend on any single statement, in
	# seconds. Zero turns it off.
	#
	# **A request that can never finish otherwise hangs for ever** (`#568`). Nothing bounded
	# how long a statement could wait, so a row lock, a slow query and a far end that has
	# stopped answering all reached the caller as silence — indistinguishable from a deploy, a
	# network fault or a proxy, which is exactly what a visitor's agent concluded about `#565`,
	# reasonably and wrongly. **A bound is the difference between an error and an absence**,
	# and this project keeps finding that distinction on the wrong side.
	#
	# **PostgreSQL only, and said rather than hidden.** It becomes `statement_timeout` on the
	# transaction each request opens. SQLite has no statement timeout of
	# any kind; what it has is `busy_timeout`, fixed at five seconds in `db/session.py`, which
	# bounds the lock wait — the case that actually hangs there — and is deliberately left
	# alone, because a person at a terminal draws on those same connections and a CLI that
	# waits half a minute for a lock is this defect wearing the other hat.
	#
	# **It does not reach a backup, and that is why it is applied to the session rather than to
	# the engine.** `POST /v1/admin/backups` legitimately takes a long time, and the item asking
	# for this said a single number that makes backups fail is worse than none. Measured: a
	# backup never runs on the request's session — `pg_dump` is a subprocess and `VACUUM INTO`
	# opens its own connection off the engine — so there is no admin exemption to write down.
	# Putting the limit on the engine's connections is what would have created the need for one.
	#
	# **Thirty seconds because it is a backstop rather than a budget.** Every listing here is
	# paged and every ordering is indexed, so a request that reaches this has met something the
	# design does not account for. A number small enough to shape behaviour would be a
	# performance policy nobody has decided.
	# **`ge=0` rather than `ge=1`, because zero is meaningful here**: `db/session.py` reads it
	# as falsy and sets no statement timeout at all, which is every caller's behaviour before
	# this setting existed. Negative is what was broken — the server started, passed
	# `/healthz`, and 500'd every read with `-1000 ms is outside the valid range`.
	request_timeout_seconds: int = pydantic.Field(default=30, ge=0)

	# The proxies whose `X-Forwarded-For` this instance believes (`#277`). Empty means the
	# header is ignored entirely and the immediate peer is the key, which is right for a
	# direct bind and wrong behind Nginx Proxy Manager, where every caller shares the proxy's
	# address and therefore one allowance.
	#
	# **It has to be a list rather than a flag, and that is the security of it.** Reading the
	# header from an untrusted peer is worse than ignoring it: the header is written by the
	# caller, so believing it hands whoever is guessing a fresh key on every request — the
	# identical defeat that keying failures on the token prefix would have been. Naming the
	# proxy is what makes the claim worth anything.
	trusted_proxies: list[str] = pydantic.Field(default_factory=list)

	# Where `db backup` writes (docs/design.md §12.6b). Unset means the instance's own data directory,
	# which is right for one laptop and wrong as soon as the point of a backup is surviving the
	# disk it is on. A network volume is a good destination and a **bad** place for the database
	# itself — so this is a separate setting rather than a directory beside `database_url`.
	backup_directory: str | None = None

	# How many pre-upgrade rollback points survive (`#1712`). `db upgrade` takes a copy nobody
	# asked for, and until this existed nothing ever removed one — a leak per upgrade, which on
	# a volume shared by several instances fills the disk and reports itself as the database
	# refusing writes rather than as anything to do with backups.
	#
	# **It counts rollback points and nothing else.** Routine backups are the operator's and go
	# only when `db backup --keep N` asks; a restore's safety copy has its own week. Three
	# lifetimes in one directory, which is the whole reason one shared counter could not work.
	#
	# **One is the floor rather than nought**, because an upgrade takes its copy and then prunes
	# to this number — so nought would delete the copy it had just taken, leaving no way back at
	# the moment one is most likely to be wanted.
	backup_keep_upgrades: int = pydantic.Field(3, ge=1)

	# The https:// address a TLS-terminating proxy serves this instance on. Unset is the
	# ordinary case — one person on a laptop, listening on loopback. Setting it is what makes
	# a non-loopback bind something `serve` will agree to (docs/design.md §12.4).
	public_url: str | None = None

	# Which connection a write goes to when the command did not say (docs/design.md §13.7). The
	# connections themselves are tables rather than settings, and live in
	# `subroutine.connections`; this is the one scalar among them.
	default_connection: str = "local"

	secret_key: str | None = None
	dev_mode: bool = False
	log_level: str = "INFO"

	# Other origins a browser may reach this API from — **and act as a signed-in reader from**,
	# which is the half nobody had written down (`#804`).
	#
	# It began as an ordinary CORS list: who may call the API from a page and read the reply.
	# `#639` gave it a second job without renaming it. A write authenticated by a session cookie
	# is refused unless the page making it is one this instance serves, and this list is how an
	# operator says another origin counts as one — deliberately, because naming an origin is
	# already a statement that a browser there may act on your behalf.
	#
	# **The browser app needs no entry here**, and that is the mistake the setting invites: it is
	# served by this instance, from this instance's own address, so it was never cross-origin.
	# `docs/hosting.md` said "right until there is a web UI" for as long as there was not one.
	#
	# **`*` admits any page that calls with a bearer token, and never a signed-in browser's
	# cookie** (`SR#5129`, decision `#5097`). It gave the defence up entirely: Starlette echoed the
	# requesting origin back with `allow-credentials`, so any page anywhere could both read and
	# write as any signed-in reader who visited it. A list holding `*` is answered without
	# credentials now, and the cookie's origin check does not read it. `tests/test_api_sessions.py`
	# pins all three cases, so changing any of them is a decision rather than a tidy-up.
	cors_origins: list[str] = pydantic.Field(default_factory=list)

	default_timezone: str = pydantic.Field(default_factory=system_timezone)

	# Which account local mode acts as, when the database holds more than one (docs/design.md
	# §12.1a). Unset is the ordinary case: with a single user there is nothing to choose,
	# and with several, guessing whose to-do list is on screen is not an error that
	# announces itself.
	local_user: str | None = None

	# Installation-wide settings for how the program behaves. Each applies to every workspace:
	# none of them is overridden by a workspace or a project.
	#
	# **How many days of events the change feed keeps** (`#251`, decision `#4233`). Unset keeps
	# every one there for ever, which is decision `#1835`'s default. Set, older events move to an
	# archive that the journal, an item's history, *revised N times*, the `touched_at` filters and an
	# export all still read, and nothing is deleted - so `#473`'s assignment history, which is the
	# event log, is moved and still read rather than exempted.
	#
	# **It arrived with what enforces it**, as `#133` requires: `#187` removed it, and
	# `trash_retention_days` with it, while both were read by nothing. The trash's comes back with
	# §6.9's purge.
	events_retention_days: int | None = pydantic.Field(default=None, ge=1)

	# **Zero here hid every row and reported nothing.** Both page sizes at zero answered 200
	# with an empty list on every listing, clamped an explicit `?limit=5` to nothing, and
	# published the zeroes through `/v1/meta` without comment — an instance that reads as
	# empty rather than as misconfigured.
	default_page_size: int = pydantic.Field(default=50, ge=1)
	max_page_size: int = pydantic.Field(default=200, ge=1)

	# **Bounded here, because the bound on the argument beside it was not the same bound**
	# (`#358`). `claims.claim(minutes=…)` refuses anything outside 1 to MAX_LEASE_MINUTES by
	# name; this went through unchecked, so the path a *caller* controls was bounded and the
	# path the *operator* controls — the one that applies by default to everybody — was not.
	# Zero was the bad one: every expiry landed on the instant of the claim, so claiming
	# succeeded, printed a confirmation, and did nothing, silently, for every worker.
	claim_lease_minutes: int = pydantic.Field(
		default=DEFAULT_LEASE_MINUTES, ge=1, le=MAX_LEASE_MINUTES
	)

	# **`require_verification_to_complete` was here and is gone**, for the same reason and with
	# a sharper history: `#133` already removed it from the `software` project *template*, on
	# the argument that a template may only write a setting something reads. The installation
	# default it was written from survived that removal and nothing read it either — so the
	# rule was applied to one of the two places the value lived. §6.12's evidence gate brings
	# it back when there is a gate.

	# Bounds how deep a project, task or document tree may nest, and with it the length of a
	# materialised path and the cost of a move (docs/design.md §5.4).
	# **Bounded at 26 because `path` is `String(1024)`** (`SR#1560`'s L-1). A depth of *n* is
	# *n + 1* segments of 37 characters plus a leading separator, so 26 is 1000 and 27 is
	# 1037 — PostgreSQL raises and SQLite stores it, which is the divergence `domain/text.py`
	# exists for, in a column no caller writes directly.
	#
	# **The literal is held to `hierarchy.MAX_DEPTH` by a test**, because importing that here
	# would make `config` depend on the domain and this module deliberately imports nothing
	# from it.
	max_hierarchy_depth: int = pydantic.Field(default=10, ge=1, le=26)

	# Which implementation answers `q` (§9.4, item `#823`).
	#
	# **`like` is the default and stays the default**, so a fresh instance needs nothing and
	# behaves exactly as every instance has until now. `native` asks for the indexed
	# implementation, which exists on PostgreSQL only — on SQLite it is *not an error*, it
	# simply is not available and `like` answers instead. `GET /v1/meta` publishes which is in
	# force, which is how a caller learns it rather than discovering it from a refusal (§9.4).
	#
	# **The two find different things, not merely at different speeds**, which is why this is
	# a setting rather than a detail. `native` stems — `seeded` and `seed` agree — and matches
	# whole words plus a trailing prefix, so `curs` finds `cursor`; `like` matches any
	# substring, so it also finds `cursor` from `ursor` and `native` never will. §10.4 says
	# substring is one of the two predicates no index can serve, so that is the trade being
	# made and not something a better implementation would recover.
	search_backend: typing.Literal["like", "native"] = "like"

	# **Whether this instance may ask what has been released** (`#2222`), written as a
	# ``[releases]`` table. Off unless an operator turns it on, because asking tells whoever
	# serves the published record that an instance exists at this address.
	releases: ReleaseChecking = pydantic.Field(default_factory=ReleaseChecking)

	@classmethod
	def settings_customise_sources (
		cls,
		settings_cls: type[pydantic_settings.BaseSettings],
		init_settings: pydantic_settings.PydanticBaseSettingsSource,
		env_settings: pydantic_settings.PydanticBaseSettingsSource,
		dotenv_settings: pydantic_settings.PydanticBaseSettingsSource,
		file_secret_settings: pydantic_settings.PydanticBaseSettingsSource,
	) -> tuple[pydantic_settings.PydanticBaseSettingsSource, ...]:
		"""Order the sources: explicit arguments, environment, file, then defaults."""

		return (init_settings, _Environment(settings_cls), TomlSettingsSource(settings_cls))

	@property
	def is_sqlite (self) -> bool:
		"""Report whether the configured database is SQLite."""

		return self.database_url.startswith("sqlite")

	@property
	def sqlite_path (self) -> pathlib.Path | None:
		"""Return the SQLite file path, or ``None`` for any other backend."""

		if not self.is_sqlite:
			return None

		# **Read the way SQLAlchemy reads it, so this is the file it opens** (`#3605`). Split by
		# hand, `%` and two hex digits stayed as written where 2.1 decodes them, and a query string
		# became part of the name.
		try:
			database = sqlalchemy.engine.make_url(self.database_url).database

		# Broad on purpose, as `db.session` is: `make_url` raises several types for a URL it
		# cannot parse, and that URL names no file anything will open. What is wrong with it is
		# `create_engine`'s to say.
		except Exception:
			return None

		return pathlib.Path(database) if database else None

	def has_no_instance_yet (self) -> bool:
		"""Report whether nothing has been set up here at all (`#165`).

		**Only answerable for SQLite, and that is the honest half.** A missing file is a fact on
		disk. A PostgreSQL database that cannot be reached might be absent, asleep or behind a
		firewall, and guessing which produces confident bad advice — telling somebody to run
		``init`` over a server that is merely restarting would be worse than saying nothing.

		The distinction it buys is the one an agent could not make: "unable to open database
		file", on a path under ``$XDG_DATA_HOME`` that does not exist, is not a reachability
		problem. It is an instance nobody has created, and the remedy is one command.
		"""

		path = self.sqlite_path

		return path is not None and not path.exists()

	def require_secret_key (self) -> str:
		"""Return the signing key, refusing to run without one outside development.

		The key signs pagination cursors. It deliberately does *not* pepper stored token
		hashes (docs/design.md §7.4), so rotating it costs an in-flight page of results rather
		than every credential in the installation. Starting with a generated-per-process
		key would still break cursors on every restart, so this fails loudly instead — for an
		instance with **no** key, which is what that sentence is about. ``dev_mode`` is the
		case where breaking cursors on a restart is the smaller cost, and see
		:func:`_development_key` for what changed there and why.
		"""

		if self.secret_key:
			return self.secret_key

		if self.dev_mode:
			return _development_key()

		raise RuntimeError(
			f"No secret_key is configured. Run '{_command('init')}' to create one, set "
			"SUBROUTINE_SECRET_KEY, or put 'dev_mode = true' in config.toml for local "
			"development."
		)


def setting_sources (settings: Settings) -> dict[str, str]:
	"""Report where each setting's value came from, for ``subroutine config show``.

	Users debugging a surprising value need to know which of four places supplied it, and
	guessing is the slowest possible way to find out.
	"""

	file_data = read_config_file()
	sources: dict[str, str] = {}

	for name in type(settings).model_fields:
		given = os.environ.get(f"SUBROUTINE_{name.upper()}")

		# **What the environment leaves unsaid is not its** (`SR#5331`, L-6 of the cold review of
		# 2026-11-11): an empty default connection is dropped where settings are read, and was
		# still said here to come from the environment.
		if given is not None and not unsaid_in_the_environment(name, given):
			sources[name] = "environment"

		elif name in file_data:
			sources[name] = str(config_file_path())

		else:
			sources[name] = "default"

	return sources


def generate_secret_key () -> str:
	"""Return a fresh signing key for a new installation."""

	return secrets.token_urlsafe(32)


def store_setting (name: str, value: str) -> pathlib.Path:
	"""Record one setting in the configuration file, and return where it was written.

	Rewrites the line in place when the setting is already there, and otherwise inserts it
	*before the first table header* — because everything this program reads is a top-level
	key, and text appended after a ``[table]`` header belongs to that table, not to the
	document. Getting either wrong produces a file TOML cannot parse, after which every
	command fails, including the ``config show`` that error messages recommend.

	Comments and ordering are preserved everywhere else. A configuration file belongs to
	whoever edits it, and silently reformatting one is not a thing a program should do to a
	file it does not own.
	"""

	path = config_file_path()
	path.parent.mkdir(parents=True, exist_ok=True)

	line = f"{name} = {_toml_string(value)}"

	if not path.exists():
		write_private(
			path, f"# Subroutine configuration. See '{_command('config', 'show')}'.\n{line}\n"
		)

		return path

	lines = path.read_text(encoding="utf-8").splitlines()
	assignment = re.compile(rf"^\s*{re.escape(name)}\s*=")
	table = re.compile(r"^\s*\[")
	replaced = False

	for index, existing in enumerate(lines):
		if table.match(existing):
			# Past this point the key would belong to a table rather than the document.
			break

		if assignment.match(existing):
			lines[index] = line
			replaced = True
			break

	if not replaced:
		insert_at = next((i for i, text in enumerate(lines) if table.match(text)), len(lines))

		# **Above the blank line before the table, not below it.** Inserting at the header's own
		# index puts the setting hard against `[connections.work]` and leaves the blank line
		# separating it from the settings it belongs with — so the file reads as though the key
		# were part of the table, which is the one thing it must not look like.
		while insert_at > 0 and not lines[insert_at - 1].strip():
			insert_at -= 1

		lines.insert(insert_at, line)

	write_private(path, "\n".join(lines) + "\n")

	return path


def store_table (header: str, values: dict[str, str | bool]) -> pathlib.Path:
	"""Add a table to the configuration file, and return where it was written.

	**Appended, never inserted.** Everything this program reads as a top-level key is written
	by :func:`store_setting`, which puts it *before* the first table header for exactly this
	reason — so a table at the end of the file cannot capture one, and the two writers stay out
	of each other's way whichever order they run in.

	Comments and ordering are preserved, as they are there: a configuration file belongs to
	whoever edits it. A header that is already present is refused rather than merged, because a
	file with the same table twice means whatever TOML decides it means, and the caller is
	better placed to say what the person should do about it.

	**That last check is a backstop and not the authority.** It matches the header as this
	function would have written it, so a hand-written ``[connections."work"]`` gets past it —
	which is fine, because the caller has already asked the *parser* whether the name is taken.
	A regex over a file is a poor way to answer a question TOML can answer.
	"""

	path = config_file_path()
	path.parent.mkdir(parents=True, exist_ok=True)

	lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
	present = re.compile(rf"^\s*\[\s*{re.escape(header)}\s*\]")

	if any(present.match(existing) for existing in lines):
		raise ValueError(f"{path} already has a [{header}] table")

	if not lines:
		lines = [f"# Subroutine configuration. See '{_command('config', 'show')}'."]

	# A blank line before the header, so a table appended to a file whose last line is a
	# setting does not read as a continuation of it.
	if lines[-1].strip():
		lines.append("")

	lines.append(f"[{header}]")
	lines.extend(f"{name} = {_toml_value(values[name])}" for name in values)

	write_private(path, "\n".join(lines) + "\n")

	return path


def _toml_value (value: str | bool) -> str:
	"""Return a setting as TOML, in the form the reader of that file expects.

	Text and true-or-false, which is what anything written here is. A number would want its own
	branch and its own test, and nothing writes one yet — a rendering nothing exercises is the
	shape this codebase keeps finding wrong.

	**The boolean check comes first and has to.** ``isinstance(True, int)`` is true in Python,
	so a numeric branch above this one would quietly write ``read_only = 1``.
	"""

	if isinstance(value, bool):
		return "true" if value else "false"

	return _toml_string(value)


def _toml_string (value: str) -> str:
	"""Return a value as a TOML basic string, escaped."""

	escaped = (
		value.replace("\\", "\\\\")
		.replace('"', '\\"')
		.replace("\n", "\\n")
		.replace("\r", "\\r")
		.replace("\t", "\\t")
	)

	return f'"{escaped}"'


def write_private (path: pathlib.Path, text: str) -> None:
	"""Write a file only its owner can read, replacing the old one whole or not at all.

	``config.toml`` and ``credentials.toml`` are both written here, so both keep these rules.

	**A new file and a rename, never a truncating write** (`#3514`). Both files were opened with
	``O_TRUNC`` and then written, so a full disk, a killed process or a power cut between the two
	left one empty or cut short: every stored token gone, or the connection a token belongs to,
	at the moment somebody was adding one. Now the text goes into a new file beside the old one,
	reaches the disk, and is renamed over it, so whatever reads it next finds the whole old file
	or the whole new one. ``claude_code.write`` takes the same shape for a project's settings, in
	code of its own rather than by calling this (`#3583`). On the CIFS share this project is
	developed on, the truncating write is also the one that hangs (`#2433`).

	**Created owner-only rather than created and then tightened** (`#205`). An earlier version
	wrote the file and chmodded it afterwards, so on a fresh install the signing key existed at
	whatever the umask allowed for the window in between. ``mkstemp`` makes the new file ``0600``
	before a byte is in it, so no other account can read it, not even before the rename. The
	mode is reasserted afterwards, because some filesystems ignore the one asked for.
	``keep_private`` on the database has the same shape and no choice, because SQLite and
	Alembic create that file.

	**A symbolic link is followed, and kept.** Somebody who keeps ``config.toml`` in a dotfiles
	repository links it into place, and renaming over the link would put a plain file where it
	was: their repository would stop seeing changes, without a word. So the new file is written
	beside the file the link names, and replaces that.

	**A directory that will not take a new file gets the old write.** Being allowed to change a
	file in a directory you may not add to is rare, and refusing to save a setting there would be
	worse than saving it the way this did before.
	"""

	target = pathlib.Path(os.path.realpath(path))

	try:
		descriptor, staged = tempfile.mkstemp(
			dir=target.parent, prefix=f".{target.name}.", suffix=".new"
		)

	except PermissionError:
		_write_in_place(target, text)

		return

	try:
		with open(descriptor, "w", encoding="utf-8") as handle:
			handle.write(text)
			handle.flush()
			os.fsync(handle.fileno())

		os.replace(staged, target)

	except BaseException:
		with contextlib.suppress(OSError):
			os.unlink(staged)

		raise

	# Some filesystems - the CIFS share this project is developed on among them - do not carry
	# POSIX modes. Refusing to save over that would be worse than saving without the tightened
	# permissions, which is why this is suppressed rather than required.
	with contextlib.suppress(OSError):
		target.chmod(0o600)


def _write_in_place (path: pathlib.Path, text: str) -> None:
	"""Truncate a file and write it, for a directory that will not take a new file."""

	descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

	# **Tightened before anything is written** (`#4408`, R2-L2 of the cold review of 2026-10-04): the
	# mode above applies only when this call *created* the file, and an existing one was made
	# owner-only only after the new text was in it.
	with contextlib.suppress(OSError):
		os.fchmod(descriptor, 0o600)

	with open(descriptor, "w", encoding="utf-8") as handle:
		handle.write(text)


def keep_private (path: pathlib.Path) -> None:
	"""Make a file readable only by its owner, where the filesystem allows it.

	**The database is more sensitive than the configuration file, and had looser permissions**
	(`#175`). ``config.toml`` is written ``0600`` and ``docs/hosting.md`` reassures the reader
	about exactly that — while the database beside it, holding every task, comment and token
	hash, was created ``0644`` by whatever umask was in force, and so were the backups. On a
	shared machine that is every other account able to read the lot.

	It is also the load-bearing control here. §12.1a says there is no local password prompt
	*because* anyone who can read the file can read every row with ``sqlite3`` — which is an
	argument for the filesystem permission being right, not for it being ignored.

	Best effort and never fatal, for the reason `write_config` gives: some filesystems do not
	carry POSIX modes, and refusing to work on one would be worse than working without this.
	"""

	with contextlib.suppress(OSError):
		path.chmod(0o600)


def ensure_secret_key (settings: Settings) -> tuple[str, pathlib.Path | None]:
	"""Return the signing key, generating and storing one if there is none.

	Returns the key and where it was written, or ``None`` for the path when one already
	existed. Generating a fresh key on every start would invalidate every pagination
	cursor on every restart, which is why this is written down rather than held in memory.
	"""

	if settings.secret_key:
		return settings.secret_key, None

	key = generate_secret_key()

	return key, store_setting("secret_key", key)


class _Environment(pydantic_settings.EnvSettingsSource):
	"""The environment, where the default connection's variable set empty is unsaid - `SR#5157`.

	**An empty value overrode the file** (a bullet of L-7 of the cold review of 2026-10-17): read
	as ``default_connection = ""``, it made the local connection the default, so ``add`` wrote to
	another instance than the one ``config.toml`` names. Only this variable: an empty one is how a
	shell or a project's settings leave it unset, where another setting's empty value can mean
	something of its own.
	"""

	def __call__ (self) -> dict[str, typing.Any]:
		"""Return what the environment sets, less a default connection set to nothing."""

		said = super().__call__()

		for name in [one for one, value in said.items() if unsaid_in_the_environment(one, value)]:
			del said[name]

		return said


def unsaid_in_the_environment (name: str, value: typing.Any) -> bool:
	"""Report whether the environment's value for a setting is read as not given at all.

	**One rule for both its readers** (`SR#5331`, L-6 of the cold review of 2026-11-11): where
	settings are read, and :func:`setting_sources`, which says where each came from. Only an empty
	default connection, since `SR#5157`: set and empty, it overrode the file's.
	"""

	return name == "default_connection" and not str(value).strip()


def load_settings (**overrides: typing.Any) -> Settings:
	"""Resolve settings, with any keyword arguments taking highest precedence."""

	return Settings(**overrides)


def _command (*words: str) -> str:
	"""Return a command line acting on the instance this process acts on - `SR#5297`.

	Through :func:`subroutine.db.migrate.command`, so a remedy names the profile in force (decision
	`#5285`). **Reached late, and aliased**, because ``db.migrate`` imports this module.
	"""

	from subroutine.db import migrate as instances

	return instances.command(*words)
