"""The ``subroutine`` command.

``init`` is the only thing a new user runs before the one they actually wanted, so it
prints **one line** (docs/design.md §12.1). The workspace, the Inbox, the role assignment and the
instance identity are all created and none of them are announced: someone setting up a
to-do list has not asked about workspaces. ``--verbose`` prints the full transcript for
whoever does want it.
"""

import contextlib
import copy
import dataclasses
import datetime
import errno
import getpass
import os
import pathlib
import re
import shlex
import shutil
import socket
import sqlite3
import sys
import threading
import tomllib
import traceback
import typing
import uuid

import pydantic
import rich.text
import sqlalchemy
import sqlalchemy.engine
import sqlalchemy.exc
import sqlalchemy.orm
import typer

import subroutine
import subroutine.auth
import subroutine.claude_code
import subroutine.cli.export
import subroutine.cli.output
import subroutine.cli.personal
import subroutine.cli.topics
import subroutine.clients.base
import subroutine.clients.opening
import subroutine.config
import subroutine.connections
import subroutine.context
import subroutine.credentials
import subroutine.db.backup
import subroutine.db.migrate
import subroutine.db.session
import subroutine.db.transfer
import subroutine.db.types
import subroutine.diagnosis
import subroutine.directory
import subroutine.domain.bootstrap
import subroutine.domain.profiles
import subroutine.domain.retention
import subroutine.domain.tokens
import subroutine.errors
import subroutine.installations
import subroutine.releases
import subroutine.views

app = typer.Typer(
	name="subroutine",
	# **No `help=` here, deliberately.** An explicit help string overrides the callback's
	# docstring, and Typer then shows only its first line — which silently dropped the
	# worked examples from the one page a new user reads first, while every subcommand had
	# them (docs/design.md §12.2a). The docstring on `_default` is the help text.
	#
	# **Not** `no_args_is_help` either: the first thing this tool does unprompted should be
	# useful, so a bare `subroutine` prints today's agenda rather than a help wall.
	# `--help` is still one keystroke away for anyone who wants the wall.
	invoke_without_command=True,
	add_completion=False,
	# **No boxed traceback** (`#258`). Typer renders an unhandled exception as source with a
	# caret, which is a developer's view of a developer's problem — and it prints from inside
	# `app()`, so `main`'s handler below would otherwise report the same defect a second time
	# in a different voice. Off here, reported there, once.
	pretty_exceptions_enable=False,
	# **`subroutine help` prints this page too** (`#154`). The two used to differ, which made
	# one question have two answers; now the epilog offers `explain` as a *second* thing to
	# reach for rather than as a correction to what the reader just typed.
	# **And it names the short spelling** (`#752`, `#499`'s rule): `subr` is installed beside
	# `subroutine` and is otherwise undiscoverable — a capability nothing announces is one
	# nobody has. The epilog is the channel every reader of `--help` gets.
	epilog=(
		"Try 'subroutine explain dates' for the ideas behind the commands - how a date is "
		"written, what a number means, what the capture shorthand does. "
		"Every command here also answers to 'subr'."
	),
)

config_app = typer.Typer(help="Inspect and manage configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")

database_app = typer.Typer(help="Look after the database.", no_args_is_help=True)
app.add_typer(database_app, name="db")

token_app = typer.Typer(help="Issue credentials for agents and other machines.", no_args_is_help=True)
app.add_typer(token_app, name="token")

agent_app = typer.Typer(
	help="Set an AI agent up as a principal of its own.", no_args_is_help=True
)
app.add_typer(agent_app, name="agent")

# Separate from `token` for the same reason `login` is: a third audience rather than a third
# flag. A calendar feed is read by a program nobody here controls — Google, Apple, Outlook —
# which is why its credential travels in a URL and why `create` prints something you paste
# somewhere rather than something you export.
calendar_app = typer.Typer(
	help="Subscribe a calendar application to your work.", no_args_is_help=True
)
app.add_typer(calendar_app, name="calendar")

# Separate from `token`, because these are separate audiences and not separate flags. A token
# is for an agent or another machine; a sign-in link is for a person with a browser, and it is
# the only one of the two that anybody would hand to somebody who does not use a terminal.
login_app = typer.Typer(
	help="Let somebody sign in to the web interface.", no_args_is_help=True
)
app.add_typer(login_app, name="login")

# **No `create` here, deliberately.** Every writer makes its own parent directories, so
# `subroutine --profile scratch init` already brings a new instance into being (docs/design.md §12.5).
# A `profile create` would be a second way to do the same thing, and the two would drift.
profile_app = typer.Typer(
	help="Keep separate installations on one machine.", no_args_is_help=True
)
app.add_typer(profile_app, name="profile")

#: Soft wrapping leaves line breaking to the terminal. Rich's own wrapper breaks inside a
#: long path, which makes an unreadable mess of exactly the values a user needs to copy.
_out = subroutine.cli.output.Terminal(soft_wrap=True)
_err = subroutine.cli.output.Terminal(stderr=True, soft_wrap=True)


def _say (message: str) -> None:
	"""Print a line of ordinary output.

	Markup is off: these lines carry user data — titles, paths, project keys — and a
	square bracket in a task title should appear, not be interpreted.
	"""

	_out.print(subroutine.cli.output.plain(message), markup=False, highlight=False)


def _fail (error: subroutine.errors.SubroutineError) -> typing.NoReturn:
	"""Report a failure the way the API would, and stop.

	The same detail, the same hint **and the same per-field hints** the HTTP layer returns, so
	a problem looks the same whichever way you meet it.

	The last of those was missing until `#79`. A `FieldError` carries a hint naming the valid
	alternatives, and this printed only its message — so `subroutine list --order banana` said
	the field was unknown and never said which ones are not, which is the half a reader can
	act on. It survived because most field hints repeat their message, and the two that differ
	are exactly the two worth having.

	Nothing is printed twice. A field's message is skipped when it merely restates the detail,
	and a field's hint when it restates the overall hint or its own message — a refusal that
	says one thing three ways is read as noise, and then so is the next one.
	"""

	_printed(error)

	raise typer.Exit(code=1)


#: Where a crash report is written, under the state directory. XDG's description of
#: ``STATE_HOME`` fits it exactly — useful to keep, safe to lose — and it is per-profile with
#: everything else (§12.5), so a disposable instance's crashes do not accumulate in the real
#: one's directory.
CRASH_DIRECTORY = "crashes"

#: A token, in whatever argument it turned up in. Tokens are not supposed to be passed on a
#: command line (§7.4) and this does not make it acceptable — it makes the *report* safe when
#: somebody has done it anyway.
_TOKEN_ARGUMENT = re.compile(rf"^{subroutine.auth.TOKEN_SCHEME}_[A-Za-z0-9_.\-]+$")

#: How long a stopping server waits for requests already in flight (`#567`). Uvicorn's own
#: default is to wait for ever, which is not a default anybody would choose out loud: one
#: request blocked on a lock and the service cannot be restarted at all. Met twice on
#: 2026-08-07, when `systemctl restart` and then `stop` both hung and systemd's 90-second
#: `TimeoutStopSec` was the real answer.
#:
#: Fifteen seconds is long enough for any request this program serves — the slowest are a
#: backup and a listing, both well inside it — and short enough that a restart is a restart.
#: A graceful shutdown that cannot finish is an ungraceful one with the timeout moved
#: somewhere the operator did not choose it.
SHUTDOWN_GRACE_SECONDS = 15


def _masked_arguments () -> list[str]:
	"""Return the command line with anything secret in it replaced.

	**A crash report is a file people are asked to send**, which makes it the same hazard
	``safe_url`` exists for one surface along — and `#189` is this project's recorded instance
	of that going wrong, where verifying a document's output put real tokens into it. Two
	things reach here: a database URL carrying a password, which ``db copy --to`` takes
	routinely, and a token somebody passed as an argument.
	"""

	masked = []

	for argument in sys.argv:
		if _TOKEN_ARGUMENT.match(argument):
			masked.append(f"{subroutine.auth.TOKEN_SCHEME}_***")

		elif "://" in argument:
			masked.append(safe_url(argument))

		else:
			masked.append(argument)

	return masked


def _crash_report (exception: BaseException) -> pathlib.Path | None:
	"""Write the traceback where it can be found later, or return ``None`` if it cannot be.

	**Nothing in here may raise.** It runs because something has already gone wrong, and a
	crash handler that crashes replaces a bad message with a worse one — an unwritable state
	directory is `#255`'s exact condition, and the moment somebody most needs the sentence
	this makes possible. A report that cannot be written is a missing convenience; an
	exception thrown from the handler is a second bug on top of the first.
	"""

	try:
		directory = subroutine.config.state_home() / CRASH_DIRECTORY
		# **Owner-only, the folder and the report** (`#4408`, R2-L2 of the cold review of 2026-10-04):
		# written at the umask, a report was 0644 in a 0755 folder - and one from a database error held
		# the statement's parameters, a token's hash among them, which a service's state folder shows to
		# every account on the machine.
		directory.mkdir(mode=0o700, parents=True, exist_ok=True)

		with contextlib.suppress(OSError):
			directory.chmod(0o700)

		now = datetime.datetime.now()
		path = directory / f"crash-{now.strftime('%Y%m%d-%H%M%S-%f')}.txt"
		descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

		with open(descriptor, "w", encoding="utf-8") as report:
			report.write(
				f"subroutine {subroutine.__version__}\n"
				f"{now.isoformat(timespec='seconds')}\n"
				f"{' '.join(_masked_arguments())}\n\n"
				+ "".join(traceback.format_exception(exception))
			)

		return path

	# Broad on purpose, and the docstring above is the reason. Anything at all raised while
	# reporting a crash must end as "no file", never as a traceback about the reporter.
	except Exception:
		return None


def _report_a_defect (exception: BaseException) -> None:
	"""Say that something broke, in a sentence, and where the details went.

	§13.5's voice rule applied to the case it is hardest to apply to: the reader is somebody
	setting up a to-do list, the program has no idea what went wrong, and forty lines of
	``pathlib`` recursion answers a question they did not ask. What they can act on is that it
	is not their fault, that the details are kept, and where to send them.
	"""

	path = _crash_report(exception)

	_err.print("Something went wrong that should not have.", markup=False, highlight=False)

	if path is None:
		# No file, so the trace is the only copy there will ever be — and withholding it now
		# would leave nothing to report at all. This is the one path that prints a stack.
		_err.print(
			"The details could not be written down, so they are here instead:",
			markup=False,
			highlight=False,
		)
		_err.print(
			"".join(traceback.format_exception(exception)), markup=False, highlight=False
		)

	else:
		_err.print(f"The details are in {path}", markup=False, highlight=False)

	_err.print(
		f"Please report it at {subroutine.ISSUES_URL}, with that file attached.",
		markup=False,
		highlight=False,
	)


#: What the API calls a field, and what a terminal calls the same one.
#:
#: `#1259`. A refusal raised below the transport deliberately names no spelling in its prose
#: (`#547`), because its two readers call one thing ``workspace_id`` and ``workspace``; the
#: ``FieldError`` carries the name and **each surface renders it in its own vocabulary**. This
#: is the terminal's half of that bargain, which nothing was doing — so a person issuing a
#: credential was told to fix ``workspace_id``, which is not something anybody can type here.
#: **Keyed on the name a problem document carries, minus its location** (`#1404`). What arrives
#: may be ``workspace_id`` or ``query.workspace_id`` depending on which layer refused and what
#: else the endpoint accepts, and a terminal reader has no query string either way — so the
#: lookup and the printed name are both :func:`subroutine.errors.field_tail`'s answer.
TERMINAL_FIELD_NAMES = {"workspace_id": "workspace"}

#: What a terminal can actually do about a refusal that came back over the wire, by the field
#: and code that carry it.
#:
#: The API's own hint for an unsettled workspace offers *"use a token pinned to one"* — advice
#: for the person **receiving** a credential, arriving in front of the person issuing one. The
#: two spellings here are the ones ``context.refuse`` already gives on the personal path, so
#: the same condition gets the same answer whichever command met it.
TERMINAL_REMEDIES = {
	("workspace_id", "missing_field"): (
		"Say which - 'subroutine -w <workspace> …' for one command, or 'subroutine use "
		"<workspace>' to keep working there."
	),
}

#: The same remedy for a command that takes its workspace only from its own command line -
#: `token create`, `agent create`, `calendar create`, `user create` and `user list` (decision
#: `#3831`). `use` and a checkout's marker are no answer for those, and offering them sent
#: `#3248`'s reader round the same refusal twice, so the command is quoted back with `-w`.
NAMED_ON_THE_COMMAND_LINE = (
	"Say which - 'subroutine -w <workspace> {command} …', or '--workspace <workspace>' after it."
)


def _printed (error: subroutine.errors.SubroutineError, *, connection: str | None = None) -> None:
	"""Write a refusal to standard error, without deciding how the process ends.

	Split out from `_fail` so that `main` can report a refusal that escaped a command
	entirely: `_fail` raises `typer.Exit`, which means nothing once click's own runner has
	been left behind, and reusing it there turned a missing backup directory into a traceback
	about `typer.Exit`.

	**One seam rather than one per command** (`#1259`). Everything the CLI prints a refusal
	through arrives here — the personal path's ``fail`` is this function's caller too — so a
	translation put here covers ``token create``, ``agent create`` and whatever routes through
	a connection next, without anybody remembering.

	``connection`` says where a refusal came from, for a read that asked several and prints
	what one of them turned down beside what the others answered (`#2954`). There the
	refusal keeps its fields and leaves its own hint out, for the reason given where it does.
	"""

	hint = error.hint
	fields = []

	for field in error.errors:
		# **Matched on the name without its location, and printed the same way** (`#1404`).
		# A problem document says ``query.workspace_id`` because an HTTP caller has to know
		# which half of the request to fix; somebody at a terminal typed a command and has no
		# query string, so the location is not a thing they can act on and the name is.
		#
		# **Nothing hands this a qualified name today**, because `errors.from_problem` takes the
		# location off at the client boundary so a fan-out cannot report one mistake two ways.
		# This is what makes that decision safe to revisit: keyed on the qualified spelling,
		# every remedy below would stop matching the day it was — silently, on remote
		# connections only, costing a person the line that says which flag to retype.
		named = subroutine.errors.field_tail(field.field)
		remedy = TERMINAL_REMEDIES.get((named, field.code))

		if remedy is not None:
			hint = remedy

		if (named, field.code) == ("workspace_id", "missing_field") and _selected.command:
			hint = NAMED_ON_THE_COMMAND_LINE.format(command=_selected.command)

		spelling = TERMINAL_FIELD_NAMES.get(named, named)

		fields.append(
			field if spelling == field.field else dataclasses.replace(field, field=spelling)
		)

	# **Beside what other connections answered, the refusal's own hint is left out**
	# (`#2954`). `Program.opened` records why: beside a partial result a hint per connection
	# is noise - a dead server among three is one line, not a remedy under every listing. The
	# fields stay, because they are the question's own answer: the values a field accepts.
	#
	# **Bar a database behind this program** (`#5060`). That is not a dead server among three:
	# waiting will not end it, the remedy is one command, and without it the line named a cause
	# and left the reader to work out what to type - where the same read over that connection
	# alone said it.
	if connection is not None and not isinstance(error, subroutine.errors.SchemaMismatch):
		hint = None

	detail = error.detail if connection is None else f"{connection}: {error.detail}"

	_err.print(subroutine.cli.output.plain(detail), markup=False, highlight=False)

	if hint is not None:
		_err.print(subroutine.cli.output.plain(hint), markup=False, highlight=False)

	for field in fields:
		# A single field error whose message is already the detail — or already the hint —
		# says nothing new. `subroutine add "#tag !3"` said "A title is required." and then
		# "  title: A title is required."; a bad date printed a 200-character remedy and then
		# repeated it verbatim under `when:`, adding one word for the second copy.
		#
		# **Only when it is the only one.** With several fields, naming each is the whole
		# value of the list, however much any one of them repeats.
		#
		# **And already *in* the detail, not only equal to it** (`#3936`). A bad setting in
		# ``config.toml`` is refused as *<file> cannot be used: <why>*, with the why as its one
		# field's message, so the sentence was printed twice; the detail keeps it, since every
		# other surface prints only that.
		said = len(fields) == 1 and (field.message in error.detail or field.message == hint)

		if not said:
			_err.print(subroutine.cli.output.plain(f"  {field.field}: {field.message}"), markup=False, highlight=False)

		if field.hint is None or field.hint in (hint, field.message):
			continue

		# Indented under the field it belongs to when that was printed, so a refusal naming
		# several fields does not run their remedies together.
		_err.print(
			subroutine.cli.output.plain(f"{'  ' if said else '    '}{field.hint}"), markup=False, highlight=False
		)


def _stop (message: str, hint: str | None = None) -> typing.NoReturn:
	"""Report a failure that has no error code yet, and stop."""

	_err.print(message, markup=False, highlight=False)

	if hint is not None:
		_err.print(hint, markup=False, highlight=False)

	raise typer.Exit(code=1)


def _set_aside (engine: sqlalchemy.engine.Engine) -> list[str]:
	"""Return the schemas a stopped restore left in this database - `#4398`."""

	with engine.connect() as connection:
		return subroutine.db.migrate.set_aside_on(connection)


def _warn (message: str) -> None:
	"""Report something that went wrong without stopping.

	To standard error, so that ``--json`` and a pipe stay clean, and the command still exits
	0. A connection being unreachable is the case this exists for (docs/design.md §13.7): an agenda
	that refuses to print because one of three servers is down is worse than an agenda with a
	line saying which one.
	"""

	_err.print(message, markup=False, highlight=False)


def _refused (error: subroutine.errors.SubroutineError, connection: str) -> None:
	"""Report what one connection refused in a read that spans several, and carry on.

	Through :func:`_printed`, so the refusal says what it says everywhere else - the field it
	is about and the values that exist - rather than its first line alone, which is what a
	merged read printed until `#2954`. `#79` was the same defect on the single path. Its own
	hint is left out, as it always was here; :func:`_printed` says why.
	"""

	_printed(error, connection=connection)


def safe_url (url: str) -> str:
	"""Return a database URL with any password replaced by ``***``.

	Every path that shows a URL goes through this. The URL is the one piece of
	configuration that routinely carries a credential, and it is also the value the CLI
	tells people to check when a connection fails — so it is exactly what ends up pasted
	into a bug report. Masking the signing key while printing a PostgreSQL password beside
	it would be a strange place to draw the line.
	"""

	try:
		parsed = sqlalchemy.engine.make_url(url)

	except Exception:
		# An unparseable URL cannot be masked field by field. Rather than guess at its
		# shape with a regular expression, say nothing about its contents.
		return "(unparseable database_url)"

	return parsed.render_as_string(hide_password=True)


#: Whether this process has already named the settings nobody reads. Module state because the
#: warning belongs to the run, not to any one call — see `_settings`.
_said_unknown_settings = False


def _settings () -> subroutine.config.Settings:
	"""Resolve configuration, explaining a bad value rather than raising through it.

	Every command starts here, so every command inherits the explanation. An unreadable
	config file or a mistyped environment variable is an ordinary mistake, and it should
	read like one.

	**A setting nobody reads is said out loud, on every command** (`#175`). It goes to
	standard error, so a pipe stays clean and the exit code is untouched — this is a warning
	about the configuration, not a refusal of the work. Repeating it every time is the point:
	a typo that silently turns off the confirmation on destructive commands should be
	annoying until somebody fixes it.
	"""

	settings = _settings_or_why_not()

	if isinstance(settings, subroutine.errors.SubroutineError):
		_stop(settings.detail, settings.hint)

	return settings


def _settings_or_why_not () -> subroutine.config.Settings | subroutine.errors.ValidationError:
	"""Resolve configuration, or return why it cannot be used - `#4000`.

	:func:`_settings`'s body, with its refusal returned rather than stopped on, so ``mcp`` can
	answer every message with it.
	"""

	# Once per process, not once per call: `_settings()` is reached more than once by some
	# commands, and a warning printed twice reads as two problems.
	global _said_unknown_settings

	if not _said_unknown_settings:
		_said_unknown_settings = True

		# **A file that is not TOML names no settings, and is refused just below** (`#3936`).
		# Reading it here raised through the command as a crash; nothing saw it while the commands
		# being registered read the configuration first and swallowed what went wrong.
		try:
			unknown = subroutine.config.describe_unknown_settings()

		# **Nor does one that is not UTF-8** (`#4022`), refused just below in its own sentence.
		except (tomllib.TOMLDecodeError, subroutine.errors.SubroutineError):
			unknown = []

		for line in unknown:
			_warn(line)

	try:
		return subroutine.config.load_settings()

	except tomllib.TOMLDecodeError as error:
		return subroutine.errors.ValidationError(
			f"{subroutine.config.config_file_path()} is not valid TOML: {error}",
			hint="Fix the file, or move it aside and run "
			f"'{subroutine.db.migrate.command('init')}' to write a new one.",
		)

	# **A file that is not UTF-8 is refused where it is read** (`#4022`), and answered here as the
	# others are, so ``mcp`` says it at the handshake.
	except subroutine.errors.ValidationError as error:
		return error

	except pydantic.ValidationError as error:
		problems = "; ".join(
			f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
			for item in error.errors()
		)

		return subroutine.errors.ValidationError(
			f"A configuration value could not be used: {problems}",
			hint="Check your SUBROUTINE_* environment variables and "
			f"{subroutine.config.config_file_path()}.",
		)


