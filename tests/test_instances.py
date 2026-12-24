"""Separate instances on one machine, and backing them up — docs/design.md §12.5, §12.6 and §12.6a.

These exist because the project is about to keep its own plan in a database it can no longer
reset. Two properties matter more than the rest and each has a test named for it: **a profile
isolates completely**, and **a restore never guesses whether it is a recovery or a clone**.

Restore is tested against a database this file creates and owns. It must never run against the
shared session-scoped one: the PostgreSQL path drops and recreates `public`, and the shared
database is where every other test in the suite lives.
"""

import ast
import contextlib
import datetime
import errno
import itertools
import os
import pathlib
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import typing
import uuid

import pytest
import sqlalchemy
import sqlalchemy.exc
import sqlalchemy.orm
import typer.testing

import conftest
import subroutine.cli.main
import subroutine.clients.local
import subroutine.config
import subroutine.connections
import subroutine.db.backup
import subroutine.db.base
import subroutine.db.migrate
import subroutine.db.models.system
import subroutine.db.models.vocabulary
import subroutine.db.session
import subroutine.diagnosis
import subroutine.domain.authentication
import subroutine.domain.authorization
import subroutine.domain.backups
import subroutine.domain.bootstrap
import subroutine.domain.users
import subroutine.domain.workspaces
import subroutine.errors
import test_api_tasks


@pytest.fixture
def home (tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
	"""Point every XDG directory at a fresh temporary home, with nothing inherited.

	``SUBROUTINE_PROFILE`` is cleared along with the rest: a leaked profile name would send
	every one of these tests at a different instance than the one it built.
	"""

	root = tmp_path / "home"

	for variable in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
		monkeypatch.setenv(variable, str(root / variable.lower()))

	for name in list(os.environ):
		if name.startswith("SUBROUTINE_"):
			monkeypatch.delenv(name, raising=False)

	monkeypatch.setenv("SUBROUTINE_DEFAULT_TIMEZONE", "Europe/London")

	return root


@pytest.fixture
def run (home: pathlib.Path) -> typing.Callable[..., typer.testing.Result]:
	"""Return a runner for the real CLI, failing loudly on an unexpected exit code."""

	runner = typer.testing.CliRunner()

	def invoke (
		*arguments: str, expect: int = 0, answers: str | None = None
	) -> typer.testing.Result:
		"""Run one command and check how it ended.

		The profile variable is cleared first, so each call behaves like a fresh shell.
		``--profile`` deliberately *exports* itself so that anything the process starts
		inherits the same instance (§12.5) — which in one process makes the choice stick to
		the next invocation, and a test that shared it would be testing the runner.

		``answers`` is what a person would type at a prompt, which is the only way to exercise
		a command's *declining* path — and a destructive command's refusal is as much of its
		behaviour as the act.
		"""

		# Each call is a fresh shell, and in a real one each command is its own process —
		# so the once-per-process configuration warning is once per command. Reset here
		# rather than per test, or the first `init` in a test consumes it for the rest.
		subroutine.cli.main._said_unknown_settings = False

		os.environ.pop(subroutine.config.PROFILE_VARIABLE, None)

		result = runner.invoke(subroutine.cli.main.app, list(arguments), input=answers)

		assert result.exit_code == expect, (
			f"'subroutine {' '.join(arguments)}' exited {result.exit_code}\n"
			f"{result.output}\n{result.exception!r}"
		)

		return result

	return invoke


# --------------------------------------------------------------------------------------
# Profile isolation (§12.5)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
	"name",
	[
		"2026",  # all digits — would become a path segment that reads as a number
		"a/b",  # a separator is a path, not a name
		"",
		" ",
		"-leading",
		"x" * (subroutine.config.MAX_PROFILE_NAME_LENGTH + 1),
	],
)
def test_an_unusable_profile_name_is_refused (name: str) -> None:
	"""§12.5 shapes a profile name like a workspace short name, and for the same reason."""

	with pytest.raises(ValueError):
		subroutine.config.check_profile_name(name)


@pytest.mark.parametrize("name", ["scratch", "test-2", "Work_1", "a"])
def test_a_usable_profile_name_is_accepted (name: str) -> None:
	"""The rule refuses what it must and nothing more."""

	assert subroutine.config.check_profile_name(name) == name


def test_a_profile_moves_every_directory_together (home: pathlib.Path) -> None:
	"""All four of an instance's files move, or the isolation is a half-measure."""

	default = (
		subroutine.config.config_home(),
		subroutine.config.data_home(),
		subroutine.config.state_home(),
	)

	subroutine.config.use_profile("scratch")

	moved = (
		subroutine.config.config_home(),
		subroutine.config.data_home(),
		subroutine.config.state_home(),
	)

	for before, after in zip(default, moved, strict=True):
		assert after == before / subroutine.config.PROFILES_DIRECTORY / "scratch"

	# And the database follows, which is the one that actually holds the work.
	assert "profiles/scratch" in subroutine.config.default_database_url()