def _read_past_a_setting_inside_a_connection () -> None:
	"""Say once that a setting of the instance is written inside a connection's table, and read
	past it - `SR#5166`, decision `#5097`.

	**``serve`` and ``mcp`` alone**, before they read anything, where every other command refuses
	the file: ``protected`` guards neither, and refusing would stop a served instance starting
	after an upgrade, and an agent's tools answering, over a line that protects neither.
	"""

	inside = subroutine.config.read_past_settings_inside_a_connection()

	if inside is not None:
		_warn(f"{inside.detail} {inside.hint}")


@contextlib.contextmanager
def _database (settings: subroutine.config.Settings) -> typing.Iterator[sqlalchemy.engine.Engine]:
	"""Yield an engine, turning connection failures into sentences.

	The failures here are ordinary operational ones — a server that is not running, a URL
	with a typo, a password that changed — and none of them is a bug in Subroutine. A
	traceback tells the user nothing they can act on and hides the one line that would.
	"""

	try:
		engine = subroutine.db.session.create_engine(settings.database_url)

	# **A refusal that already says what to do is reported as it stands** (`#5075`). The one
	# raised here is a driver this installation does not have, and its hint says how to install
	# it; under the sentence below it said to check a URL that was right - in `db upgrade`, the
	# command an operator runs after a reinstall that left the extra behind.
	except subroutine.errors.SubroutineError as refused:
		_fail(refused)

	except Exception as error:
		_stop(
			f"That database URL cannot be used: {error}",
			f"Check 'database_url' in '{subroutine.db.migrate.command('config', 'show')}'.",
		)

	try:
		yield engine

	except sqlalchemy.exc.OperationalError as error:
		_stop(
			f"Could not reach the database at {safe_url(settings.database_url)}: "
			f"{error.orig or error}",
			"Check that the server is running, and check 'database_url' in "
			f"'{subroutine.db.migrate.command('config', 'show')}'.",
		)

	except sqlalchemy.exc.SQLAlchemyError as error:
		_stop(
			f"The database rejected that: {error.orig if hasattr(error, 'orig') else error}",
			"If this looks like a bug rather than a bad value, please report it.",
		)

	finally:
		engine.dispose()


# Registered before `init` and `help` so that they head the command list. docs/design.md §12.2
# puts `add`, `today`, `ls`, `done`, `plan` first and says the ordering is deliberate: they
# are the whole surface a personal user needs, and Typer lists commands in registration
# order.
_show_today, _selected, _program = subroutine.cli.personal.register(
	app,
	say=_say,
	fail=_fail,
	stop=_stop,
	settings=_settings,
	console=_out,
	warn=_warn,
	refused=_refused,
	mask=safe_url,
)

# **Its own module, with the same program** (`#4053`): ``register`` above only ever shrinks.
subroutine.cli.export.register(app, _program)


def _system_username () -> str:
	"""Return who this system says is running the command, or refuse asking for ``--username``.

	**A refusal rather than a crash report** (`#3932`). ``getpass.getuser`` falls back to the
	password database, and in a container run with a user id it has no entry for, and with
	neither ``LOGNAME`` nor ``USER`` set, that raises - ``KeyError`` before Python 3.13 and
	``OSError`` from it.
	"""

	try:
		return getpass.getuser()

	except (KeyError, OSError):
		_stop(
			"This system does not say who is running this, so the first account has no name.",
			f"Name it: {subroutine.db.migrate.command('init', '--username', '<name>')}",
		)


#: The shells an account is given so that nobody can sign in as it.
NO_LOGIN_SHELLS = frozenset({"nologin", "false"})

#: Where a Linux system states the least user id it gives a person.
LOGIN_DEFS = pathlib.Path("/etc/login.defs")


def _warn_a_service_named_the_first_account (system: str, named: str) -> None:
	"""Say that the first account was named after a service rather than a person - `SR#5171`.

	**Decided in `#5097`**: on a service install ``init`` runs as the service's account, and
	without ``--username`` the first account, which administers the instance and owns its first
	workspace, is named after it - an account nobody signs in as - and nothing said so. Said
	after *Ready.*, naming both steps that make the reader what that account is: ``--superuser``
	joins no workspace and refuses ``--role`` beside it, so a role alone leaves the service the
	only account that can make others.
	"""

	if not _looks_like_a_service(system):
		return

	# **Under its profile** (`SR#5529`, L-1 of the cold review of 2026-11-30): typed as written
	# under `--profile`, the note made an administrator of the default instance instead.
	you = subroutine.db.migrate.command("user", "create", "<you>", "--superuser")
	role = subroutine.db.migrate.command("user", "add", "<you>", "--role", "admin")
	_warn(
		f"The first account, which administers this instance, is named {named}, after the "
		"system account running this, which looks like a service rather than a person. To "
		f"administer it as yourself: {you}, then {role}"
	)


def _looks_like_a_service (name: str) -> bool:
	"""Say whether a system account looks like a service's rather than a person's - `SR#5171`.

	**Any of three signals, measured**: a shell that refuses a login, ``/usr/sbin/nologin``, which
	is what the hosting guide's ``useradd`` gives the service; ``root``; or a
	user id below the least this system gives a person, which catches a service given a real
	shell - ``postgres`` has one here, at 122 against 1000. A person's own login has a shell and
	an ordinary id, so is not warned. **No ``/etc/login.defs``, as on macOS, and the id is not
	asked**: its people start at 501, and its services already have ``/usr/bin/false``. An
	account the system cannot look up is not guessed at, and neither is one on Windows, which
	has no password database: ``pwd`` is imported here, not with the module, so the program
	still imports there.
	"""

	if sys.platform == "win32":
		return False

	import pwd

	try:
		account = pwd.getpwnam(name)

	except KeyError:
		return False

	least = _least_ordinary_user_id()

	return (
		pathlib.Path(account.pw_shell).name in NO_LOGIN_SHELLS
		or account.pw_uid == 0
		or (least is not None and account.pw_uid < least)
	)


def _least_ordinary_user_id () -> int | None:
	"""Return the least user id this system gives a person, as ``/etc/login.defs`` states it, or
	``None`` where it states none."""

	try:
		written = LOGIN_DEFS.read_text(encoding="utf-8", errors="replace")

	except OSError:
		return None

	for line in written.splitlines():
		words = line.split()

		if len(words) >= 2 and words[0] == "UID_MIN" and words[1].isdigit():
			return int(words[1])

	return None


#: What `init` calls the first workspace when nobody says - and so how it tells a name somebody
#: gave from its own default, for an instance that already has one (`#3932`).
_FIRST_WORKSPACE = "Projects"


@app.command()
def init (
	username: str = typer.Option(
		"", "--username", help="Who you are. Defaults to your system username."
	),
	workspace: str = typer.Option(
		_FIRST_WORKSPACE, "--workspace", help="What to call your first workspace."
	),
	instance_name: str = typer.Option(
		"", "--instance-name", help="What to call this installation. Defaults to the hostname."
	),
	# **Accepted, and true whether or not it is given**: nothing here prompts. It was read only by
	# what took a password from the pipe (`#2923`), and an unattended install still passes it.
	non_interactive: bool = typer.Option(
		False, "--non-interactive", help="Never prompt; fail instead."
	),
	verbose: bool = typer.Option(False, "--verbose", help="Print what was created."),
) -> None:
	"""Set up Subroutine: create the database and everything a first task needs."""

	settings = _settings()

	_refuse_a_local_connection_that_is_off()

	_refuse_unusable_storage(settings)

	_warn_an_earlier_instance_is_elsewhere(settings)

	_key, written_to = subroutine.config.ensure_secret_key(settings)

	if verbose:
		_say(f"Database:   {safe_url(settings.database_url)}")

		if written_to is not None:
			_say(f"Config:     {written_to} (signing key written)")

	try:
		# **Never beside data a restore set aside** (`#4398`, decision `#4399`).
		subroutine.db.migrate.refuse_building_beside_a_set_aside(settings.database_url)
		subroutine.db.migrate.upgrade(settings.database_url)

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	except sqlalchemy.exc.SQLAlchemyError as error:
		_stop(
			f"Could not prepare the database at {safe_url(settings.database_url)}: "
			f"{getattr(error, 'orig', None) or error}",
			"Check that the server is running, and check 'database_url' in "
			f"'{subroutine.db.migrate.command('config', 'show')}'.",
		)

	if verbose:
		_say(f"Schema:     migrated to {subroutine.db.migrate.head_revision()}")

	with _database(settings) as engine:
		factory = sqlalchemy.orm.sessionmaker(bind=engine, expire_on_commit=False)

		with factory() as session:
			try:
				result = subroutine.domain.bootstrap.initialise(
					session,
					username=username or _system_username(),
					instance_name=instance_name or _default_instance_name(),
					workspace_title=workspace,
					timezone=settings.default_timezone,
				)

			except subroutine.errors.SubroutineError as error:
				session.rollback()
				_fail(error)

			session.commit()

			if verbose:
				_say(f"Instance:   {result.instance.id}")
				_say(f"User:       {result.user.username}")
				_say(f"Workspace:  {result.workspace.title} ({result.workspace.slug})")
				_say(f"Inbox:      {result.inbox.key}")

			if not result.created:
				_say("Already set up. Try: subroutine add \"something to do\"")

				# **Said rather than dropped** (`#3932`): a workspace asked for by name on an
				# instance that has its first one already was ignored without a word.
				if workspace != _FIRST_WORKSPACE:
					_say(
						f"'--workspace {workspace}' was not used, because this instance already "
						"has its first workspace. To make another: subroutine workspace create "
						"<short-name> <title>"
					)

				return

	_say('Ready. Try: subroutine add "something to do"')

	if not username:
		_warn_a_service_named_the_first_account(_system_username(), result.user.username)

	_warn_an_environment_database_is_not_recorded(settings)


@app.command()
def mcp (
	connection: str = typer.Option(
		"",
		"--connection",
		help="Which instance to work in. Defaults to the one 'subroutine connections' marks "
		"default, not the one in use.",
	),
	workspace: str = typer.Option(
		"",
		"--workspace",
		"-w",
		help="Which workspace its calls land in. Unset means say each time.",
	),
) -> None:
	"""Serve this instance to an AI agent over MCP, on stdin and stdout.

	Examples:

	  subroutine mcp

	  subroutine mcp --connection work

	  subroutine mcp --connection work --workspace metacortex

	Speaks the Model Context Protocol over stdio, so a client starts this as a child process
	rather than connecting to a port. There is nothing to expose and no listener: if the
	client is not running it, nothing is serving.

	One connection, chosen here. Unlike 'agenda', which merges every configured instance
	because a person has one day, a tool call writes somewhere - and where it writes has to
	be a decision you can see rather than one this process takes for you.

	'--workspace' is the same argument one level down, and it matters as soon as an instance
	holds two: without it every read is refused as ambiguous, and the agent has no way to
	learn a name it was never told. It is a default rather than a limit - a call naming a
	workspace still goes there, and a token pinned to one narrows it for real.
	"""

	# Imported inside the function like `serve`'s uvicorn: an MCP session is a long-lived
	# child process where an extra import costs nothing, and every other `subroutine`
	# invocation is a command line where it would.
	import subroutine.mcp.relay

	_read_past_a_setting_inside_a_connection()

	# **Answered at the handshake, as an unreadable configuration is** (`#4314`, of the cold review
	# of 2026-10-03): a command line naming two workspaces or two connections stopped here with
	# the sentence on standard error, which a plugin's client never shows.
	contradicted: subroutine.errors.SubroutineError | None = None

	# **Through the helper the other commands with a workspace of their own share** (`#3942`,
	# decision `#3831`): a ``-w`` before ``mcp`` was dropped without a word, one after it was
	# *No such option*, and given both, the option after it won. ``use`` and a checkout's marker
	# are not read here, as ever.
	try:
		named = subroutine.cli.personal.workspace_named(workspace, _selected, command="mcp")

	except subroutine.errors.SubroutineError as error:
		named, contradicted = "", error

	# **And the connection by the same rule** (`#4014`, M-12 of the cold review of 2026-09-30): a
	# ``-c`` before ``mcp`` was dropped without a word, so an agent's writes went to the default
	# instance rather than the one named. A name nothing answers to is refused at the handshake,
	# as ``--connection`` already was (`#3906`).
	try:
		chosen = subroutine.cli.personal.connection_named(connection, _selected)

	except subroutine.errors.SubroutineError as error:
		chosen, contradicted = "", contradicted or error

	# **A configuration that cannot be read is answered at the handshake** (`#4000`, NEW-1 of the
	# verification of the cold review of 2026-09-30): stopping here, as every other command does,
	# left an agent's tools absent with the one sentence on standard error, which a client does
	# not show.
	settings = _settings_or_why_not()
	refused = contradicted or (
		settings if isinstance(settings, subroutine.errors.SubroutineError) else None
	)

	subroutine.mcp.relay.run(
		sys.stdin,
		sys.stdout,
		connection=chosen or None,
		workspace=named or None,
		settings=None if isinstance(settings, subroutine.errors.SubroutineError) else settings,
		refused=refused,
	)


#: The levels uvicorn takes, in its order (`SR#5158`): written out so the refusal names them,
#: and held to uvicorn's own by a test.
LOG_LEVELS = ("critical", "error", "warning", "info", "debug", "trace")


@app.command()
def serve (
	host: str = typer.Option("", "--host", help="What to listen on. Defaults to 127.0.0.1."),
	# `0` means "whatever is configured", and printing it as the default said the program
	# listens on port zero (`#170`). `--host` has always described its default in words for
	# the same reason; this is the same treatment on the option beside it.
	port: int = typer.Option(
		0,
		"--port",
		show_default=False,
		help="Which port to listen on. Defaults to the one in 'subroutine config show'.",
	),
	insecure: bool = typer.Option(
		False,
		"--insecure",
		help="Listen beyond this machine without TLS. Say this out loud, or set public_url.",
	),
	log_level: str = typer.Option("", "--log-level", help="How much to log."),
) -> None:
	"""Serve the HTTP API.

	Examples:

	  subroutine serve

	  subroutine serve --host 0.0.0.0 --insecure

	There is no setting that turns the API on or off, deliberately: if this process is not
	running there is no socket, and a configuration key that made 'serve' refuse to start
	would be a confusing way of saying "do not run it". The control that actually controls
	anything is the bind address, and its default is loopback.
	"""

	_read_past_a_setting_inside_a_connection()
	settings = _settings()
	# Brackets are how a *URL* writes an IPv6 address, not how a socket takes one. `is_loopback`
	# strips them so `[::1]` is recognised; handing them on unstripped made uvicorn die in
	# `getaddrinfo` with `[Errno -2]` after the safety check had already approved the bind.
	where = (host.strip() or settings.host).strip("[]")
	listening = port or settings.port

	if not 1 <= listening <= 65535:
		_stop(
			f"{listening} is not a port.",
			"A port is between 1 and 65535. Leave --port off to use "
			f"{settings.port}.",
		)

	# **The flags become the settings the application is built from** (`#931`, `#927` H-4).
	# `--host` reached uvicorn and the TLS refusal and stopped there, so `create_app` was
	# handed settings still saying `127.0.0.1` on an instance bound to the world. Two things
	# read that: `Limits` turns credential-guessing limiting *off* when the bind keeps the
	# socket on one machine, and `/readyz` decides from it whether a driver error — an internal
	# hostname, a database name, a filesystem path — may go to an unauthenticated caller.
	#
	# `api/app.py` already says it reads the bind "from settings rather than from the `serve`
	# flag, so an application started by gunicorn or by a test gets the same answer as one
	# started by the CLI". That was right, and the CLI was the one caller not making it true.
	#
	# Rebound rather than passed separately so everything below — the refusals, the messages
	# and the app — reads one description of where this instance is listening.
	settings = settings.model_copy(update={"host": where, "port": listening})

	_refuse_unusable_storage(settings)
	_refuse_an_unusable_public_url(settings)
	_refuse_public_bind(settings, where, insecure=insecure)

	if _database_is_absent(settings):
		_refuse_absent_database(settings, doing=", so there would be nothing to serve")

	# **After the database, deliberately.** An instance that has never been set up has neither,
	# and a refusal about the signing key would then be a true sentence about the smaller of two
	# problems — sending somebody to write a setting when what they need is `init`. The order is
	# the one they meet things in.
	_refuse_without_a_signing_key(settings)

	# **A level uvicorn does not take is refused before anything is printed** (`SR#5158`, a bullet
	# of L-7 of the cold review of 2026-10-17): it printed the banner and then the crash report.
	# Checked where the flag and the setting meet, since either can name one.
	given = log_level.strip()
	level = (given or settings.log_level).lower()

	if level not in LOG_LEVELS:
		_stop(
			f"{given!r} is not a log level."
			if given
			else f"The log_level setting is {settings.log_level!r}, which is not a log level.",
			"A log level is critical, error, warning, info, debug or trace.",
		)

	# **Imported here rather than at the top of the module**, and measured rather than
	# assumed: FastAPI and uvicorn together cost 0.3 seconds of this program's 0.8-second
	# start, on every `subroutine add` — for one command most people never run. The `as`
	# aliases are the house style's documented exception for a nested import, because a plain
	# `import subroutine.api.app` here would bind `subroutine` as a *local* name and shadow
	# every other use of it in this function. **uvicorn needs no exception** (`#2898`): a
	# local `uvicorn` shadows nothing, so it is imported the ordinary way.
	import uvicorn

	from subroutine.api import app as api
	from subroutine.api import logs as access
	from subroutine.api import schema as schemas

	# **Before the server starts, because the filter belongs to a logger rather than to a
	# request** (`#806`). A sign-in link travels in a query string and so lands in the access
	# log — and since `#803` it can land there *unspent*, because a browser not signed in as the
	# link's account already is shown a confirmation (every signed-out one too, since `#4393`) and
	# the link is left usable. An API token somebody
	# wrongly put in `?token=` lands there too, having just been told to treat it as compromised.
	#
	# This reaches the log this process writes and no further. An operator's proxy logs the same
	# request line on its own retention; `docs/hosting.md` carries that half as advice, because
	# it is the only form we can give it in.
	access.redact_access_logs()

	# **And the server's second traceback of a failure already reported** (`SR#5335`).
	access.report_each_error_once()

	shown = f"[{where}]" if ":" in where else where

	# **What is running is read off the routes, not described here** (`#780`). This line used
	# to name the agent guide and nothing else, so an MCP server started on every `serve` and
	# said nothing — the one way into this product that needs nothing installed at the far end.
	# `api.serving()` answers what is mounted; the widths are the only thing decided here.
	# **Built before anything is announced** (`#927` H-20). Constructing the application is
	# what first opens a database, so with this below the print an instance configured for
	# PostgreSQL on a machine without the driver said `Serving on http://…` and *then* died.
	# A reader who has been told a thing is serving does not go looking for a reason it is not.
	application = api.create_app(settings=settings)

	surfaces = api.serving()
	column = max((len(surface.path) for surface in surfaces), default=0)
	bound = f"http://{shown}:{listening}"

	_refuse_a_port_in_use(where, listening)

	_say(f"Serving on {bound}")

	# **Where somebody else reaches it, when that is not where it bound** (`#793`). The lines
	# below tell an agent it needs *the address above*, and on the deployment this project
	# actually runs that address is a loopback socket behind a proxy — it reaches nobody.
	# `public_url` is what an operator has already said about this, and `_refuse_public_bind`
	# reads it a few lines up to decide whether a public bind is safe at all; this is the same
	# fact serving the same reader.
	#
	# Printed only when it differs, because a second line repeating the first is noise on the
	# commonest case — a laptop, bound to loopback, reached at loopback.
	reachable = (settings.public_url or "").rstrip("/")

	if reachable and reachable != bound:
		_say(f"Reached at {reachable}")

	for surface in surfaces:
		_say(f"  {surface.path:<{column}}  {surface.what} - {surface.note}")

	_warn_about_an_open_origin_list(settings)
	_warn_about_osc_elsewhere(settings)

	def asked () -> tuple[str, str] | None:
		"""Ask what schema the database is at, and give back what asking opened - `#5058`.

		Given back so the engine's pool starts empty, as it did before anything was asked, and
		nothing is held by a server that never starts: Python 3.13 reports that as a database
		left unclosed, measured on the tests that start one with uvicorn replaced.
		"""

		try:
			return schemas.disagreement(application)

		finally:
			api.released(application)

	_warn_about_a_schema_this_build_does_not_expect(asked)

	uvicorn.run(
		application,
		host=where,
		port=listening,
		log_level=level,
		# **The application's own lines, at the same level and in the same form** (`#2834`).
		log_config=_logging(level),
		timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS,
		# **Off, because this application already does it and does it properly** (`#931`,
		# `#927` H-5). uvicorn defaults it *on*, with `forwarded_allow_ips` falling back to
		# `127.0.0.1`, and its middleware rewrites `scope["client"]` from `X-Forwarded-For`
		# before the application sees the request. So `limits._where_from` — which reads the
		# peer, checks it against `trusted_proxies` and only then walks the header from the
		# right — was being handed a forged address as the peer, and returned it as the
		# rate-limit bucket key. A caller could pick their own bucket.
		#
		# `docs/hosting.md` states that with `trusted_proxies` empty "the header is ignored
		# entirely". That is what this makes true; uvicorn had already made it false.
		#
		# Two mechanisms for one job is this codebase's signature defect, and the one that
		# stays is the one that can see the configuration.
		proxy_headers=False,
	)


def _logging (level: str) -> dict[str, typing.Any]:
	"""Return uvicorn's own logging configuration, with this application's loggers in it - `#2834`.

	**uvicorn configures the loggers it names and no others.** Handed only a level, it left the
	application's loggers with no handler at all, so Python's last resort wrote a warning as a
	bare message and an info line not at all, whatever ``--log-level`` said. Measured under
	uvicorn's configuration on 2026-09-17, and the served instance's journal agreed: ten days
	of it held no line of the application's own. `#2224`'s note that a release check failed is
	an info line, so it would never have been written.

	**The same handler and formatter as uvicorn's lines**, so a line from here reads like one of
	them - ``WARNING:  ...`` - goes where they go, and obeys the level an operator chose for
	both. A copy, because uvicorn's dictionary is its module's own and is read again by anything
	that starts a server in the same process.
	"""

	import uvicorn.config

	configured = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
	configured["loggers"]["subroutine"] = {
		"handlers": ["default"],
		"level": level.upper(),
		"propagate": False,
	}

	return configured


def _warn_about_an_open_origin_list (settings: subroutine.config.Settings) -> None:
	"""Say out loud that this instance answers any origin, if it does — `SR#1558`.

	``cors_origins = ["*"]`` on a published instance lets a page anywhere call it with an API
	token, and since `SR#5129` never as anybody signed in: it let any page read and write as
	anybody who was signed in and visited it, and a list holding ``*`` is answered without
	credentials now. **Still said**, since an operator who wrote ``*`` may have meant a narrower
	list.

	**The reasoning was written down twice and said by nothing.** ``config.py`` measures and
	documents it in full, and ``docs/hosting.md`` gives the operator a curl one-liner to check
	what their instance answers — while ``serve`` printed nothing and ``doctor`` said nothing
	needed attention. ``db/backup.py``'s `#172`: *"the document knew and the program did not."*

	**A line rather than a refusal, and that is a decision rather than caution.**
	``_refuse_public_bind`` is the precedent for refusing, and it is about a bind that cannot be
	made safe; an open origin list is a thing an operator may have chosen, on an instance that
	is already running. Refusing it would stop a machine that starts today from starting after
	an upgrade, which is a worse failure than the one being reported. Refusing it was declined
	in decision `#5097`.
	"""

	if not settings.public_url or "*" not in settings.cors_origins:
		return

	_say(
		"  Note: cors_origins is '*', so a page on any site may call this instance with an API "
		"token, though none may act as anybody signed in."
	)

	# **And each origin named beside it, which loses its credentials too** (`SR#5342`, decided in
	# `#5285`).
	for origin in subroutine.config.without_credentials(settings.cors_origins):
		_say(f"  Note: {subroutine.config.LOST_CREDENTIALS.format(origin=origin)}")


def _warn_about_osc_elsewhere (settings: subroutine.config.Settings) -> None:
	"""Say when this server and the rest of its machine would decide OSC differently - `#4024`.

	Decision `#4098`. Each process decides for itself whether it sends OSC
	(:func:`subroutine.config.sends_osc`), and every process but this one - the terminal on the
	local connection, a stdio ``subroutine mcp``, the administrative commands - decides from
	``config.toml`` alone. This one decides from what it was started with as well: ``--host``, or a
	``SUBROUTINE_HOST`` or ``SUBROUTINE_PUBLIC_URL`` in the service's own environment. Where they
	differ, a workspace's settings page says this server sends nothing while a terminal here sends
	to the address that workspace chose, or the other way round.

	**A line rather than a refusal**, for :func:`_warn_about_an_open_origin_list`'s reason: a refusal
	would stop a machine that serves today from serving after an upgrade, for a feature that is off
	until a workspace turns it on. The one person who can close the gap reads it as it opens.
	"""

	stated = subroutine.config.read_config_file()
	fields = subroutine.config.Settings.model_fields
	picked = {
		name: stated.get(name, fields[name].default) for name in ("host", "public_url", "osc_enabled")
	}

	# **Read as every other process reads them** (`#4314`, of the cold review of 2026-10-03):
	# copied in unvalidated, ``osc_enabled = "true"`` stayed a string and ``"false"`` read as
	# true, so this warned of a disagreement nobody had. A value nothing can read is refused by
	# whatever reads it, which says so itself.
	try:
		alone = subroutine.config.Settings.model_validate({**settings.model_dump(), **picked})

	except pydantic.ValidationError:
		return

	here = subroutine.config.sends_osc(settings)

	if subroutine.config.sends_osc(alone) == here:
		return

	_say(
		f"  Warning: this server {'sends' if here else 'sends no'} OSC, and config.toml has every other "
		f"process on this machine {'send none' if here else 'send it'}. Set osc_enabled in "
		"config.toml, or put host and public_url there, so they agree."
	)


#: How long ``serve`` waits to learn what schema its database is at, before it starts regardless.
SCHEMA_ASKED_FOR_SECONDS = 5.0


def _warn_about_a_schema_this_build_does_not_expect (
	ask: typing.Callable[[], tuple[str, str] | None],
) -> None:
	"""Say as the server starts that its database is not at this build's schema - `#5058`.

	An instance in that state starts, serves what it can still read and refuses writes, by the
	decision of 2026-08-22 (`#973`). So a mistimed deploy printed exactly what a working service
	prints, and the one place that said otherwise was ``/readyz``. On 2026-10-13 a ``db upgrade``
	run without the service's environment had acted on another database and reported success,
	and ``systemctl status`` showed a service that had started normally.

	``ask`` is ``api.schema.disagreement`` over the application about to be served, so this is the
	sentence ``/readyz`` and a refused write give, about the database they give it for.

	**A line rather than a refusal**, which is that decision. **And it waits only so long**,
	because nothing else here waits on the database at all: one that is not up yet is the reason
	``/readyz`` exists (`#179`), and one whose host does not answer would otherwise keep the port
	closed for as long as the operating system goes on trying. No answer in time is left to
	``/readyz`` to say, as it always was.
	"""

	answered: list[tuple[str, str] | None] = []

	def asked () -> None:
		"""Keep what the database said, and nothing where asking it failed."""

		with contextlib.suppress(Exception):
			answered.append(ask())

	asking = threading.Thread(target=asked, daemon=True)
	asking.start()
	asking.join(SCHEMA_ASKED_FOR_SECONDS)

	if not answered or answered[0] is None:
		return

	detail, hint = answered[0]

	_say(f"  Warning: {detail[0].lower()}{detail[1:]}")
	_say(f"  {hint}")
	_say("  Until then this instance answers what it can still read and refuses every write.")


def _refuse_a_port_in_use (host: str, port: int) -> None:
	"""Refuse to serve where something is listening already - `#3911`.

	uvicorn meets a taken port only when it binds, by which time ``serve`` has said the address
	is serving and named what is on it: then came uvicorn's own error, and an exit code of its own.
	**Asked by binding and letting go**, as uvicorn binds, reusing an address a closed server left
	waiting, so only a listener is found; one that takes the port in the moment between still meets
	uvicorn's error, which is the case this cannot close.
	"""

	family = socket.AF_INET6 if ":" in host else socket.AF_INET

	with socket.socket(family, socket.SOCK_STREAM) as probe:
		probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

		try:
			probe.bind((host, port))

		except OSError as taken:
			if taken.errno == errno.EADDRINUSE:
				_stop(
					f"Port {port} is already in use, so nothing was started.",
					"Another 'subroutine serve' may be running there. Stop it, or pass --port to "
					"serve on another.",
				)

			_stop(*_not_served(host, port, taken))


def _not_served (host: str, port: int, refused: OSError) -> tuple[str, str]:
	"""Say why ``serve`` cannot bind where it was asked to, and what to pass instead - `#3999`.

	**Every refusal by name**, where only a taken port was one: ``--port 80`` as an ordinary user,
	and ``--host`` with an address this machine does not have or a name it cannot look up, were
	raised on, and ended in a crash report asking to be sent upstream.
	"""

	if isinstance(refused, socket.gaierror):
		return (
			f"{host!r} is not a name this machine can look up, so nothing was started.",
			"Pass --host with an address, such as 127.0.0.1, or 0.0.0.0 for every one this machine has.",
		)

	if refused.errno == errno.EACCES:
		return (
			f"This account may not serve on port {port}, so nothing was started.",
			"Ports below 1024 need privileges: pass --port with a number above 1023."
			if port < 1024
			else "Pass --port with another number.",
		)

	if refused.errno == errno.EADDRNOTAVAIL:
		return (
			f"This machine has no address {host}, so nothing was started.",
			"Pass --host with one of this machine's own addresses, or 0.0.0.0 for every one of them.",
		)

	return (
		f"Port {port} on {host} could not be used ({refused.strerror or refused}), so nothing was "
		"started.",
		"Pass --host and --port with an address and a port this machine can serve on.",
	)


def _refuse_public_bind (
	settings: subroutine.config.Settings, host: str, *, insecure: bool
) -> None:
	"""Refuse a non-loopback bind unless somebody has said out loud that it is intended.

	docs/design.md §12.4. Binding beyond this machine is the moment bearer tokens start crossing a
	network, and the previous posture — a note about TLS in the documentation — put the
	warning where it would not be read. One-time friction, imposed at exactly the moment the
	risk appears.

	The check passes when ``public_url`` is an ``https://`` address, which is the correct
	production setup and says a TLS-terminating proxy is in front; or when ``--insecure`` is
	passed, which is the honest way to say "this is a home LAN and I know". A *warning* was
	rejected rather than overlooked: a warning on a long-running server scrolls away in the
	first minute.
	"""

	if insecure or subroutine.config.is_loopback(host):
		return

	public = (settings.public_url or "").strip()

	if public.lower().startswith("https://"):
		return

	if public:
		_stop(
			f"Refusing to listen on {host} without TLS: public_url is set to {public!r}, "
			"which is not an https:// address.",
			"Point public_url at the https:// address your proxy serves this on, or pass "
			"--insecure if this network is genuinely trusted.",
		)

	_stop(
		f"Refusing to listen on {host} without TLS: bearer tokens sent over plain HTTP are "
		"compromised tokens.",
		"Either put a TLS-terminating proxy in front and set public_url to its https:// "
		"address, or pass --insecure if this network is genuinely trusted.",
	)


def _refuse_an_unusable_public_url (settings: subroutine.config.Settings) -> None:
	"""Refuse a ``public_url`` that is not an address at all (`#1257`).

	**Before the TLS refusal**, which reads the same value and asks a different question. That
	one wants to know whether bearer tokens are about to cross a network in the clear and is
	satisfied by the scheme, deliberately — the documentation says so in terms: *the check is
	satisfied by the https:// scheme, so this is you taking responsibility rather than the
	program verifying anything.* That is right, and it leaves *is this a URL* asked by nobody.

	Said in terms of what it will break rather than of parsing, because the value has no effect
	at the moment it is set. It is what a calendar subscription, an MCP origin and a login link
	are all built from, and each of those fails later, elsewhere, looking like a different
	problem.
	"""

	fault = subroutine.config.public_url_fault(settings.public_url or "")

	if fault is None:
		return

	_stop(
		f"public_url is set to {(settings.public_url or '').strip()!r}, and {fault}.",
		"It is what calendar subscriptions, sign-in links and the origins an agent may "
		"connect from are all built from, so it has to be the address people actually reach "
		"this on - through a proxy if there is one.",
	)


def _refuse_without_a_signing_key (settings: subroutine.config.Settings) -> None:
	"""Refuse to start with no ``secret_key``, rather than fail on the first listing (`#1254`).

	**``init`` is the only thing that writes one**, and a service whose database arrived by any
	other route never ran it — ``db copy`` into a new instance's directories, a backup restored
	into a fresh service account, a personal install promoted to a service, a container mounting
	a database beside an empty configuration directory. Every one of those skips ``init`` for the
	good reason that the database already exists.

	Nothing noticed. ``serve`` started, ``/healthz`` and ``/readyz`` were green, ``doctor`` said
	nothing needed attention, and the first *paginated* listing raised out of six endpoints — a
	``500`` with a ``RuntimeError`` in the journal, a long way from the decision that caused it,
	on an instance every check called healthy.

	Refused at startup, beside the bind and TLS refusals, which already establish that this
	program declines to start wrong rather than fail later. **Not a key generated per process**:
	:meth:`~subroutine.config.Settings.require_secret_key` argues that out, and it is right — it
	would break every cursor on every restart, silently, which is worse than refusing.

	**``dev_mode`` excuses the missing key only where it means what it says** (Simon,
	2026-09-19, `#2902`). It makes a key up per process, which costs a machine being developed on
	nothing and costs every reader of a served instance their place in a listing at each
	restart - and a ``public_url`` is the operator saying this instance has readers. So that
	combination is refused here too, naming the setting to add; with a key, ``dev_mode`` changes
	nothing, and nothing is refused.
	"""

	if settings.secret_key:
		return

	if settings.dev_mode and not (settings.public_url or "").strip():
		return

	if settings.dev_mode:
		_stop(
			"This instance has a public_url and no secret_key, and dev_mode makes one up each "
			"time it starts - so anybody paging through a listing would be refused after every "
			"restart.",
			f"Put a secret_key in {subroutine.config.config_file_path()} or set "
			"SUBROUTINE_SECRET_KEY. dev_mode can stay: it changes nothing once there is a key.",
		)

	_stop(
		"There is no secret_key here, and it signs the cursor that carries a listing from "
		"one page to the next - so this would start, pass every health check, and fail on "
		"the first listing longer than a page.",
		f"Put a secret_key in {subroutine.config.config_file_path()} or set "
		f"SUBROUTINE_SECRET_KEY. '{subroutine.db.migrate.command('init')}' "
		"writes one, and a database that arrived any other way has never had it run.",
	)


@app.command("upgrade", hidden=True)
def upgrade_moved (
	# **The options the real command has, accepted and ignored** (`#2216`). This took none,
	# so Click refused `subroutine upgrade --check` before the body ran — *"No such option:
	# --check (Possible options: --help)"* — and the redirect below, which is the entire
	# reason this command exists, was never reached. The bare spelling was signposted and the
	# useful one, which is what `#321` shipped and what every note written before `#509`'s
	# rename carries, was a parse error.
	#
	# **Still not an alias** (`#509`, Simon's). It does nothing, exactly as it did nothing
	# before; what changed is that it is reached. Doing the upgrade under this name is the
	# thing that decision refuses, because `db upgrade` used to mean the blunt migrator and
	# one spelling would mean two things depending on when somebody learned it.
	yes: bool = typer.Option(False, "--yes", hidden=True),
	check: bool = typer.Option(False, "--check", hidden=True),
) -> None:
	"""Say where this went. It is not an alias and does not upgrade anything.

	'subroutine db upgrade' is the command now.
	"""

	# **Not the alias Simon turned down** (`#509`), and the distinction is the whole reason this
	# exists: an alias would *do the upgrade* under a name whose sibling `db upgrade` used to
	# mean the blunt migrator, so one spelling would mean two things depending on when somebody
	# learned it. This refuses, which is what a removed command should do.
	#
	# **Without it the removal misdirects.** Typer offers the nearest command it can find, and
	# for `upgrade` that is `update` — so an operator migrating a database was pointed at the
	# one that edits a task. A bare removal was worse than either option on the table.
	_say(f"'subroutine upgrade' is now '{subroutine.db.migrate.command('db', 'upgrade')}'.")
	_say("")
	_say("Everything that acts on the database is under 'db'. The blunt migrator that used")
	_say("to be 'db upgrade' - no backup, no confirmation - is now 'db migrate'.")

	raise typer.Exit(2)


@app.command("help")
def help_command (context: typer.Context) -> None:
	"""Show what this can do - the same as 'subroutine --help'.

	The same answer, deliberately. This used to explain concepts while '--help' listed
	commands, so one question had two answers and the reader had to learn which was which
	before learning either. 'help' is what everybody types first, so it answers the
	commonest question; the concepts moved to 'explain', whose name says what it is for in
	a way 'help <topic>' never did.
	"""

	parent = context.parent

	_say(context.get_help() if parent is None else parent.get_help())


@app.command("explain")
def explain_topic (
	topic: str = typer.Argument("", help="A concept to explain. Omit to list them."),
) -> None:
	"""Explain a concept - refs, dates, the capture grammar, scripting.

	Examples:

	  subroutine explain

	  subroutine explain dates
	"""

	if not topic.strip():
		_say("Concepts this tool can explain:")
		_say("")

		width = max(len(item.name) for item in subroutine.cli.topics.TOPICS)

		for item in subroutine.cli.topics.TOPICS:
			_say(f"  {item.name.ljust(width)}  {item.summary}")

		_say("")
		_say("  subroutine explain dates")
		_say("  subroutine help            for the list of commands")

		return

	found = subroutine.cli.topics.find(topic)

	if found is None:
		_stop(
			f"There is nothing to say about {topic!r}.",
			f"Topics: {', '.join(subroutine.cli.topics.names())}.",
		)

	_say(found.body)


@config_app.command("show")
def config_show () -> None:
	"""Print the resolved settings and where each value came from."""

	settings = _settings()
	sources = subroutine.config.setting_sources(settings)
	fields = sorted(type(settings).model_fields)
	width = max(len(name) for name in fields)

	for name in fields:
		value = getattr(settings, name)

		# Two settings are never printed as they stand. The signing key is not shown at
		# all — whether it is set is the useful part. The database URL carries a password
		# on any networked backend, and this output is what people paste into bug reports.
		if name == "secret_key":
			value = "(set)" if value else "(not set)"

		elif name == "database_url":
			value = safe_url(str(value))

		# **A setting whose default is a *place* names the place** (`#175`). `backup_directory`
		# printed `None [default]`, which says where backups go only to somebody who already
		# knows — and the thing it does not say is the one that matters: unset means beside the
		# database, which is the arrangement this project's own hosting page opens by calling
		# "not a backup". `subroutine db upgrade` takes one automatically, so an operator who never
		# set the value has their pre-upgrade copy on the disk they are worried about.
		elif name == "backup_directory" and not value:
			value = f"(unset - beside the database, in {subroutine.db.backup.directory(settings)})"

		_say(f"{name.ljust(width)}  {value}  [{sources[name]}]")


@database_app.command("migrate")
def database_migrate () -> None:
	"""Migrate the database, with none of the ceremony.

	No backup, no confirmation and no version report. That is deliberate: this has to work
	when everything else refuses, which is what makes it the thing to reach for during a
	recovery and the wrong thing to reach for otherwise.

	Use 'subroutine db upgrade' unless you know why you are here. It runs this, after
	reporting both versions and taking a backup it has verified.
	"""

	# **Renamed by `#509`. This was `db upgrade`, and the safe procedure was a top-level
	# `upgrade`** — two commands one word apart, wildly different safety, and nothing in either
	# name saying which was which. The dangerous one sat in the namespace where a careful reader
	# would look for the safe one; the safe one sat where `upgrade` reads as *upgrade the
	# software*, which §12.4a says it must never do, so its help had to spend a paragraph
	# denying it.
	#
	# **The old spelling is gone rather than kept as an alias** (Simon, 2026-08-05): `db
	# upgrade` now means very nearly the opposite of what it meant, so an alias would answer to
	# a name whose meaning had changed underneath it. A removed command refuses; a repurposed
	# one does the other thing and says nothing.

	settings = _settings()

	_refuse_unusable_storage(settings)

	# **A database that is not there is not one to migrate** (`#394`). Alembic will happily
	# create it, run every migration into it and leave an empty instance behind — and this then
	# reported a schema head as though all was well. The empty file sits at the default path
	# and shadows the real instance for every later command run without the right
	# configuration; on this machine it absorbed four backups, each reporting a plausible size
	# and a correct schema.
	#
	# **§12.4's blunt-tool licence does not stretch to this.** It is deliberately without
	# confirmation, a backup or a version report, so that recovery works when everything else
	# refuses — that is about skipping ceremony. There is nothing to recover from a database
	# that does not exist.
	#
	# The three commands beside it already refuse this way, which is what made the silence
	# here read as house style rather than as a gap.
	if _database_is_absent(settings):
		_refuse_absent_database(settings)

	try:
		# **Nor beside data a restore set aside** (`#4398`, decision `#4399`), for the reason above:
		# building a fresh schema there is not recovery.
		subroutine.db.migrate.refuse_building_beside_a_set_aside(settings.database_url)
		subroutine.db.migrate.upgrade(settings.database_url)

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	except sqlalchemy.exc.SQLAlchemyError as error:
		_stop(
			f"Could not upgrade the database at {safe_url(settings.database_url)}: "
			f"{getattr(error, 'orig', None) or error}",
			"Check that the server is running, and check 'database_url' in "
			f"'{subroutine.db.migrate.command('config', 'show')}'.",
		)

	_say(f"Schema is at {subroutine.db.migrate.head_revision()}.")


@database_app.command("copy")
def database_copy (
	to: str = typer.Option(..., "--to", help="The database URL to copy into."),
) -> None:
	"""Copy this instance's data into another database - SQLite to PostgreSQL, or back.

	Examples:

	  subroutine db copy --to postgresql+psycopg:///subroutine

	A copy, and the original is untouched. Nothing here writes to or deletes the current
	database: when the new one looks right, point 'database_url' at it. Until then you have
	two, which is the reassurance somebody changing engines on a Tuesday evening actually
	wants.

	The target must be empty. Merging two instances is not this command, and doing it by
	accident would leave neither of them right.
	"""

	settings = _settings()

	if _database_is_absent(settings):
		_refuse_absent_database(settings)

	unusable = subroutine.db.transfer.unusable_target(to)

	if unusable is not None:
		_stop(
			unusable,
			"A URL looks like 'postgresql+psycopg:///subroutine' or "
			"'sqlite:////var/lib/subroutine/subroutine.db'.",
		)

	_say(f"Copying {safe_url(settings.database_url)}")
	_say(f"     to {safe_url(to)}")

	try:
		copied = subroutine.db.transfer.copy_into(settings.database_url, to)

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	except sqlalchemy.exc.SQLAlchemyError as error:
		_stop(
			f"Could not copy into {safe_url(to)}: {getattr(error, 'orig', None) or error}",
			"The database this instance uses is untouched. Nothing has been lost.",
		)

	_say("")

	for line in subroutine.db.transfer.summarise(copied):
		_say(line)

	_say("")
	_say(f"Copied {copied.rows:,} rows, and read them back to check.")
	_say("")
	# **Masked, as it was two lines up** (`#3936`). The line to paste printed the password in
	# full, into a terminal's scrollback and whatever logs it; the password is the one given.
	shown = safe_url(to)

	_say("Nothing has changed here yet. To start using the copy, set in config.toml:")
	_say(f'  database_url = "{shown}"')

	if shown != to:
		_say("with the password you gave where the stars are.")