def test_a_broken_profile_name_raises_rather_than_using_the_default (
	home: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""**The important one.** Falling back would act on the instance holding real work.

	A mistyped ``SUBROUTINE_PROFILE`` must not quietly resolve to the default instance — that
	is precisely the accident §12.5 exists to prevent, and it would be invisible.
	"""

	monkeypatch.setenv(subroutine.config.PROFILE_VARIABLE, "2026")

	with pytest.raises(ValueError):
		subroutine.config.config_home()


def test_profiles_are_listed_once_they_exist (home: pathlib.Path) -> None:
	"""``profile list`` reads the configuration root, so an instance appears when it is made."""

	assert subroutine.config.profile_names() == []

	for name in ("beta", "alpha"):
		subroutine.config.use_profile(name)
		subroutine.config.config_home().mkdir(parents=True)

	subroutine.config.use_profile(None)

	assert subroutine.config.profile_names() == ["alpha", "beta"]


def test_profile_directories_covers_all_three_roots (home: pathlib.Path) -> None:
	"""Destroying an instance has to remove all of it, so this is what it removes."""

	directories = subroutine.config.profile_directories("scratch")

	assert len(directories) == 3
	assert all(path.name == "scratch" for path in directories)
	assert len({path.parent.parent for path in directories}) == 3


def test_two_instances_do_not_see_each_other (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""End to end: the whole point of §12.5, through the real command surface."""

	run("init", "--workspace", "Real")
	run("add", "Keep me")

	run("--profile", "scratch", "init", "--workspace", "Scratch")
	run("--profile", "scratch", "add", "Throwaway")

	assert "Keep me" in run("ls").output
	assert "Throwaway" not in run("ls").output

	scratch = run("--profile", "scratch", "ls").output

	assert "Throwaway" in scratch
	assert "Keep me" not in scratch


def test_a_profile_behind_its_build_is_told_the_command_that_upgrades_it (
	run: typing.Callable[..., typer.testing.Result],
) -> None:
	"""`SR#5059`: the remedy left the profile out, so run as written it upgraded another instance.

	Found by the upgrade rehearsal of 2026-10-13: ``--profile scratch list`` over a database that
	was behind said to run ``subroutine db upgrade``, which acts on the default instance - there it
	found nothing to do, and the scratch instance went on refusing.
	"""

	run("init", "--workspace", "Real")
	run("--profile", "scratch", "init", "--workspace", "Scratch")

	database = next(
		directory / "subroutine.db"
		for directory in subroutine.config.profile_directories("scratch")
		if (directory / "subroutine.db").is_file()
	)

	# Assigned and closed rather than ``with``, which commits and does not close (`SR#1272`).
	opened = sqlite3.connect(database)

	try:
		opened.execute("UPDATE alembic_version SET version_num = '6c708db1582c'")
		opened.commit()

	finally:
		opened.close()

	refused = run("--profile", "scratch", "list", expect=1)

	assert "Run 'subroutine --profile scratch db upgrade'" in refused.output, refused.output


def test_without_a_profile_the_remedy_names_none (monkeypatch: pytest.MonkeyPatch) -> None:
	"""`SR#5059`: the default instance's remedy is the one every page and transcript quotes."""

	monkeypatch.delenv(subroutine.config.PROFILE_VARIABLE, raising=False)

	assert subroutine.db.migrate.upgrade_remedy() == (
		"Run 'subroutine db upgrade' - it backs up first, then migrates."
	)

	monkeypatch.setenv(subroutine.config.PROFILE_VARIABLE, "scratch")

	assert subroutine.db.migrate.mismatch_reason(None, "head") == (
		"This database has no Subroutine schema in it.",
		"Run 'subroutine --profile scratch init' to set it up.",
	)


def test_destroying_an_instance_takes_all_of_it (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""A disposable instance has to be genuinely disposable, including its backups."""

	run("--profile", "scratch", "init", "--workspace", "Scratch")

	assert "scratch" in run("profile", "list").output

	# The name has to be typed back, so a shell-history recall cannot delete an instance.
	run("profile", "destroy", "scratch", expect=1)
	run("profile", "destroy", "scratch", "--confirm", "scratch")

	assert subroutine.config.profile_names() == []

	for directory in subroutine.config.profile_directories("scratch"):
		assert not directory.exists()


def test_a_protected_instance_refuses_a_restore_without_agreement (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""Protection belongs to the instance, not to whoever remembers a flag (§12.5)."""

	run("init", "--workspace", "Real")
	run("add", "Keep me")
	taken = run("db", "backup")

	configuration = subroutine.config.config_file_path()

	with configuration.open("a", encoding="utf-8") as handle:
		handle.write("\nprotected = true\n")

	name = _backup_name(taken.output)
	refused = run("db", "restore", name, "--recover", expect=1)

	assert "protected" in refused.output

	# And it goes ahead when told to out loud.
	run("db", "restore", name, "--recover", "--yes")


def _damage (path: pathlib.Path) -> None:
	"""Scramble a SQLite database's schema page, leaving the header intact.

	How a crash or a bad disk actually leaves a file: the magic still says "SQLite", so it
	opens, and it fails on the first real read. Truncating it instead would be caught earlier
	by something else and would not reach the code these tests are about.
	"""

	with path.open("r+b") as handle:
		handle.seek(100)
		handle.write(b"\x00\xff" * 1998)


def test_a_rescue_restore_completes_when_the_damaged_database_cannot_be_copied (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#173`, and the worst defect the clean-room review found in this command.

	The safety copy is taken *first*, it reads the database being replaced, and its failure
	used to abort the restore — so ``db restore --recover`` failed on exactly the damaged
	database it exists for. §12.4's argument is that recovery works when nothing else does;
	a safety net that blocks the rescue is not a safety net.

	The escape hatch existed — ``--no-safety-backup`` — and was named in no document and in no
	message, so the operator meeting this at 2 a.m. had no way to find it.
	"""

	run("init", "--workspace", "Real")
	run("add", "Worth recovering")

	name = _backup_name(run("db", "backup").output)
	database = _settings().sqlite_path

	assert database is not None

	_damage(database)

	restored = run("db", "restore", name, "--recover", "--yes")

	assert "Restored" in restored.output
	assert "Worth recovering" in run("list").output


def test_a_lost_database_is_not_made_again_empty_by_the_next_command (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#4403`, NEW-C-1 of the verification of the cold review of 2026-10-04.

	With the data directory still there, the next command made an empty, world-readable file and
	said to run ``init``, so the answer for an instance nobody has set up could never be given.
	"""

	run("init", "--workspace", "Real")
	database = _settings().sqlite_path

	assert database is not None

	database.unlink()
	listed = run("list", expect=1)

	assert "no Subroutine instance has been set up here yet" in listed.output, listed.output
	assert not database.exists(), "the command made the database again"


@pytest.mark.parametrize("before", ["nothing", "a list", "an empty file"])
def test_a_restore_over_a_lost_database_asks_nothing (
	before: str, run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#4403`, R2-M3 of the cold review of 2026-10-04: the restore made the file itself.

	Asking for a set-aside schema connected to the absent file, creating it empty; the safety copy
	then refused it as damaged and asked whether to go on, so a restore run by nobody at a terminal
	exited 1 and left the empty file behind. **And the two older ways to an empty file**: a command
	run first, and one an older version left.
	"""

	run("init", "--workspace", "Real")
	run("add", "Worth recovering")
	name = _backup_name(run("db", "backup").output)
	database = _settings().sqlite_path

	assert database is not None

	database.unlink()

	if before == "a list":
		run("list", expect=1)

	if before == "an empty file":
		database.touch()

	restored = run("db", "restore", name, "--recover")

	assert "Restored" in restored.output and "Restore anyway" not in restored.output, restored.output
	assert database.stat().st_mode & 0o077 == 0, oct(database.stat().st_mode)
	assert "Worth recovering" in run("list").output


def test_a_safety_copy_that_fails_is_said_out_loud (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""The other half, and the one nothing would ever have reported.

	The first fix for `#173` suppressed the failure, so a restore that saved nothing printed
	exactly what one that saved everything printed. The operator was told it worked and found
	out there was no way back only on the day they wanted one — which is later than any other
	moment they could have been told.
	"""

	run("init", "--workspace", "Real")

	name = _backup_name(run("db", "backup").output)
	database = _settings().sqlite_path

	assert database is not None

	_damage(database)

	restored = run("db", "restore", name, "--recover", "--yes")

	assert "could not be backed up" in restored.output
	assert "no way back" in restored.output

	# And the healthy case still says where the copy went, so the sentence above is a
	# difference the operator can act on rather than one that is always printed.
	healthy = run("db", "restore", name, "--recover", "--yes")

	assert "was saved to" in healthy.output
	assert "could not be backed up" not in healthy.output


def test_declining_after_a_failed_safety_copy_restores_nothing (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path, piped: None
) -> None:
	"""It is the operator's call, which means "no" has to be a real answer.

	Going ahead regardless would be the old bug with better prose: only they know whether the
	state about to be overwritten was worth anything, and the refusal names what to do instead.
	"""

	run("init", "--workspace", "Real")

	name = _backup_name(run("db", "backup").output)
	database = _settings().sqlite_path

	assert database is not None

	_damage(database)

	refused = run("db", "restore", name, "--recover", expect=1, answers="n\n")

	assert "Nothing restored" in refused.output
	assert "--no-safety-backup" in refused.output


def _backup_name (output: str) -> str:
	"""Pull the written backup's filename out of what ``db backup`` printed."""

	for word in output.split():
		if word.endswith((".db", ".sql")):
			return pathlib.Path(word).name

	raise AssertionError(f"no backup filename in: {output}")


# --------------------------------------------------------------------------------------
# Backup, on both backends (§12.6)
# --------------------------------------------------------------------------------------


def test_a_backup_records_the_schema_it_was_taken_on (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""The value inside is the authority, and the filename echoes it (§12.6).

	Runs on both backends: ``VACUUM INTO`` and ``pg_dump`` are different mechanisms and the
	property they have to share is that the copy says which schema it holds.
	"""

	written = subroutine.db.backup.take(engine, _settings())
	head = subroutine.db.migrate.head_revision()

	assert written.path.is_file()
	assert written.size_bytes > 0
	assert written.schema_head == head

	# Read back out of the file, not off its name.
	assert subroutine.db.backup.head_in(written.path) == head
	assert head is not None and head in written.name


def test_a_file_that_is_not_a_backup_is_refused (home: pathlib.Path, tmp_path: pathlib.Path) -> None:
	"""Told plainly, rather than reported as a backup with no schema version."""

	stray = tmp_path / "notes.db"
	stray.write_text("this is not a database", encoding="utf-8")

	with pytest.raises(subroutine.errors.BadRequest):
		subroutine.db.backup.head_in(stray)

	unknown = tmp_path / "notes.txt"
	unknown.write_text("nor is this", encoding="utf-8")

	with pytest.raises(subroutine.errors.BadRequest):
		subroutine.db.backup.head_in(unknown)


def test_a_newer_schema_is_refused_and_an_equal_one_is_not (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path, tmp_path: pathlib.Path
) -> None:
	"""§12.6's asymmetry. Refusing the newer case is the only honest answer available."""

	written = subroutine.db.backup.take(engine, _settings())

	# Equal: this installation took it, so it can put it back.
	assert subroutine.db.backup.check_restorable(written.path) == (
		subroutine.db.migrate.head_revision()
	)

	forged = _with_schema_head(engine, "ffffffffffff", tmp_path)

	with pytest.raises(subroutine.errors.SchemaMismatch):
		subroutine.db.backup.check_restorable(forged)


def test_the_core_tables_are_still_tables_this_schema_has () -> None:
	"""`#928`'s floor stays honest, or every backup becomes unrestorable in silence.

	``CORE_TABLES`` names what a file must contain to be a backup at all. It is deliberately
	the *initial* migration's tables rather than today's, so that an older backup still passes
	— but that means nothing else notices if one is ever dropped, and the failure would be a
	refusal to restore anything rather than an error anybody could read.
	"""

	live = set(subroutine.db.base.Base.metadata.tables)

	# `alembic_version` is Alembic's and is not in our metadata, so it is excused by name
	# rather than by weakening the comparison.
	assert subroutine.db.backup.CORE_TABLES - {"alembic_version"} <= live


def test_a_file_that_records_a_schema_and_holds_no_database_is_refused (
	tmp_path: pathlib.Path,
) -> None:
	"""`#928`. A schema version is one string, and one string is not a database.

	Measured before the fix: a 12 KB file holding ``alembic_version`` and a table called
	``loot`` was accepted, installed over the live database, and reported as a success.
	"""

	forged = tmp_path / "forged.db"
	connection = sqlite3.connect(forged)

	try:
		connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
		connection.execute(
			"INSERT INTO alembic_version VALUES (?)", (subroutine.db.migrate.head_revision(),)
		)
		connection.execute("CREATE TABLE loot (secret TEXT)")
		connection.commit()

	finally:
		connection.close()

	with pytest.raises(subroutine.errors.BadRequest) as refused:
		subroutine.db.backup.check_restorable(forged)

	# Named, because "this is not a backup" and "this backup is too new" send the reader to
	# completely different places.
	assert "missing" in str(refused.value)
	assert "task" in str(refused.value)


def test_a_dump_that_runs_a_command_is_refused (tmp_path: pathlib.Path) -> None:
	"""`#928`. ``psql --file`` executes backslash commands, so a backup is code until read.

	Reproduced before the fix with the restore's own invocation: ``\\!`` ran and psql exited 0.

	**Since `SR#1554` this guards the *legacy* path only**, and it is worth saying which: nothing
	writes a `.sql` backup any more, so what this covers is the files an earlier version left
	behind. The scan is still not a boundary — `SR#1553` drove five shapes past it and one of
	them is asserted in `test_a_forged_backup_cannot_run_a_command_when_it_is_restored`. What
	closed the class is the format, not this.
	"""

	dump = tmp_path / "hostile.sql"
	dump.write_text(
		"SET client_encoding = 'UTF8';\n"
		"\\! touch /tmp/owned\n"
		"CREATE TABLE alembic_version (version_num character varying(32));\n"
	)

	with pytest.raises(subroutine.errors.BadRequest) as refused:
		subroutine.db.backup.refuse_unsafe_commands(dump)

	# The line number, because a dump is thousands of lines and "somewhere in here" is not
	# something an operator can act on.
	assert "line 2" in str(refused.value)


@pytest.mark.skipif(os.getuid() == 0, reason="root reads a 0000 file, so there is nothing to refuse")
def test_a_backup_that_cannot_be_read_is_refused_rather_than_crashing (
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#1695`, found on a real node and reproduced here. Verified against the 0.8.7 wheel.

	``db restore`` pointed at a dump it cannot read raised ``PermissionError`` through Typer and
	wrote a crash report asking the operator to open an issue. **It lands at the worst moment**:
	a restore is what somebody runs when something has already gone wrong, and permissions are
	most likely to be wrong exactly then — a dump copied between machines, pulled from object
	storage as root, or carried into a ``DynamicUser`` unit's state directory by a root process,
	which is how this was found.

	**All three readers, not the one that was reported.** The item was found through
	``head_in``; ``tables_in`` and ``refuse_unsafe_commands`` read the same path, so guarding
	only the first would have moved the crash two functions along. They share one reader now,
	which is why this asserts all three rather than the reported route.

	**The SQLite side is deliberately not in scope and is checked anyway** — it opens through
	``sqlite3``, whose ``OperationalError`` was already caught and reported, so there was never
	a crash there and there is nothing to change.

	Skipped as root, which reads a ``0000`` file happily — the condition the test creates does
	not exist for that account, and asserting a refusal would fail for a correct reason.
	"""

	dump = tmp_path / "unreadable.sql"
	dump.write_text(
		"COPY public.alembic_version (version_num) FROM stdin;\na986838fadc4\n\\.\n"
	)
	dump.chmod(0o000)

	try:
		for reading in (
			subroutine.db.backup.head_in,
			subroutine.db.backup.tables_in,
			subroutine.db.backup.refuse_unsafe_commands,
		):
			with pytest.raises(subroutine.errors.BadRequest) as refused:
				reading(dump)

			# **The file and the reason**, because "could not be read" alone does not tell an
			# operator whether to fix a permission, a mount or a filename.
			assert "unreadable.sql" in str(refused.value), reading.__name__
			assert "Permission denied" in str(refused.value), reading.__name__

	finally:
		# Restored so `tmp_path` can be cleaned up on every platform.
		dump.chmod(0o600)


def test_data_that_begins_with_a_backslash_is_not_read_as_a_command (
	tmp_path: pathlib.Path,
) -> None:
	"""`#928`'s other half, and the one a careless scan gets wrong.

	Inside a ``COPY … FROM stdin;`` block a leading backslash is data — ``\\N`` is how every
	NULL is written — and the block ends at a lone ``\\.``. A scan that does not track which
	of the two it is reading refuses ordinary rows, so both directions are asserted here.
	"""

	body = (
		"COPY public.task (id, title) FROM stdin;\n"
		"\\N\tsomething\n"
		"\\.\n"
		"CREATE TABLE alembic_version (version_num character varying(32));\n"
	)

	inside = tmp_path / "ordinary.sql"
	inside.write_text(body)

	subroutine.db.backup.refuse_unsafe_commands(inside)

	# The same file with a command *after* the block closes must still be refused, or the
	# tolerance above is simply a scan that stopped looking.
	after = tmp_path / "after.sql"
	after.write_text(body + "\\i /etc/passwd\n")

	with pytest.raises(subroutine.errors.BadRequest):
		subroutine.db.backup.refuse_unsafe_commands(after)


def test_a_backup_whose_pages_do_not_hold_together_is_refused (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path, tmp_path: pathlib.Path
) -> None:
	"""`#928`. The size and the schema head are both satisfied by a torn file.

	This is the check that reads the pages. Falsified by corrupting a copy in place, which
	keeps the length identical and leaves the header — and therefore the recorded schema —
	perfectly readable.
	"""

	if engine.dialect.name != "sqlite":
		pytest.skip("The page check is SQLite's; a dump is a script, and truncation is size.")

	written = subroutine.db.backup.take(engine, _settings())

	torn = tmp_path / "torn.db"
	original = written.path.read_bytes()

	# Past the header and into the b-tree, and the same length, so every other check passes.
	damaged = original[:2048] + bytes(len(original) - 4096) + original[-2048:]
	torn.write_bytes(damaged)

	assert len(torn.read_bytes()) == len(original)

	with pytest.raises(subroutine.errors.ServiceUnavailable):
		subroutine.db.backup._refuse_a_corrupt_copy(torn)


def _with_schema_head (
	engine: sqlalchemy.engine.Engine, head: str, into: pathlib.Path
) -> pathlib.Path:
	"""Take a real backup that records a different schema head, standing in for another version.

	The only way to test the refusal: there is one migration head in this tree, so no
	*genuinely* newer backup can be produced from it.

	**It moves the head in the database and takes an ordinary backup**, rather than editing the
	written file. `SR#1554` made a PostgreSQL backup a compressed archive, so the revision is no
	longer a string sitting in text somebody can replace — and a fixture that rewrote bytes
	would be testing a file this program cannot produce. Going through :func:`take` also keeps
	the filename, the size and the counts consistent with each other, which is what
	``check_restorable`` reads.

	The head is put back in a ``finally``, because every other test on this engine would
	otherwise see a database claiming a revision that does not exist.
	"""

	current = subroutine.db.migrate.head_revision()

	assert current is not None

	def record (revision: str) -> None:
		"""Say which migration this database is at, without running one."""

		with engine.begin() as connection:
			connection.exec_driver_sql(
				"UPDATE alembic_version SET version_num = :revision".replace(
					":revision", "?" if engine.dialect.name == "sqlite" else "%s"
				),
				(revision,),
			)

	record(head)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		record(current)

	target = into / written.path.name
	shutil.move(str(written.path), target)

	return target


def test_pruning_keeps_the_newest_and_refuses_to_keep_none (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""Nothing is deleted unless asked, and "keep zero" is not a thing anyone means."""

	moment = datetime.datetime(2026, 7, 30, 12, 0, tzinfo=datetime.UTC)

	for offset in range(3):
		subroutine.db.backup.take(
			engine, _settings(), moment=moment + datetime.timedelta(minutes=offset)
		)

	assert len(subroutine.db.backup.catalogue(_settings())) == 3

	with pytest.raises(subroutine.errors.ValidationError):
		subroutine.db.backup.prune(_settings(), keep=0)

	assert len(subroutine.db.backup.catalogue(_settings())) == 3

	subroutine.db.backup.prune(_settings(), keep=1)
	remaining = subroutine.db.backup.catalogue(_settings())

	assert len(remaining) == 1
	assert remaining[0].taken_at == moment + datetime.timedelta(minutes=2)


# --------------------------------------------------------------------------------------
# Restore, on a database this file owns (§12.6a)
# --------------------------------------------------------------------------------------


@pytest.fixture(params=["sqlite", "postgresql"])
def own_database (
	request: pytest.FixtureRequest, home: pathlib.Path, tmp_path: pathlib.Path
) -> typing.Iterator[str]:
	"""Yield a database URL this test owns outright, on each backend in turn.

	**Not the shared engine.** Restoring on PostgreSQL drops and recreates ``public``, and the
	session-scoped database is where the rest of the suite lives. So a restore test gets its own
	database and drops it afterwards.
	"""

	if request.param == "sqlite":
		yield f"sqlite:///{tmp_path / 'own.db'}"

		return

	reason = conftest._postgres_unavailable_reason()

	if reason is not None:
		if conftest.REQUIRE_POSTGRES:
			pytest.fail(reason)

		pytest.skip(reason)

	name = conftest.throwaway_name("restore")
	admin = sqlalchemy.create_engine(
		conftest.POSTGRES_ADMIN_URL, isolation_level="AUTOCOMMIT"
	)

	try:
		with admin.connect() as connection:
			connection.execute(sqlalchemy.text(f'DROP DATABASE IF EXISTS "{name}"'))
			connection.execute(sqlalchemy.text(f'CREATE DATABASE "{name}"'))

		yield conftest.with_database(conftest.POSTGRES_ADMIN_URL, name)

		with admin.connect() as connection:
			connection.execute(sqlalchemy.text(f'DROP DATABASE IF EXISTS "{name}"'))

	finally:
		admin.dispose()


def test_a_restore_puts_the_data_back (
	own_database: str,
) -> None:
	"""The whole point: what was lost comes back, on both backends."""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	_forget_the_instance_row(own_database)

	assert _instance_id(own_database) is None

	engine = subroutine.db.session.create_engine(own_database)

	try:
		_restored(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	# Recovered, and it kept the identity it had — agents and configuration refer to it.
	assert _instance_id(own_database) == identity


def test_a_postgresql_restore_that_is_stopped_leaves_the_database_as_it_was (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4002`, M-5 of the cold review of 2026-09-30, and NEW-1 of its verification.

	The schema was dropped in a transaction of its own and only then loaded, so a load stopped at
	its time limit - or failing any other way - rolled back into an empty schema. **Stopped here
	after it has begun, the database is as it was**, and says so; and a restore that goes through
	leaves nothing set aside behind it.
	"""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())
		postgresql = not subroutine.db.backup._is_sqlite(engine)

	finally:
		engine.dispose()

	if not postgresql:
		return

	real = subroutine.db.backup._run

	def stopped (command: list[str], *, what: str, secrets: dict[str, str] | None = None) -> str:
		"""Stop the load as the time limit stops it, and let every other tool run."""

		if "--single-transaction" in command:
			raise subroutine.errors.ServiceUnavailable(
				f"{what} was still running after 10 minutes, so it was stopped before it finished."
			)

		return real(command, what=what, secrets=secrets)

	monkeypatch.setattr(subroutine.db.backup, "_run", stopped)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
			subroutine.db.backup.restore(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	assert "left as it was before the restore" in refused.value.detail, refused.value.detail
	assert _instance_id(own_database) == identity, "a stopped restore took the database with it"

	monkeypatch.setattr(subroutine.db.backup, "_run", real)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		subroutine.db.backup.restore(engine, written.path, as_clone=False)

		with engine.connect() as connection:
			left: list[str] = list(
				connection.execute(
					sqlalchemy.text(
						"SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE :aside"
					),
					{"aside": f"{subroutine.db.backup._SET_ASIDE}%"},
				).scalars()
			)

	finally:
		engine.dispose()

	assert left == [], f"a restore that went through left the old schema behind: {left}"
	assert _instance_id(own_database) == identity


def _set_aside_schemas (database_url: str) -> list[str]:
	"""Return the set-aside schemas a database holds, asked directly."""

	engine = subroutine.db.session.create_engine(database_url)

	try:
		with engine.connect() as connection:
			return subroutine.db.migrate.set_aside_on(connection)

	finally:
		engine.dispose()


def test_an_emptied_database_beside_set_aside_data_is_never_told_to_init (
	own_database: str,
) -> None:
	"""`#4281` (M10 of the cold review of 2026-10-03), decision `#4302`: stopped before the load.

	A restore stopped after it set ``public`` aside and before the backup loaded leaves an empty
	``public`` beside the data. Every command then said *Run 'subroutine init' to set it up*, which
	made an empty-looking instance beside the hidden data. And a restore over it is refused,
	naming the schema, so it cannot be buried under a second one.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)
	aside = f"{subroutine.db.backup._SET_ASIDE}_0badc0de"

	try:
		if subroutine.db.backup._is_sqlite(engine):
			return

		written = subroutine.db.backup.take(engine, _settings())

		with engine.begin() as connection:
			connection.exec_driver_sql(f'ALTER SCHEMA public RENAME TO "{aside}"')
			connection.exec_driver_sql("CREATE SCHEMA public")

		engine.dispose()
		client = subroutine.clients.local.Client(
			subroutine.connections.Connection(name="local"),
			subroutine.config.Settings(dev_mode=True),
			session_factory=subroutine.db.session.create_session_factory(engine),
		)

		with client, pytest.raises(subroutine.errors.SchemaMismatch) as told:
			client.me()

		with pytest.raises(subroutine.errors.RestoreUnfinished) as refused:
			subroutine.db.backup.restore(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	assert aside in told.value.detail, told.value.detail
	assert "init" not in (told.value.hint or ""), told.value.hint
	assert aside in refused.value.detail and "RENAME TO public" in (refused.value.hint or "")
	assert _set_aside_schemas(own_database) == [aside], "the refusal touched what was set aside"


def test_nothing_builds_beside_set_aside_data_and_every_report_names_it (
	own_database: str,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#4398`, R2-L3 of the cold review of 2026-10-04, decision `#4399`: stopped before the load.

	``init`` said *Ready.* and ``db migrate`` built a fresh schema beside the set-aside data, an
	instance that looked like a working one with nothing in it; ``db current``, ``db upgrade`` and
	``db backup`` pointed at ``init`` or ``db upgrade``. Each now names the schema, and nothing is
	built.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)
	aside = f"{subroutine.db.backup._SET_ASIDE}_0badc0de"

	try:
		if subroutine.db.backup._is_sqlite(engine):
			return

		with engine.begin() as connection:
			connection.exec_driver_sql(f'ALTER SCHEMA public RENAME TO "{aside}"')
			connection.exec_driver_sql("CREATE SCHEMA public")

	finally:
		engine.dispose()

	monkeypatch.setenv("SUBROUTINE_DATABASE_URL", own_database)

	for command in (("init",), ("db", "migrate"), ("db", "upgrade", "--yes"), ("db", "backup")):
		refused = run(*command, expect=1)

		assert aside in refused.output and "init'" not in refused.output, (command, refused.output)

	current = run("db", "current")

	assert aside in current.output and "init'" not in current.output, current.output
	engine = subroutine.db.session.create_engine(own_database)

	try:
		assert subroutine.db.migrate.current_revision(engine) is None, "something was built"

	finally:
		engine.dispose()

	assert _set_aside_schemas(own_database) == [aside], "what was set aside was touched"


def test_a_restore_whose_last_drop_fails_has_finished_and_says_so (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#4398`, R2-L3 of the cold review of 2026-10-04: the final drop failing.

	The answer said the database could not be reached, about a restore that had loaded, and a clone
	kept the source's identity, since it was given its own after the drop. It finishes now, says
	which schema is left and how to drop it, and a clone has its own identity first.
	"""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		if subroutine.db.backup._is_sqlite(engine):
			return

		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	def held (engine: sqlalchemy.engine.Engine, aside: str) -> None:
		"""Fail the drop, as a lock held elsewhere fails it."""

		raise sqlalchemy.exc.OperationalError("DROP SCHEMA", {}, Exception("lock timeout"))

	monkeypatch.setattr(subroutine.db.backup, "_drop_aside", held)
	said: list[str] = []
	engine = subroutine.db.session.create_engine(own_database)

	try:
		subroutine.db.backup.restore(engine, written.path, as_clone=True, said=said.append)

	finally:
		engine.dispose()

	left = _set_aside_schemas(own_database)

	assert len(left) == 1 and len(said) == 1, (left, said)
	assert "The restore finished" in said[0] and left[0] in said[0], said
	assert _instance_id(own_database) not in (None, identity), "the clone kept the source's id"


def test_a_schema_set_aside_beside_restored_data_is_left_out_of_backups_and_named (
	own_database: str, home: pathlib.Path
) -> None:
	"""`#4281`, decision `#4302`: stopped after the load, as a kill of the parent alone leaves it.

	The restored data is in place and what it replaced is in a schema nothing named. Every later
	backup carried that schema, and restoring one failed - the restore makes a schema of that
	name itself. Measured besides: ``--schema=public``, the review's remedy, made every backup
	unrestorable for the same reason about ``public``.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)
	aside = f"{subroutine.db.backup._SET_ASIDE}_0badc0de"

	try:
		if subroutine.db.backup._is_sqlite(engine):
			return

		with engine.begin() as connection:
			connection.exec_driver_sql(f'CREATE SCHEMA "{aside}"')
			connection.exec_driver_sql(f'CREATE TABLE "{aside}".what_was_replaced (kept integer)')

		written = subroutine.db.backup.take(engine, _settings())
		found = subroutine.diagnosis._the_set_aside(
			subroutine.config.Settings(dev_mode=True, database_url=own_database)
		)

		with engine.begin() as connection:
			connection.exec_driver_sql(f'DROP SCHEMA "{aside}" CASCADE')

		engine.dispose()
		subroutine.db.backup.restore(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	assert written.left_out == (aside,)
	assert [one.ok for one in found] == [False] and aside in found[0].detail, found
	assert _set_aside_schemas(own_database) == [], "the backup carried the set-aside schema"


def test_a_restore_that_cannot_put_the_old_schema_back_says_where_the_data_is (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#4281`: the load failed, and so did putting the database back.

	The operator was told to check ``database_url``, while every row they had was in a schema
	with a random name that nothing would mention again.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		if subroutine.db.backup._is_sqlite(engine):
			return

		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	real = subroutine.db.backup._run

	def stopped (command: list[str], *, what: str, secrets: dict[str, str] | None = None) -> str:
		"""Fail the load, as a backup that will not load fails it, and run every other tool."""

		if "--single-transaction" in command:
			raise subroutine.errors.BadRequest(f"{what} could not load it.")

		return real(command, what=what, secrets=secrets)

	def unreachable (engine: sqlalchemy.engine.Engine, aside: str) -> None:
		"""Fail to put it back, as a lost connection fails it."""

		raise sqlalchemy.exc.OperationalError("ALTER SCHEMA", {}, Exception("connection lost"))

	monkeypatch.setattr(subroutine.db.backup, "_run", stopped)
	monkeypatch.setattr(subroutine.db.backup, "_put_back", unreachable)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
			subroutine.db.backup.restore(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	left = _set_aside_schemas(own_database)

	assert len(left) == 1, left
	assert left[0] in refused.value.detail and "could not load it" in refused.value.detail


def test_a_postgresql_backup_is_an_archive_that_no_command_can_be_written_into (
	own_database: str,
) -> None:
	"""`SR#1554`. The fix is that the vector cannot exist, not that it is searched for.

	`SR#928` guarded a plain dump by scanning it for `psql` meta-commands, and `SR#1553` drove
	five shapes past that scan. **What closes the class is the format**: a custom-format archive
	is read by ``pg_restore``, which has no meta-command lexer at all.

	Asserted on what :func:`take` *writes*, because that is the property — a scan that can be
	evaded is still there for the `.sql` files taken before this and is deliberately not the
	thing being relied on.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())
		postgresql = not subroutine.db.backup._is_sqlite(engine)

	finally:
		engine.dispose()

	if not postgresql:
		assert written.path.suffix == subroutine.db.backup.SQLITE_SUFFIX

		return

	assert written.path.suffix == subroutine.db.backup.POSTGRESQL_ARCHIVE_SUFFIX
	assert subroutine.db.backup.is_archive(written.path)

	# **The archive's own magic number**, so this fails if `--format=custom` is ever dropped
	# while the suffix stays — which is the shape that would leave the name saying one thing
	# and the bytes another.
	assert written.path.read_bytes()[:5] == b"PGDMP"

	# The scan does not apply, and that is a statement about the file rather than about the
	# scan: there is nothing in an archive for it to read.
	subroutine.db.backup.refuse_unsafe_commands(written.path)

	# And the reads that used to regex the text still answer, through `pg_restore`.
	assert subroutine.db.backup.head_in(written.path) == subroutine.db.migrate.head_revision()
	assert "task" in subroutine.db.backup.tables_in(written.path)


def test_a_forged_backup_cannot_run_a_command_when_it_is_restored (
	own_database: str, tmp_path: pathlib.Path,
) -> None:
	"""`SR#1554`, and it is the cold reviewer's own reproduction turned into a guard.

	They took a genuine 87 KB backup, appended four lines, and ``db restore --recover --yes``
	**executed the shell command and reported success**. Nothing said a command had run.

	**The payload is the mid-line shape rather than a leading ``\\!``**, and that is what makes
	this falsifiable. Driven on 2026-09-02 against a scratch database: ``SELECT 1; \\! touch …``
	is *allowed* by :func:`refuse_unsafe_commands` — its `_META_COMMAND` anchors at line start —
	and `psql` runs it. So a naive payload would be caught by the scan and this test would pass
	against the defect it was written for, which is this project's most-recorded shape of
	useless test.

	What closes it is that :func:`take` writes a ``pg_dump`` archive now: ``pg_restore`` has no
	meta-command lexer, so bytes appended to the file are read as nothing at all. Measured both
	ways before this was written — the archive ignored the appended text and the plain script
	ran it.

	**SQLite is exercised too and the vector never existed there**, because a `.db` backup is a
	database rather than a script. Running it on both is what keeps this a statement about the
	backup mechanism rather than about one backend.
	"""

	marker = tmp_path / "executed"

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	# Appended to a real backup, exactly as the reviewer did: everything before this point is a
	# file the program itself wrote and would happily restore.
	with written.path.open("ab") as forged:
		forged.write(f"\nSELECT 1; \\! touch {marker}\n".encode())

	_forget_the_instance_row(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		# **Refusing is a fine outcome and so is restoring it as inert bytes.** The property is
		# that nothing runs, not which way the file is declined — a corrupt archive and an
		# ignored trailer are both honest answers, and pinning one would freeze an
		# implementation detail of `pg_restore`.
		with contextlib.suppress(subroutine.errors.SubroutineError):
			_restored(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	assert not marker.exists(), (
		"a backup with a command appended to it executed that command when it was restored"
	)

	# And the restore either happened or did not; what must not happen is a half-restore that
	# also ran something. Checked because `--single-transaction` is what makes that true.
	assert _instance_id(own_database) in (identity, None)


def test_a_recovery_refuses_another_instance_s_backup_and_takes_one_into_nothing (
	own_database: str,
) -> None:
	"""`SR#5308`, NEW-C-1: a backup of one instance, recovered where another now lives, is refused.

	The database is seeded, backed up, and given a second identity in place of the first, which
	is two instances on one database as a recovery would meet them. The check refuses, naming
	both, and changes nothing; with no instance left there it lets the backup in, as onto a fresh
	machine, and the backup then recovers into its own instance.
	"""

	subroutine.db.migrate.upgrade(own_database)
	first = _seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	assert str(subroutine.db.backup.instance_in(written.path)[0]) == first  # type: ignore[index]

	_forget_the_instance_row(own_database)
	second = _seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		with pytest.raises(subroutine.errors.ValidationError) as refused:
			subroutine.db.backup.check_same_instance(engine, written.path)

		said = str(refused.value)

		assert first in said and second in said, said
		assert "Test instance" not in said, "a name both share was said as if it told them apart"
		assert "--as-clone" in str(refused.value.hint), refused.value.hint
		assert _instance_id(own_database) == second, "a refusal changed the database"

		# Named where the names differ, as two instances renamed apart are.
		with engine.begin() as connection:
			connection.exec_driver_sql("UPDATE instance SET name = 'Real'")

		with pytest.raises(subroutine.errors.ValidationError) as named:
			subroutine.db.backup.check_same_instance(engine, written.path)

		assert f"another instance, Test instance ({first}), than this one, Real ({second})," in (
			str(named.value)
		), named.value

		_forget_the_instance_row(own_database)
		subroutine.db.backup.check_same_instance(engine, written.path)
		_restored(engine, written.path, as_clone=False)

		assert _instance_id(own_database) == first

		# And its own backup recovers into it, which is what a recovery is for.
		subroutine.db.backup.check_same_instance(engine, written.path)

	finally:
		engine.dispose()


def _initialised (url: str) -> None:
	"""Set this database up as ``init`` does, and write nothing more."""

	engine = subroutine.db.session.create_engine(url)

	try:
		factory = subroutine.db.session.create_session_factory(engine)

		with subroutine.db.session.session_scope(factory) as session:
			subroutine.domain.bootstrap.initialise(
				session, username="laurence", instance_name="MetaCortex"
			)

	finally:
		engine.dispose()


def test_only_what_init_writes_counts_as_untouched (own_database: str) -> None:
	"""`SR#5518`, decision `#5515`: an instance ``init`` has just made, and nobody has used, takes a
	recovery, since the hosting guide's fresh machine has run ``init``.

	**Anything used since is seen**: a row in a table ``init`` does not write - here a tag, as a
	token, a calendar feed or a saved view would be, none of which leaves an event - and an event
	naming somebody as its actor. A test of tasks, documents and events alone missed the first.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_initialised(own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		assert subroutine.db.backup.untouched_since_init(engine)

		with engine.begin() as connection:
			workspace = connection.exec_driver_sql("SELECT id FROM workspace").scalar()
			account = connection.exec_driver_sql('SELECT id FROM "user"').scalar()

		factory = subroutine.db.session.create_session_factory(engine)

		with subroutine.db.session.session_scope(factory) as session:
			session.add(
				subroutine.db.models.vocabulary.Tag(
					workspace_id=uuid.UUID(str(workspace)), name="kept", name_normalized="kept"
				)
			)

		assert not subroutine.db.backup.untouched_since_init(engine), "a tag was overlooked"

		with engine.begin() as connection:
			connection.exec_driver_sql("DELETE FROM tag")

		assert subroutine.db.backup.untouched_since_init(engine)

		with engine.begin() as connection:
			connection.execute(
				sqlalchemy.text("UPDATE event SET actor_user_id = :account"), {"account": account}
			)

		assert not subroutine.db.backup.untouched_since_init(engine), "an actor was overlooked"

	finally:
		engine.dispose()


def test_a_recovery_over_an_instance_init_has_just_made_goes_ahead (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#5518`, M-2 of the cold review of 2026-11-30: install, ``init``, then restore - the
	commonest recovery - was refused, and offered only ``--as-clone``, which gives up the identity.

	It goes ahead now, takes the backup's identity, and clears the context stored against the one
	``init`` made, which names a workspace nothing holds any more.
	"""

	run("--profile", "scratch", "init", "--workspace", "Scratch")
	run("--profile", "scratch", "add", "Collect the package from reception")
	run("--profile", "scratch", "db", "backup")
	(taken,) = [
		found
		for root in subroutine.config.profile_directories("scratch")
		for found in sorted(root.rglob("subroutine-scratch-*.db"))
	]
	theirs = subroutine.db.backup.instance_in(taken)

	run("init", "--workspace", "Real")
	run("use", "real")
	context = subroutine.config.state_home() / "context.toml"

	assert context.exists()

	restored = run("db", "restore", str(taken), "--recover", "--yes")
	said = " ".join(restored.output.split())

	assert theirs is not None
	assert subroutine.clients.local.instance_id(_settings()) == theirs[0], said
	assert "in place of the one init made here" in said, said
	assert not context.exists(), "the context still names what init made"
	assert "Collect the package from reception" in run("list").output


def test_a_recovery_into_an_instance_used_since_init_names_the_way_through (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#5518`: a token issued is use, though no event records it, so the recovery is refused -
	and the refusal names setting this database aside, beside ``--as-clone``."""

	run("--profile", "scratch", "init", "--workspace", "Scratch")
	run("--profile", "scratch", "db", "backup")
	(taken,) = [
		found
		for root in subroutine.config.profile_directories("scratch")
		for found in sorted(root.rglob("subroutine-scratch-*.db"))
	]

	run("init", "--workspace", "Real")
	run("token", "create", "--title", "Laurence's laptop")
	ours = subroutine.clients.local.instance_id(_settings())
	refused = run("db", "restore", str(taken), "--recover", "--yes", expect=1)
	said = " ".join(refused.output.split())

	assert "If this instance is new and that backup is the one coming back, move" in said, said
	assert "aside and run" in said and "--recover' again" in said, said
	assert "--as-clone" in said, said
	assert subroutine.clients.local.instance_id(_settings()) == ours


def test_a_database_holding_no_table_has_nothing_to_save (own_database: str) -> None:
	"""`SR#5518`, NEW-B-1 of the verification of the cold review of 2026-11-30: on PostgreSQL a
	database dropped and created again to take a recovery - the way through its refusal names - was
	copied before the restore, called already damaged, and the restore asked whether to go on. An
	empty SQLite file has had nothing to save since `#4403`, and a server's empty database now has
	nothing either."""

	settings = subroutine.config.Settings(dev_mode=True, database_url=own_database)

	assert subroutine.cli.main._nothing_to_save(settings)

	subroutine.db.migrate.upgrade(own_database)

	assert not subroutine.cli.main._nothing_to_save(settings)


def test_a_recovery_into_a_database_that_cannot_be_read_goes_ahead (tmp_path: pathlib.Path) -> None:
	"""`SR#5308`, decided in `#5285`: a database that cannot be read holds no instance."""

	unreadable = tmp_path / "unreadable.db"
	unreadable.write_bytes(b"not a database at all, and long enough to look like one\n" * 64)
	backup = tmp_path / "subroutine-scratch-20261117T120000Z-0123456789ab.db"
	backup.write_bytes(b"")
	engine = sqlalchemy.create_engine(f"sqlite:///{unreadable}")

	try:
		subroutine.db.backup.check_same_instance(engine, backup)

	finally:
		engine.dispose()


def test_recovering_another_profile_s_backup_is_refused_before_anything_is_set_aside (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#5308`, as it was met: scratch's backup recovered into the default instance went ahead.

	Afterwards both claimed scratch's identity. **Refused before the safety copy**, so nothing is
	replaced or set aside, and the default instance keeps its own; as a clone, the same backup
	goes ahead with an identity of its own.
	"""

	run("--profile", "scratch", "init", "--workspace", "Scratch")
	run("--profile", "scratch", "db", "backup")
	(taken,) = [
		found
		for root in subroutine.config.profile_directories("scratch")
		for found in sorted(root.rglob("subroutine-scratch-*.db"))
	]
	theirs = subroutine.db.backup.instance_in(taken)

	run("init", "--workspace", "Real")
	run("add", "Keep me")

	ours = subroutine.clients.local.instance_id(_settings())
	kept = sorted(subroutine.db.backup.directory(_settings()).iterdir())
	refused = run("db", "restore", str(taken), "--recover", "--yes", expect=1)
	said = " ".join(refused.output.split())

	assert theirs is not None and ours is not None and theirs[0] != ours
	assert "was taken from another instance" in said and "--as-clone" in said, said
	assert subroutine.clients.local.instance_id(_settings()) == ours
	assert sorted(subroutine.db.backup.directory(_settings()).iterdir()) == kept, (
		"something was set aside before the refusal"
	)
	assert "Keep me" in run("list").output

	run("db", "restore", str(taken), "--as-clone", "--yes")

	assert subroutine.clients.local.instance_id(_settings()) not in (None, ours, theirs[0])


def test_a_clone_keeps_the_data_and_takes_a_new_identity (
	own_database: str,
) -> None:
	"""§12.6a: two live instances may never claim one ``instance_id``.

	The failure this prevents is invisible at restore time — ``refuse_duplicate_instances``
	starts refusing legitimate fan-out, and an agent files two datasets under one cache key.
	"""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	engine = subroutine.db.session.create_engine(own_database)

	try:
		_restored(engine, written.path, as_clone=True)

	finally:
		engine.dispose()

	restored = _instance_id(own_database)

	assert restored is not None
	assert restored != identity


#: What a refusal says when something else is connected to the database (`#171`).
#:
#: `#377`. These tests each own their database outright, so this refusal is never a legitimate
#: outcome for one of them — and when it fires it *pre-empts* the check under test, which then
#: reports an opaque substring mismatch about a message it never expected to see.
_IN_USE = "using this database"


def _refusal (raised: subroutine.errors.SubroutineError) -> str:
	"""Return a refusal's text, failing loudly where it is `#377`'s race instead.

	**Twice this cost most of a session** (`#377`, and `#284` before it was merged into it).
	The assertion read ``assert 'runs on' in 'Something else is using this database: 1 other
	connection'`` — true of nothing, about a database the change in flight had never touched,
	in a test whose name mentions engines. Both times it was read as a regression from whatever
	was being worked on, and both times it passed on a re-run.

	**The cause has never been identified and this does not claim to fix it.** `#725` measured
	four hypotheses away — a lingering ``pg_dump``, a disposed pool's backend, an autovacuum
	worker, and 504 restore runs under eight-way parallel load with no reproduction — and
	shipped the two things `#377` asked for: the refusal names the connection rather than
	counting it, and it is asked twice so something on its way out does not count. There has
	been no sighting since the day that landed.

	What this adds is the cheap half that holds whatever the cause turns out to be: **a failure
	that says which failure it is.** The message now carries the backend type, its state, its
	application name and its age, so a recurrence is a minute's reading rather than an
	afternoon's diagnosis of an innocent change.
	"""

	said = str(raised)

	assert _IN_USE not in said, (
		f"`#377`: a connection leaked into this test's own database, so the in-use refusal "
		f"fired before the check under test could. **This is not a regression in whatever you "
		f"are changing** — it has been seen three times since 2026-08-02, always in an "
		f"unrelated change, and it passes on a re-run. What the database said: {said}"
	)

	return said


def _restored (engine: typing.Any, path: pathlib.Path, **how: typing.Any) -> None:
	"""Restore, turning `#377`'s race into a failure that names itself.

	The counterpart to :func:`_refusal`, for the tests that expect a restore to *succeed* —
	which is where the 2026-08-09 sighting landed, on ``test_a_restore_puts_the_data_back``.
	There the refusal is not caught at all, so it surfaces as a ``ValidationError`` about a
	database the change in flight never touched.
	"""

	try:
		subroutine.db.backup.restore(engine, path, **how)

	except subroutine.errors.SubroutineError as refused:
		_refusal(refused)

		raise


def test_a_backup_from_the_other_engine_is_refused_before_anything_is_dropped (
	own_database: str,
) -> None:
	"""`#172`. The defect was one of order, and the cost was the whole instance.

	Restoring into PostgreSQL drops and recreates ``public`` and *then* hands the file to
	``psql``, so a SQLite backup picked by mistake destroyed the database and reported an
	encoding error that never said "SQLite" or "wrong file". It was recoverable only because
	the safety copy happened to have run.

	Runs on both backends because the mistake is symmetrical, and asserts the *data* survived
	rather than only that an error was raised — an error raised after the drop is the bug.
	"""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	# **A backup that reads as perfectly valid**, which is what makes this dangerous. Copying
	# the bytes under the other suffix would be caught by `head_in` anyway and would prove
	# nothing: the reported failure is a *real* backup of the other engine, whose schema head
	# is readable, that passes every check there was and is then handed to the wrong loader.
	foreign = _a_real_backup_of_the_other_engine(written.path)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		with pytest.raises(subroutine.errors.SubroutineError) as refused:
			subroutine.db.backup.restore(engine, foreign, as_clone=False)

	finally:
		engine.dispose()

	assert "runs on" in _refusal(refused.value)

	# **And it names the suffix this engine's backups really end in** (`#3937`): a PostgreSQL
	# one said `.sql`, which nothing has written since `#1554`.
	assert written.path.suffix in (refused.value.hint or ""), refused.value.hint

	# The point of the item: still there, and still itself.
	assert _instance_id(own_database) == identity


def test_a_restore_is_refused_while_something_else_holds_the_database (
	own_database: str,
) -> None:
	"""`#171`. It reported success and left the instance permanently corrupt.

	The serving process keeps its descriptors on the file that was replaced, so every write it
	accepts is lost and its next checkpoint lands on top of the restored database. The API
	answered 200 throughout — including ``/readyz``, the endpoint an operator would use to
	check that the restore had worked.

	One holder, both backends, because the question is the same one asked two ways: SQLite
	answers by refusing an exclusive lock, PostgreSQL out of ``pg_stat_activity``.
	"""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)

	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	holder = subroutine.db.session.create_engine(own_database)

	try:
		# Idle, exactly as a serving process is between requests — which is what makes this
		# hard to see and is why an idle connection was the case it was verified against.
		with holder.connect():
			engine = subroutine.db.session.create_engine(own_database)

			try:
				# **Not through `_restored`**, which exists to turn this refusal into a
				# failure naming `#377`. Here it is the behaviour under test: something
				# genuinely is connected, and refusing is the whole point.
				with pytest.raises(subroutine.errors.SubroutineError) as refused:
					subroutine.db.backup.restore(engine, written.path, as_clone=False)

			finally:
				engine.dispose()

			assert "using this database" in str(refused.value)

			# And --force is a real way through, for the operator who knows better.
			engine = subroutine.db.session.create_engine(own_database)

			try:
				subroutine.db.backup.restore(
					engine, written.path, as_clone=False, force=True
				)

			finally:
				engine.dispose()

	finally:
		holder.dispose()

	assert _instance_id(own_database) == identity


def test_a_restore_is_not_undone_by_the_log_it_replaced (tmp_path: pathlib.Path) -> None:
	"""`#194`. The restore reported success and the database held what it had before.

	SQLite replays a ``-wal`` it finds beside a database when that database is opened, and
	nothing removed the one belonging to the file a restore had just replaced. So the backup's
	content was discarded on the next read and the pre-restore state came back — `#171`'s
	signature exactly, on the command §12.4 says has to work under pressure.

	**The path is the ordinary recovery, not a corner.** The operator loses the database file
	and reaches for ``db restore --recover``; the sidecars are still there because nothing
	deleted them. Written this way rather than with a live holder because the two steps that
	happen to save the ordinary path — the safety copy, and ``_sqlite_readable`` inside
	``check_unused`` — both need the main file to exist. With it gone neither runs, which is
	what makes this reachable and what made it invisible.

	SQLite only: PostgreSQL has no such file, and ``restore`` refuses a backup from the other
	engine long before any of this.
	"""

	url = f"sqlite:///{tmp_path / 'own.db'}"
	database = tmp_path / "own.db"

	subroutine.db.migrate.upgrade(url)
	_seed_instance(url)

	# The two states have to differ in something the assertion can *see*. The identity survives
	# a replay — the log carries back the same row — so the name is what tells them apart, and
	# asserting on the id would be a test that passes either way. It did, on the first attempt.
	backed_up = _instance_name(url)

	engine = subroutine.db.session.create_engine(url)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	# A writer that dies without closing, which is what leaves a log behind at all. Its work is
	# committed and uncheckpointed, so the log is valid and SQLite will happily replay it.
	_a_writer_that_never_closed(database)

	assert database.with_name("own.db-wal").exists(), "the reproduction needs a log to survive"

	# The loss the command answers. Deleting the database and not its sidecars is the state a
	# person is in when they run this.
	database.unlink()

	engine = subroutine.db.session.create_engine(url)

	try:
		_restored(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	# The assertion the item is about: reading it back gives the backup, not what the log said.
	assert _instance_name(url) == backed_up

	for suffix in subroutine.db.backup.SQLITE_SIDECARS:
		assert not database.with_name(f"own.db{suffix}").exists()


def _a_writer_that_never_closed (database: pathlib.Path) -> None:
	"""Commit a change to a SQLite database and abandon the process, leaving its log behind.

	In a subprocess because that is the only way to get the state honestly: a connection closed
	by any means checkpoints its log away, and writing the file by hand would prove that a
	hand-written file is ignored rather than that a real one is replayed.
	"""

	code = (
		"import os, sqlite3, sys\n"
		"connection = sqlite3.connect(sys.argv[1])\n"
		"connection.execute('PRAGMA journal_mode=WAL')\n"
		"connection.execute(\"UPDATE instance SET name = 'from the abandoned log'\")\n"
		"connection.commit()\n"
		"os._exit(0)\n"
	)
	process = subprocess.Popen(
		[sys.executable, "-c", code, str(database)],
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		text=True,
	)

	# `communicate` rather than `wait`: a pipe left open trips the ResourceWarning this suite
	# turns into an error, and the traceback then points at the wrong place entirely.
	_output, complaint = process.communicate(timeout=60)

	assert process.returncode == 0, complaint


def _a_real_backup_of_the_other_engine (beside: pathlib.Path) -> pathlib.Path:
	"""Build a backup of whichever engine ``beside`` is *not*, and return where it went.

	Real on both sides, because a synthetic file proves the wrong thing. A SQLite backup is a
	migrated database, so it is built by migrating one; a PostgreSQL dump is a script, and the
	only part any of this reads is the ``alembic_version`` block, so that is written out in
	``pg_dump``'s own plain form rather than by standing up a server for one table.
	"""

	head = subroutine.db.migrate.head_revision()

	if beside.suffix == subroutine.db.backup.SQLITE_SUFFIX:
		dump = beside.with_suffix(subroutine.db.backup.POSTGRESQL_SUFFIX)
		dump.write_text(
			"--\n-- PostgreSQL database dump\n--\n\n"
			"COPY public.alembic_version (version_num) FROM stdin;\n"
			f"{head}\n\\.\n",
			encoding="utf-8",
		)

		return dump

	database = beside.with_suffix(subroutine.db.backup.SQLITE_SUFFIX)
	subroutine.db.migrate.upgrade(f"sqlite:///{database}")

	return database


def _seed_instance (url: str) -> str:
	"""Write the single ``instance`` row a real installation has, and return its id."""

	engine = subroutine.db.session.create_engine(url)

	try:
		factory = subroutine.db.session.create_session_factory(engine)

		with subroutine.db.session.session_scope(factory) as session:
			instance = subroutine.db.models.system.Instance(
				singleton=1, name="Test instance", timezone="Europe/London"
			)
			session.add(instance)
			session.flush()

			return str(uuid.UUID(str(instance.id)))

	finally:
		engine.dispose()


def _instance_name (url: str) -> str | None:
	"""Return this database's instance name, which is what a replayed log would change."""

	engine = subroutine.db.session.create_engine(url)

	try:
		with engine.connect() as connection:
			rows = connection.exec_driver_sql("SELECT name FROM instance").fetchall()

	finally:
		engine.dispose()

	return str(rows[0][0]) if rows else None


def _forget_the_instance_row (url: str) -> None:
	"""Delete the instance row, standing in for the loss a recovery answers."""

	engine = subroutine.db.session.create_engine(url)

	try:
		with engine.begin() as connection:
			connection.exec_driver_sql("DELETE FROM instance")

	finally:
		engine.dispose()


def _instance_id (url: str) -> str | None:
	"""Return this database's instance identity, or ``None`` if it has none."""

	engine = subroutine.db.session.create_engine(url)

	try:
		with engine.connect() as connection:
			rows = connection.exec_driver_sql("SELECT id FROM instance").fetchall()

	finally:
		engine.dispose()

	# Normalised through `uuid.UUID`: SQLite stores the value as bare hex and PostgreSQL as a
	# dashed uuid, so comparing the raw strings compares storage formats, not identities.
	return str(uuid.UUID(str(rows[0][0]))) if rows else None


# --------------------------------------------------------------------------------------
# POST /v1/admin/backups (§12.6)
# --------------------------------------------------------------------------------------


@pytest.fixture
def elsewhere (tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
	"""Send the data directory somewhere temporary, so a test never writes to a real home."""

	root = tmp_path / "served"
	monkeypatch.setenv("XDG_DATA_HOME", str(root))

	return root


def test_an_admin_can_take_a_backup_over_http (
	session: sqlalchemy.orm.Session, elsewhere: pathlib.Path
) -> None:
	"""An agent about to do something bulk should be able to snapshot first (§12.6).

	**The file is checked through the directory rather than through the response** (`#186`).
	It used to be opened at the path the body reported, which was the neatest available check
	and was also the reason the path was there — a test that reads a field is a reader, and it
	made a field nobody else could use look used.
	"""

	world = test_api_tasks._world(session)
	response = world.call("POST", "/v1/admin/backups")

	assert response.status_code == 201

	body = response.json()

	assert body["schema_head"] == subroutine.db.migrate.head_revision()
	assert body["size_bytes"] > 0

	written = [one.name for one in elsewhere.rglob(body["name"])]

	assert written == [body["name"]], (
		f"the response named {body['name']!r} and the data directory holds {written}, so the "
		f"name a caller is given does not identify the file that was made"
	)

	listed = world.call("GET", "/v1/admin/backups")

	assert listed.status_code == 200
	assert [item["name"] for item in listed.json()["items"]] == [body["name"]]


def test_a_backup_over_http_is_named_without_naming_the_server_s_filesystem (
	session: sqlalchemy.orm.Session, elsewhere: pathlib.Path
) -> None:
	"""`#186`. A caller over HTTP is somewhere else, by construction.

	They cannot open the file, and **no endpoint takes a path** — §12.4 gives restore none on
	purpose, so the one thing a reader might do with an absolute path is the one thing they
	cannot. What it did say is where this instance keeps its data, which is a fact about the
	machine rather than about the backup.

	**Asserted on the whole body rather than on the absence of one key**, because the value is
	the disclosure and it could come back under any name — `location`, `file`, `directory`.
	The data directory is a temporary one here, so its own path is the thing to search for.
	"""

	world = test_api_tasks._world(session)
	taken = world.call("POST", "/v1/admin/backups")

	assert taken.status_code == 201

	listed = world.call("GET", "/v1/admin/backups")

	assert listed.status_code == 200

	root = str(elsewhere)

	for what, body in (("the backup it took", taken.text), ("the catalogue", listed.text)):
		assert root not in body, (
			f"{what} carries {root!r}, which is this server's own filesystem layout handed to "
			f"somebody who is not on this server and has no endpoint that would take it"
		)

	assert taken.json()["name"], "the backup is not identified by anything at all"


def test_a_copy_marked_unfinished_is_named_apart_over_http (
	session: sqlalchemy.orm.Session, elsewhere: pathlib.Path
) -> None:
	"""`#4409`: the listing over HTTP names a copy marked unfinished, apart from the backups.

	Measured before: it rendered the catalogue alone, so a marked copy was never mentioned.
	"""

	world = test_api_tasks._world(session)
	taken = world.call("POST", "/v1/admin/backups").json()["name"]
	marked = next(elsewhere.rglob(taken))
	marked.with_name(marked.name + subroutine.db.backup.PARTIAL_SUFFIX).write_bytes(b"")

	listed = world.call("GET", "/v1/admin/backups").json()

	assert listed["items"] == [] and listed["unfinished"] == [taken], listed


def test_a_backup_asked_to_keep_none_is_refused_before_it_is_taken (
	session: sqlalchemy.orm.Session, elsewhere: pathlib.Path
) -> None:
	"""`SR#3937`, L-6 of the cold review of 2026-09-28: the refusal came after the copy.

	A ``keep`` below 1 was refused by the pruning that runs once the backup is written, so the
	caller was told no in the terminal's words - *--keep must be 1 or more* - with a new backup
	and its record left on disk. **Refused as a field of the request now**, before anything is
	written.
	"""

	world = test_api_tasks._world(session)
	refused = world.call("POST", "/v1/admin/backups", json={"keep": 0})

	assert refused.status_code == 422, refused.text
	assert "--keep" not in refused.text, refused.text
	assert "keep" in refused.json()["errors"][0]["field"], refused.text
	assert not [one for one in elsewhere.rglob("*") if one.is_file()], (
		"the backup was taken before the refusal"
	)


@pytest.mark.parametrize(
	"fault",
	["unreadable", "unversioned", "the folder", "no free name", "the copy", "the delivery"],
)
def test_a_backup_the_server_cannot_take_says_so_over_http (
	session: sqlalchemy.orm.Session,
	elsewhere: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	fault: str,
) -> None:
	"""`SR#4130`, decided on `#3990`: a failure on the server answered 400 ``malformed_request``.

	That told an agent snapshotting before something bulk to fix a request that had been read
	perfectly well, when trying later or telling the operator is what helps, and one failure to
	write answered 503 ``service_unavailable`` while the rest answered 400. **One code for each of
	them, ``backup_failed`` at 503**, and nothing left on disk. ``the copy`` reaches each backend's
	own: ``VACUUM INTO`` on SQLite and ``pg_dump`` on PostgreSQL, both writing to a folder that is
	not there.
	"""

	def unreadable (engine: typing.Any) -> str:
		"""Fail as a damaged database does when its schema version is asked for."""

		raise sqlalchemy.exc.OperationalError("SELECT version_num", {}, Exception("disk I/O error"))

	def unwritable (source: typing.Any, target: typing.Any) -> None:
		"""Fail as a full volume does."""

		raise OSError(errno.ENOSPC, "No space left on device")

	# A file where the backup folder would go, so the folder cannot be made.
	blocker = elsewhere / "blocker"
	instance = {"backup_directory": str(blocker / "backups")} if fault == "the folder" else {}
	world = test_api_tasks._world(session, instance=instance)

	if fault == "unreadable":
		monkeypatch.setattr(subroutine.db.migrate, "current_revision", unreadable)

	elif fault == "unversioned":
		monkeypatch.setattr(subroutine.db.migrate, "current_revision", lambda engine: None)

	elif fault == "the folder":
		blocker.parent.mkdir(parents=True, exist_ok=True)
		blocker.write_text("not a folder", encoding="utf-8")

	elif fault == "no free name":
		monkeypatch.setattr(subroutine.db.backup, "_MAX_NAME_ATTEMPTS", 0)

	elif fault == "the copy":
		monkeypatch.setattr(
			subroutine.db.backup, "_staging_directory", lambda: elsewhere / "not-there"
		)

	else:
		monkeypatch.setattr(subroutine.db.backup, "_copy_into", unwritable)

	refused = world.call("POST", "/v1/admin/backups")

	assert refused.status_code == 503, refused.text
	assert refused.json()["code"] == "backup_failed", refused.text
	assert not [one for one in elsewhere.rglob("*") if one.is_file() and one != blocker], (
		"a backup that failed left a file behind"
	)


def _locked (folder: pathlib.Path) -> None:
	"""Make a folder this process cannot list, or skip where nothing can refuse it."""

	folder.mkdir(parents=True, exist_ok=True)
	folder.chmod(0o000)

	try:
		list(folder.iterdir())

	except PermissionError:
		return

	folder.chmod(0o700)
	pytest.skip("this process can list a folder with no permissions on it")


@pytest.mark.parametrize("fault", ["made", "read"])
def test_listing_the_backups_when_their_folder_fails_says_backup_failed (
	session: sqlalchemy.orm.Session, elsewhere: pathlib.Path, fault: str
) -> None:
	"""`#4171` (decision `#4236`) and `#4242`: one fault, answered as taking a backup answers it.

	A folder that could not be *made* answered 503 ``service_unavailable``, which says the instance
	cannot serve anything yet, and `#4130` had moved only the taking of a backup to
	``backup_failed``. One that could not be *read* escaped as an unexpected error, at 500.
	"""

	blocker = elsewhere / "blocker"
	folder = blocker / "backups" if fault == "made" else elsewhere / "locked"
	world = test_api_tasks._world(session, instance={"backup_directory": str(folder)})

	if fault == "made":
		blocker.parent.mkdir(parents=True, exist_ok=True)
		blocker.write_text("not a folder", encoding="utf-8")

	else:
		_locked(folder)

	try:
		refused = world.call("GET", "/v1/admin/backups")

	finally:
		if fault == "read":
			folder.chmod(0o700)

	assert refused.status_code == 503, refused.text
	assert refused.json()["code"] == "backup_failed", refused.text
	assert str(folder) in refused.json()["detail"], "it should name the folder"


def test_a_narrowed_token_cannot_take_a_backup (
	session: sqlalchemy.orm.Session, elsewhere: pathlib.Path
) -> None:
	"""``instance:admin`` is not something a task-scoped agent quietly acquires (§7.3).

	The shape this guards against has recurred three times here: a rule documented, believed,
	and enforced nowhere. A backup is a complete copy of everything in the instance, so an agent
	holding ``task:read`` obtaining one would be an exfiltration path, not an inconvenience.
	"""

	world = test_api_tasks._world(session, scopes=["task:read"])

	assert world.call("POST", "/v1/admin/backups").status_code == 403
	assert world.call("GET", "/v1/admin/backups").status_code == 403


def test_the_domain_asks_who_may_take_or_list_a_backup (
	session: sqlalchemy.orm.Session, tmp_path: pathlib.Path
) -> None:
	"""`SR#4550`: ``instance:admin`` is the domain's question, so every transport meets it.

	The route asked it itself, so a second door to a backup would have had to remember. A member
	of the workspace and the superuser's own credential pinned to one workspace are refused both
	taking and listing, with nothing written; the superuser's unpinned credential is answered.
	"""

	world = test_api_tasks._world(session)
	settings = subroutine.config.Settings(backup_directory=str(tmp_path))
	member = subroutine.domain.users.create(session, username=f"member-{uuid.uuid4().hex[:8]}")
	subroutine.domain.workspaces.add_member(session, world.workspace, member, role_key="member")
	_row, issued = subroutine.domain.authentication.issue_token(
		session, user=world.user, title="One workspace", workspace_id=world.workspace.id
	)
	session.flush()
	pinned = subroutine.domain.authentication.authenticate(
		session, issued.value.get_secret_value()
	)

	for refused in (subroutine.domain.authentication.Principal(user=member), pinned):
		with pytest.raises(subroutine.domain.authorization.AuthorizationError):
			subroutine.domain.backups.take(session, settings, actor=refused)

		with pytest.raises(subroutine.domain.authorization.AuthorizationError):
			subroutine.domain.backups.held(settings, actor=refused)

	assert list(tmp_path.iterdir()) == [], "a refused caller left a copy behind"
	assert subroutine.domain.backups.held(
		settings, actor=subroutine.domain.authentication.Principal(user=world.user)
	) == ([], [])


def _settings () -> subroutine.config.Settings:
	"""Resolve settings the way a command does, for the active instance."""

	return subroutine.config.load_settings()


# --------------------------------------------------------------------------------------
# Where backups go (§12.6b)
# --------------------------------------------------------------------------------------


def test_backups_go_where_they_are_configured_to (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""The point of a backup is surviving the disk it is on, so the path has to be settable."""

	elsewhere = tmp_path / "volume" / "subroutine-backups"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))

	written = subroutine.db.backup.take(engine, _settings())

	assert written.path.parent == elsewhere
	assert written.path.is_file()

	# And the catalogue reads the same place, or `db backups` would list nothing.
	assert [found.name for found in subroutine.db.backup.catalogue(_settings())] == [
		written.name
	]


def test_a_listed_backup_says_what_it_holds (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#432`. `#395` made the *taking* say what it copied and left the *listing* saying size.

	Both facts in that line are correct for a backup of an empty instance — an empty database is
	a valid one — so four hollow copies sat at the top of the list, newest first, with nothing
	to be suspicious of. The counts are known only at the moment the backup is taken, off the
	source, so they are written beside the copy and read back here.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path / "volume"))

	written = subroutine.db.backup.take(engine, _settings())

	assert written.holdings is not None

	[listed] = subroutine.db.backup.catalogue(_settings())

	assert listed.holdings == written.holdings, (
		"a backup listed from disk reports what it recorded, not what a fresh count says — "
		"the source may have moved on or gone by the time anybody lists it"
	)


def test_a_backup_with_no_record_is_unknown_rather_than_empty (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#432`'s third state, and the reason this is not a boolean.

	Every backup taken before the counts were written beside them has no record. Reporting
	those as holding nothing would be the same false confidence pointing the other way — and
	they are exactly the backups an operator is most likely to be reaching for.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path / "volume"))

	written = subroutine.db.backup.take(engine, _settings())
	beside = written.path.with_name(written.path.name + subroutine.db.backup.RECORD_SUFFIX)

	assert beside.is_file(), "the record is written beside the copy it describes"

	beside.unlink()

	[listed] = subroutine.db.backup.catalogue(_settings())

	assert listed.holdings is None, "no record must not read as a count of zero"


def test_pruning_takes_a_backups_record_with_it (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""Or a directory accumulates one orphan per deleted backup, for ever.

	Worse than clutter: `_free_name` walks a colliding instant forward, so a later backup could
	be given a name a deleted one had — and would inherit its counts.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path / "volume"))

	first = subroutine.db.backup.take(engine, _settings())
	subroutine.db.backup.take(engine, _settings())

	subroutine.db.backup.prune(_settings(), keep=1)

	assert not first.path.exists()
	assert not first.path.with_name(
		first.path.name + subroutine.db.backup.RECORD_SUFFIX
	).exists()


def test_the_database_never_gets_written_to_the_backup_volume (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""§12.6b: a backup is built locally and moved, because the destination may not take a lock.

	``VACUUM INTO`` creates a database and locks it, and the volume somebody sensibly wants
	backups on is often one where SQLite cannot lock at all. Nothing proves the staging happened
	from the outside, so this asserts what it is for: no leftovers, and a readable result.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))

	written = subroutine.db.backup.take(engine, _settings())
	staging = subroutine.config.data_home() / subroutine.db.backup.DIRECTORY_NAME / ".staging"

	assert list(staging.iterdir()) == [], "the staged copy should not be left behind"
	assert subroutine.db.backup.head_in(written.path) == subroutine.db.migrate.head_revision()


def test_no_other_account_can_read_a_backup_at_any_moment_of_taking_it (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4280` (H3 of the cold review of 2026-10-03): owner-only from the first byte, not after.

	Measured at the service's umask, 022: the staged copy and its folder, the delivered backup and
	the record beside it were each made readable by every account and tightened only afterwards,
	and a take killed during delivery left a readable copy of the whole database staged for good.
	**``keep_private`` is turned off here**, so every mode below is the one a file was created
	with: the tightening afterwards is what used to hide the window.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))
	monkeypatch.setattr(subroutine.config, "keep_private", lambda path: None)
	seen: list[tuple[str, int]] = []

	def watched (taking: typing.Callable[..., None]) -> typing.Callable[..., None]:
		"""Record the modes the staged copy is held under, the moment it has been written."""

		def take (engine: sqlalchemy.engine.Engine, target: pathlib.Path) -> None:
			"""Take the copy, then look at what holds it."""

			taking(engine, target)
			seen.append(("the folder it is staged in", target.parent.stat().st_mode & 0o777))
			seen.append(("the staging folder", target.parent.parent.stat().st_mode & 0o777))

		return take

	for name in ("_take_sqlite", "_take_postgresql"):
		monkeypatch.setattr(subroutine.db.backup, name, watched(getattr(subroutine.db.backup, name)))

	previous = os.umask(0o022)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		os.umask(previous)

	record = written.path.with_name(written.path.name + subroutine.db.backup.RECORD_SUFFIX)
	seen.append(("the backup", written.path.stat().st_mode & 0o777))
	seen.append(("its record", record.stat().st_mode & 0o777))

	assert len(seen) == 4, seen
	assert all(mode & 0o077 == 0 for _, mode in seen), seen


def test_a_take_clears_away_what_a_killed_one_left_staged (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4280`: a take killed part way can remove nothing, so the next one clears it after a day.

	Something younger is left, since a take still running may own it - **judged by its file, not its
	folder** (`SR#4410`, R2-L5 of the cold review of 2026-10-04): a folder's time does not move while
	a file in it is written, so a take writing for more than a day lost its folder to the next.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path / "volume"))
	staging = subroutine.config.data_home() / subroutine.db.backup.DIRECTORY_NAME / ".staging"
	staging.mkdir(parents=True)
	stale, recent = staging / "left-by-a-killed-take.db", staging / "a-take-still-running"
	stale.write_bytes(b"a whole database")
	recent.mkdir()
	old = time.time() - subroutine.db.backup.STALE_STAGING.total_seconds() - 60
	os.utime(stale, (old, old))
	writing, stopped = staging / "a-take-writing-for-a-day", staging / "a-take-stopped-a-day-ago"

	for folder in (writing, stopped):
		folder.mkdir()
		(folder / "copy.db").write_bytes(b"half a database")

	os.utime(stopped / "copy.db", (old, old))

	for folder in (writing, stopped):
		os.utime(folder, (old, old))

	subroutine.db.backup.take(engine, _settings())

	assert not stale.exists()
	assert recent.exists()
	assert writing.exists(), "a take still writing lost its folder because the folder was old"
	assert not stopped.exists(), "a take stopped a day ago was left"
	assert staging.stat().st_mode & 0o077 == 0


def test_a_backup_folder_that_cannot_be_searched_is_refused_by_name (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4285` (NEW-B-1 of the verification of the cold review of 2026-10-03).

	Choosing a free name asks whether each candidate exists, and ``Path.exists`` swallows only a
	missing path: in a folder this account may not search it raised ``PermissionError``, a 500 over
	HTTP and a crash report in the terminal, where listing the same folder said what was wrong.
	"""

	locked = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(locked))
	_locked(locked)

	try:
		with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
			subroutine.db.backup.take(engine, _settings())

	finally:
		locked.chmod(0o700)

	assert refused.value.code == "backup_failed"
	assert str(locked) in refused.value.detail


def test_a_delivery_interrupted_part_way_leaves_nothing_that_reads_as_a_backup (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4282` (M11 of the cold review of 2026-10-03): Ctrl-C half way through the copy.

	Delivery removed a failed copy only on ``OSError``, so an interrupt left a short file under a
	backup's name, listed as a routine backup. A good take leaves no marker behind.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))
	good = subroutine.db.backup.take(engine, _settings())

	def interrupted (source: pathlib.Path, target: pathlib.Path) -> None:
		"""Write half the copy, then stop as Ctrl-C stops it."""

		target.write_bytes(source.read_bytes()[:512])

		raise KeyboardInterrupt

	monkeypatch.setattr(subroutine.db.backup, "_copy_into", interrupted)

	with pytest.raises(KeyboardInterrupt):
		subroutine.db.backup.take(engine, _settings())

	assert [one.path for one in subroutine.db.backup.catalogue(_settings())] == [good.path]
	assert sorted(one.name for one in elsewhere.iterdir()) == [
		good.path.name,
		good.path.name + subroutine.db.backup.RECORD_SUFFIX,
	]


def test_a_copy_a_killed_take_left_is_never_listed_pruned_or_called_the_newest (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4282`: what a kill leaves - a short copy, and the marker written before it - is named.

	Measured on the code before the marker: the short copy was listed above two good ones,
	``prune --keep 2`` deleted the oldest good one to keep it, and ``doctor`` called it the newest.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))
	older = subroutine.db.backup.take(engine, _settings())
	newer = subroutine.db.backup.take(engine, _settings())
	newer.path.write_bytes(newer.path.read_bytes()[:512])
	marker = newer.path.with_name(newer.path.name + subroutine.db.backup.PARTIAL_SUFFIX)
	marker.write_bytes(b"")

	# Stopped two days ago, so nothing can still be writing it (`#4409`).
	stopped = time.time() - 2 * 86400
	os.utime(newer.path, (stopped, stopped))
	os.utime(marker, (stopped, stopped))

	assert [one.path for one in subroutine.db.backup.catalogue(_settings())] == [older.path]
	assert subroutine.db.backup.prune(_settings(), keep=1) == []
	assert older.path.exists() and newer.path.exists()
	assert [one.path for one in subroutine.db.backup.unfinished(_settings())] == [newer.path]

	found = subroutine.diagnosis._the_backups(_settings())

	assert older.path.name in found[0].detail and found[0].ok, found
	assert [one.ok for one in found[1:]] == [False], found
	assert newer.path.name in found[1].detail and "unfinished" in found[1].detail, found


def test_a_copy_marked_unfinished_is_named_with_its_removal_and_refused_at_restore (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4409`: a marked copy is named, with the command that removes it, and refused for what it is.

	Measured before: a restore of one was refused as *not a Subroutine backup*, or by
	``pg_restore``, and never as unfinished; ``db backups`` and the listing over HTTP did not
	mention it, and ``doctor`` named it with no way to remove it - and called a take still writing
	stopped.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))
	good = subroutine.db.backup.take(engine, _settings())
	moment = datetime.datetime(2026, 10, 4, 12, 0, tzinfo=datetime.UTC)
	stopped = subroutine.db.backup.take(engine, _settings(), moment=moment)
	writing = subroutine.db.backup.take(engine, _settings(), moment=moment)

	for copy in (stopped, writing):
		copy.path.with_name(copy.name + subroutine.db.backup.PARTIAL_SUFFIX).write_bytes(b"")

	long_ago = time.time() - 2 * 86400

	for path in (stopped.path, stopped.path.with_name(stopped.name + ".partial")):
		os.utime(path, (long_ago, long_ago))

	removal = f"rm -f {stopped.path} {stopped.path}{subroutine.db.backup.PARTIAL_SUFFIX}"
	found = subroutine.diagnosis._the_backups(_settings())
	said = {one.detail.split()[0]: one for one in found[1:]}

	assert not said[stopped.name].ok and removal in said[stopped.name].detail, found
	assert said[writing.name].ok and said[writing.name].unknown, found
	assert "may still be writing it" in said[writing.name].detail, found

	runner = typer.testing.CliRunner()
	listed = runner.invoke(subroutine.cli.main.app, ["db", "backups"])

	assert listed.exit_code == 0, listed.output
	assert removal in listed.output and writing.name in listed.output, listed.output

	with pytest.raises(subroutine.errors.BadRequest) as refused:
		subroutine.db.backup.restore(engine, stopped.path, as_clone=False)

	assert "marked unfinished" in refused.value.detail, refused.value.detail
	assert refused.value.hint is not None and removal in refused.value.hint, refused.value.hint

	restored = runner.invoke(
		subroutine.cli.main.app, ["db", "restore", stopped.name, "--recover", "--yes"]
	)

	assert restored.exit_code == 1, restored.output
	assert "marked unfinished" in restored.output, restored.output
	assert good.path.exists() and stopped.path.exists()


def test_two_takes_in_one_second_both_deliver_under_different_names (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4409`: a take that reaches a name second moves on to the next one, rather than failing.

	Measured before: one of each pair failed, *something else was written there first*. The name
	was chosen by whether a copy was there, and another take's marker goes down before its copy.
	The first take here is beaten to its name between choosing and marking it; the second chooses
	while that other take's marker stands alone.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))
	moment = datetime.datetime(2026, 10, 4, 12, 0, tzinfo=datetime.UTC)
	real = subroutine.db.backup._created_private
	beaten: list[pathlib.Path] = []
	tried: list[str] = []

	def beaten_to_it (path: pathlib.Path) -> typing.BinaryIO:
		"""Let another take mark this name first, between choosing it and marking it."""

		if not beaten:
			beaten.append(path)
			real(path).close()

		tried.append(path.name)

		return real(path)

	monkeypatch.setattr(subroutine.db.backup, "_created_private", beaten_to_it)
	first = subroutine.db.backup.take(engine, _settings(), moment=moment)
	tried.clear()
	second = subroutine.db.backup.take(engine, _settings(), moment=moment)

	assert beaten and beaten[0].name.endswith(subroutine.db.backup.PARTIAL_SUFFIX), beaten
	assert len({beaten[0].name, first.name + ".partial", second.name + ".partial"}) == 3
	assert first.taken_at < second.taken_at, (first, second)

	# The second chose past the name the other take had only marked, rather than trying it first.
	assert [name for name in tried if name.endswith(".partial")] == [second.name + ".partial"]
	assert [one.path for one in subroutine.db.backup.catalogue(_settings())] == [
		second.path,
		first.path,
	]


def test_a_good_copy_whose_marker_stays_says_so (
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4409`: a proved copy whose marker would not come away is kept marked, and the take says so.

	Measured before: *Backed up ... to X* and nothing else, while ``db backups`` did not list X.
	"""

	run("init", "--workspace", "Real")
	real = pathlib.Path.unlink

	def stuck (self: pathlib.Path, missing_ok: bool = False) -> None:
		"""Refuse to remove a marker, as a volume that forbids it does."""

		if self.name.endswith(subroutine.db.backup.PARTIAL_SUFFIX):
			raise PermissionError(errno.EACCES, "Permission denied", str(self))

		real(self, missing_ok=missing_ok)

	monkeypatch.setattr(pathlib.Path, "unlink", stuck)
	taken = run("db", "backup")
	name = _backup_name(taken.output)
	path = next(word for word in taken.output.split() if word.endswith(name))

	assert "stays marked unfinished" in taken.output, taken.output
	assert f"To count it: rm -f {path}.partial" in taken.output, taken.output

	listed = run("db", "backups")

	assert f"  {name}, which " in listed.output, listed.output


def test_a_delivery_never_writes_over_or_removes_a_file_already_at_its_name (
	tmp_path: pathlib.Path,
) -> None:
	"""`#4280`: the copy is created exclusively, and a name somebody reached first is theirs.

	The name was free when it was chosen, so a file there now was written by another take; a
	failed delivery removes what it wrote, and must not remove that.
	"""

	staged, target = tmp_path / "staged.db", tmp_path / "taken.db"
	staged.write_bytes(b"this take's copy")
	target.write_bytes(b"another take's backup")

	with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
		subroutine.db.backup._delivered(staged, target, head="0", size=len(b"this take's copy"))

	assert refused.value.code == "backup_failed"
	assert target.read_bytes() == b"another take's backup"


def test_a_backup_that_does_not_arrive_intact_is_not_left_looking_usable (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""**The failure worth spending code on.** A short file on a flaky mount looks like a backup.

	It appears in the catalogue, its name states which schema it holds, and it is discovered to be
	truncated on the one day it matters. So delivery is verified where the file landed, and a copy
	that fails is removed rather than left.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))

	def truncating_copy (source: pathlib.Path, destination: pathlib.Path) -> None:
		"""Stand in for a network write that stops half way through."""

		destination.write_bytes(source.read_bytes()[:512])

	monkeypatch.setattr(subroutine.db.backup, "_copy_into", truncating_copy)

	with pytest.raises(subroutine.errors.ServiceUnavailable):
		subroutine.db.backup.take(engine, _settings())

	assert subroutine.db.backup.catalogue(_settings()) == [], (
		"a truncated backup must not survive to be listed as one"
	)


def test_a_backup_arrives_on_a_volume_whose_files_this_account_cannot_own (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#505`. The served instance wrote three perfect backups and called every one a failure.

	§12.6b says a network mount is the intended destination, and the commonest kind — CIFS with
	``forceuid``, NFS with ``root_squash`` — presents every file as owned by somebody the writing
	process is not. ``shutil.move`` falls back to ``copy2`` across a filesystem boundary, and
	``copy2`` copies metadata: ``os.utime`` and ``os.chmod`` then raise ``EPERM`` **after the
	bytes have landed**, so the operator is told there is no backup while holding one.

	Both halves of the real mount are reproduced rather than the library step between them: a
	destination on another filesystem, and a destination whose files this account cannot own.
	"""

	elsewhere = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(elsewhere))

	def somewhere_else (path: object) -> bool:
		"""Whether this path is on the pretend volume, so the real filesystem is left alone."""

		return str(path).startswith(str(elsewhere))

	renames, changes_ownership, restamps = os.rename, os.chmod, os.utime

	def across_a_filesystem_boundary (source: typing.Any, destination: typing.Any) -> None:
		"""What a rename onto another filesystem does, and why ``move`` falls back at all."""

		if somewhere_else(destination):
			raise OSError(errno.EXDEV, "Invalid cross-device link")

		renames(source, destination)

	def refuses_to_be_owned (path: typing.Any, *rest: typing.Any, **named: typing.Any) -> None:
		"""``forceuid`` makes every file somebody else's, so metadata calls are refused."""

		if somewhere_else(path):
			raise PermissionError(errno.EPERM, "Operation not permitted")

		changes_ownership(path, *rest, **named)

	def refuses_to_be_restamped (path: typing.Any, *rest: typing.Any, **named: typing.Any) -> None:
		"""The other half of ``copystat``, and the one that raises first."""

		if somewhere_else(path):
			raise PermissionError(errno.EPERM, "Operation not permitted")

		restamps(path, *rest, **named)

	monkeypatch.setattr(os, "rename", across_a_filesystem_boundary)
	monkeypatch.setattr(os, "chmod", refuses_to_be_owned)
	monkeypatch.setattr(os, "utime", refuses_to_be_restamped)

	written = subroutine.db.backup.take(engine, _settings())

	assert written.path.exists(), "the backup arrived and must be reported as having arrived"
	assert written.path.stat().st_size == written.size_bytes
	assert subroutine.db.backup.head_in(written.path) == subroutine.db.migrate.head_revision()

	assert [found.path for found in subroutine.db.backup.catalogue(_settings())] == [written.path]


# --------------------------------------------------------------------------------------
# The operations surface — item `#175`
# --------------------------------------------------------------------------------------


def test_an_unsupported_backend_is_named_rather_than_missing_a_driver (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#175`. 'No module named MySQLdb' invites installing a driver that cannot help.

	It is not a missing dependency, it is a database this is not built for — and the message
	that reads like the first sends somebody off to install something, meet a stranger failure
	after they have, and never learn the actual answer.
	"""

	run("init", "--workspace", "Real")

	configuration = subroutine.config.config_file_path()

	with configuration.open("a", encoding="utf-8") as handle:
		handle.write('\ndatabase_url = "mysql://user@localhost/thing"\n')

	refused = run("list", expect=1)

	assert "not a database Subroutine can use" in refused.output
	assert "sqlite" in refused.output and "postgresql" in refused.output
	assert "MySQLdb" not in refused.output


def test_a_supported_backend_with_no_driver_names_what_installs_it (
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#927`'s H-20 — the sibling of the test above, and the commoner of the two.

	PostgreSQL is an *optional* dependency, deliberately: §1.4's shopping-list user must not be
	made to install a database driver. So a `postgresql://` URL on a machine that never took
	the extra is an ordinary state — anybody who edits `database_url` before running
	`pip install 'subroutine[postgres]'` — where `mysql://` is a mistake.

	**It reported that as a bug in Subroutine.** `ModuleNotFoundError` escaped
	`clients/local.Client.__init__`, which builds its engine outside every guard `cli/main`
	has, so the answer was *"Something went wrong that should not have… please report it"*
	plus a crash file holding a traceback. The one line that fixes it is in the README and
	appeared on none of the three surfaces that met this.

	Driven through `list` rather than by calling `create_engine`, because the defect was never
	in what that raised — it was that nothing between it and the reader turned it into a
	sentence.

	A bare `postgresql://` names no driver, and SQLAlchemy 2.1 reaches for `psycopg`, which is
	the driver the extra installs, so the advice is right for this URL; 2.0 reached for
	`psycopg2`, which no extra here ships (`#3605`). Hiding `psycopg` from the import system is
	what a machine that never took the extra looks like to SQLAlchemy.
	"""

	run("init", "--workspace", "Real")

	configuration = subroutine.config.config_file_path()

	with configuration.open("a", encoding="utf-8") as handle:
		handle.write('\ndatabase_url = "postgresql://user@localhost/thing"\n')

	monkeypatch.setitem(sys.modules, "psycopg", None)

	refused = run("list", expect=1)

	assert "no postgresql driver" in refused.output
	assert "psycopg is not installed" in refused.output
	assert "subroutine[postgres]" in refused.output
	# **And the way the README installs it** (`SR#3932`), whose environment pip cannot reach.
	assert "uv tool install 'subroutine[postgres]'" in " ".join(refused.output.split())

	# **The half that is the finding.** The message it replaced was the crash report, which
	# tells a reader to open an issue about their own configuration.
	assert "should not have" not in refused.output
	assert "report it" not in refused.output


def test_init_with_no_driver_for_its_database_names_what_installs_it (
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5061`: ``init`` crashed where every other command says which driver to install.

	Found by the upgrade rehearsal of 2026-10-13. Before it builds anything, ``init`` asks a
	PostgreSQL database whether a restore set a schema aside (`SR#4398`), and it built the engine
	for that with SQLAlchemy's own ``create_engine``, which the refusal above does not wrap - so
	the first command of a new PostgreSQL installation answered with a crash report.
	"""

	monkeypatch.setenv("SUBROUTINE_DATABASE_URL", "postgresql://user@localhost/thing")
	monkeypatch.setitem(sys.modules, "psycopg", None)

	refused = run("init", "--workspace", "Real", expect=1)

	assert "no postgresql driver" in refused.output, refused.output
	assert "subroutine[postgres]" in refused.output, refused.output
	assert "should not have" not in refused.output
	assert "report it" not in refused.output


@pytest.mark.parametrize(
	"command",
	[
		("db", "upgrade", "--yes"),
		("db", "current"),
		("db", "backup"),
		("db", "archive"),
		("db", "restore", "BACKUP", "--recover", "--yes"),
	],
)
def test_a_db_command_with_no_driver_for_its_database_names_what_installs_it (
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
	tmp_path: pathlib.Path,
	command: tuple[str, ...],
) -> None:
	"""`SR#5075`: the ``db`` commands said to check a database URL that was right.

	Found by the upgrade rehearsal of 2026-10-14. Each builds its engine inside a helper that
	turned every failure into *That database URL cannot be used*, so the refusal that says which
	driver to install kept its first line and lost the line that is the remedy. ``db upgrade`` is
	the command an operator runs after a reinstall that left the extra behind.

	``db archive`` is given a floor and ``db restore`` a file, or each stops before the database.
	"""

	backup = tmp_path / "elsewhere.db"
	backup.write_bytes(b"")

	monkeypatch.setenv("SUBROUTINE_DATABASE_URL", "postgresql://user@localhost/thing")
	monkeypatch.setenv("SUBROUTINE_EVENTS_RETENTION_DAYS", "30")
	monkeypatch.setitem(sys.modules, "psycopg", None)

	refused = run(*(str(backup) if word == "BACKUP" else word for word in command), expect=1)
	said = " ".join(refused.output.split())

	assert "no postgresql driver" in said, said
	assert "uv tool install 'subroutine[postgres]'" in said, said
	assert "Check 'database_url'" not in said, said


def test_a_failed_pragma_closes_the_connection_it_was_handed (tmp_path: pathlib.Path) -> None:
	"""`#228`. The one moment nothing else can clean up after a connection.

	SQLite opens lazily, so a damaged file is accepted by ``connect`` and only rejected when
	``journal_mode=WAL`` reads its header — at which point the driver's connection exists and
	the pool has not recorded it, so ``engine.dispose()`` will never see it. Every attempt to
	open a corrupt database leaked a file handle until the process ended, and
	``db restore --recover`` — the command most likely to meet one — opens the database twice.

	**Asserted on the listener rather than through an engine, deliberately.** Reaching it the
	public way means provoking the leak and then waiting for the garbage collector to notice,
	which is what made this invisible on every Python before 3.13: the warning is real on
	3.11 and 3.12 too and simply never fires. A test that has to collect garbage to reach its
	subject is a test that reports the interpreter's mood.
	"""

	corrupt = tmp_path / "corrupt.db"
	corrupt.write_bytes(b"this is definitely not a database" * 40)

	connection = sqlite3.connect(corrupt)

	with pytest.raises(sqlite3.DatabaseError):
		subroutine.db.session._apply_sqlite_pragmas(connection, None)

	# Closed, not merely unusable. `sqlite3` refuses a closed connection by name, which is
	# what tells this apart from the connection simply being broken.
	with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
		connection.execute("SELECT 1")


def test_a_failed_jit_setting_closes_the_connection_it_was_handed () -> None:
	"""`SR#4412`, R2-L7 of the cold review of 2026-10-04, for `#228`'s reason on PostgreSQL.

	The pool has not yet recorded a connection its connect handler is setting up, so one the
	``SET`` failed on was held open until the process ended. Asserted on the listener, as the
	SQLite half is, with a connection that refuses the statement.
	"""

	class Refusing:
		"""A cursor whose one statement fails."""

		def execute (self, _statement: str) -> None:
			"""Refuse, as a server that will not take the setting does."""

			raise RuntimeError("unrecognized configuration parameter")

		def close (self) -> None:
			"""Close nothing: there is nothing to close."""

	class Handed:
		"""A connection that remembers whether it was closed."""

		autocommit = False
		closed = False

		def cursor (self) -> Refusing:
			"""Return the cursor that refuses."""

			return Refusing()

		def close (self) -> None:
			"""Note that it was closed."""

			self.closed = True

	handed = Handed()

	with pytest.raises(RuntimeError):
		subroutine.db.session._apply_postgresql_settings(handed, None)

	assert handed.closed, "a connection the setting failed on was left open"


def test_a_setting_nobody_reads_is_said_out_loud (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#175`. Silence is how somebody comes to believe they set something they did not.

	The two that matter fail dangerously and quietly: a misspelled `protected` means the
	destructive commands stop asking, and a misspelled `backup_directory` means backups go
	next to the database. `docs/errors.md` argues exactly this for request bodies, and the
	configuration file was the one place the principle did not hold.
	"""

	run("init", "--workspace", "Real")

	configuration = subroutine.config.config_file_path()

	with configuration.open("a", encoding="utf-8") as handle:
		handle.write('\nprotectd = true\n')

	warned = run("list")

	assert "protectd" in warned.output
	assert "protected" in warned.output, "the nearest real setting is the useful half"


def test_pruning_names_what_it_deleted (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#175`. `hosting.md` recommends a timer, whose log is the only record there will be.

	A deletion nothing reports cannot be audited, on the command whose entire subject is not
	losing data.
	"""

	run("init", "--workspace", "Real")

	first = _backup_name(run("db", "backup").output)
	second = _backup_name(run("db", "backup").output)

	assert first != second, "the two backups collided, so this is not testing pruning"

	pruned = run("db", "backup", "--keep", "1")

	assert "Deleted" in pruned.output
	assert first in pruned.output


def test_the_database_and_its_backups_are_owner_only (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`#175`. `config.toml` was 0600 and the database beside it was 0644.

	§12.1a's argument for having no local password is that anyone who can read the file can
	read every row with `sqlite3` — which makes the filesystem permission the authentication,
	not a detail. A backup is the whole database, so it is exactly as sensitive.
	"""

	run("init", "--workspace", "Real")
	taken = _backup_name(run("db", "backup").output)

	database = _settings().sqlite_path

	assert database is not None
	assert database.stat().st_mode & 0o077 == 0, oct(database.stat().st_mode)

	copy = subroutine.db.backup.directory(_settings()) / taken

	assert copy.stat().st_mode & 0o077 == 0, oct(copy.stat().st_mode)

	# **And everything written beside it** (`#927`'s L-8). The row-count note was written at
	# whatever umask was in force, so a directory of `-rw-------` copies carried a `-rw-rw-r--`
	# file beside each one — and this test passed throughout, because it looked at the backup
	# and not at the directory. Row counts are not the rows, which is why this was Low; a
	# backup directory where one file in two is world-readable is the part worth not having.
	beside = [
		found
		for found in copy.parent.iterdir()
		if found.is_file() and found.name.startswith(copy.name) and found != copy
	]

	assert beside, "nothing was written beside the backup, so this checks nothing"

	for found in beside:
		assert found.stat().st_mode & 0o077 == 0, (
			f"{found.name} is {oct(found.stat().st_mode)} beside a backup that is not"
		)


def test_restoring_a_readable_backup_leaves_the_database_private (
	run: typing.Callable[..., typer.testing.Result], home: pathlib.Path
) -> None:
	"""`SR#1563`. A restore copied the backup's mode onto the live database.

	``_restore_sqlite`` stages with ``shutil.copy2``, which preserves permissions, and then
	``os.replace``s it into place — so a backup that arrived ``0644`` from the shared volume
	``docs/hosting.md`` recommends left the database holding every task, comment and token hash
	readable by every account on the machine. `#175`'s own argument, undone one command along.

	**Nothing was wrong at the site that was supposed to catch it, which is why it survived.**
	``migrate.upgrade`` makes a new database private and its docstring claimed to be *"the one
	place that catches every route to a new database — init, db upgrade, db copy's target and a
	restore"*. Migrating happens only when the backup's schema head differs from the running
	one, so the protection held for an **older** backup and was absent for a **current** one. A
	conditional protection described as unconditional is worse than none, because it stops the
	next reader checking.

	**The backup is made group-readable deliberately**, since a backup taken here is ``0600``
	already and restoring one would prove nothing. What is being reproduced is a file that came
	from somewhere else.
	"""

	run("init", "--workspace", "Real")
	run("add", "something worth keeping")

	taken = _backup_name(run("db", "backup").output)
	copy = subroutine.db.backup.directory(_settings()) / taken

	database = _settings().sqlite_path

	assert database is not None
	assert database.stat().st_mode & 0o077 == 0, "the database did not start out private"

	copy.chmod(0o644)

	assert copy.stat().st_mode & 0o077 != 0, "the reproduction needs a readable backup"

	run("db", "restore", str(copy), "--recover", "--yes")

	assert database.stat().st_mode & 0o077 == 0, (
		f"the database is {oct(database.stat().st_mode)} after restoring a 0644 backup, so the "
		f"copy's mode came with it"
	)


def test_a_restore_never_lays_a_readable_copy_beside_the_database (
	run: typing.Callable[..., typer.testing.Result],
	home: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#4280`: the restore's staged copy is owner-only from its first byte.

	``copy2`` made ``<database>.restoring`` at the umask and then gave it the backup's own mode, so
	the whole backup lay readable beside the live database while it was copied in, and the mode
	was put right only after the rename. **``keep_private`` is turned off here**, so the database's
	mode afterwards is the one its staged copy was created with.
	"""

	run("init", "--workspace", "Real")
	run("add", "something worth keeping")

	taken = _backup_name(run("db", "backup").output)
	copy = subroutine.db.backup.directory(_settings()) / taken
	copy.chmod(0o644)
	database = _settings().sqlite_path

	assert database is not None

	monkeypatch.setattr(subroutine.config, "keep_private", lambda path: None)
	previous = os.umask(0o022)

	try:
		run("db", "restore", str(copy), "--recover", "--yes", "--no-safety-backup")

	finally:
		os.umask(previous)

	assert database.stat().st_mode & 0o077 == 0, oct(database.stat().st_mode)


def test_a_backup_says_how_much_it_copied (
	own_database: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#395`. A backup of an empty instance passed every check there was.

	Size, and the schema head read back from inside the copy — both correct, because an empty
	database is a *valid* database. §12.6's verification asks whether the file arrived intact
	and never asked whether it held anything.

	**Measured on the machine this was found on: the empty backup and a real one were the same
	size, 458,752 bytes, at the same schema.** So neither figure in the reported line could
	have told them apart, and four hollow backups reported success over a day.

	Counted on the *source*, which is the half that is always answerable — a PostgreSQL backup
	is a `pg_dump` script, not a database anything can open without restoring it first.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path))
	subroutine.db.migrate.upgrade(own_database)

	settings = subroutine.config.Settings(
		database_url=own_database, backup_directory=str(tmp_path)
	)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		empty = subroutine.db.backup.take(engine, settings)

		assert empty.holdings is not None
		assert not any(empty.holdings.values()), (
			"a migrated but unused instance holds no work, and must say so"
		)

		# A workspace rather than `_seed_instance`, which writes only the `instance` row —
		# that is configuration, not work, and counting it would report an empty instance as
		# full. Which is the distinction this whole check exists to make.
		factory = subroutine.db.session.create_session_factory(engine)

		with subroutine.db.session.session_scope(factory) as session:
			session.add(
				subroutine.db.models.identity.Workspace(
					slug=f"ws-{uuid.uuid4().hex[:8]}", title="Something to back up"
				)
			)

		filled = subroutine.db.backup.take(engine, settings)

		assert filled.holdings is not None
		assert filled.holdings["workspace"] >= 1, "and a real one reports what it copied"

	finally:
		engine.dispose()


def test_counting_a_backup_never_turns_a_good_one_into_a_failure (
	own_database: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""The check must not become the thing that loses the data.

	A backup that succeeded and then could not be *described* is still a backup. Reporting it
	as failed would make a legibility feature into the loss it was written to prevent — so an
	unreadable count is an empty mapping and a sentence telling the operator to look, never an
	exception.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path))
	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)

	settings = subroutine.config.Settings(
		database_url=own_database, backup_directory=str(tmp_path)
	)
	engine = subroutine.db.session.create_engine(own_database)

	monkeypatch.setattr(subroutine.db.backup, "COUNTED", ("no_such_table",))

	try:
		written = subroutine.db.backup.take(engine, settings)

	finally:
		engine.dispose()

	assert written.path.exists(), "the backup itself must still have been taken"
	assert written.holdings == {}, "an uncountable backup is described as unknown, not refused"
	assert "check the copy" in subroutine.cli.main._what_it_held(written)


def test_a_table_that_cannot_be_counted_loses_only_its_own_count (
	own_database: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#3937`, L-6 of the cold review of 2026-09-28: the first failure lost every count.

	Each table is counted on a connection of its own so that one refusal cannot poison the rest,
	and the loop then gave up at the first refusal, so the tables it could have counted were
	reported as uncountable too. **Each failure loses its own count now**, and both lines an
	operator reads name what could not be counted rather than leaving it to read as none.
	"""

	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(tmp_path))
	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)

	settings = subroutine.config.Settings(
		database_url=own_database, backup_directory=str(tmp_path)
	)
	engine = subroutine.db.session.create_engine(own_database)

	monkeypatch.setattr(subroutine.db.backup, "COUNTED", ("workspace", "no_such_table", "task"))

	try:
		written = subroutine.db.backup.take(engine, settings)

	finally:
		engine.dispose()

	assert written.holdings is not None
	assert sorted(written.holdings) == ["task", "workspace"], written.holdings

	said = subroutine.cli.main._what_it_held(written)

	assert "no_such_tables could not be counted" in said, said

	listed = [one for one in subroutine.db.backup.catalogue(settings) if one.path == written.path]

	assert len(listed) == 1, listed

	cell = subroutine.cli.main._holdings_cell(listed[0])

	assert "no_such_tables could not be counted" in cell, cell


@pytest.mark.parametrize(
	("holdings", "said"),
	[
		(None, "Holdings not recorded"),
		({}, "could not be counted"),
		({"workspace": 0, "project": 0, "task": 0, "document": 0}, "Holds nothing"),
		({"workspace": 1, "project": 0, "task": 0}, "0 tasks; its documents could not be counted"),
		({"workspace": 1, "project": 2, "task": 3, "document": 0}, "1 workspace, 2 projects, 3 tasks"),
	],
	ids=["not recorded", "nothing counted", "an empty instance", "partly counted", "counted"],
)
def test_a_listed_backup_says_what_could_not_be_counted (
	tmp_path: pathlib.Path, holdings: dict[str, int] | None, said: str
) -> None:
	"""`SR#3937`, NEW-1 of the verification of the cold review of 2026-09-28.

	A backup whose counts failed recorded an empty mapping, and the listing read it as *Holds
	nothing: an empty instance, not your work* - the false confidence its three states (`SR#432`)
	exist to prevent, and on the one line an operator reads on the day they need a copy. **An
	empty record is a count that failed**, an empty instance is every kind counted at zero, and a
	record missing some kinds names them.
	"""

	backup = subroutine.db.backup.Backup(
		path=tmp_path / "subroutine-20260929T120000Z.db",
		taken_at=datetime.datetime(2026, 9, 29, 12, tzinfo=datetime.UTC),
		schema_head="58c81c09d101",
		size_bytes=1,
		profile=None,
		holdings=holdings,
	)
	cell = subroutine.cli.main._holdings_cell(backup)

	assert said in cell, cell

	if holdings is not None and set(holdings) != set(subroutine.db.backup.COUNTED):
		assert "Holds nothing" not in cell, cell


@pytest.mark.parametrize(
	("holdings", "said"),
	[
		({}, "Could not count what it holds"),
		({"workspace": 0, "project": 0, "task": 0, "document": 0}, "It holds nothing"),
		({"workspace": 1, "project": 0, "task": 0}, "its documents could not be counted, so check"),
		({"workspace": 1, "project": 2, "task": 3, "document": 0}, "1 workspace, 2 projects, 3 tasks."),
	],
	ids=["nothing counted", "an empty instance", "partly counted", "counted"],
)
def test_a_backup_says_what_it_holds_as_it_is_taken (
	tmp_path: pathlib.Path, holdings: dict[str, int], said: str
) -> None:
	"""`SR#4030`, gap 12 of L-10 of the cold review of 2026-09-30: the listing's cell was asked.

	The line said when a backup is taken has the same three states and was asked only where nothing
	could be counted. **An empty instance is said in a whole sentence**, since that is the backup
	somebody should not take comfort from, and it is said only where every kind counted zero.
	"""

	backup = subroutine.db.backup.Backup(
		path=tmp_path / "subroutine-20260930T120000Z.db",
		taken_at=datetime.datetime(2026, 9, 30, 12, tzinfo=datetime.UTC),
		schema_head="58c81c09d101",
		size_bytes=1,
		profile=None,
		holdings=holdings,
	)
	line = subroutine.cli.main._what_it_held(backup)

	assert said in line, line
	assert ("It holds nothing" in line) == (said == "It holds nothing"), line


def test_a_postgresql_tool_that_runs_out_of_time_is_stopped_and_said (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#3937`, L-6 of the cold review of 2026-09-28: running out of time stopped nothing.

	``communicate`` raises when its time is up and leaves the child running, so a ``pg_dump`` or
	``pg_restore`` that hung went on behind a crash report or a 500. **It is stopped now, and the
	refusal says so in words.** Driven with ``sleep``, since the runner is the same whatever it
	runs, and asserted on the child's own exit: killed, not left to finish.
	"""

	started: list[typing.Any] = []
	real = subprocess.Popen

	def recording (*arguments: typing.Any, **options: typing.Any) -> typing.Any:
		"""Start the child as the runner would, and keep hold of it."""

		process = real(*arguments, **options)
		started.append(process)

		return process

	monkeypatch.setattr(subprocess, "Popen", recording)
	monkeypatch.setattr(subroutine.db.backup, "_SUBPROCESS_TIMEOUT_SECONDS", 0.2)

	with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
		subroutine.db.backup._run(["sleep", "10"], what="pg_dump")

	assert "pg_dump was still running" in str(refused.value), str(refused.value)
	assert [process.returncode for process in started] == [-signal.SIGKILL], (
		"the tool was left to finish rather than stopped"
	)


def test_a_connection_that_has_gone_by_the_second_look_is_not_using_the_database (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#725`. The gate refused a restore twice in one day over a connection nobody could name.

	**The cause is not identified and this does not claim to fix it.** Four hypotheses were put
	up and measured away — a lingering ``pg_dump``, a disposed pool's backend, an autovacuum
	worker, and 504 restore runs under eight-way parallel load with no reproduction.

	What is claimed is narrower and holds whatever the cause turns out to be: this guard is
	about a database somebody is **using**, and use persists. A running service holds its
	connection for as long as it runs, so a look a moment later cannot miss one — and anything
	gone within that moment was not using it.

	Driven through ``in_use_by``'s own entry point with the backend answer replaced, because the
	real race is rare enough that 504 attempts did not produce it and a test that waits for it
	would be the flake it is fixing.
	"""

	answers = iter(["1 other connection — client backend, idle", None])
	asked = []

	def _answered (engine: sqlalchemy.engine.Engine) -> str | None:
		"""Record which engine was asked, and give the next prepared answer."""

		asked.append(engine)

		return next(answers)

	monkeypatch.setattr(subroutine.db.backup, "_postgresql_in_use_by", _answered)
	monkeypatch.setattr(subroutine.db.backup, "_is_sqlite", lambda _engine: False)
	# The wait itself is not what is being checked, and a test that pauses for it is a test
	# that pauses.
	monkeypatch.setattr(subroutine.db.backup, "_SETTLE_SECONDS", 0)

	engine = sqlalchemy.create_engine("postgresql+psycopg:///nowhere")

	try:
		assert subroutine.db.backup.in_use_by(engine) is None, (
			"a connection that had gone by the second look was still reported as a holder"
		)

	finally:
		engine.dispose()

	assert len(asked) == 2, f"the database was asked {len(asked)} times rather than twice"


def test_something_still_there_on_the_second_look_is_reported (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""The half that stops the retry becoming "never refuse".

	Without it, `#725`'s fix and a deleted guard are indistinguishable — which is the shape
	`#405` is about, and the reason a refusal test always needs its opposite beside it.

	**The second answer is what is reported**, not the first: if something really is holding the
	database, its description a moment later is the more current of the two.
	"""

	# The first look of every pair says "idle" and the second says "active", so both callers
	# below get a fresh pair — `check_unused` asks `in_use_by`, which asks twice itself.
	looks = itertools.count()

	monkeypatch.setattr(
		subroutine.db.backup,
		"_postgresql_in_use_by",
		lambda _engine: (
			"1 other connection — idle" if next(looks) % 2 == 0
			else "1 other connection — active"
		),
	)
	monkeypatch.setattr(subroutine.db.backup, "_is_sqlite", lambda _engine: False)
	# The wait itself is not what is being checked, and a test that pauses for it is a test
	# that pauses.
	monkeypatch.setattr(subroutine.db.backup, "_SETTLE_SECONDS", 0)

	engine = sqlalchemy.create_engine("postgresql+psycopg:///nowhere")

	try:
		assert subroutine.db.backup.in_use_by(engine) == "1 other connection — active"

		with pytest.raises(subroutine.errors.ValidationError) as refused:
			subroutine.db.backup.check_unused(engine)

	finally:
		engine.dispose()

	assert "active" in str(refused.value)


def test_a_database_nobody_is_using_reports_nobody_however_it_is_asked (
	own_database: str,
) -> None:
	"""`SR#741`. The other half of `SR#725`, driven against a real database rather than a patched one.

	**The refusal half is driven with a real second connection open**, deliberately, because a
	hand-made row would only prove the formatting. The same reasoning applies here and had not
	been applied: an idle database answering *nobody* was checked only with
	``_postgresql_in_use_by`` replaced, which proves the retry's control flow and nothing about
	the query.

	**That is the half the retry can break, and it is not hypothetical.** ``in_use_by`` now looks
	twice, so the second look happens while the first look's own connection may still be open —
	and ``pg_stat_activity`` excludes only the backend asking. A change to pooling, to where
	``engine.dispose()`` sits, or to the settle time could make this function report *itself*.
	Every test would stay green while an operator halfway through a recovery is refused for a
	reason nothing can account for, which is the exact failure `SR#725` exists to remove.

	**Both connection paths, because they are not the same risk.** One engine asked repeatedly
	reuses a pooled backend, which is excluded by pid; a fresh engine each time — what
	``db restore`` actually does — opens and closes one per call, and a backend on its way out is
	precisely what the four refuted hypotheses were about.
	"""

	subroutine.db.migrate.upgrade(own_database)

	reused = subroutine.db.session.create_engine(own_database)

	try:
		pooled = [subroutine.db.backup.in_use_by(reused) for _ in range(5)]

	finally:
		reused.dispose()

	fresh = []

	for _ in range(5):
		engine = subroutine.db.session.create_engine(own_database)

		try:
			fresh.append(subroutine.db.backup.in_use_by(engine))

		finally:
			engine.dispose()

	assert pooled == [None] * 5, (
		f"asking one engine repeatedly reported somebody on a database nobody is using: {pooled}"
	)

	assert fresh == [None] * 5, (
		f"a fresh engine per call — what db restore does — reported somebody on a database "
		f"nobody is using: {fresh}"
	)

	# And the guard built on it agrees, since that is what an operator actually meets.
	quiet = subroutine.db.session.create_engine(own_database)

	try:
		subroutine.db.backup.check_unused(quiet)

	finally:
		quiet.dispose()

	# **The case ``engine.dispose()`` is actually there for**, which nothing exercised: an engine
	# whose pool already holds idle connections. One of them answers the question and the rest
	# look like somebody else — *"our own pool would otherwise answer for somebody else"*, which
	# is a comment nothing was measuring. Two, because with one the pool hands back the same
	# backend and it is excluded by pid, so the defect cannot appear.
	warm = subroutine.db.session.create_engine(own_database)

	try:
		if not own_database.startswith("sqlite"):
			pooled_pair = [warm.connect(), warm.connect()]

			for connection in pooled_pair:
				connection.execute(sqlalchemy.text("SELECT 1"))

			for connection in pooled_pair:
				connection.close()

			assert subroutine.db.backup.in_use_by(warm) is None, (
				"this engine's own idle pool was reported as somebody else using the database"
			)

	finally:
		warm.dispose()


def test_a_refusal_says_who_is_holding_it_rather_than_how_many (
	own_database: str,
) -> None:
	"""`#725`. *"1 other connection to the database"* is the same sentence for three situations.

	A colleague connected, your own service running, and something on its way out all produced
	it — three different next actions, and an operator halfway through a recovery could not tell
	which they had. Every column needed to say so was already in ``pg_stat_activity``.

	Driven against a real database holding a real second connection, because what is being
	checked is that the *query* returns those columns — a hand-made row would only prove the
	formatting.
	"""

	if own_database.startswith("sqlite"):
		pytest.skip("the columns being checked are PostgreSQL's")

	subroutine.db.migrate.upgrade(own_database)

	held = subroutine.db.session.create_engine(own_database)
	asking = subroutine.db.session.create_engine(own_database)

	try:
		with held.connect() as connection:
			connection.execute(sqlalchemy.text("SELECT 1"))

			said = subroutine.db.backup.in_use_by(asking)

	finally:
		held.dispose()
		asking.dispose()

	assert said is not None, "a database with another connection open reported nobody"

	# What it is, not merely that there is one. `backend_type` is what separates a client from
	# an autovacuum worker, which was one of the hypotheses this could not previously rule out.
	assert "client backend" in said, f"the refusal does not say what is holding it: {said}"
	assert "s old" in said, f"the refusal does not say how long it has been there: {said}"


def test_a_database_password_is_never_written_onto_a_command_line () -> None:
	"""``/proc/<pid>/cmdline`` is world-readable, and a dump of a large database runs for minutes.

	The URL handed to ``pg_dump`` and ``psql`` carried the password, so for the whole life of a
	backup every process on the machine could read it — including one belonging to somebody who
	has an account and nothing else. ``PGPASSWORD`` in the child's environment is the supported
	alternative and is what these tools document.

	Both halves are asserted, because passing neither is also a way to keep the password off the
	command line, and it does not work.
	"""

	# A real engine, not a mock: `_connectable` and `_secret_of` both read `engine.url`, and a
	# stand-in without one would be a test of the stand-in. Nothing connects — SQLAlchemy builds
	# an engine lazily — so the address need not exist.
	engine = sqlalchemy.create_engine("postgresql+psycopg://someone:hunter2@db.example:5432/work")

	connectable = subroutine.db.backup._connectable(engine)

	assert "hunter2" not in connectable, connectable
	assert "someone@db.example" in connectable, "and everything else survives"
	assert connectable.startswith("postgresql://"), "the DBAPI is still stripped"

	assert subroutine.db.backup._secret_of(engine) == {"PGPASSWORD": "hunter2"}


# **PostgreSQL alone** (`SR#5332`, L-7 of the cold review of 2026-11-11): its SQLite half
# returned before asserting anything, and passed.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_postgresql_url_with_a_space_in_its_query_backs_up_and_restores (
	own_database: str,
) -> None:
	"""`SR#4413`, NEW-C-2 of the verification of the cold review of 2026-10-04.

	A ``database_url`` setting a server option per connection - ``options=-c%20jit%3Doff``, libpq's
	own way - served every ordinary command, and every backup, upgrade and restore failed: the tools
	were handed the space written ``+``, which libpq does not read as a space. On SQLite there is no
	such option and nothing to hand a tool, so it runs on PostgreSQL alone.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	spaced = f"{own_database}{'&' if '?' in own_database else '?'}options=-c%20jit%3Doff"
	engine = subroutine.db.session.create_engine(spaced)

	try:
		assert "+jit" not in subroutine.db.backup._connectable(engine)

		written = subroutine.db.backup.take(engine, _settings())
		subroutine.db.backup.restore(engine, written.path, as_clone=False)

	finally:
		engine.dispose()

	assert subroutine.db.backup.head_in(written.path) == subroutine.db.migrate.head_revision()


def test_a_url_with_no_password_adds_nothing_to_the_environment () -> None:
	"""Which is the ordinary case here — authentication by Unix socket — and it must not change.

	An empty mapping means the child inherits this process's environment untouched, so the
	common path is byte for byte what it was.
	"""

	engine = sqlalchemy.create_engine("postgresql+psycopg:///subroutine")

	assert subroutine.db.backup._secret_of(engine) == {}


# --------------------------------------------------------------------------------------
# Client tools newer than the server (`#5280`, decision `#5283`)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
	("printed", "major"),
	[
		("pg_restore (PostgreSQL) 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1)\n", 16),
		("pg_restore (PostgreSQL) 18.6\n", 18),
		("pg_restore (PostgreSQL) 19beta1\n", 19),
		("pg_restore (PostgreSQL) 9.6.24\n", 9),
		("a pg_restore that says nothing about its version\n", None),
	],
)
def test_a_tool_s_major_version_is_read_off_what_it_prints (
	printed: str, major: int | None
) -> None:
	"""What ``--version`` prints on the platforms met so far, and a build that says nothing."""

	assert subroutine.db.backup._major_version(printed) == major


def _server_major (url: str) -> int:
	"""Return the major version of the PostgreSQL server holding ``url``."""

	engine = subroutine.db.session.create_engine(url)

	try:
		with engine.connect() as connection:
			number: str = connection.exec_driver_sql("SHOW server_version_num").scalar_one()

	finally:
		engine.dispose()

	return int(number) // 10000


def _reporting (
	version: int | None, ran: list[list[str]], *, listed: bool = False
) -> typing.Callable[..., str]:
	"""Stand in for ``_run``: ``pg_restore --version`` says ``version``, and every other tool runs.

	Each command is recorded in ``ran``. ``None`` is a build that prints no version this can read.
	``listed`` stands in for ``pg_restore --list`` too, as reading any archive, for a check given
	one that is only a header or no file at all.
	"""

	real = subroutine.db.backup._run

	def reported (command: list[str], *, what: str, secrets: dict[str, str] | None = None) -> str:
		"""Answer the version question as told, and hand everything else to the real tool."""

		ran.append(command)

		if command == ["pg_restore", "--version"]:
			if version is None:
				return "a pg_restore that says nothing about its version\n"

			return f"pg_restore (PostgreSQL) {version}.0\n"

		if listed and command[:2] == ["pg_restore", "--list"]:
			return ""

		return real(command, what=what, secrets=secrets)

	return reported


# **PostgreSQL alone** (`SR#5332`, L-7 of the cold review of 2026-11-11): its SQLite half
# returned before asserting anything, and passed.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_restore_refuses_a_pg_restore_newer_than_its_server (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`#5280`: refused before anything is set aside, naming both versions and the remedy.

	``pg_restore`` from 17 on cannot restore into a 16 server, so where the client tools were
	newer than the server every restore failed in PostgreSQL's words. Faked by what ``--version``
	prints, one major version ahead of whichever server this runs against. **Every other tool is
	the real one, and this is a clone**, so a check that let it through would load for real and
	change the instance's identity.
	"""

	subroutine.db.migrate.upgrade(own_database)
	identity = _seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	server = _server_major(own_database)
	ran: list[list[str]] = []
	monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(server + 1, ran))
	engine = subroutine.db.session.create_engine(own_database)

	try:
		with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
			subroutine.db.backup.restore(engine, written.path, as_clone=True)

	finally:
		engine.dispose()

	assert f"version {server + 1} and the server is version {server}" in refused.value.detail
	assert "Nothing has been changed" in refused.value.detail
	assert f"postgresql-client-{server}" in (refused.value.hint or "")
	assert not [command for command in ran if "--single-transaction" in command], ran
	assert _set_aside_schemas(own_database) == []
	assert _instance_id(own_database) == identity


@pytest.mark.parametrize("ahead", [0, -1, None])
def test_a_pg_restore_no_newer_than_its_server_is_not_refused (
	own_database: str, monkeypatch: pytest.MonkeyPatch, ahead: int | None
) -> None:
	"""The server's own version, an older one, and a build whose version cannot be read.

	An older tool is how a dump taken before an upgrade is loaded after it, and refusing a version
	nobody could read would name a cause nothing established. On SQLite nothing is asked at all.
	"""

	ran: list[list[str]] = []
	postgresql = not own_database.startswith("sqlite")
	told = None if ahead is None or not postgresql else _server_major(own_database) + ahead
	monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(told, ran, listed=True))
	engine = subroutine.db.session.create_engine(own_database)
	archive = pathlib.Path(f"any{subroutine.db.backup.POSTGRESQL_ARCHIVE_SUFFIX}")

	try:
		subroutine.db.backup.check_tools(engine, archive)

	finally:
		engine.dispose()

	asked = [["pg_restore", "--version"], ["pg_restore", "--list", str(archive)]]

	assert ran == (asked if postgresql else [])


# **PostgreSQL alone** (`SR#5332`, L-7 of the cold review of 2026-11-11): its SQLite half
# returned before asserting anything, and passed.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_script_backup_does_not_ask_the_tool_s_version (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""A script from before `#1554` is loaded by ``psql`` and holds what its own ``pg_dump`` wrote.
	"""

	ran: list[list[str]] = []
	monkeypatch.setattr(
		subroutine.db.backup, "_run", _reporting(_server_major(own_database) + 1, ran)
	)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		subroutine.db.backup.check_tools(engine, pathlib.Path("before-the-archive.sql"))

	finally:
		engine.dispose()

	assert ran == []


# **PostgreSQL alone** (`SR#5332`, L-7 of the cold review of 2026-11-11): its SQLite half
# returned before asserting anything, and passed.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_db_restore_refuses_newer_tools_before_taking_a_safety_copy (
	own_database: str,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`#5280` at the terminal: refused with the other checks, before the safety copy is taken.

	A protected instance asks before replacing its database, and being asked and then refused
	teaches an operator to stop reading the question; a safety copy taken first would be one more
	file for nothing. This instance is not protected, so a check that let it through would take
	the copy and restore for real - which is what the code before did, exiting 0.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	monkeypatch.setenv("SUBROUTINE_DATABASE_URL", own_database)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	kept = sorted(path.name for path in written.path.parent.iterdir())
	server = _server_major(own_database)
	monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(server + 1, []))

	refused = run("db", "restore", str(written.path), "--recover", expect=1)

	assert f"version {server + 1} and the server is version {server}" in refused.output
	assert sorted(path.name for path in written.path.parent.iterdir()) == kept, "a copy was taken"


#: The opening of an archive pg_dump 18.7 wrote from a version 16 server, as far as the version
#: it gives, measured on 2026-11-24 (`SR#5333`): format 1.16, which version 16's pg_restore
#: refuses as unsupported.
DUMPED_BY_18 = bytes.fromhex(
	"5047444d5001100004080101000e000000001100000000100000000018000000000a000000007e000000000000"
	"00000008000000706f737467726573001f00000031362e3136202844656269616e2031362e31362d312e706764"
	"6731332b3129001d00000031382e37202844656269616e2031382e372d312e7067646731332b3529"
)


def _archive_by (major: int, path: pathlib.Path, minor: int = 16) -> pathlib.Path:
	"""Write the opening of an archive ``pg_dump`` ``major`` wrote, in format 1.``minor``."""

	def number (value: int) -> bytes:
		"""Return an integer as the format writes one: a sign byte, then four bytes."""

		return b"\x00" + value.to_bytes(4, "little")

	def text (value: str) -> bytes:
		"""Return a string as the format writes one: its length, then its bytes."""

		return number(len(value)) + value.encode()

	compression = b"\x00" if minor >= 15 else number(0)
	path.write_bytes(
		b"PGDMP" + bytes([1, minor, 0, 4, 8, 1]) + compression
		+ b"".join(number(0) for _field in range(7))
		+ text("postgres") + text(f"{major}.1") + text(f"{major}.1")
	)

	return path


def _dumping (version: int, ran: list[list[str]]) -> typing.Callable[..., str]:
	"""Stand in for ``_run``: ``pg_dump --version`` says ``version``, and every other tool runs."""

	real = subroutine.db.backup._run

	def reported (command: list[str], *, what: str, secrets: dict[str, str] | None = None) -> str:
		"""Answer the version question as told, and hand everything else to the real tool."""

		ran.append(command)

		if command == ["pg_dump", "--version"]:
			return f"pg_dump (PostgreSQL) {version}.0\n"

		return real(command, what=what, secrets=secrets)

	return reported


def test_an_archive_says_which_pg_dump_wrote_it (tmp_path: pathlib.Path) -> None:
	"""`SR#5333`: read off the archive's own header, and nothing where it says nothing.

	The measured opening of pg_dump 18's archive, one written here for a format with the
	compression as a byte and one for the format before, where it was an integer; and what is no
	archive, an archive cut short and a file that is not there.
	"""

	read = subroutine.db.backup._dump_version_in

	assert read(DUMPED_BY_18) == 18
	assert read(_archive_by(17, tmp_path / "a.dump").read_bytes()) == 17
	assert read(_archive_by(14, tmp_path / "b.dump", minor=14).read_bytes()) == 14
	# The first format with the compression as a byte (`SR#5528`, L-6 of the cold review of
	# 2026-11-30): its boundary held only where this machine's own pg_dump is 16.
	assert read(_archive_by(16, tmp_path / "c.dump", minor=15).read_bytes()) == 16
	assert read(b"-- PostgreSQL database dump") is None
	assert read(DUMPED_BY_18[:100]) is None
	assert subroutine.db.backup._dumped_by(tmp_path / "missing.dump") is None


# **PostgreSQL alone**, as `SR#5332` set the tests beside these: on SQLite nothing is asked.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_backup_says_when_only_newer_tools_can_read_it (
	own_database: str,
	run: typing.Callable[..., typer.testing.Result],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5333`: a backup by a pg_dump newer than its server is taken, and said to be one.

	**Read off the archive the backup wrote**, which here says what this machine's pg_dump is. A
	newer one is faked by what the archive is read as, one major version ahead of the server.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	monkeypatch.setenv("SUBROUTINE_DATABASE_URL", own_database)
	server = _server_major(own_database)
	here = subroutine.db.backup._major_version(
		subprocess.run(["pg_dump", "--version"], capture_output=True, text=True).stdout
	)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, _settings())

	finally:
		engine.dispose()

	assert subroutine.db.backup._dumped_by(written.path) == here
	assert written.tools_ahead == subroutine.db.backup._ahead(here, server)

	monkeypatch.setattr(subroutine.db.backup, "_dumped_by", lambda _path: server + 1)
	backed_up = run("db", "backup")
	said = " ".join(backed_up.output.split())

	assert f"This pg_dump is version {server + 1} and the server is version {server}" in said, said
	# **May not, since nothing here has tried them** (`SR#5957`): 17's tools read what 18's wrote.
	assert f"version {server}'s tools may not be able to read a backup it takes" in said, said
	assert f"postgresql-client-{server}" in said, said
	assert "Backed up" in said, "the backup was not taken"


# **PostgreSQL alone**, as `SR#5332` set the tests beside these.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_pg_restore_newer_than_its_server_names_the_server_s_own_tools_first (
	own_database: str, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
	"""`SR#5957`, M-2 of the cold review of 2026-12-23: with a pg_restore newer than the server, the
	refusal names the server's own tools, and a newer server only if those cannot read what newer
	tools wrote (`SR#5333`). It ruled them out, though 17's restore what 18's wrote. An archive by
	the server's own version names no other server. The listing is stood in, as reading both."""

	server = _server_major(own_database)
	suffix = subroutine.db.backup.POSTGRESQL_ARCHIVE_SUFFIX
	newer = _archive_by(server + 1, tmp_path / f"newer{suffix}")
	own = _archive_by(server, tmp_path / f"own{suffix}")
	engine = subroutine.db.session.create_engine(own_database)
	monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(server + 1, [], listed=True))

	def refusal (archive: pathlib.Path) -> subroutine.errors.ServiceUnavailable:
		"""Return what the check says of one archive."""

		with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
			subroutine.db.backup.check_tools(engine, archive)

		return refused.value

	try:
		older = refusal(newer)
		ordinary = refusal(own)

	finally:
		engine.dispose()

	assert f"version {server + 1} and the server is version {server}" in older.detail
	assert (older.hint or "").startswith(f"Put version {server}'s client tools first on PATH"), older
	assert (older.hint or "").endswith(
		"If they cannot read this backup, restore it into a server of version "
		f"{server + 1} or newer."
	), older.hint
	assert f"postgresql-client-{server}" in (ordinary.hint or "")
	assert "or newer" not in (ordinary.hint or ""), "it named a server nothing here needs"


# **PostgreSQL alone**, as `SR#5332` set the tests beside these.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_restore_is_refused_only_where_pg_restore_cannot_read_the_backup (
	own_database: str, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
	"""`SR#5528`, Open Question 4 of the cold review of 2026-11-30: asked of pg_restore itself.

	A real archive passes with the real listing. The same archive in a format no pg_restore reads
	is refused in PostgreSQL's words, with newer tools as the remedy where its header names a newer
	pg_dump, and otherwise that the backup may be damaged, which newer tools would not mend; so is
	one cut short. ``--version`` says the server's own, so only the listing can refuse.

	**Which newer tools depends on what was tried** (`SR#5957`, M-2 of the cold review of
	2026-12-23): where the server's own could not read it, only a newer server is left, and where
	an older version could not, the server's own come first.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	server = _server_major(own_database)
	suffix = subroutine.db.backup.POSTGRESQL_ARCHIVE_SUFFIX
	engine = subroutine.db.session.create_engine(own_database)
	monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(server, []))

	def refusal (archive: pathlib.Path, dumped: int) -> subroutine.errors.ServiceUnavailable:
		"""Return what the check says of one archive, its header read as naming ``dumped``."""

		monkeypatch.setattr(subroutine.db.backup, "_dumped_by", lambda _path: dumped)

		with pytest.raises(subroutine.errors.ServiceUnavailable) as refused:
			subroutine.db.backup.check_tools(engine, archive)

		return refused.value

	try:
		written = subroutine.db.backup.take(engine, _settings()).path
		subroutine.db.backup.check_tools(engine, written)
		held = bytearray(written.read_bytes())
		held[5:7] = bytes([1, 99])
		unreadable = tmp_path / f"unreadable{suffix}"
		unreadable.write_bytes(bytes(held))
		short = tmp_path / f"short{suffix}"
		short.write_bytes(written.read_bytes()[:512])
		damaged = refusal(unreadable, server)
		newer = refusal(unreadable, server + 1)
		cut = refusal(short, server)
		monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(server - 1, []))
		level = refusal(unreadable, server)
		behind = refusal(unreadable, server + 1)

	finally:
		engine.dispose()

	assert "unsupported version (1.99) in file header" in damaged.detail, damaged.detail
	assert damaged.detail.endswith(". Nothing has been changed."), damaged.detail
	assert "may be damaged" in (damaged.hint or "") and "postgresql-client" not in (
		damaged.hint or ""
	), damaged.hint
	assert newer.detail.startswith(
		f"This backup was written by pg_dump {server + 1}, and this pg_restore cannot read it: "
	), newer.detail
	assert "unsupported version (1.99)" in newer.detail, newer.detail
	assert newer.hint == (
		f"Version {server}'s own client tools cannot read it either. Restore it into a server of "
		f"version {server + 1} or newer, with that version's tools."
	), newer.hint
	assert (level.hint or "").startswith(f"Put version {server}'s client tools first"), level.hint
	assert "or newer" not in (level.hint or ""), level.hint
	assert (behind.hint or "").startswith(f"Put version {server}'s client tools first"), behind.hint
	assert (behind.hint or "").endswith(f"a server of version {server + 1} or newer."), behind.hint
	assert "Nothing has been changed" in cut.detail and "may be damaged" in (cut.hint or "")


# **PostgreSQL alone**, as `SR#5332` set the tests beside these.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_a_pg_restore_older_than_the_pg_dump_is_not_refused_an_archive_it_reads (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5528`: 17 reads the 1.16 archives 18 writes, and was refused them for its version.

	Faked by what ``--version`` says - one major version below the pg_dump that wrote a real
	archive, and no newer than the server - with the listing left real.
	"""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	engine = subroutine.db.session.create_engine(own_database)
	ran: list[list[str]] = []

	try:
		written = subroutine.db.backup.take(engine, _settings()).path
		here = subroutine.db.backup._dumped_by(written)

		assert here is not None, "the archive this machine wrote says nothing of its pg_dump"

		told = min(here - 1, _server_major(own_database))
		monkeypatch.setattr(subroutine.db.backup, "_run", _reporting(told, ran))
		subroutine.db.backup.check_tools(engine, written)

	finally:
		engine.dispose()

	assert ["pg_restore", "--list", str(written)] in ran, ran


# **PostgreSQL alone**, as `SR#5332` set the tests beside these.
@pytest.mark.parametrize("own_database", ["postgresql"], indirect=True)
def test_doctor_warns_of_a_pg_dump_newer_than_its_server (
	own_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5333`: said before a backup is taken, and nothing where pg_dump is the server's own."""

	subroutine.db.migrate.upgrade(own_database)
	_seed_instance(own_database)
	server = _server_major(own_database)
	settings = subroutine.config.Settings(dev_mode=True, database_url=own_database)

	monkeypatch.setattr(subroutine.db.backup, "_run", _dumping(server + 1, []))
	ahead = subroutine.diagnosis._the_dump_tools(settings)
	# **Asked by doctor itself**, past its connections' check, which this database's lack of an
	# account would fail and so silence it, as it silences the set-aside check.
	monkeypatch.setattr(subroutine.diagnosis, "_the_connections", lambda _settings: [])
	examined = subroutine.diagnosis.examine(settings)
	monkeypatch.setattr(subroutine.db.backup, "_run", _dumping(server, []))
	level = subroutine.diagnosis._the_dump_tools(settings)

	assert [(one.area, one.ok) for one in ahead] == [("backups", False)], ahead
	assert f"This pg_dump is version {server + 1}" in ahead[0].detail
	assert ahead[0] in examined, "doctor does not ask it"
	assert level == []


# --------------------------------------------------------------------------------------
# Three lifetimes in one directory (`#1712`)
# --------------------------------------------------------------------------------------


def _taken (
	engine: sqlalchemy.engine.Engine, reason: str, minutes: int
) -> subroutine.db.backup.Backup:
	"""Take one backup of a given kind, that many minutes before the fixed moment."""

	return subroutine.db.backup.take(
		engine,
		_settings(),
		taken_for=reason,
		moment=_RETENTION_MOMENT - datetime.timedelta(minutes=minutes),
	)


#: A fixed instant these tests date everything from, so nothing here reads a wall clock.
#: `#1245` is the recorded cost of a fixture that pairs a frozen constant with a real one.
_RETENTION_MOMENT = datetime.datetime(2026, 7, 30, 12, 0, tzinfo=datetime.UTC)


def test_an_operators_keep_never_reaches_a_copy_the_program_took_itself (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""``--keep`` counts routine backups, and only routine backups (`#1712`).

	**This is the defect the item was filed for.** ``prune`` deleted ``catalogue()[keep:]`` —
	every copy in the directory by age — so an hourly timer asking for the newest twenty-four
	reached back one day and deleted the rollback point for an upgrade that had gone wrong the
	day before, which is the copy somebody wants precisely then.
	"""

	rollback = _taken(engine, subroutine.db.backup.BEFORE_UPGRADE, 50)
	safety = _taken(engine, subroutine.db.backup.BEFORE_RESTORE, 40)

	for offset in (30, 20, 10):
		_taken(engine, subroutine.db.backup.ROUTINE, offset)

	removed = subroutine.db.backup.prune(_settings(), keep=1)

	assert [backup.taken_for for backup in removed] == ["routine", "routine"], (
		f"--keep reached something it does not own: {[b.taken_for for b in removed]}. It "
		f"counts routine backups; a rollback point and a restore-safety copy have their own "
		f"lifetimes and are not in the running."
	)

	left = {backup.path for backup in subroutine.db.backup.catalogue(_settings())}

	assert rollback.path in left, "an operator's --keep deleted an upgrade's rollback point"
	assert safety.path in left, "an operator's --keep deleted a restore-safety copy"


def test_an_upgrades_own_copies_bound_themselves_and_leave_routine_backups_alone (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""An upgrade prunes its own rollback points and may never touch anybody else's copies.

	Both halves matter and they pull opposite ways. Nothing bounded these before, so one
	accumulated per upgrade for ever (`#1676`) — and the obvious remedy, passing a plain
	``keep``, would have deleted twenty-seven of somebody's thirty nightly copies as a side
	effect of upgrading.
	"""

	settings = _settings().model_copy(update={"backup_keep_upgrades": 2})
	routine = [
		_taken(engine, subroutine.db.backup.ROUTINE, offset) for offset in (60, 50, 40)
	]
	oldest = _taken(engine, subroutine.db.backup.BEFORE_UPGRADE, 30)

	_taken(engine, subroutine.db.backup.BEFORE_UPGRADE, 20)

	written = subroutine.db.backup.take(
		engine,
		settings,
		taken_for=subroutine.db.backup.BEFORE_UPGRADE,
		moment=_RETENTION_MOMENT,
	)

	assert [backup.path for backup in written.removed] == [oldest.path], (
		"a third rollback point against a ceiling of two should evict the first and nothing "
		f"else, and it removed {[b.name for b in written.removed]}"
	)

	# The record goes with the copy, or a directory accumulates one note per deleted backup.
	assert not subroutine.db.backup._record_beside(oldest.path).is_file()

	surviving = {backup.path for backup in subroutine.db.backup.catalogue(settings)}

	assert all(backup.path in surviving for backup in routine), (
		"upgrading deleted a routine backup, which is the door this deliberately keeps shut"
	)


def test_a_restore_safety_copy_lives_a_week_and_is_measured_by_age (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""What a pre-restore copy protects against is discovered on a human timescale.

	By age rather than by count, so somebody restoring three times in an afternoon keeps all
	three ways back, and somebody who restored in March is not still carrying it.
	"""

	week = subroutine.db.backup.RESTORE_SAFETY_LIFETIME
	stale = _taken(
		engine, subroutine.db.backup.BEFORE_RESTORE, int(week.total_seconds() // 60) + 1
	)
	inside = _taken(
		engine, subroutine.db.backup.BEFORE_RESTORE, int(week.total_seconds() // 60) - 1
	)
	routine = _taken(engine, subroutine.db.backup.ROUTINE, 60 * 24 * 365)

	written = subroutine.db.backup.take(
		engine,
		_settings(),
		taken_for=subroutine.db.backup.BEFORE_RESTORE,
		moment=_RETENTION_MOMENT,
	)

	assert [backup.path for backup in written.removed] == [stale.path], (
		f"only the copy past the week should go, and {[b.name for b in written.removed]} did"
	)

	left = {backup.path for backup in subroutine.db.backup.catalogue(_settings())}

	assert inside.path in left, "a restore-safety copy inside the week was deleted"
	assert routine.path in left, (
		"a year-old routine backup was deleted by age, and age governs restore copies alone"
	)


def test_a_copy_taken_before_any_of_this_counts_as_routine_and_says_it_is_unrecorded (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""Retention treats an unlabelled copy as routine; a listing must still tell them apart.

	Every copy on every disk predates this, so the reading has to be the one that keeps more
	than it deletes. But rendering *unrecorded* as *routine* would let a directory of
	accumulated pre-upgrade copies describe itself as a directory of deliberate backups — and
	it is the sentence that explains why retention is not clearing them.
	"""

	written = _taken(engine, subroutine.db.backup.ROUTINE, 10)

	subroutine.db.backup._record_beside(written.path).unlink()

	found = subroutine.db.backup.catalogue(_settings())[0]

	assert found.taken_for is None, "a missing record must read as unrecorded, not as routine"
	assert subroutine.db.backup.taken_for(found, subroutine.db.backup.ROUTINE), (
		"an unlabelled copy has to count as routine, or nothing would ever remove one"
	)
	assert not subroutine.db.backup.taken_for(
		found, subroutine.db.backup.BEFORE_UPGRADE
	), "an unlabelled copy must not answer to a kind nobody recorded"


def test_keeping_no_rollback_points_is_refused_because_it_would_eat_the_one_just_taken (
	engine: sqlalchemy.engine.Engine, home: pathlib.Path
) -> None:
	"""An upgrade takes its copy and then prunes, so nought would leave it with no way back."""

	_taken(engine, subroutine.db.backup.BEFORE_UPGRADE, 10)

	with pytest.raises(subroutine.errors.ValidationError):
		subroutine.db.backup.prune_rollback_points(_settings(), keep=0)

	assert len(subroutine.db.backup.catalogue(_settings())) == 1


def test_every_backup_this_program_takes_says_what_it_is_for () -> None:
	"""Each caller under ``src`` names the lifetime its copy has (`#1712`).

	``take`` has a default so that a copy taken by something which never considered the question
	is counted as routine — the safe direction, since routine copies are removed only on
	request. **The default must never be reached by accident**, though: a rollback point filed
	as routine is one an operator's hourly ``--keep`` can delete, which is the whole defect.
	So the decision is required where it is actually made, and this is what requires it.

	This is `test_actor_discipline`'s shape, and for the same reason: the parameter that must
	not be forgotten is the one nothing else can check.
	"""

	root = pathlib.Path(__file__).resolve().parent.parent / "src"
	unsaid = []
	found = 0

	for path in sorted(root.rglob("*.py")):
		for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
			if not isinstance(node, ast.Call):
				continue

			called = node.func

			if not isinstance(called, ast.Attribute) or called.attr != "take":
				continue

			if not (
				isinstance(called.value, ast.Attribute) and called.value.attr == "backup"
			):
				continue

			found += 1

			if not any(word.arg == "taken_for" for word in node.keywords):
				unsaid.append(f"{path.relative_to(root)}:{node.lineno}")

	assert not unsaid, (
		f"{len(unsaid)} call(s) to backup.take do not say what the copy is for: "
		f"{', '.join(unsaid)}. Pass taken_for=ROUTINE, BEFORE_UPGRADE or BEFORE_RESTORE — "
		f"the default exists for a caller nobody has written yet, not for these."
	)

	# A floor, because a scan that reads nothing has no offenders either and looks identical.
	assert found >= 3, (
		f"this walked {found} call(s) to backup.take and there are at least three — one per "
		f"kind. The scan has stopped finding them rather than the callers having gone."
	)


# --------------------------------------------------------------------------------------
# A backup folder's name, and a relative SQLite path (`SR#5152`)
# --------------------------------------------------------------------------------------

#: Folders whose names a file URI must encode: a ``#`` and a ``?`` ended the path early, and a
#: ``%41`` decoded to another name (M-12 of the cold review of 2026-10-17).
AWKWARD_FOLDERS = ("backups #1", "what?now", "100%41")


@pytest.mark.parametrize("folder", AWKWARD_FOLDERS)
def test_a_backup_goes_into_a_folder_whose_name_a_uri_must_encode (
	engine: sqlalchemy.engine.Engine,
	home: pathlib.Path,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	folder: str,
) -> None:
	"""`SR#5152`: it failed as unreadable, deleted the copy it had written, and left an empty
	database named for the part of the path before the ``#`` or ``?`` beside the folder. **Taken
	and read back, with nothing left beside it**, on both backends."""

	volume = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(volume / folder))

	written = subroutine.db.backup.take(engine, _settings())

	assert written.path.is_file()
	assert subroutine.db.backup.head_in(written.path) == subroutine.db.migrate.head_revision()
	assert (
		sorted(one.name for one in volume.iterdir()) == [folder]
	), "a stray file was left beside it"


@pytest.mark.parametrize("folder", AWKWARD_FOLDERS)
def test_a_backup_in_such_a_folder_is_restored_by_a_relative_path (
	own_database: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
	"""`SR#5152`: restoring a good copy from there was refused as *not a Subroutine backup*. **Put
	back, named by a path relative to where the command runs**, which is how ``db restore`` passes
	its argument on and what the encoding needs made absolute first."""

	volume = tmp_path / "volume"
	monkeypatch.setenv("SUBROUTINE_BACKUP_DIRECTORY", str(volume / folder))
	subroutine.db.migrate.upgrade(own_database)
	settings = subroutine.config.Settings(
		database_url=own_database, backup_directory=str(volume / folder)
	)
	engine = subroutine.db.session.create_engine(own_database)

	try:
		written = subroutine.db.backup.take(engine, settings)
		monkeypatch.chdir(volume)
		restored = subroutine.db.backup.restore(
			engine, pathlib.Path(folder) / written.path.name, as_clone=False
		)

		assert restored == subroutine.db.migrate.head_revision()

	finally:
		engine.dispose()


def test_a_restore_over_a_relative_sqlite_path_does_not_crash (
	run: typing.Callable[..., typer.testing.Result],
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""NEW-D-1 of the verification of the cold review of 2026-10-17 (`SR#5152`): with
	``sqlite:///reldb.db`` and the file there, ``db restore --recover --yes`` ended in the crash
	report, *relative path can't be expressed as a file URI*, asking whether there was anything to
	save."""

	monkeypatch.chdir(tmp_path)
	monkeypatch.setenv("SUBROUTINE_DATABASE_URL", "sqlite:///reldb.db")

	run("init", "--workspace", "Acme")
	name = _backup_name(run("db", "backup").output)
	restored = run("db", "restore", name, "--recover", "--yes")

	assert "Traceback" not in restored.output and restored.exception is None, restored.output