@database_app.command("current")
def database_current () -> None:
	"""Report which migration the database is at."""

	settings = _settings()

	if _database_is_absent(settings):
		_say(f"There is no database at {safe_url(settings.database_url)}.")
		_say(_where_a_database_would_come_from(settings))

		return

	with _database(settings) as engine:
		current = subroutine.db.migrate.current_revision(engine)
		head = subroutine.db.migrate.head_revision()
		aside = _set_aside(engine) if current is None else []

	# **Naming what a restore set aside, never *init*** (`#4398`, decision `#4399`).
	if current is None and aside:
		told = subroutine.db.migrate.mismatch_reason(current, head, set_aside=aside)

		if told is not None:
			_say(told[0])
			_say(told[1])

		return

	if current is None:
		# **Which database, on this branch too** (`#1269`). The one four lines above names the
		# URL, says where the value came from and points at the file to set it in; this one said
		# *"This database has no schema yet. Run 'subroutine init'."* and named nothing — so an
		# operator who ran it from their own shell instead of the service's got a true sentence
		# about the wrong database, with `init` offered as the remedy. On a machine whose work is
		# on a served instance, taking that advice makes a **second** personal instance.
		#
		# **And a file that exists holding nothing is the likelier state**, not the rarer one: a
		# retired instance, a path something touched, a copy taken and emptied. The branch with
		# no file at all was the one that got the explanation.
		_say(f"There is no schema in the database at {safe_url(settings.database_url)}.")
		_say(_where_a_database_would_come_from(settings))

		return

	_say(f"Schema is at {current}." if current == head else f"Schema is at {current}; newest is {head}.")


def _schema_now (settings: subroutine.config.Settings) -> str:
	"""Report which migration the database is at, for a message written after a failure.

	Never raises. It is called on the way out of a failed upgrade, and a second failure while
	trying to describe the first one would replace the sentence somebody needs with a traceback
	about our own reporting.
	"""

	try:
		with _database(settings) as engine:
			return subroutine.db.migrate.current_revision(engine) or "no schema at all"

	except Exception:
		return "a revision that could not be read"


@app.command("doctor")
def doctor () -> None:
	"""Say whether this machine's installation is coherent, and change nothing.

	Examples:

	  subroutine doctor

	What is running and where it came from, which configuration it is reading, what each
	connection answers, and when a backup was last taken. One command because getting it wrong
	is nearly always the same mistake: running something without the environment the service
	uses, which acts on a different database and looks exactly like success.

	It exits non-zero if anything needs attention, so it can be the last line of an update
	script rather than something a person reads and forgets.

	It talks to the instances you have configured and to nothing else. Whether a newer release
	exists is a different question, asked with 'subroutine db upgrade --check'.
	"""

	# **Read past, so it is named among the findings** (`SR#5166`) rather than refused before any.
	subroutine.config.read_past_settings_inside_a_connection()
	findings = subroutine.diagnosis.examine(_settings())
	width = max(len(finding.area) for finding in findings)

	for finding in findings:
		line = f"  {finding.area.ljust(width)}  {finding.detail}"

		# **Colour marks the exception and never carries the meaning** (decision `#102`). A
		# failing line says so in a word as well, because a reader piping this into a log, or
		# one who cannot distinguish red, has to get the same answer.
		if finding.ok:
			_say(line)

		else:
			_out.print(
				rich.text.Text(f"{line}  - needs attention", style="red"),
				markup=False,
				highlight=False,
			)

	_say("")
	_say(f"  {subroutine.diagnosis.verdict(findings)}")

	# **The adjacent question, named rather than answered** (`#1635`). This command's own
	# docstring already says it talks to the configured instances and to nothing else, so
	# *is a newer release out* is deliberately not one of the findings above — and a reader
	# who has just been told their installation is coherent is exactly the one asking it.
	#
	# **Free, because naming is not asking** (§12.4a). `doctor` is run by update scripts, so
	# an outbound call here would need its own flag; a signpost needs nothing.
	subroutine.cli.personal.suggest(
		subroutine.db.migrate.command("db", "upgrade", "--check"), "whether a newer release exists"
	)

	if any(not finding.ok for finding in findings):
		raise typer.Exit(1)


@database_app.command("upgrade")
def upgrade (
	yes: bool = typer.Option(False, "--yes", help="Do not ask, even if protected."),
	check: bool = typer.Option(
		False, "--check", help="Ask whether a newer release exists, and change nothing."
	),
) -> None:
	"""Bring the database up to the schema this version needs, backing it up first.

	Examples:

	  subroutine db upgrade

	  subroutine db upgrade --check

	This does not install anything, and will not try to. Update Subroutine itself with
	whatever you installed it with - pip, pipx, uv, your package manager, a new container -
	and then run this to bring the database along.

	'--check' asks whether a newer release exists and whether it changes the database schema,
	which is the part worth knowing in advance: it is the difference between planning a short
	outage and meeting one halfway through an install. It touches nothing.

	Nothing else here ever reaches the network. Subroutine does not check for updates unless
	you tell it to: this command's '--check', or 'check = true' under '\\[releases]' in a served
	instance's configuration, which then asks once a day while somebody signed in is using it.
	With neither, it makes no outbound request at all.
	"""

	if check:
		_report_the_newest_release()

		return

	settings = _settings()

	if _database_is_absent(settings):
		_refuse_absent_database(settings)

	_refuse_unusable_storage(settings)

	with _database(settings) as engine:
		current = subroutine.db.migrate.current_revision(engine)

	expected = subroutine.db.migrate.head_revision()

	# **Both numbers, before anything happens and whatever the answer turns out to be.** They
	# are step 1 of decision `#97`, and they are what the whole conversation is about: one
	# says what the software wants and the other what it has got.
	#
	# **And the program's own version, because the two schema numbers cannot tell "the code
	# moved and the schema did not" from "nothing moved at all"** — `#343`. Both print
	# "Nothing to do.", and on 2026-08-03 the served instance was upgraded, was not, and said
	# what a successful upgrade says. It is the number an operator can compare against what
	# they thought they installed, and this command already knows it.
	running = subroutine.installations.program()

	_say(f"Subroutine {running} expects schema {expected}.")
	_say(
		f"The database is at {current}."
		if current is not None
		else "The database has no schema recorded."
	)

	if subroutine.installations.ordered(running) is None:
		# `ordered` declines anything that is not three plain numbers, which is exactly the
		# shape of a build made from a checkout — and that is when `pip install --upgrade`
		# compares the installed copy as *newer* than the index and declines, silently. The
		# rule is not restated here: two spellings of "is this a release" is how the reach and
		# the write set came apart in `#413`.
		_say(
			f"{running} is a development build rather than a release, so upgrading from a "
			f"package index may have declined to replace it - it can compare as newer than "
			f"anything published."
		)

	if current == expected:
		_say("Nothing to do.")

		return

	if current is None:
		with _database(settings) as engine:
			aside = _set_aside(engine)

		# **Not *init* over data a restore set aside** (`#4398`, decision `#4399`).
		if aside:
			told = subroutine.db.migrate.mismatch_reason(current, expected, set_aside=aside)

			if told is not None:
				_stop(*told)

		_stop(
			"There is no Subroutine schema in that database.",
			f"Run '{subroutine.db.migrate.command('init')}' to set it up.",
		)

	if not subroutine.db.migrate.knows_revision(current):
		# **Ahead, not behind, and there is no way back.** Migrating cannot produce a revision
		# this build has never seen, so "run the upgrade" would be a confident instruction to
		# do nothing. `db restore` refuses a newer backup for the same reason (§12.6).
		_stop(
			f"That database is newer than this software: it is at {current}, which this "
			f"version has never heard of.",
			"Update Subroutine rather than the database - there is no downgrade. Whatever "
			"installed it is what upgrades it.",
		)

	_confirm_destructive(settings, "About to upgrade the database of", yes=yes)

	# **Back up before touching anything, always.** `take` verifies the copy where it landed
	# rather than where it was aimed (§12.6b) — size, and the schema head read back out — so
	# "backed up" here means a file somebody could actually restore, not a write that returned.
	with _database(settings) as engine:
		try:
			written = subroutine.db.backup.take(
				engine, settings, taken_for=subroutine.db.backup.BEFORE_UPGRADE
			)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	_say(f"Backed up to {written.path} ({written.size_bytes:,} bytes).")
	_say_if_still_marked(written)
	_say_if_only_newer_tools_read_it(written)

	# **Say what the rule is, because an operator cannot otherwise find out** (`#1676`, `#1712`).
	# This used to say that nothing removed the copy and that every upgrade left one, which was
	# true and was not a bound: a leak per upgrade fills a volume shared by several instances,
	# and reports itself as the database refusing writes rather than as anything to do with
	# backups.
	#
	# **The copy now bounds itself and only itself.** `take` reads the kind it was given and
	# prunes rollback points against `backup_keep_upgrades` — never routine backups, which stay
	# the operator's to remove. That door is deliberately shut: passing a plain `keep` here
	# would have deleted `catalogue(settings)[keep:]`, so somebody keeping thirty nightly copies
	# would lose twenty-seven of them *as a side effect of upgrading*.
	#
	# **Two short lines rather than one long one**, because `_say` prints through a console
	# that wraps at the terminal's width — so a single sentence lands differently on every
	# machine and `docs/hosting.md`'s quoted transcript could not be true of all of them.
	_say(f"The newest {settings.backup_keep_upgrades} of these are kept, and older ones go.")
	_say("Your routine backups are untouched by that; only an upgrade's own copies count.")

	# Named, not counted, for the reason `db backup` gives: an upgrade is often run from a
	# package manager's hook, and its log is the only record there will be of what stopped
	# existing. Nothing is printed when nothing went, which is every upgrade until the fourth.
	for gone in written.removed:
		_say(f"Deleted {gone.path}, an older rollback point.")

	try:
		subroutine.db.migrate.upgrade(settings.database_url)

	# **A migration's refusal, with where it stopped and where the backup is** (`SR#5155`), as
	# `init` and `db migrate` say it, where it reached the crash report.
	except subroutine.errors.SubroutineError as error:
		_stop(
			error.detail,
			f"{error.hint} What was there before the upgrade is at {written.path} - "
			f"'{_restore_command(written.path)}' puts it back.",
		)

	except sqlalchemy.exc.SQLAlchemyError as error:
		# **Say where it stopped, never "the database is unchanged".** Alembic runs each
		# migration in its own transaction, so a failure part-way along a chain of three leaves
		# the first two applied and committed — and an upgrade spanning several releases is
		# exactly when this fires. Read the revision back and report it; the one thing that is
		# certainly true is where the backup is.
		_stop(
			f"The upgrade failed: {getattr(error, 'orig', None) or error}",
			f"It stopped at {_schema_now(settings)}. What was there before the upgrade is at "
			f"{written.path} - '{_restore_command(written.path)}' puts it back.",
		)

	# **Read it back rather than assuming.** A migration that reports success and leaves the
	# schema somewhere unexpected is exactly the state somebody needs to be told about, and
	# `alembic upgrade head` is not the only thing that could have written here.
	with _database(settings) as engine:
		landed = subroutine.db.migrate.current_revision(engine)

	if landed != expected:
		_stop(
			f"The upgrade ran but the database is at {landed}, not {expected}.",
			f"'{_restore_command(written.path)}' puts back what was there before.",
		)

	_say(f"Upgraded from {current} to {landed}.")


def _instance_label () -> str:
	"""Name the instance a command is about to act on, for output that must be unambiguous.

	Every destructive command says this before doing anything (docs/design.md §12.5). The isolation
	between instances is invisible, which is what makes it safe to use and what makes it
	dangerous to trust silently.
	"""

	active = subroutine.config.profile()

	return "the default instance" if active is None else f"instance '{active}'"


def _confirm_destructive (
	settings: subroutine.config.Settings, action: str, *, yes: bool
) -> None:
	"""Name the target, and require agreement before damaging a protected instance.

	Protection is a property of the instance rather than of the command, because the thing
	worth protecting is a particular database and a flag on the command only protects whoever
	remembers to type it.
	"""

	_say(f"{action} {_instance_label()}, at {safe_url(settings.database_url)}.")

	if not settings.protected or yes:
		return

	# Asked of `personal`, where a closed input is no terminal rather than a crash (`SR#5187`).
	if not subroutine.cli.personal.at_a_terminal():
		_stop(
			f"{_instance_label().capitalize()} is marked protected and this is not an "
			f"interactive terminal.",
			"Pass --yes if you are certain, or unset 'protected' in its config.toml.",
		)

	if not typer.confirm("This instance is marked protected. Go on?"):
		_stop("Nothing was changed.")


@database_app.command("backup")
def database_backup (
	# `0` means "prune nothing", and printing it as the default put `[default: 0]` directly
	# beneath "delete all but this many of the newest backups" — which reads as *delete every
	# backup you have*, on the one command somebody runs because they are worried about losing
	# data (`#170`). The guard found this; the clean-room review did not.
	keep: int = typer.Option(
		0,
		"--keep",
		show_default=False,
		help=(
			"Afterwards, delete all but this many of the newest routine backups. "
			"Copies taken before an upgrade or a restore are not counted. "
			"Nothing is deleted unless you ask."
		),
	),
) -> None:
	"""Take a datetime-stamped copy of the database.

	The copy records the schema it was taken on, so a restore can tell whether this version
	is able to read it.
	"""

	settings = _settings()

	if _database_is_absent(settings):
		_refuse_absent_database(settings)

	with _database(settings) as engine:
		try:
			written = subroutine.db.backup.take(
				engine,
				settings,
				taken_for=subroutine.db.backup.ROUTINE,
				keep=keep if keep > 0 else None,
			)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	_say(f"Backed up {_instance_label()} to {written.path}")
	_say(f"{written.size_bytes:,} bytes, schema {written.schema_head}.")
	_say_if_still_marked(written)
	_say_if_only_newer_tools_read_it(written)

	# **Says what it copied, because a hollow backup passed every check there was** (`#395`).
	# Size and schema were both correct for four backups of an empty instance — an empty
	# database is a valid one — and the sentence gave an operator nothing to be suspicious of.
	# A count is the one fact that distinguishes them.
	_say(_what_it_held(written))

	# Named, not counted. This is recommended for a timer, and the timer's log is the only
	# record there will ever be of which backups stopped existing.
	for gone in written.removed:
		_say(f"Deleted {gone.path} to keep {keep}.")

	# **Said on every take while it is there** (`#4281`): the timer's log is where somebody looks.
	for schema in written.left_out:
		_say(
			f"Left out schema {schema}, set aside by a restore that did not finish - it is not in "
			f"this backup. '{subroutine.db.migrate.command('doctor')}' says what to do about it."
		)


def _say_if_still_marked (written: subroutine.db.backup.Backup) -> None:
	"""Say that a good copy stays marked unfinished, when its marker would not come away - `#4409`.

	**Kept marked is the safe direction** (decision `#4302`), so the take succeeded; but the copy is
	then listed and pruned by nothing, and *Backed up* alone described a backup no listing shows.
	"""

	if written.still_marked is None:
		return

	_warn(
		f"The copy is whole, but stays marked unfinished, so nothing lists or prunes it: its marker "
		f"could not be removed ({written.still_marked}). To count it: {written.marker_removal}"
	)


def _say_if_only_newer_tools_read_it (written: subroutine.db.backup.Backup) -> None:
	"""Say that only tools newer than the server can read a copy just taken - `#5333`.

	**Taken all the same** (decided in `#5285`): a backup somebody can restore into a newer server
	is worth more than none, and the warning says what makes the next one restorable here.
	"""

	if written.tools_ahead is None:
		return

	_warn(subroutine.db.backup.newer_tools_warning(written.tools_ahead))


def _say_unfinished (stopped: list[subroutine.db.backup.Unfinished]) -> None:
	"""Name each copy marked unfinished, with the command that removes it - `#4409`.

	**Listed apart, and never counted.** None is a backup anything has proved, and nothing removes
	one by itself, so this and ``doctor`` are where an operator learns one is there.
	"""

	if not stopped:
		return

	now = subroutine.db.types.utcnow()

	_say("Marked unfinished, so not counted as backups:")

	for marked in stopped:
		_say(f"  {marked.name}, which {marked.state(now)}")

		if marked.may_be_running(now):
			_say(f"    If no backup is, remove it and its marker: {marked.removal}")

		else:
			_say(f"    Remove it and its marker: {marked.removal}")


def _taken_for_cell (backup: subroutine.db.backup.Backup) -> str:
	"""Say what a copy was taken for, in the words an operator would use.

	**Unrecorded is said as unrecorded, never as routine** — even though retention treats the
	two the same. Every copy on every disk predates this, so rendering them as *routine* would
	describe a directory of accumulated pre-upgrade copies as a directory of deliberate
	backups, which is the one thing somebody looking at an unexplained pile needs told apart.
	"""

	if backup.taken_for is None:
		return "purpose not recorded"

	return subroutine.db.backup.TAKEN_FOR_WORDS[backup.taken_for]


def _what_it_held (written: subroutine.db.backup.Backup) -> str:
	"""Say how much work the backup contains, in the terms somebody would recognise it by.

	**An empty instance is stated rather than left to be inferred from four zeroes.** Somebody
	reading a backup line is looking for a reason to stop worrying, so the one case worth
	spending a whole sentence on is the case where they should not.
	"""

	held = written.holdings

	if not held:
		return "  Could not count what it holds; check the copy before relying on it."

	missing = _uncounted(held)

	if missing:
		return f"  {_partly_counted(held, missing)}, so check the copy before relying on it."

	if not any(held.values()):
		return (
			"  It holds nothing - no workspaces, no projects, no tasks and no documents. "
			"That is a backup of an empty instance, not of your work."
		)

	return "  " + ", ".join(
		f"{count:,} {name}{'' if count == 1 else 's'}"
		for name, count in held.items()
		if count
	) + "."


def _uncounted (held: dict[str, int]) -> list[str]:
	"""Return the kinds of work a backup's record has no count for, in the order they are counted.

	**A kind left out is one whose count failed** (`#3937`): each is counted on its own, so one
	table that cannot be read no longer loses the others, and what is missing is said rather than
	left to read as none.
	"""

	return [name for name in subroutine.db.backup.COUNTED if name not in held]


def _partly_counted (held: dict[str, int], missing: list[str]) -> str:
	"""Say what a backup held where some kinds of work could not be counted.

	**Every count is shown, a zero included**, where a whole count leaves its zeroes out: beside a
	kind that could not be counted, *none* is a finding rather than a tidy omission.
	"""

	counted = ", ".join(
		f"{count:,} {name}{'' if count == 1 else 's'}" for name, count in held.items()
	)
	plural = [f"{name}s" for name in missing]
	named = plural[0] if len(plural) == 1 else f"{', '.join(plural[:-1])} and {plural[-1]}"

	return f"{counted}; its {named} could not be counted"


def _holdings_cell (backup: subroutine.db.backup.Backup) -> str:
	"""Say what one backup in a listing holds, in one line under it — item `#432`.

	**The surface an operator actually reads on the day they need one**, and the one `#395` did
	not change. It made ``db backup`` say what it had copied; the listing beside it went on
	reporting a size and a schema head, both of which are *correct* for a backup of an empty
	instance — so four hollow copies sat at the top of the list, newest first, with nothing in
	the line to be suspicious of. Restoring "the latest backup" got an empty database.

	**Three states, and the third is why this is not a boolean.** Not recorded is not the same
	as empty: every backup taken before the counts were written beside them has no record, and
	saying those hold nothing would be the same false confidence pointing the other way.
	"""

	held = backup.holdings

	if held is None:
		return (
			"Holdings not recorded - taken before this was written down. Check it before "
			"relying on it."
		)

	# **An empty record is a count that failed, not an empty instance** (`#3937`): an instance
	# with nothing in it is four zeroes. Read as *holds nothing*, it was the false confidence the
	# three states exist to prevent.
	if not held:
		return "Holdings could not be counted when it was taken. Check it before relying on it."

	missing = _uncounted(held)

	if missing:
		return f"{_partly_counted(held, missing)}. Check it before relying on it."

	if not any(held.values()):
		return "Holds nothing: an empty instance, not your work."

	return ", ".join(
		f"{count:,} {name}{'' if count == 1 else 's'}"
		for name, count in held.items()
		if count
	)


@database_app.command("archive")
def database_archive () -> None:
	"""Move events older than events_retention_days out of the change feed, into the archive.

	Nothing is deleted. The journal, each item's history and an export still read the events
	that move; a client resuming the change feed from before them is told the last event that
	moved, and carries on after it. Only a run of old events moves, so an old one numbered after a
	newer one waits for it, and the newest event always stays. A served instance does this itself
	once a day while it is in use, so this is for one that is not served, or for a timer.
	"""

	settings = _settings()
	days = settings.events_retention_days

	# **Said rather than done, with the setting named** (`#251`): with no floor every event stays
	# in the feed, which is the default and not a fault.
	if days is None:
		_say(
			"No events_retention_days is set, so every event stays in the change feed. Set it to "
			"move older ones to the archive."
		)

		return

	if _database_is_absent(settings):
		_refuse_absent_database(settings)

	with _database(settings) as engine:
		try:
			now = subroutine.db.types.utcnow()
			factory = subroutine.db.session.create_session_factory(engine)
			archived = subroutine.domain.retention.run(factory, days=days, now=now)

			# **Why nothing moved, where old events wait behind newer ones** (`#4442`, R2-D10 of the cold
			# review of 2026-10-04): it said nothing was older than the floor, about an instance holding
			# old events that only wait their turn.
			with factory() as session:
				held = (
					0
					if archived.moved
					else subroutine.domain.retention.held_back(session, days=days, now=now)
				)

		except sqlalchemy.exc.SQLAlchemyError as failure:
			_fail(
				subroutine.errors.ServiceUnavailable(
					f"The events could not be moved: {getattr(failure, 'orig', None) or failure}"
				)
			)

	if not archived.moved and held:
		_say(
			f"{_counted(held, 'event')} older than {_counted(days, 'day')} in {_instance_label()} "
			f"{subroutine.domain.retention.held_behind(held)}. Nothing moved."
		)

		return

	if not archived.moved:
		_say(
			f"Nothing in {_instance_label()} is older than {_counted(days, 'day')}, so nothing moved."
		)

		return

	_say(
		f"Moved {_counted(archived.moved, 'event')} older than {_counted(days, 'day')} from "
		f"{_instance_label()}'s change feed to its archive."
	)


def _counted (count: int, name: str) -> str:
	"""Return a count and its noun, singular for one: *1 day*, *30 days* - `#4299`."""

	return f"{count:,} {name}{'' if count == 1 else 's'}"


@database_app.command("backups")
def database_backups () -> None:
	"""List the backups this instance has, newest first."""

	settings = _settings()
	found = subroutine.db.backup.catalogue(settings)
	stopped = subroutine.db.backup.unfinished(settings)

	if not found:
		_say(
			f"No backups of {_instance_label()} yet. "
			f"Run '{subroutine.db.migrate.command('db', 'backup')}'."
		)
		_say_unfinished(stopped)

		return

	_say(f"Backups of {_instance_label()}, in {subroutine.db.backup.directory(settings)}:")

	# **The engine is shown only when the list holds more than one of them** — §12.2a's rule
	# that a column saying the same thing on every row says nothing. It earns its place here
	# exactly when it matters: a directory holding both kinds is where somebody picks the
	# wrong row, which was `#172`. When they are all the same, no wrong row exists to pick.
	engines = {subroutine.db.backup.engine_in(backup.path) for backup in found}

	# **Why each copy is here, shown whenever they are not all routine** (`#1712`). §12.2a's
	# rule that a uniform column says nothing applies to the ordinary case and not to this one:
	# a directory where every copy is routine needs no column, and a directory where every copy
	# is *unrecorded* needs one badly — those are the pre-upgrade copies that accumulated before
	# any of this existed, and dropping the column would let them describe themselves as
	# deliberate backups. It is also the sentence that explains why retention is not clearing
	# them: nothing knows what they are, so they are kept.
	purposes = any(
		backup.taken_for != subroutine.db.backup.ROUTINE for backup in found
	)

	for backup in found:
		when = backup.taken_at.strftime("%Y-%m-%d %H:%M UTC")
		kind = f"  {subroutine.db.backup.engine_in(backup.path)}" if len(engines) > 1 else ""
		why = f"  {_taken_for_cell(backup)}" if purposes else ""

		_say(
			f"  {backup.name}  {when}  {backup.size_bytes:,} bytes  "
			f"schema {backup.schema_head}{why}{kind}"
		)
		_say(f"    {_holdings_cell(backup)}")

	_say_unfinished(stopped)


@database_app.command("restore")
def database_restore (
	source: str = typer.Argument(..., help="The backup file to put back."),
	recover: bool = typer.Option(
		False, "--recover", help="This instance's own data, coming back. Keeps its identity."
	),
	as_clone: bool = typer.Option(
		False, "--as-clone", help="A copy standing up as a separate instance. New identity."
	),
	yes: bool = typer.Option(False, "--yes", help="Do not ask, even if protected."),
	safety_backup: bool = typer.Option(
		True,
		"--safety-backup/--no-safety-backup",
		help="Back up what is about to be replaced. Failing to is reported, never fatal.",
	),
	force: bool = typer.Option(
		False, "--force", help="Restore even though something else is using the database."
	),
) -> None:
	"""Put a backup back, replacing this instance's database.

	Restoring is two different operations and this will not guess which. --recover is your
	own data returning: the instance keeps its identity, because agents and configuration
	files already refer to it. --as-clone is a copy becoming a separate instance: it gets a
	new identity, because two live instances may not claim the same one.

	Stop the service first. Restoring underneath a running one does not reach it: it goes on
	writing to the file that was replaced, and its next checkpoint can corrupt the restored
	one. This refuses when it can see another connection, and --force overrides that.
	"""

	if recover == as_clone:
		_stop(
			"Say which kind of restore this is: --recover for this instance's own data "
			"coming back, or --as-clone for a copy becoming a separate instance.",
			"They differ in whether the instance keeps its identity, and guessing wrong is "
			"not visible until an agent's cached knowledge disagrees with reality.",
		)

	settings = _settings()
	path = pathlib.Path(source).expanduser()

	if not path.is_file():
		candidate = subroutine.db.backup.directory(settings) / source

		if not candidate.is_file():
			_stop(
				f"No backup at {path}.",
				f"Run '{subroutine.db.migrate.command('db', 'backups')}' to see what "
				"this instance has.",
			)

		path = candidate

	# Before anything is destroyed, and before the operator is asked to agree to anything:
	# refuse a copy marked unfinished, first and before anything is read from it (`#4409`), a
	# database something else is using (`#171`), a backup taken from the other engine (`#172`),
	# a database still holding what a stopped restore set aside (`#4398`), a ``pg_restore``
	# newer than the server (`#5280`), a backup this version cannot read, and, for a recovery,
	# another instance's backup (`SR#5308`). All seven are knowable while the current database
	# is still intact,
	# and being asked to confirm a destructive act that is then refused teaches an operator to
	# stop reading the question.
	replacing = False

	try:
		subroutine.db.backup.check_finished(path)

		with _database(settings) as engine:
			if not force:
				subroutine.db.backup.check_unused(engine)

			subroutine.db.backup.check_engine(engine, path)
			subroutine.db.backup.check_tools(engine, path)
			subroutine.db.backup.check_nothing_set_aside(engine)

			if recover:
				replacing = subroutine.db.backup.check_same_instance(engine, path)

		head = subroutine.db.backup.check_restorable(path)

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	_confirm_destructive(settings, "About to replace the database of", yes=yes)

	# **Whether to upgrade what is restored, asked before anything is replaced and done once it is**
	# (`SR#5330`, L-3 of the cold review of 2026-11-11; `SR#5153`, decision `#5097`, M-16). Asked
	# after the restore, an empty pipe passed the check that something could answer, and the
	# question then ended in *Aborted.*, the database restored and behind its schema. A blank line
	# still takes the default, as at a terminal.
	newest = subroutine.db.migrate.head_revision()
	upgrading = False

	if head != newest:
		_say(f"That backup is on schema {head}; this version is at {newest}.")
		upgrading = yes or subroutine.cli.personal.confirmed(UPGRADE_THE_RESTORED, default=True)

	if safety_backup and not _nothing_to_save(settings):
		_safety_copy(settings, yes=yes)

	with _database(settings) as engine:
		try:
			subroutine.db.backup.restore(engine, path, as_clone=as_clone, force=force, said=_warn)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	_say(f"Restored {path.name} into {_instance_label()}.")

	if as_clone:
		_say("This is now a separate instance: new identity, and the stored context cleared.")

	# **Over an instance `init` had just made** (`SR#5518`, decision `#5515`): its identity is gone,
	# so a context stored against it names a workspace and project nothing holds now.
	if replacing:
		subroutine.db.backup.forget_the_stored_context()
		_say(
			"It takes the backup's identity in place of the one init made here, and the stored "
			"context is cleared."
		)

	if upgrading:
		# Restored, and the upgrade of what was restored refused (`SR#5155`): said, not crashed.
		try:
			subroutine.db.migrate.upgrade(settings.database_url)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

		_say(f"Schema is at {subroutine.db.migrate.head_revision()}.")


#: The question ``db restore`` asks before it restores a backup on an older schema, whose answer it
#: acts on once the backup is restored (`SR#5153`, `SR#5330`).
UPGRADE_THE_RESTORED = "Upgrade it once it is restored?"


@profile_app.command("list")
def profile_list () -> None:
	"""Show every installation on this machine."""

	names = subroutine.config.profile_names()

	_say("default   (no --profile)")

	for name in names:
		_say(f"{name}")

	if not names:
		_say("")
		_say("Only the default. 'subroutine --profile <name> init' makes another.")


@profile_app.command("destroy")
def profile_destroy (
	name: str = typer.Argument(..., help="The instance to remove."),
	confirm: str = typer.Option(
		"", "--confirm", help="The name again, to show you mean this one."
	),
	yes: bool = typer.Option(False, "--yes", help="Do not ask, even if protected."),
) -> None:
	"""Delete a separate installation and everything in it.

	The default instance cannot be removed this way: it has no name to pass, which is the
	point. Disposable instances are meant to be thrown away, and the one holding real work
	should not be reachable by a command whose whole purpose is deletion.
	"""

	try:
		wanted = subroutine.config.check_profile_name(name)

	except ValueError as error:
		_stop(str(error))

	if wanted not in subroutine.config.profile_names():
		_stop(
			f"There is no instance called '{wanted}'.",
			"Run 'subroutine profile list' to see what exists.",
		)

	if confirm != wanted:
		_stop(
			f"Pass --confirm {wanted} as well, to show which instance you mean.",
			"Everything in it is deleted, including its backups.",
		)

	if _profile_is_protected(wanted) and not yes:
		if not subroutine.cli.personal.at_a_terminal():
			_stop(
				f"Instance '{wanted}' is marked protected and this is not an interactive "
				f"terminal.",
				"Pass --yes if you are certain.",
			)

		if not typer.confirm(f"Instance '{wanted}' is marked protected. Delete it anyway?"):
			_stop("Nothing was changed.")

	for directory in subroutine.config.profile_directories(wanted):
		if directory.is_dir():
			shutil.rmtree(directory)
			_say(f"Removed {directory}")

	_say(f"Instance '{wanted}' is gone.")


def _profile_is_protected (name: str) -> bool:
	"""Report whether another instance has marked itself protected.

	Reads that instance's own configuration by standing in it briefly, so the answer comes
	from the same resolution chain every other setting uses rather than a second reader that
	could disagree with it.
	"""

	was = subroutine.config.profile()

	try:
		subroutine.config.use_profile(name)

		return _settings().protected

	finally:
		subroutine.config.use_profile(was)


def _shaped_by_profile (
	profile: str,
	*,
	project: list[str] | None,
	write: list[str] | None,
	scope: list[str] | None,
	workspace: str,
	for_an_agent: bool = False,
) -> subroutine.domain.profiles.Shape:
	"""Turn what was typed into the arguments a credential is issued with — item ``#372``.

	**One helper for both commands**, because ``token create`` and ``agent create`` are two
	ways of taking the same decision and a profile that behaved differently between them would
	be the divergence this codebase keeps meeting. The tidying of whitespace happens here too,
	so the two cannot part company over whether ``--project ' SR'`` names a project.

	No profile means exactly what it meant before profiles existed: whatever was typed, and no
	narrowing that nobody asked for.
	"""

	projects = [item.strip() for item in (project or []) if item.strip()]
	writes = [item.strip() for item in (write or []) if item.strip()]
	scopes = [item.strip() for item in (scope or []) if item.strip()]
	chosen = profile.strip()

	if not chosen:
		return subroutine.domain.profiles.Shape(
			scopes=scopes, projects=projects or None, writes=writes or None
		)

	try:
		return subroutine.domain.profiles.expand(
			# **Only an agent's profiles named to ``agent create``** (`SR#5324`).
			subroutine.domain.profiles.named(chosen, for_an_agent=for_an_agent),
			projects=projects,
			writes=writes,
			scopes=scopes,
			workspace=workspace.strip() or None,
		)

	except subroutine.errors.SubroutineError as error:
		_fail(error)


def _named_on_the_command_line (own: str, command: str) -> str:
	"""Return the workspace the command line names for ``command``, or refuse by name.

	Decision ``#3831``, through the helper all eight commands share, with the refusal sent
	out the ordinary way so it is printed wherever the command runs.
	"""

	try:
		return subroutine.cli.personal.workspace_named(own, _selected, command=command)

	except subroutine.errors.SubroutineError as error:
		_fail(error)


@token_app.command("create")
def token_create (
	title: str = typer.Option("", "--title", help="What this credential is for."),
	username: str = typer.Option(
		"",
		"--username",
		help="Issue for somebody who already has an account, by the name 'user list' shows.",
	),
	service_account: str = typer.Option(
		"",
		"--service-account",
		help="Issue for a machine identity of this name, creating it if needed.",
	),
	workspace: str = typer.Option(
		"", "--workspace", "-w", help="Pin the token to one workspace. Unset means all of them."
	),
	scope: list[str] = typer.Option(
		None, "--scope", help="Narrow the token to these permissions. Repeatable."
	),
	project: list[str] = typer.Option(
		None,
		"--project",
		help="Restrict it to this project and everything under it. Repeatable.",
	),
	write: list[str] = typer.Option(
		None,
		"--write",
		help="Only let it change things in this project. Must be one it can reach.",
	),
	profile: str = typer.Option(
		"", "--profile", help=subroutine.domain.profiles.catalogue_help()
	),
	expires: str = typer.Option(
		"", "--expires", help="Stop it working after this day, e.g. 2026-09-01 or now+30d."
	),
	store: str = typer.Option(
		"", "--store", help="Also write it to credentials.toml under this connection name."
	),
) -> None:
	"""Issue a token, and print it once.

	Examples:

	  subroutine token create --title "My laptop"

	  subroutine token create --username keanu --title "Keanu's laptop"

	  subroutine token create --service-account claude --scope task:read --scope task:write

	  subroutine token create --service-account claude --workspace metacortex --project web

	  subroutine token create --title "MetaCortex, this month" --expires now+30d

	Named on its own it is yours. '--username' issues for somebody who already has an
	account; '--service-account' issues for a machine identity and creates one if there is
	none. They are separate flags because they are separate decisions: naming a person under
	'--service-account' is refused rather than quietly handing out their credential.

	Neither will issue for an account that could not use it. A deactivated account is turned
	down here, rather than given a token that fails the first time it is presented.

	'--expires' names a whole day and the credential works through the end of it, the same
	reading a deadline gets. A token that stopped at midnight starting the day somebody
	named is the kind of surprise that arrives at the worst moment.

	The secret is readable exactly once, here. Nothing recovers it afterwards, including
	this program: what is stored is a hash. It is never passed as an argument to anything,
	because that would put it in 'ps' output and shell history.

	'--scope' and '--project' narrow different things and are both worth saying for an agent.
	A scope decides which *verbs* the credential carries; a project decides which *items* it
	can reach at all, and it brings everything underneath that project with it. Giving an
	agent one project and nothing else is what makes it a bounded worker rather than a
	trusted one.

	'--profile' names a scenario instead, and expands into exactly those flags: 'worker' for
	an agent that owns one project, 'collaborator' to read several and write one, 'observer'
	to report on work and change nothing, 'colleague' for a second person in one workspace.
	It refuses a combination that means two things at once rather than picking one.

	'--store' is opt-in rather than the default, and that is a deliberate choice. Writing a
	narrow token into credentials.toml under the local connection would silently narrow your
	own CLI to whatever the agent was given - a token that quietly takes authority away is
	worse than one you have to paste somewhere.

	With '--service-account' it is stored as that connection's agent instead, which is the one
	case where the paragraph above does not apply: an agent's token is resolved only by a
	process an agent started, so it narrows nothing of yours.
	"""

	workspace = _named_on_the_command_line(workspace, "token create")
	shaped = _shaped_by_profile(
		profile, project=project, write=write, scope=scope, workspace=workspace
	)

	# Checked *before* anything is issued, so a credential is never minted and then
	# stranded. `store` reads the existing file (which refuses unparseable TOML) and writes
	# a new one; both can fail, and doing that after the commit left a live token whose
	# secret had never been shown and cannot be recovered — only a hash is kept (§7.4).
	target = store.strip()

	if target:
		# **A name a connection could have, before anything is minted** (`#3907`). ``My Laptop``
		# was written as ``[My Laptop]``, which no TOML reader accepts, so every command after it
		# failed; and ``Work`` as ``[Work]``, which no connection reads. A capital is lower-cased,
		# as everywhere a connection is named.
		try:
			target = subroutine.connections.check_name(target)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

		_refuse_unusable_credentials_file(target)

	with _administering() as client:
		try:
			minted = client.issue_token(
				title=title.strip() or None,
				username=username.strip() or None,
				service_account=service_account.strip() or None,
				workspace=workspace.strip() or None,
				scopes=shaped.scopes,
				projects=shaped.projects,
				writes=shaped.writes,
				expires=expires.strip() or None,
			)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

		# **The day it stops, as `token list` will say it** (`SR#4564`): in the zone this account
		# reads days in, asked only where there is a day to say.
		until = None if minted.expires_at is None else _reading(client).day(minted.expires_at)

	secret = minted.token

	# Printed before it is stored. If the write fails now, the secret is at least on screen.
	if minted.account_created:
		_say(
			f"Created service account {minted.username}, with the "
			f"{subroutine.domain.tokens.SERVICE_ACCOUNT_ROLE} role."
		)

	# **What it may do, in every surface's words** (`SR#4564`, decision `#4527`). This said the
	# projects and nothing else, so a credential pinned to a workspace, narrowed to some
	# permissions, writing in one project or stopping on a day was described by what it reached.
	_say(f"This credential may do {subroutine.views.narrowing(minted, until=until)}.")

	# **And the subtree, because it is the part nobody would guess.** A restriction to `SR` also
	# reaches `SR/WEB` and everything under it (§7.4), which is what makes it usable on a tree
	# deeper than one level and is not visible in what was typed.
	if subroutine.views.reach(minted):
		_say("Each of its projects includes anything filed underneath it.")

	_say("")
	_say(secret)
	_say("")
	_say("That is the only time it is shown. Store it now.")

	if target:
		# **Which slot follows what was asked for, not a second flag.** A credential issued
		# for a machine identity is an agent's by construction, so deriving it here means the
		# two cannot be given inconsistently — and `agent create` reaches the same rule.
		for_an_agent = bool(service_account.strip())

		try:
			written = subroutine.credentials.store(target, secret, agent=for_an_agent)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

		if for_an_agent:
			_say(f"Written to {written} as the agent on connection {target!r}.")

		else:
			_say(f"Written to {written} for connection {target!r}.")

	else:
		_say(
			# **The variable a client reads for this instance** (`#3910`): a bare one belongs to its
			# default connection, which on a machine with a list of its own is not this instance.
			# **And the whole of the rule** (`#4028`, L-8 (4) of the cold review of 2026-09-30):
			# ``credentials.variable_for`` turns what is not a letter or a digit into ``_`` as well, so
			# ``my-work`` is ``..._MY_WORK``, and a reader given half the rule wrote a name no shell exports.
			f"Give it to a client as {subroutine.credentials.DEFAULT_VARIABLE}_<CONNECTION>, the "
			f"client's name for this instance in capitals, with anything that is not a letter or a "
			f"digit as an underscore, or add it to {subroutine.credentials.credentials_file_path()}."
		)


def _there (connection: subroutine.connections.Connection, *words: str) -> str:
	"""Return a command that acts where this one just did, run later and from anywhere here.

	**Naming the profile and the connection both** (`SR#5963`, L-5 of the cold review of
	2026-12-23). One remedy named the connection (`#4028`) and another the profile (`SR#5529`), and
	each left out the other: ``token revoke`` for a credential made with ``-c work`` asked this
	machine's own list, which had none by that prefix, and left it working. **Wherever there is more
	than one connection**, this machine's own included, since which one a bare command reaches is
	settled by the context, the directory and the default when it is run, and not by where this ran.
	"""

	several = subroutine.connections.roster(_settings()).qualifies

	return subroutine.db.migrate.command(*(["-c", connection.name] if several else []), *words)


def _resetting (connection: subroutine.connections.Connection, prefix: str) -> str:
	"""Return the command that resets a calendar, as its connection is reached - `#4028`."""

	return f"  {_there(connection, 'calendar', 'reset', prefix)}"


@token_app.command("list")
def token_list () -> None:
	"""Show the credentials this instance has issued.

	Examples:

	  subroutine token list

	Prefixes, never secrets. Only a hash is stored, so there is nothing here to leak - and
	the prefix is what 'token revoke' takes, which is the point of printing it.

	Each credential says what it can reach and when it was last used, so "which of these can
	write?" and "is this one still in use?" are answerable here rather than by reading the
	database. A credential narrowed to nothing in particular says so in one word.
	"""

	with _administering() as client:
		try:
			listed = client.tokens()

			# One call, and the only thing it is for: a pin is stored as an id and a listing
			# that printed one would be sending its reader to look something up. The workspaces
			# a connection reaches come back with both, so this is a lookup rather than a query.
			places = {
				workspace.id: workspace.slug for workspace in client.identity().workspaces
			}
			reading = _reading(client)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	if not listed:
		_say("No credentials have been issued.")
		_say("  subroutine token create --title \"My laptop\"")

		return

	width = max(len(row.prefix) for row in listed)

	for row in listed:
		_say(
			f"  {row.prefix.ljust(width)}  {row.username}  {row.title}  "
			f"{_credential_state(row, reading)}"
		)
		_say(f"  {' ' * width}  {_credential_reach(row, places, reading)}")

	_say_the_zone(reading)


class Reading(typing.NamedTuple):
	"""The zone this surface shows days in, and whether it had to be assumed.

	**The administrative commands are where decision `#1088` runs out of chain.** A moment
	renders in the reader's zone and the reader's means the account's per §6.5 — but §12.4
	requires these commands to work against a local database when the service will not start,
	and the credential listing itself is not about a workspace. So the fallback is this
	machine's zone, and it is **said out loud** rather than guessed silently, which is Simon's
	decision of 2026-08-22.
	"""

	timezone: str
	assumed: bool

	#: Who is reading, where the instance said - so a listing can name whose each row is only where
	#: it is not the reader's own (`SR#4566`).
	reader: str | None = None

	def day (self, instant: datetime.datetime) -> str:
		"""Render one stored moment as the day it fell on where this reader is."""

		return subroutine.views.moment_day(instant, self.timezone)


def _reading (client: subroutine.clients.base.Client) -> Reading:
	"""Return the zone this connection's account reads days in, or this machine's.

	Asks ``/v1/me`` rather than ``/v1/meta``: the question here is about the *principal* and
	is not scoped to a workspace, so the per-workspace answer beside it would be resolved
	through whichever workspace happened to be first.

	**A failure is an assumption rather than a refusal.** These commands exist to work when
	other things do not, so an instance that cannot answer must not stop somebody reading
	their own credential list — it changes which zone a date is shown in, which the caller is
	then told.
	"""

	try:
		me = client.me()

	except subroutine.errors.SubroutineError:
		me = None

	said = None if me is None else me.reader_timezone
	reader = None if me is None else me.user.username

	if said is not None:
		return Reading(said, assumed=False, reader=reader)

	return Reading(subroutine.config.system_timezone(), assumed=True, reader=reader)


def _say_the_zone (reading: Reading) -> None:
	"""Name the zone days were shown in, where it was this machine's rather than an account's.

	**Once, rather than on every cell.** §12.2a's rule that a mark saying the same thing on
	every row says nothing applies here exactly: a listing can carry nine dates, and suffixing
	each with the same zone name would bury the rows it is about.
	"""

	if not reading.assumed:
		return

	_say("")
	_say(
		f"  Days above are this machine's ({reading.timezone}). This instance did not say "
		"which zone your account reads in."
	)


def _credential_reach (
	token: subroutine.views.Token, places: dict[uuid.UUID, str], reading: Reading
) -> str:
	"""Say what a credential can reach, and when it was last used.

	**"Which of my tokens can write?" had no answer** (`#175`). The listing showed a prefix, an
	owner, a title and an expiry, and every fact that decides what a leaked credential could
	*do* was absent — which is the question somebody is asking at the moment they read this.

	An empty `scopes` means no narrowing rather than no permission (§12.1a), and that reversal
	is exactly the kind of thing nobody should have to remember while working out whether to
	revoke something. It is spelled out.
	"""

	# **Every surface's words** (`SR#4564`, decision `#4527`), without the expiry, which the line
	# above says. A pin it could not name was left out, which described the credential as reaching
	# every workspace its owner does.
	#
	# A credential issued and never presented is the interesting case here — it is either
	# unused or was pasted somewhere that has not run yet — so it is stated rather than left
	# as a blank the reader has to interpret.
	used = (
		"never used"
		if token.last_used_at is None
		else f"last used {reading.day(token.last_used_at)}"
	)

	return f"{subroutine.views.narrowing(token, places=places)} · {used}"


def _credential_state (token: subroutine.views.Token, reading: Reading) -> str:
	"""Say whether a credential still works, and until when.

	**Reported rather than left to be worked out from two nullable columns.** A listing whose
	reader has to compare `expires_at` against the clock is one where somebody eventually
	reads a dead credential as live, on the day they are checking whether it is.
	"""

	if token.revoked_at is not None:
		return f"revoked {reading.day(token.revoked_at)}"

	if token.expires_at is None:
		return "no expiry"

	if token.expires_at <= subroutine.db.types.utcnow():
		return f"expired {reading.day(token.expires_at)}"

	return f"until {reading.day(token.expires_at)}"


@agent_app.command("create")
def agent_create (
	name: str = typer.Argument("", help="What to call the agent, e.g. 'claude'."),
	project: list[str] = typer.Option(
		None,
		"--project",
		help="Restrict it to this project and everything under it. Repeatable.",
	),
	write: list[str] = typer.Option(
		None,
		"--write",
		help="Only let it change things in this project. Must be one it can reach.",
	),
	workspace: str = typer.Option(
		"",
		"--workspace",
		"-w",
		help="Which workspace it joins - its home. Does not pin its credential; '--pin' does.",
	),
	pin: bool = typer.Option(
		False, "--pin", help="Pin its credential to that workspace, so it reaches no other."
	),
	scope: list[str] = typer.Option(
		None, "--scope", help="Narrow it to these permissions. Repeatable."
	),
	profile: str = typer.Option(
		"", "--profile", help=subroutine.domain.profiles.catalogue_help(for_an_agent=True)
	),
	expires: str = typer.Option(
		"", "--expires", help="Stop it working after this day, e.g. 2026-09-01 or now+30d."
	),
	title: str = typer.Option("", "--title", help="What this credential is for."),
	store: bool = typer.Option(
		False, "--store", help="Record it on this machine as this connection's agent."
	),
	here: bool = typer.Option(
		False,
		"--here",
		help="Give it to the Claude Code sessions started in this directory - their shell, and "
		"the 'subroutine' plugin's tools - and print nothing secret.",
	),
) -> None:
	"""Give an agent an identity of its own, and say how to hand it over.

	Examples:

	  subroutine agent create web --workspace metacortex --here

	  subroutine agent create claude --profile worker --project web

	  subroutine agent create web --profile collaborator --project web --project ops --write web

	  subroutine agent create claude --profile observer --expires now+30d

	  subroutine agent create web --workspace metacortex --project web

	This is 'user create', 'user add' and 'token create' as one act, because they are one
	decision: an account with no membership authenticates and can do nothing, which reads as a
	broken token rather than as a missing role.

	Handing the token over is half the work. An agent that can run shell commands reaches this
	instance two ways - through the tools its editor wired up, and by running 'subroutine'
	itself - and those resolve credentials separately. Give the token only to the editor and the
	agent is itself over the tools and *you* in its shell, which is worse than plainly acting as
	you: half its work is correctly attributed, so a spot check finds its name and concludes the
	setup worked.

	'--here' covers both halves for one project, where the 'subroutine' plugin runs the tools.
	Run it in the directory Claude Code is opened in: it writes the credential into that
	directory's .claude/settings.local.json, under this connection's variable, makes the
	repository ignore that file, and prints nothing secret - so an agent can run it for you
	without ever seeing the credential. A session started there afterwards acts as the agent,
	in its tools too: where this connection is not the machine's default, it is named there as
	the project's own, as SUBROUTINE_DEFAULT_CONNECTION.
	Under 'subroutine-remote' it covers the shell only: that plugin's tools present its one
	token in every project, until the directory is switched to the 'subroutine' plugin, which
	it says how to do.

	'--store' covers both halves for every agent on this machine instead. It records the
	credential beside yours rather than in place of it, and 'subroutine' then acts as the agent
	in a process the agent started and as you everywhere else - including in 'git' hooks, which
	are the highest-volume writer here.

	'--workspace' is where it joins, its home: on an instance with several workspaces, the one it
	works in. It does not pin the credential, so the agent reaches whatever it is later added to;
	'--pin' pins it to its home. Without '--workspace' it joins the workspace its projects are in,
	or your only one.

	'--profile' says what the agent is *for*, and expands into the flags below it. 'worker'
	owns one project; 'collaborator' reads several and writes one of them; 'observer' reports
	and changes nothing. A combination that means two things at once is refused rather than
	resolved - '--profile observer --write web' is not a narrower observer.

	The credential is checked by being presented, not by being described: what it can actually
	do is read back from the instance before this command claims anything.

	It says whom the agent answers to, which is whoever ran it. When that is another agent, it
	prints the one command that hands the new one to the person that agent answers to, which
	only a person who may make accounts can run.
	"""

	workspace = _named_on_the_command_line(workspace, "agent create")

	# **Not a profile for an agent, refused before anything is issued** (`SR#5119`,
	# decision `#5097`).
	try:
		subroutine.domain.profiles.refuse_for_an_agent(profile.strip())

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	shaped = _shaped_by_profile(
		profile,
		project=project,
		write=write,
		scope=scope,
		workspace=workspace,
		for_an_agent=True,
	)
	wanted = name.strip()

	if not wanted:
		_stop(
			"Say what to call the agent.",
			"For example: subroutine agent create claude --project web",
		)

	# **Two hand-overs are two decisions** (`#3286`). The machine's agent and one directory's
	# are different names on the record, so a credential given to both would leave which one
	# acted a guess.
	# **A pin is to the home, so it needs the home named** (`#4561`): the instance would otherwise
	# choose the home, and this cannot say beforehand which one it would pin to.
	if pin and not workspace.strip():
		_stop(
			"'--pin' pins it to the workspace '--workspace' names, so it needs one.",
			"For example: subroutine agent create claude --workspace metacortex --pin",
		)

	if store and here:
		_stop(
			"'--store' and '--here' hand the credential to two different places.",
			"'--store' gives it to every agent on this machine, and '--here' to the Claude Code "
			"sessions started in this directory. Choose one.",
		)

	# Checked *before* anything is issued, for the reason `token create` records: a credential
	# minted and then stranded by an unparseable file is a live token whose secret can never be
	# recovered.
	if store:
		_refuse_unusable_credentials_file(wanted)

	handover: subroutine.claude_code.Handover | None = None
	machine: str | None = None

	if here:
		try:
			handover = subroutine.claude_code.prepare(pathlib.Path.cwd())

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	with _administering() as client:
		try:
			# **Who this machine acts as *now*, asked before anything is minted.** It is the
			# comparison the closing sentence needs, and asking afterwards would report the
			# same thing while being one step further from the truth.
			operator = client.me()

			# **The ignore rule goes in before the credential exists** (Simon, 2026-09-23), and
			# comes out again where the instance refuses to make one (`SR#5966`).
			if handover is not None:
				# **Which instance the project's tools fall back to, settled before minting**
				# (`#4772`), for the reason everything here is: a refusal after the mint
				# strands a live credential.
				machine = subroutine.connections.machine_default(_settings())

			with _ignoring_first(handover):
				minted = client.issue_token(
					service_account=wanted,
					title=title.strip() or f"{wanted} agent",
					workspace=(workspace.strip() or None) if pin else None,
					home=workspace.strip() or None,
					scopes=shaped.scopes,
					projects=shaped.projects,
					writes=shaped.writes,
					expires=expires.strip() or None,
				)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

		connection = client.connection
		presented = _presented(client, minted.token)

	variable = subroutine.credentials.variable_for(connection.name)

	if minted.account_created:
		_say(
			f"Created service account {minted.username}, with the "
			f"{subroutine.domain.tokens.SERVICE_ACCOUNT_ROLE} role."
		)

	# **Printed before it is stored**, which is `token create`'s rule and matters more here: if
	# the write fails now, the secret is at least on screen and can be put somewhere by hand.
	# **'--here' prints it only when its own write fails** (Simon, 2026-09-23), because the point
	# of that flag is that the secret never passes through whoever ran it - an agent included.
	if handover is None:
		_shown_once(minted.token)

	written: pathlib.Path | None = None

	if store:
		try:
			written = subroutine.credentials.store(
				connection.name, minted.token, agent=True
			)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	placed: subroutine.claude_code.Written | None = None

	if handover is not None:
		try:
			placed = subroutine.claude_code.write(
				handover,
				variable,
				minted.token,
				connection=None if connection.name == machine else connection.name,
			)

		# **Whatever stopped it** (`#3585`). Only a failure of the disk was caught, so any other -
		# the settings' own text, say - left a live credential that was recorded nowhere and shown
		# to nobody.
		except Exception as error:
			_shown_once(minted.token)
			_stop(
				f"The credential could not be written to {handover.settings}: "
				f"{getattr(error, 'strerror', None) or error}.",
				f"Put it in that file by hand as {variable}, as docs/connecting.md shows, or "
				f"stop it working with '{_there(connection, 'token', 'revoke', minted.prefix)}'.",
			)

	if presented is not None:
		_say("")
		_say(f"Checked, by presenting it: {_what_the_credential_can_do(presented)}")
		_say_whom_it_answers_to(connection, presented.user)

	# **The sentence that stops this looking finished when it is not.** Until the credential is
	# recorded, the agent's shell keeps resolving whatever the command line resolves — normally
	# the operator's own, which on this machine is the *unbounded* one. Naming who that is makes
	# the gap concrete rather than theoretical.
	#
	# **Short lines rather than long ones**, because `_say` wraps at the terminal's width and a
	# sentence that lands differently on every machine cannot be quoted in documentation.
	#
	# **And the variable is named, not described** (`#3286`). The page's example was copied in
	# place of its rule, and a name that is not the connection's is ignored without a word - so
	# the one place that knows the name says it. **For this machine**, because it is this
	# machine's name for the connection: an administrator minting on the server for somebody
	# else would otherwise hand over the server's name for it, typically `local`.
	_say("")

	if placed is not None:
		if placed.private:
			# **Of this machine and no further** (`#3701`): a folder that syncs its files elsewhere
			# copies this one with the rest, and the mode it has here cannot see that happen.
			_say(
				f"Written to {placed.path} as {variable}, readable only by your account on this "
				"machine."
			)

		else:
			# **With what to do instead** (`#3701`, Simon's decision of 2026-09-27: warn, and
			# redesign nothing). A drive that does not keep file permissions - a network share
			# mounted with fixed modes - leaves the token readable by anybody who can read the
			# directory, and nothing here can put that right. A checkout on a local disk can, and
			# so can one agent for the whole machine.
			_say(
				f"Written to {placed.path} as {variable}, but this drive does not keep file "
				f"permissions, so anybody who can read {placed.path.parent.parent} can read the token."
			)
			_say(
				"To keep it to your account, run this in a checkout on a local disk, or use --store "
				"instead of --here if one agent is enough for this machine."
			)

		if placed.replaced is not None:
			_say(
				f"It replaces credential {placed.replaced}…, which works until "
				f"'{_there(connection, 'token', 'revoke', placed.replaced)}'."
			)

		# **The instance named beside the credential, and why** (`#4772`, decision `#4774`). The
		# 'subroutine' plugin's tools follow the default, so a credential for another instance
		# reached the shell alone; and a name an earlier run left would keep them on an instance
		# this credential is not for.
		naming = subroutine.config.DEFAULT_CONNECTION_VARIABLE

		if placed.named is not None:
			_say(
				f"It names {placed.named!r} there as this project's connection too, as {naming}"
				+ (f", in place of {placed.named_before!r}" if placed.named_before else "")
				+ f", since this machine's default is {machine!r}."
			)

		elif placed.named_before is not None and placed.named_before.lower() != connection.name:
			_say(
				f"It took out {naming}, which named {placed.named_before!r}, so this project's tools "
				f"now reach {connection.name!r}, this machine's default."
			)

		# **Before anything else, and why** (`#3310`, measured on `#3309`). Claude Code can hand a
		# running session's shell the new file straight away while its tools keep the credential
		# they started with, so a session already open is two names at once until it reloads -
		# whether this ran inside that session or in a terminal beside it.
		_say("Reload the window, or start a new Claude Code session there, before anything else:")
		_say(
			f"one already open may act as {minted.username} in its shell and as before in its tools."
		)
		# **Which tools that reaches is the plugin's to say** (`#3407`, measured on hpz2g9). The
		# 'subroutine' plugin starts a process, which inherits the file; 'subroutine-remote'
		# starts none, and its editor presents the plugin's one token in every project. So the
		# shell is promised and the tools are promised only where they can follow.
		#
		# **And where they cannot, the switch is named rather than made** (`#3454`, measured on
		# hpz2g4). Claude Code's own commands move one directory to the 'subroutine' plugin, and
		# with '--scope local' they install nothing, so updating stays once per machine. Nothing
		# here writes those settings: whether the plugin is installed is not ours to see, and
		# switching 'subroutine-remote' off without it would leave the project with no tools.
		#
		# **And this connection is the one they reach** (`#3585`, then `#4772`). A plugin naming
		# none binds the default (`#276`), which the line above names where this connection is not
		# this machine's: until it did, the tools went on as before there, and this said so.
		_say(
			f"Then 'subroutine whoami' names {minted.username}, and 'subroutine_whoami' does too"
		)
		_say("where the 'subroutine' plugin runs the tools. Where 'subroutine-remote' runs")
		_say("them, switch this directory to 'subroutine', then reload:")

		_say("  claude plugin enable subroutine@subroutine --scope local")
		_say("  claude plugin disable subroutine-remote@subroutine --scope local")
		_say("That needs 'subroutine' installed here, and uv; docs/connecting.md has the rest.")

	elif written is None:
		_say("Nothing here will use it yet. For one project on this machine, it goes in")
		_say(f"its .claude/settings.local.json as {variable} - '--here' does that for you.")
		_say("'--store' would give it to every agent on this machine instead.")
		_say(
			f"Until then its shell acts as {operator.user.username}, and nothing above bounds "
			f"what it does there."
		)

	else:
		_say(f"Written to {written} as the agent on connection {connection.name!r}.")
		_say(
			f"'subroutine' here acts as {minted.username} wherever {connection.agent_variable} "
			f"is set, and as {operator.user.username} otherwise."
		)


@contextlib.contextmanager
def _ignoring_first (handover: subroutine.claude_code.Handover | None) -> typing.Iterator[None]:
	"""Have git ignore a directory's settings before the credential they will hold is minted.

	**In before the mint, and out again where there is none** (`SR#5966`). A refusal - a workspace
	mistyped, say - left the line in the person's ``.gitignore`` and told them to commit it, for an
	agent that was never made. So it is said once there is one; or where it could not be taken out,
	because the file has changed since, so that it is never there unsaid.
	"""

	added = None if handover is None else subroutine.claude_code.ensure_ignored(handover)

	def said () -> None:
		"""Say what was added, and that it is the reader's to commit."""

		if handover is not None and added is not None:
			_say(
				f"Added {handover.missing_rule} to {added.path}, so git keeps the credential out "
				"of the repository. Commit that."
			)

	try:
		yield

	except BaseException:
		if added is not None and not subroutine.claude_code.take_back(added):
			said()

		raise

	said()


def _shown_once (secret: str) -> None:
	"""Print a freshly minted credential, the one time it is ever shown."""

	_say("")
	_say(f"  {secret}")
	_say("")
	_say("That is the only time the credential is shown. Nothing recovers it afterwards.")


def _presented (
	client: subroutine.clients.base.Client, secret: str
) -> subroutine.views.Me | None:
	"""Present a freshly minted credential, and return what the instance says about it.

	**Checked rather than described.** A report assembled from what was *asked for* agrees with
	itself whatever the instance decided — and the interesting failures are exactly the ones
	where those differ: a scope that names a permission the owner's role does not carry, a
	workspace pin on a workspace the account was never added to. Presenting the credential is
	the only version of this check worth printing, and whom the agent answers to is read from
	the same answer (`#3348`).

	``None`` when the check itself could not be made, which is reported as silence rather than
	as a claim: the credential exists either way.
	"""

	try:
		settings = _settings()
		roster = subroutine.connections.roster(settings)

		with subroutine.clients.opening.for_connection(
			client.connection, roster, settings, token=secret
		) as presented:
			return presented.me()

	except subroutine.errors.SubroutineError:
		return None


def _what_the_credential_can_do (answer: subroutine.views.Me) -> str:
	"""Describe what the instance said a freshly presented credential may do."""

	credential = answer.credential
	kind = "agent" if answer.user.is_service_account else "person"
	where = ", ".join(
		f"{workspace.slug} ({', '.join(workspace.permissions)})"
		for workspace in answer.workspaces
	)

	if not where:
		# The failure this check exists to catch: a credential that authenticates and reaches
		# nothing reads, from every other command, as an instance with no work in it.
		return f"{answer.user.username} ({kind}), and it can read no workspace at all"

	# **What the instance says it may do in each workspace, then what the credential is, in every
	# surface's words** (`SR#4564`, decision `#4527`). This said the projects and the write set in
	# words of its own, and *unnarrowed* where every other surface said *everything its owner can
	# do*. A credential the instance does not describe - an older one - is described by its name.
	said = f"{answer.user.username} ({kind}), in {where}."

	if credential is None:
		return said

	return f"{said} This credential may do {subroutine.views.credential_in_words(credential, answer)}."


def _say_whom_it_answers_to (
	connection: subroutine.connections.Connection, user: subroutine.views.Caller
) -> None:
	"""Say whom a new agent answers to, and how a person takes it on from an agent — `#3348`.

	**Whoever runs the command becomes the parent** (decision `#473`), and nothing said so. An
	agent that gave a project its agent - which the skill's offer has it do - was that agent's
	parent unannounced, so a question the new one handed back went to it before any person
	(decision `#2700` §3). Twice on 2026-09-23, and both times only ``whoami`` found it.

	**Read off the credential just presented**, like the check above it, rather than assumed
	from whoever ran this: the parent is what the instance recorded, which for an agent that
	already existed and was only given a new credential is whoever made it in the first place.

	**The command, not a description of it**, because the example is what gets copied
	(`#3286`). It names the person at the end of the chain, and says an agent cannot run it:
	``user transfer`` refuses one by name, and an agent reading this would otherwise try.
	"""

	said = subroutine.views.accountable_in_words(user)

	if said is None:
		return

	_say(said)

	# **Only where the parent is not the person at the end of the chain**, which is exactly where
	# `accountable_in_words` adds its second sentence: an agent made by an agent.
	if user.answers_to is None or user.answers_to == user.account_parent:
		return

	_say(f"A question it hands back goes to {user.account_parent} first. To take it on,")
	# **If they may make accounts** (`SR#5345`, L-5 of the cold review of 2026-11-11): handing an
	# agent over asks the installation's ``instance:user_create``, and this told any person to run
	# a command that refuses most of them.
	handing = _there(connection, "user", "transfer", user.username, "--to", user.answers_to)
	_say(
		f"{user.answers_to} runs '{handing}' if they may make accounts, or asks somebody who may - an "
		"agent cannot."
	)


@login_app.command("link")
def login_link (
	username: str = typer.Option(
		"",
		"--username",
		help="Issue for somebody else, by the name 'user list' shows. Unset means you.",
	),
) -> None:
	"""Make a sign-in link for the web interface, and print it once.

	Examples:

	  subroutine login link

	  subroutine login link --username keanu

	Hand it over however you would hand over anything private - it signs in as whoever it
	names, once, and stops working after half an hour.

	It is how a browser signs in - nothing sends a sign-in link by email yet - which is why it
	is at a terminal: the console has to be a way in.
	"""

	with _administering() as client:
		try:
			minted = client.create_login_link(username=username.strip() or None)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	# **Rendered where `user create --browser` renders it** (`#587`). Both mint a link and
	# both have to say the same four things about it; the wording, the duration and the
	# `public_url` note live in one function so a change reaches whichever command the reader
	# happened to run.
	for line in subroutine.cli.output.sign_in_lines(
		username=minted.username,
		url=minted.url,
		minutes=subroutine.cli.output.minutes_until(
			minted.expires_at, subroutine.db.types.utcnow()
		),
		address_assumed=minted.address_assumed,
	):
		_say(line)


@login_app.command("revoke")
def login_revoke (
	username: str = typer.Argument(
		..., help="Whose sessions to end, by the name 'user list' shows."
	),
) -> None:
	"""Sign somebody out of every browser they are signed in on.

	Examples:

	  subroutine login revoke keanu

	Immediate, and it takes any unused sign-in links with it. This is what a lost laptop
	needs; it does not touch their API tokens, which 'subroutine token revoke' stops.
	"""

	with _administering() as client:
		try:
			stopped = client.sign_out_everywhere(username=username.strip())

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	if not stopped.sessions_ended:
		_say(f"{stopped.username} was not signed in anywhere. Any unused links are spent.")

		return

	_say(
		f"Signed {stopped.username} out of {stopped.sessions_ended} "
		f"{'browser' if stopped.sessions_ended == 1 else 'browsers'}, and spent any unused "
		f"links."
	)


@token_app.command("revoke")
def token_revoke (
	prefix: str = typer.Argument("", help="The credential's prefix, as 'token list' shows."),
) -> None:
	"""Stop a credential working, now.

	Examples:

	  subroutine token revoke sr_a1b2c3d4

	Immediate. A revoked credential is checked on every request rather than cached, so there
	is no session to wait out - which is what makes this the answer when a token has leaked
	or a piece of work has ended.
	"""

	named = _named_prefix(prefix)

	with _administering() as client:
		# **Asked before, so "already revoked" can be said.** Revoking keeps the *first*
		# instant, so the response alone cannot tell a first call from a repeat — and which of
		# the two it was is the fact somebody re-running this wants.
		try:
			before = next(
				(row for row in client.tokens() if row.prefix == named), None
			)

			if before is None:
				_stop(
					f"There is no credential with the prefix {named!r}.",
					"Run 'subroutine token list' to see them.",
				)

			stopped = client.revoke_token(id_or_prefix=named)
			reading = _reading(client)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	when = "?" if stopped.revoked_at is None else reading.day(stopped.revoked_at)

	if before.revoked_at is not None:
		_say(f"{named} was already revoked, on {when}.")

		return

	_say(f"Revoked {named}. It stops working immediately.")


@calendar_app.command("create")
def calendar_create (
	title: str = typer.Argument("", help="What this calendar is for, as a person would say it."),
	workspace: str = typer.Option(
		"", "--workspace", "-w", help="Whose work to show. Unset means your only one."
	),
	project: str = typer.Option(
		"", "--project", help="Narrow it to this project and everything under it."
	),
	mine: bool = typer.Option(
		False, "--mine", help="Show only what is assigned to you, rather than everything."
	),
	item_type: list[str] = typer.Option(
		None, "--type", help="Show only these item types. Repeatable."
	),
	expires: str = typer.Option(
		"", "--expires", help="Stop it working after this day, e.g. 2026-09-01 or now+90d."
	),
) -> None:
	"""Make a calendar subscription, and print its address once.

	Examples:

	  subroutine calendar create "My work"

	  subroutine calendar create "The web rebuild" --project web

	  subroutine calendar create "Just mine" --mine --type bug

	Give the address to whatever you keep your diary in - Google Calendar, Apple Calendar,
	Outlook and Thunderbird all take one. Anything with a date shows up there and updates on
	its own; nothing you do in the calendar comes back here, which is the trade for it
	working everywhere without an account.

	The address is a password. Anybody who has it sees this work, so treat it the way you
	would treat one: paste it into the calendar application and nowhere else. If it gets out,
	'subroutine calendar reset' gives this feed a new one and the old address stops working.

	It is shown exactly once, here. Nothing recovers it afterwards, including this program -
	what is kept is a fingerprint of it rather than the address itself.

	It shows what *you* can see, at the moment somebody's calendar asks. Losing sight of a
	project takes it out of the feed the same day, and there is no way to make one that shows
	somebody else's work.
	"""

	workspace = _named_on_the_command_line(workspace, "calendar create")
	named = title.strip()

	if not named:
		_stop(
			"What is this calendar for?",
			"Give it a name you will recognise later, like: subroutine calendar create "
			"\"My work\"",
		)

	with _administering() as client:
		local = client.connection.is_local
		on_connection = client.connection

		try:
			made = client.create_calendar(
				title=named,
				workspace=workspace.strip() or None,
				project=project.strip() or None,
				audience="assigned_to_me" if mine else "everything",
				# **`or None` is what a blank `--type` must not be collapsed into** (`#1081`).
				# `None` means every type, so tidying an all-blank list into it answered *show
				# me nothing* with *show me everything* — the refusal
				# `domain.calendars.create` states in those very words, undone one layer up by
				# the step that drops the blanks. The option not being given is the only thing
				# that means nothing was asked.
				item_types=(
					None
					if not item_type
					else [one for one in item_type if one.strip()]
				),
				expires=expires.strip() or None,
			)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	_say(f"Made {made.title}, showing {_calendar_covers(made)}.")

	# **Said before anything else that could fail**, the same way `token create` prints the
	# secret before storing it. There is nothing after this that can go wrong, and that is
	# the arrangement rather than a coincidence worth relying on later.
	if made.url is None:
		_say("")
		_say("This instance has not been told its own address, so there is nothing to give")
		_say("a calendar application.")

		for line in _setting_the_address(local):
			_say(line)

		_say(_resetting(on_connection, made.prefix))

		return

	_say("")
	_say(made.url)
	_say("")
	_say("That is the only time it is shown. Add it to your calendar now.")
	_say("Treat it as a password: anybody holding it sees this work.")


def _setting_the_address (local: bool) -> list[str]:
	"""Say who sets ``public_url`` so a calendar's address can be given - `#3944`.

	**The server's setting, over a connection.** The reader's own ``config.toml`` does nothing for
	an instance somebody else runs, and this told them to edit it.
	"""

	if local:
		return ["Set 'public_url' in config.toml, then run:"]

	return ["Whoever runs the instance sets 'public_url' in its config.toml; then run:"]


@calendar_app.command("list")
def calendar_list (
	revoked: bool = typer.Option(
		False, "--revoked", help="Include the ones that have been stopped."
	),
) -> None:
	"""Show your calendar subscriptions, and those you may revoke.

	Examples:

	  subroutine calendar list

	Never the address, which cannot be recovered - what is printed is the short reference
	'reset' and 'revoke' take. The feeds of the agents that answer to you are listed too, and
	an administrator of this instance sees everybody's, each with whose it is.

	'last polled' is the one worth reading. A calendar application fetches every quarter of
	an hour or so, so one that has not asked for months is a subscription nobody is using,
	and revoking it costs nothing.
	"""

	with _administering() as client:
		try:
			listed = client.calendars(include_revoked=revoked)
			reading = _reading(client)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	if not listed:
		_say("You have no calendar subscriptions.")
		_say("  subroutine calendar create \"My work\"")

		return

	width = max(len(row.prefix) for row in listed)

	# **Whose, where any is not yours** (`SR#4566`): an agent's feed is listed to the person it
	# answers to, and everybody's to an instance administrator, and a column saying the reader's own
	# name on every row says nothing.
	owners = {row.owner for row in listed}
	whose = owners != {reading.reader} and owners != {None}
	named = max((len(row.owner or "") for row in listed), default=0) if whose else 0

	for row in listed:
		owner = f"{(row.owner or '').ljust(named)}  " if whose else ""

		_say(
			f"  {row.prefix.ljust(width)}  {owner}{row.title}  {_calendar_state(row, reading)}"
		)
		_say(f"  {' ' * width}  {' ' * (named + 2) if whose else ''}{_calendar_covers(row)}")

	_say_the_zone(reading)


def _calendar_covers (feed: subroutine.views.Calendar) -> str:
	"""Say what one feed shows, in the words somebody chose when they made it.

	**"everything" is said only when nothing narrows**, which reading the output is what
	found: a feed of your own bugs across a whole workspace described itself as *everything,
	assigned to you, bug*, and the first word reads as a contradiction of the two after it.
	Where something else narrows, the whole workspace is what is left unsaid.
	"""

	# Where it is, then what kind, then whose — which is the order the sentence reads in:
	# *inbox, bug, assigned to you* rather than *assigned to you, inbox, bug*.
	parts = []

	if feed.item_types:
		parts.append(", ".join(feed.item_types))

	if feed.audience == "assigned_to_me":
		parts.append("assigned to you")

	if feed.project_key:
		return ", ".join([feed.project_key, *parts])

	return ", ".join(parts) if parts else "everything"


def _calendar_state (feed: subroutine.views.Calendar, reading: Reading) -> str:
	"""Say whether a feed still works, and when a calendar last asked it.

	**Stated rather than left to be worked out from three nullable dates**, which is `token
	list`'s own argument: a reader comparing an expiry against the clock is one who eventually
	reads a dead subscription as live, on the day they are checking whether it is.
	"""

	if feed.revoked_at is not None:
		return f"revoked {reading.day(feed.revoked_at)}"

	if not feed.usable:
		return (
			"expired "
			f"{'?' if feed.expires_at is None else reading.day(feed.expires_at)}"
		)

	if feed.last_polled_at is None:
		return "never polled"

	return f"last polled {reading.day(feed.last_polled_at)}"


@calendar_app.command("reset")
def calendar_reset (
	reference: str = typer.Argument("", help="The feed's reference, as 'calendar list' shows."),
) -> None:
	"""Give a subscription a new address, and print it once.

	Examples:

	  subroutine calendar reset a1b2c3d4

	The old address stops working immediately, so this is what to run if one has got out. The
	subscription itself survives - same name, same scope - which is why this exists rather
	than making another one.

	Whoever was subscribed to the old address will find their calendar quietly stops
	updating. Nothing tells them, because there is nobody to tell: send them the new address
	the same way you sent the first.
	"""

	named = _named_prefix(
		reference, noun="calendar address", part="reference", listing="calendar list"
	)

	with _administering() as client:
		local = client.connection.is_local
		on_connection = client.connection

		try:
			made = client.reset_calendar(id_or_prefix=named)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	# **The new reference is said on both branches** (`#3944`). A reset replaces the credential,
	# reference and all, so *run this again* named one that no longer answered, and the next
	# reset was refused for a calendar that was there.
	if made.url is None:
		_say(f"{made.title} has a new address, and this instance cannot say what it is.")
		_say(f"Its reference is now {made.prefix}.")

		for line in _setting_the_address(local):
			_say(line)

		_say(_resetting(on_connection, made.prefix))

		return

	_say(f"{made.title} has a new address. The old one no longer works.")
	_say(f"Its reference is now {made.prefix}.")
	_say("")
	_say(made.url)
	_say("")
	_say("That is the only time it is shown. Update your calendar now.")


@calendar_app.command("revoke")
def calendar_revoke (
	reference: str = typer.Argument("", help="The feed's reference, as 'calendar list' shows."),
) -> None:
	"""Stop a calendar subscription for good.

	Examples:

	  subroutine calendar revoke a1b2c3d4

	Immediate, and there is no undoing it: the address is checked on every fetch rather than
	remembered, so it stops working the moment this returns. If you only want a new address,
	'subroutine calendar reset' keeps the subscription.
	"""

	named = _named_prefix(
		reference, noun="calendar address", part="reference", listing="calendar list"
	)

	with _administering() as client:
		# **Asked before, so "already revoked" can be said.** Revoking keeps the *first*
		# instant, so the response alone cannot tell a first call from a repeat — and which of
		# the two it was is the fact somebody re-running this wants. `token revoke`'s
		# reasoning, and its shape.
		try:
			before = next(
				(
					row
					for row in client.calendars(include_revoked=True)
					if row.prefix == named
				),
				None,
			)

			if before is None:
				_stop(
					f"You have no calendar subscription called {named!r}.",
					"Run 'subroutine calendar list' to see them.",
				)

			stopped = client.revoke_calendar(id_or_prefix=named)
			reading = _reading(client)

		except subroutine.errors.SubroutineError as error:
			_fail(error)

	when = "?" if stopped.revoked_at is None else reading.day(stopped.revoked_at)

	if before.revoked_at is not None:
		_say(f"{stopped.title} was already stopped, on {when}.")

		return

	_say(f"Stopped {stopped.title}. Its address no longer works.")


def _named_prefix (
	given: str,
	*,
	noun: str = "token",
	part: str = "prefix",
	listing: str = "token list",
) -> str:
	"""Read the prefix out of whatever the caller pasted, or refuse.

	A token is written ``sr_<prefix>_<secret>`` and only the prefix is stored, so ``token
	list`` prints eight hex characters while the thing somebody kept is the whole string.
	Both spellings of the *prefix* are taken — with the scheme and without — for the same
	reason a ref accepts ``42`` and ``#42``: the notation the program printed should be one
	it reads back.

	**A whole token is refused rather than accepted**, and that is the point of this
	function. It would work — the prefix is right there in it — and it would put a live
	credential into shell history and into ``ps`` output for every process on the machine,
	which is the one thing §7.4 never lets a secret do.

	``noun``, ``part`` and ``listing`` name what the caller is holding, what they should have
	passed and where they saw it, because a refusal has to name something they actually have
	(`#547`). A calendar feed's address is ``sr_cal_<prefix>_<secret>``, so it meets every
	one of these refusals — and being told to run ``subroutine token list`` sends somebody to
	a listing their feed is not in. The second caller is why these are parameters rather than
	literals; the defaults are what this said before there was one.
	"""

	named = given.strip()

	if not named:
		_stop(f"Which {noun}?", f"Run 'subroutine {listing}' to see them.")

	# **Asked of `parse_token` rather than by counting underscores**, because the secret half
	# comes from `token_urlsafe` and may contain them — so a split cannot say where the prefix
	# ends and a rule here would be a second, worse copy of the grammar that mints these.
	# Every kind is tried, since which one somebody pasted is the thing being worked out.
	for kind in (None, *subroutine.auth.CREDENTIAL_KINDS):
		whole = subroutine.auth.parse_token(named, kind=kind)

		if whole is not None:
			_stop(
				f"That is a whole {noun}, not a {part}.",
				f"Pass only the {part} - '{whole[0]}' here - so the secret stays out of "
				f"your shell history. 'subroutine {listing}' prints them.",
			)

	parts = named.split("_")

	# The scheme is accepted in front of a bare reference, for the reason a ref accepts `42`
	# and `#42`: the notation the program printed should be one it reads back. A kind between
	# them is accepted too, since that is how a feed's reference reads inside its own address.
	if parts[0] == subroutine.auth.TOKEN_SCHEME and len(parts) in (2, 3):
		named = parts[-1]

	return named


def _refuse_unusable_credentials_file (name: str) -> None:
	"""Check the credentials file can be read, before a token is issued against it.

	Only the read is checked here — a directory that becomes unwritable between this and the
	write is not worth guarding against, and the secret is now printed before the write in any
	case. What this catches is the common one: a `credentials.toml` that does not parse.
	"""

	try:
		subroutine.credentials.read_file()

	except subroutine.errors.SubroutineError as error:
		_fail(error)


@contextlib.contextmanager
def _administering () -> typing.Iterator[subroutine.clients.base.Client]:
	"""Yield the client a credential command should act through — item `#348`.

	**Which one is decided by the connection, not by a flag.** A flag would leave the bare
	command still failing on every machine whose work is on a served instance, which is the
	whole complaint: `token list`, `create` and `revoke` opened a local database because §12.4
	requires the administrative commands to work when the service will not start, and where
	there is no local database they simply refused.

	So: a remote connection goes over the wire, and a local one opens the database directly as
	it always has. That falls out correctly on both sides of the case this was found in. On a
	laptop the direct path would target whatever ``database_url`` names, which after a
	migration is a file nobody uses — the wrong answer, silently. On the server, the service
	account's own connection *is* local, so §12.4's recovery path is exactly where it was: the
	database is reachable with the service stopped, because reaching it never involved the
	service.

	The connection is the one a write would go to, so `-c` chooses it for one command the same
	way it chooses where `add` lands.
	"""

	settings = _settings()

	try:
		roster = subroutine.connections.roster(settings)

		# **Where a write would go, not the configured default.** `subroutine use` and a
		# `.subroutine` marker both move that, and a credential command that ignored them would
		# put `token create` and `add` on different instances from one directory — which is the
		# shape `#278` found and is worse here, because the thing that lands in the wrong place
		# is authority. Resolved exactly as the personal commands resolve it.
		current = subroutine.context.resolve(
			roster,
			connection=_selected.connection,
			workspace=_selected.workspace,
			marker=subroutine.directory.find(said=_warn),
		)
		connection = roster.require(current.connection)

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	if connection.is_local and _database_is_absent(settings):
		_refuse_absent_database(settings)

	try:
		with subroutine.clients.opening.for_connection(connection, roster, settings) as client:
			yield client

	except subroutine.errors.SubroutineError as error:
		_fail(error)


def _safety_copy (settings: subroutine.config.Settings, *, yes: bool) -> None:
	"""Save what a restore is about to replace, and let the operator decide if that cannot be done.

	**Best effort, and never fatal on its own** (`#173`). A restore is most often the answer to a
	database that is already unwell, so this is the copy in the whole program most likely to
	fail — and aborting the rescue because the broken thing could not be copied first withholds
	the remedy on account of the symptom. §12.4's argument is that recovery works under
	pressure; a safety net that blocks the rescue is not a safety net.

	**And never silent, which is the half that was missing.** The previous form suppressed the
	failure and printed nothing, so a restore that saved nothing looked exactly like one that
	had: the operator was told it succeeded, and discovered they had no way back only on the day
	they wanted one.

	So the failure is reported, and then it is *their* call, because only they know whether the
	state about to be overwritten was worth anything.
	"""

	try:
		engine = subroutine.db.session.create_engine(settings.database_url)

		try:
			kept = subroutine.db.backup.take(
				engine, settings, taken_for=subroutine.db.backup.BEFORE_RESTORE
			)

		finally:
			engine.dispose()

	# Broad on purpose. Every failure here has the same answer — say so, then ask — and
	# narrowing it means the one storage error nobody predicted aborts the restore all over
	# again. `_database` cannot be reused for this: it turns a database error into `_stop`,
	# which is precisely the behaviour being fixed.
	except Exception as error:
		_warn(f"The database being replaced could not be backed up: {error}")
		_warn(
			"That usually means it is already damaged, which is a reason to go on rather than "
			"to stop - but it does mean there is no way back to the state it is in now."
		)

		if not (yes or subroutine.cli.personal.confirmed("Restore anyway?", default=True)):
			_stop(
				"Nothing restored. The database is as it was.",
				"To keep a way back, copy the database file somewhere by hand first. To skip "
				"this copy every time, add --no-safety-backup.",
			)

		return

	_say(f"The database being replaced was saved to {kept.path}")
	_say_if_still_marked(kept)
	_say_if_only_newer_tools_read_it(kept)


def _report_the_newest_release () -> None:
	"""Say what is running, what has been released, and whether the gap moves the schema.

	**One of the two outbound requests this program can make**, and only when somebody typed
	``--check``. The other is a served instance's daily check, which ``[releases] check`` turns
	on and nothing turns on by default (`#2887`: this said *the only one* after that setting
	existed). §12.4a's rule is that a self-hosted tool must never phone home uninvited; a
	command or a setting is the invitation, and an instance with neither never talks to anybody.

	The version reported is what is *running* rather than what a package index thinks is
	installed — `#321` was found on an instance reporting ``0.1.5.dev7`` while running
	something thirty-four commits later, with a laptop beside it reporting a third number.
	"""

	try:
		record = subroutine.releases.published()

	except subroutine.errors.SubroutineError as error:
		_fail(error)

	newest = record[0] if record else None
	standing = subroutine.releases.Standing(
		running=subroutine.installations.program(),
		schema=subroutine.db.migrate.head_revision(),
		published=tuple(record),
		# **Asked of the migration history, not of the version strings.** A revision this
		# build knows is one it could migrate forward from, so the release is behind it; one
		# it has never seen was written by a later release. That is the whole direction.
		knows_the_newest_schema=(
			newest is not None and subroutine.db.migrate.knows_revision(newest.schema)
		),
	)

	for line in subroutine.releases.describe(standing):
		_say(line)


def _nothing_to_save (settings: subroutine.config.Settings) -> bool:
	"""Report whether a restore has nothing to keep a copy of: no database, or one with no tables.

	**An empty file too** (`#4403`, R2-M3 of the cold review of 2026-10-04): one left by a command
	that connected to a lost database was copied, refused as damaged, and the restore asked
	whether to go on - exiting 1 where nobody was there to answer. Opened read-only, so asking
	creates nothing.
	"""

	if _database_is_absent(settings):
		return True

	path = settings.sqlite_path

	# **A server's empty database too** (`SR#5518`, NEW-B-1 of the verification of the cold review
	# of 2026-11-30): one dropped and created again to take a recovery was called damaged.
	if path is None:
		return subroutine.db.backup.holds_no_tables(settings.database_url)

	try:
		with contextlib.closing(
			sqlite3.connect(subroutine.db.backup.read_only(path), uri=True)
		) as database:
			tables = database.execute("SELECT count(*) FROM sqlite_master").fetchone()

	except sqlite3.Error:
		return False

	return tables is not None and tables[0] == 0


def _database_is_absent (settings: subroutine.config.Settings) -> bool:
	"""Report whether the configured SQLite file has not been created yet.

	One definition, shared with the local client, which needs the same question answered to
	tell "never set up" from "cannot be reached" (`#165`). They had two readings of it for a
	day and only the administrative half was right.
	"""

	return settings.has_no_instance_yet()


def _refuse_a_local_connection_that_is_off () -> None:
	"""Stop before building a database nothing on this machine could reach — `#1470`.

	``connections.roster`` drops anything declared with ``enabled = false``, so on a machine
	whose ``config.toml`` turns ``local`` off there is no route to a local database at all —
	``subroutine connections`` does not list it, and every write goes to whichever remote is
	the default.

	**Driven before this was written**: ``init`` migrated the schema, seeded the workspace,
	printed *"Ready. Try: subroutine add …"*, and the 569 KB it had just created was
	unreachable — the command in its own closing line wrote to the server instead. Every step
	reported success about the thing it owned while the person asked about the result.

	**Refused rather than turned back on**, and the difference matters because nothing tells
	the two apart: a setting this program wrote for somebody, and one a person wrote by hand
	with a comment explaining why. `hpz2g4`'s own configuration is the second kind. Reversing
	it silently would be the larger mistake, and the step this costs is one line in a file the
	reader is being sent to anyway.

	**Before ``_refuse_unusable_storage``**, so nothing is created and no directory is made:
	`#587`'s lesson is that a correct rule firing after the thing it should have prevented
	leaves somebody with no way forward.
	"""

	if not subroutine.connections.turned_off(subroutine.connections.LOCAL_NAME):
		return

	_stop(
		f"{subroutine.connections.LOCAL_NAME!r} is turned off in "
		f"{subroutine.config.config_file_path()}, so a database created here could not be "
		f"reached.",
		f"Set 'enabled = true' under [connections.{subroutine.connections.LOCAL_NAME}] and "
		f"run this again - or leave it off, if this machine is meant to reach a server and "
		f"keep no list of its own.",
	)


def _refuse_unusable_storage (settings: subroutine.config.Settings) -> None:
	"""Make every directory ``init`` writes into, and stop with a sentence if one cannot be.

	docs/design.md §10.4 for the second half — SQLite's locking failure otherwise arrives as
	``database is locked`` on the first write, which reads as a concurrency bug rather than as
	"this directory is on a network share", and by then there is a half-built database to clean
	up.

	**All three XDG directories, not only the database's** (`#255`). This checked
	``settings.sqlite_path``, which is ``None`` on PostgreSQL, so it returned immediately and
	``ensure_secret_key`` walked into an unwritable configuration directory a moment later —
	reaching a person setting up a server as four frames of ``pathlib.mkdir`` recursion and a
	bare ``PermissionError``. Simon met that following ``docs/hosting.md`` on a clean Ubuntu
	server, where ``/var/lib/subroutine`` does not exist until the service first starts and the
	service cannot start until this has run.

	Not PostgreSQL-specific, which is what makes it worth the wider check: a writable data
	directory and an unwritable configuration one produced the same traceback on SQLite.
	"""

	for what, directory in (
		("configuration", subroutine.config.config_home()),
		("data", subroutine.config.data_home()),
		("state", subroutine.config.state_home()),
	):
		_make_directory(what, directory)

	path = settings.sqlite_path

	if path is None:
		return

	# Usually inside the data directory and already made above, but `database_url` may name
	# somewhere else entirely, and that somewhere still has to exist.
	_make_directory("database", path.parent)

	problem = subroutine.config.probe_sqlite_locking(path.parent)

	if problem is not None:
		_err.print(problem, markup=False, highlight=False)

		raise typer.Exit(code=1)


def _make_directory (what: str, directory: pathlib.Path) -> None:
	"""Create one of the directories ``init`` needs, or stop and say what to do about it.

	**Names the outermost part that is missing, not the leaf.** Told it cannot create
	``/var/lib/subroutine/config/subroutine``, somebody reasonably tries to create exactly
	that and is refused again; the part they can actually act on is ``/var/lib/subroutine``,
	four levels up, and it is the only one that needs root.
	"""

	try:
		directory.mkdir(parents=True, exist_ok=True)

	except OSError as error:
		blocked = _outermost_missing(directory)

		_err.print(
			f"Cannot create the {what} directory {directory}: {error.strerror or error}.",
			markup=False,
			highlight=False,
		)
		_err.print("", markup=False, highlight=False)

		if blocked != directory:
			_err.print(
				f"{blocked} does not exist, and this account cannot create it. Make it as "
				f"root and hand it to this account, or point the XDG directories somewhere "
				f"this account can already write.",
				markup=False,
				highlight=False,
			)

		else:
			_err.print(
				f"Give this account permission to write in {directory.parent}, or point the "
				f"XDG directories somewhere it can already write.",
				markup=False,
				highlight=False,
			)

		raise typer.Exit(code=1) from None


def _outermost_missing (directory: pathlib.Path) -> pathlib.Path:
	"""Return the highest ancestor of ``directory`` that does not exist, or ``directory``."""

	missing = directory

	for parent in directory.parents:
		if parent.exists():
			break

		missing = parent

	return missing


def _warn_an_earlier_instance_is_elsewhere (settings: subroutine.config.Settings) -> None:
	"""Say so before building a *second* instance, when the first one is somewhere else (`#267`).

	The state is specific and the signal is exact rather than heuristic: ``config.toml``
	already carries a ``secret_key``, which only ``init`` writes, so ``init`` has run in this
	configuration directory before — and the database it is looking at now is absent, so that
	earlier run cannot have used it. The first instance is therefore somewhere this
	configuration does not name.

	**Which is what happens on a PostgreSQL install where the URL was given in the environment
	and never written down** (`#265`). Without this, ``init`` reports ``Ready.``, ``db current``
	reports a healthy schema and ``list`` reports an empty backlog — three confident answers
	about a database nobody wanted, and a service that then starts against it and serves
	nothing. Worse than the restart loop of `#264`, because a loud failure has become a quiet
	wrong answer whose shape is "the data has gone".

	**A warning rather than a refusal, and not out of caution.** ``ensure_secret_key`` runs
	before ``migrate.upgrade``, so an ``init`` that failed while preparing its database leaves a
	key behind and no database; refusing would block that retry. It has to come *before* the
	work, though — after ``Ready.`` it reads as a footnote to a success.
	"""

	if not subroutine.config.config_file_path().exists():
		return

	if "secret_key" not in subroutine.config.read_config_file():
		return

	if not _database_is_absent(settings):
		return

	# **Phrased as a condition, not as a finding.** The same two facts are left behind by an
	# `init` that failed while preparing its database, where no earlier instance exists at all —
	# so asserting that one does would be false exactly when somebody is already recovering.
	_warn(
		f"'init' has run here before - {subroutine.config.config_file_path()} already holds a "
		f"signing key - and there is no database at {safe_url(settings.database_url)}. If you "
		f"set an instance up earlier and it is not there, it is somewhere this configuration "
		f"does not name: put its 'database_url' in that file and run this again, or carrying "
		f"on will build a second, empty one."
	)


def _warn_an_environment_database_is_not_recorded (
	settings: subroutine.config.Settings
) -> None:
	"""Say so when the database just built is one nothing will remember (`#265`).

	A fresh PostgreSQL installation has a chicken-and-egg in it: ``config.toml`` does not exist
	until ``init`` has run, so the database is named in the environment for that one run. It
	works, the schema lands, and **nothing records where it went** — ``init`` writes only
	``secret_key``. The variable dies with the shell, the unit sets only the XDG paths, and the
	service comes up configured for SQLite and restarts every five seconds.

	**Writing it to ``config.toml`` here would be the wrong fix and is not on the table.** A
	PostgreSQL URL routinely carries a password, and a password belongs with the tokens rather
	than beside the connection settings — which is the entire reason ``credentials.toml``
	exists. Persisting an environment value into a file would also invert the precedence the
	configuration model rests on.

	**This used to argue that from "``config.toml`` holds no secrets", four lines below saying
	``init`` writes ``secret_key`` into it** (`#831`). The conclusion was right and the premise
	was contradicted by its own paragraph; the file is 0600 and does hold one thing.

	So the value cannot be written for the operator, and the operator can be told they must
	write it. This is the moment to do that: before the mistake, rather than after it, in a
	service log.
	"""

	if subroutine.config.setting_sources(settings).get("database_url") != "environment":
		return

	_warn(
		f"This database came from the environment, and nothing has recorded it. Put "
		f"'database_url' in {subroutine.config.config_file_path()}, or anything started "
		f"without that variable - a service, another shell - will look somewhere else."
	)


def _refuse_absent_database (
	settings: subroutine.config.Settings, *, doing: str = ""
) -> typing.NoReturn:
	"""Stop, naming the database that is not there and what to do about it.

	**Written once and called eight times, because it was written eight times** — six of them
	character-identical. That is how a message comes to be improved in one command and not the
	other seven, and how `#264` cost Simon an afternoon: a service in ``Restart=on-failure``
	repeating "run 'subroutine init' first" while a populated PostgreSQL database sat beside it
	and the configuration quietly pointed at a SQLite path nobody had chosen.
	"""

	_stop(
		f"There is no database at {safe_url(settings.database_url)}{doing}.",
		_where_a_database_would_come_from(settings),
	)


def _instances_reached_from_here (settings: subroutine.config.Settings) -> tuple[str, ...]:
	"""Return the names of the connections that are somebody else's instance, if any.

	**A refusal is the wrong place to raise from**, so a configuration this cannot read is
	reported as no connections at all and the caller falls back to the advice it gave before
	this existed. Losing one sentence beats replacing a clear message with a traceback.
	"""

	try:
		found = subroutine.connections.roster(settings)

	except subroutine.errors.SubroutineError:
		return ()

	return tuple(
		connection.name for connection in found if not connection.is_local
	)


def _where_a_database_would_come_from (settings: subroutine.config.Settings) -> str:
	"""Return the advice to print beside "there is no database", given what this machine has.

	**Three different faults wear the same message.** Somebody who has never set an instance up
	needs ``init``. Somebody who set one up in PostgreSQL, whose service is looking at a SQLite
	path, needs to know ``database_url`` is not configured — telling *them* to run ``init``
	sends them back to the command that already worked. And somebody whose work is on a served
	instance needs to be told that this command is not about that instance at all: ``init``
	would build a second, empty one beside a connection that works, which is the outcome `#264`
	and `#267` exist to prevent, arriving by a different door (`#328`).

	The first is distinguished by where the setting came from, and ``setting_sources`` already
	knows: a default means nobody chose this database, anything else means somebody did. The
	third is distinguished by whether any connection reaches somewhere else — which was the one
	fact this never consulted, though it sat one module away.

	**Only the default branch is widened.** Naming a ``database_url`` states an intention to
	keep an instance here, so a connection beside it changes nothing about that fault.
	"""

	if subroutine.config.setting_sources(settings).get("database_url") != "default":
		return f"Run '{subroutine.db.migrate.command('init')}' first."

	elsewhere = _instances_reached_from_here(settings)

	if elsewhere:
		# Not a prose list: `Roster.alternatives` joins with commas for the same reason, and a
		# second way of writing a series is a second thing to keep consistent.
		return (
			f"This machine has no instance of its own; it reaches {', '.join(elsewhere)}. "
			f"This command acts on a local database, so run it where that instance lives - "
			f"'{subroutine.db.migrate.command('init')}' would set up a second, empty one here."
		)

	return (
		"Nothing has configured 'database_url', so this is the default. Run "
		f"'{subroutine.db.migrate.command('init')}' to set an instance up here, or name the "
		f"database you meant in "
		f"{subroutine.config.config_file_path()} - a URL given only in the environment is not "
		f"recorded anywhere, so a service started without it will not find it."
	)


def _default_instance_name () -> str:
	"""Return a name for this installation, from the machine it is on."""

	try:
		return pathlib.Path("/etc/hostname").read_text(encoding="utf-8").strip() or "Subroutine"

	except OSError:
		return "Subroutine"


def _report_version (asked: bool) -> None:
	"""Print what is installed, and stop before anything else runs.

	Two numbers, because two different conversations need them. The **release** is what a bug
	report is asked for first. The **schema** is what an upgrade is about (docs/design.md §12.4a): the
	package manager moves the code and this command says which shape of database that code now
	expects, so a migration can be planned rather than discovered.

	The version is read from the installed distribution rather than written here, because a
	constant in the source is a second copy of the one in ``pyproject.toml`` and the two would
	part company at the first release. Running from a source tree with nothing installed says
	``0.0.0+unknown``, which is true and is not a version anybody will mistake for one.

	**Handled as a parameter callback, which is what lets it answer through a broken profile.**
	A bad ``--profile`` — or a stale ``SUBROUTINE_PROFILE`` in the environment — refuses every
	command by design (docs/design.md §12.5), and "what am I running?" is the question somebody asks
	*while* working that out. Parameters are processed before the callback body, so this runs
	and exits before :func:`subroutine.config.use_profile` is ever reached; printing from the
	body instead makes ``subroutine --profile ../evil --version`` exit 2 with a message about
	the profile, which ``tests/test_smoke.py`` was checked against. ``is_eager`` is not what
	buys that today — no other option here has a callback to be ordered against — it is what
	keeps it true if one grows.
	"""

	if not asked:
		return

	_say(f"subroutine {subroutine.__version__}")
	_say(f"schema {subroutine.db.migrate.head_revision() or 'unknown'}")

	# **One tip per line printed above, in the order they were printed** (`#1635`). This
	# command answers *what am I running*, and the question a reader has next is *is that
	# current* — which lived on a flag of a **database** command, the last place anybody looks
	# for it. That placement was a side effect of `#509`'s rename rather than a decision:
	# `#321` shipped it as `subroutine upgrade --check`.
	#
	# **Naming a command is not a check** (§12.4a). Nothing here reaches the network, and the
	# rule that a self-hosted tool must not phone home uninvited governs who makes a request,
	# not who is told a command exists. `#499`'s rule is the other half: the guaranteed channel
	# names the one nobody will find.
	subroutine.cli.personal.suggest(
		subroutine.db.migrate.command("db", "upgrade", "--check"), "whether a newer release exists"
	)

	# The schema line above is what this build *expects*; `db current` is what the database in
	# front of you actually has. One without the other cannot answer whether an upgrade is owed.
	subroutine.cli.personal.suggest(
		subroutine.db.migrate.command("db", "current"), "what your database is at"
	)

	raise typer.Exit()


@app.callback()
def _default (
	context: typer.Context,
	workspace: str = typer.Option(
		"", "--workspace", "-w", help="Which workspace this command is about."
	),
	connection: str = typer.Option(
		"", "--connection", "-c", help="Which instance this command is about."
	),
	profile: str = typer.Option(
		"",
		"--profile",
		help="Act on a separate installation on this machine, by name.",
		envvar=subroutine.config.PROFILE_VARIABLE,
	),
	version: bool = typer.Option(
		False,
		"--version",
		callback=_report_version,
		is_eager=True,
		help="Print the installed version and the schema it expects.",
	),
) -> None:
	"""A self-hosted, agent-native task and decision tracker for people and coding agents working on complex projects.

	Examples:

	  subroutine add "Call the dentist before Sunday"

	  subroutine agenda

	  subroutine done 1

	  subroutine explain dates

	Run with no arguments, this shows today's agenda.
	"""

	# **First, before anything reads a path.** A profile decides where the configuration file,
	# the database, the credentials and the current context all live (docs/design.md §12.5), so it has
	# to be settled before any of them is looked up. It goes here rather than on each command
	# because it applies to all of them — which does mean it precedes the subcommand:
	# `subroutine --profile scratch db backup`, not `subroutine db backup --profile scratch`.
	try:
		subroutine.config.use_profile(profile.strip() or None)

	except ValueError as error:
		raise typer.BadParameter(str(error), param_hint="--profile") from error

	# Before the subcommand, because that is where Typer puts an application-wide option and
	# because these two change what every command means rather than what one of them does.
	# `subroutine use` makes the same choice durably (docs/design.md §13.7).
	_selected.workspace = workspace.strip() or None
	_selected.connection = connection.strip() or None
	# Cleared on every run, because the object outlives a command in one process - a test
	# runs hundreds - and a stale one would quote the wrong command back in a refusal.
	_selected.command = None

	if context.invoked_subcommand is not None:
		return

	# The bare invocation (docs/design.md §12.2a). `today` answers the question somebody opening
	# this tool is actually asking; a help wall answers one nobody asked.
	behind = _show_today()

	# **And one line saying there is more.** §12.2a's habit is that the user is never left
	# wondering what exists — every command prints the next one to try — and this, the single
	# most likely first thing anybody types, had no such line at all.
	#
	# On the *bare* invocation only, never on an explicit `subroutine agenda`. The two are the
	# same output and different questions: bare is somebody arriving, `today` is somebody who
	# already knows what they want, and a daily habit should not carry a beginner's signpost
	# forever. `invoked_subcommand` is what tells them apart.
	subroutine.cli.personal.suggest("subroutine --help", "everything it can do")

	# **And, only while this program is behind what has been released, that** (`#2224`, Simon's
	# answer of 2026-09-17). The same reasoning as the signpost's: bare is the daily habit, so
	# the line is seen, and nothing a script or an agent reads carries it.
	for line in behind:
		_say(f"  {line}")


def main () -> None:
	"""Entry point for the 'subroutine' command.

	**A refusal that reaches here is still a sentence, not a traceback** (`#175`). Every
	command is supposed to catch its own and call `_fail`, and most do — but `db backups`
	printed sixty lines of Python and three chained exceptions for an unusable
	`backup_directory`, while `db backup` beside it caught the identical condition and said
	something useful. That is the failure `docs/hosting.md` predicts, and the command an
	operator would check with was the one that exploded.

	Catching it once here is the fix that does not rot. A per-command `try` is a thing to
	remember on every command ever added, and the evidence that it gets forgotten is the item
	this note comes from. Commands still catch what they can say something *better* about;
	this is only the floor.
	"""

	try:
		app()

	except subroutine.errors.SubroutineError as error:
		_printed(error)

		raise SystemExit(1) from None

	# **Everything else is a defect, and is reported as one** (`#258`). Typer's boxed source
	# and caret is a developer's view of a developer's problem; §1.4's reader is setting up a
	# to-do list and can act on none of it.
	#
	# **Caught after the refusal above, which is what stops the two being flattened.** A
	# failure the program understands — an unwritable directory the *operator* chose, a
	# database that is not there — is a `SubroutineError` with a sentence naming the thing,
	# and `#255` is the item that made those specific. This only ever sees what nothing
	# anticipated.
	#
	# `Exception` rather than `BaseException`, so `KeyboardInterrupt` still ends the process
	# quietly and `SystemExit` still carries its own code.
	except Exception as defect:
		_report_a_defect(defect)

		raise SystemExit(1) from None


def _restore_command (path: pathlib.Path) -> str:
	"""Return the command that puts an upgrade's own backup back, into the instance it came from.

	**Through :func:`subroutine.db.migrate.command`** (`SR#5297`, M-9 of the cold review of
	2026-11-11, decision `#5285`): under ``--profile scratch`` the sentence written by hand,
	typed in a fresh shell, restored scratch's backup over the default instance. **The path is
	quoted**, as a shell needs it, which the sentence written by hand never did.
	"""

	return subroutine.db.migrate.command("db", "restore", shlex.quote(str(path)), "--recover")
