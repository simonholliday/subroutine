"""Cut a release — one version, written everywhere it has to appear. Item ``#239``.

**The number is a judgement and stays a human's.** Nothing here guesses whether a change is a
patch or a minor; what it removes is the chance to decide 0.1.3 and then say it in only some of
the places. ``#234`` took ``pyproject.toml`` out of that list by deriving the package version
from the tag. What is left has to agree on a single commit:

1. the git tag, which is what the package version is built from;
2. **every** ``plugin.json``, which Claude Code reads straight from a clone with no build step,
   so nothing can derive it — and there is more than one since `#540`, which is why
   :data:`PLUGINS` is discovered rather than listed;
3. the changelog heading, which is how a person finds out what they are upgrading into.

**Two of the first three releases needed a corrective commit for exactly this** — 0.1.0's
changelog still said *Unreleased*, and 0.1.2 was tagged with the manifest reading 0.1.1, which
CI refused. Neither was carelessness; both were one step in a sequence somebody was holding in
their head.

**It refuses rather than repairs.** A dirty tree, a tag that exists, a version that goes
backwards and a changelog with nothing unreleased in it are all reasons to stop and let a
person look, because each means the release is not the thing they think it is.

**It rehearses the upgrade before it writes anything** (`#5063`): the last release, installed and
filled through its own commands, then met by this tree before and after ``db upgrade``. A
release that would answer an operator's reads with a server error is not cut.

**It never pushes.** Publishing is outward-facing and belongs to whoever owns the repository;
this stops at a commit and a tag, and prints the two commands that finish the job.
"""

import argparse
import contextlib
import datetime
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import typing

import subroutine.db.migrate
import subroutine.installations

#: The repository, resolved from this file rather than from the working directory — the script
#: is run from wherever somebody happens to be standing.
ROOT = pathlib.Path(__file__).resolve().parent.parent

#: The files that carry a version. The changelog's heading and every plugin manifest; the tag is
#: made rather than written, and `pyproject.toml` no longer has one at all (`#234`).
CHANGELOG = ROOT / "CHANGELOG.md"

#: **Discovered rather than listed** (`#540`). Two plugins ship from this repository and a third
#: is a directory away, so naming them here would mean a release that silently left one behind —
#: at a version somebody already has cached, which is `#380`'s failure with nobody to notice it.
#: Sorted, so the dry run and the commit list them in the same order every time.
PLUGINS = tuple(
	sorted(
		path / ".claude-plugin" / "plugin.json"
		for path in (ROOT / "plugins").iterdir()
		if (path / ".claude-plugin" / "plugin.json").is_file()
	)
)

#: The plugin server definitions that bootstrap through ``uvx`` and so carry a version pin.
#: Discovered the same way :data:`PLUGINS` is and for the same reason, and filtered by *reading*
#: rather than by naming: a plugin reaching an instance over HTTP has no package to pin, and one
#: added later that does will be found without this line being touched.
BOOTSTRAPS = tuple(
	sorted(
		path
		for path in (ROOT / "plugins").glob("*/.mcp.json")
		if "subroutine~=" in path.read_text(encoding="utf-8")
	)
)

#: How a published page runs the package through ``uvx``: pinned as a bootstrap is, and quoted,
#: because zsh reads ``~`` and ``=`` itself.
PAGE_PIN = re.compile(r"uvx '(subroutine~=[0-9]+\.[0-9]+\.0)'")

#: The published pages that run the package through ``uvx``, and so carry a pin the release
#: moves - `SR#5527`, L-5 of the cold review of 2026-11-30. Found by *reading*, as
#: :data:`BOOTSTRAPS` is, among the pages a reader is sent to: the README, the contributors'
#: guide and ``docs/``. An ``init`` there at another series than the plugin's own makes an
#: instance its program may not read, so the page moves with the plugin.
PAGES = tuple(
	sorted(
		path
		for path in (ROOT / "README.md", ROOT / "CONTRIBUTING.md", *(ROOT / "docs").glob("**/*.md"))
		if path.is_file() and PAGE_PIN.search(path.read_text(encoding="utf-8"))
	)
)

#: The header a plugin uses to tell an instance which cached copy of itself is talking.
#:
#: `#839`. A plugin is a cache key, so what goes stale is the copy on somebody's machine — and a
#: server-side fix would be useless for exactly that population, because a stale caller runs old
#: client code by definition. So a release writes the version into the manifest that emits it.
PLUGIN_HEADER = "Subroutine-Plugin"

#: The plugin server definitions that announce their own version in a header. Discovered by
#: *reading*, like :data:`BOOTSTRAPS` and for the same reason: a plugin that starts a program can
#: report its version at runtime and needs no literal, so only a manifest that already carries
#: one is rewritten. It is the plugin's **own** version rather than the series the ``uvx`` pin
#: takes — the question it answers is *which copy is this*, and a series cannot say.
ANNOUNCERS = tuple(
	sorted(
		path
		for path in (ROOT / "plugins").glob("*/.mcp.json")
		if PLUGIN_HEADER in path.read_text(encoding="utf-8")
	)
)

#: The record `subroutine db upgrade --check` reads — item `#321`. **Written here rather than
#: derived by whoever asks**, because the fact it carries is only knowable at the moment of
#: release: the schema head this version expects. PyPI publishes a version and nothing about a
#: database, so without this an operator can be told a release exists and not whether taking it
#: means stopping the service.
#:
#: Newest first, matching the changelog, so the file *is* the ordering and nothing that reads
#: it has to compare version strings.
RELEASES = ROOT / "docs" / "releases.json"

#: What a version may look like. Deliberately narrow: three numbers. A tag is not the place to
#: discover that somebody typed `v0.1.3` or `0.1` — the first would produce `vv0.1.3` and the
#: second a version PyPI sorts in a way nobody expects.
#:
#: **And no pre-release** (`#3940`), which this used to allow. Its suffix cannot be ordered
#: against the tags or the manifests, so both of those refusals were skipped without a word,
#: and the tag it made failed the release's own check that the tag names the build, after it
#: was pushed: `1.0.0-rc1` against PEP 440's `1.0.0rc1`.
VERSION = re.compile(r"^\d+\.\d+\.\d+$")

#: The heading this promotes. **An `Unreleased` section has to already exist**, which is the
#: point rather than a limitation: it means the changelog was written while the work was fresh,
#: by whoever did it, instead of at the moment of release by whoever is in a hurry. The
#: changelog's own preamble already describes the file this way.
UNRELEASED = re.compile(r"^##\s+Unreleased\b.*$", re.IGNORECASE | re.MULTILINE)

#: The README, whose *It runs on itself* gives figures about this project's own tracker, and the
#: words that date them (`#3607`). Read by the dry run, which says when they were measured.
README = ROOT / "README.md"
MEASURED = re.compile(r"At\s+the\s+time\s+of\s+writing\s+\(([^)]+)\)")


def main (argv: list[str] | None = None) -> int:
	"""Write ``version`` into every place a release names itself, then commit and tag it."""

	parsed = _arguments(argv)
	version = parsed.version

	if not VERSION.match(version):
		return _refuse(f"{version!r} is not a version. Write it as 1.2.3, with no leading 'v'.")

	problem = _reasons_to_stop(version)

	if problem is not None:
		return _refuse(problem)

	on = parsed.date or datetime.date.today().isoformat()
	changelog = UNRELEASED.sub(f"## {version} — {on}", CHANGELOG.read_text(encoding="utf-8"), 1)

	head = subroutine.db.migrate.head_revision()

	if head is None:
		return _refuse("no migration head could be read, so the release record cannot say what "
		               "schema this version expects.")

	major, minor, *_ = version.split(".")
	pinned = PIN.format(major=major, minor=minor)

	if parsed.dry_run:
		# **What would actually change, not what would be attempted** (`#749`). This listed every
		# file the script *touches*, which is a different set — and the gap is exactly what gave
		# false confidence before `v0.6.2`: it reported the uvx pin being written when the pin was
		# already correct, so the line described a no-op and read like a change.
		#
		# A release is entitled to leave a file alone, and a dry run that cannot say which files
		# those are is not answering the question somebody runs it to ask.
		changing = [
			f"  {CHANGELOG.name}: the Unreleased heading becomes '## {version} — {on}'"
		]
		changing += [
			f"  {manifest.parent.parent.name}: version becomes {version}"
			for manifest in PLUGINS
			if json.loads(manifest.read_text(encoding="utf-8"))["version"] != version
		]
		changing += [
			f"  {bootstrap.parent.name}: uvx is pointed at '{pinned}'"
			for bootstrap in BOOTSTRAPS
			if _pins_in(bootstrap) - {pinned}
		]
		changing += [
			f"  {page.relative_to(ROOT)}: uvx is pointed at '{pinned}'"
			for page in PAGES
			if set(PAGE_PIN.findall(page.read_text(encoding="utf-8"))) - {pinned}
		]
		changing += [
			f"  {manifest.parent.name}: {PLUGIN_HEADER} becomes {version}"
			for manifest in ANNOUNCERS
			if _announced_in(manifest) - {version}
		]
		changing.append(f"  {RELEASES.name}: {version} recorded at schema {head}")

		print(f"Would release {version} ({on}):")
		print("  first, rehearse the upgrade from the last release, before anything is written")

		for line in changing:
			print(line)

		unchanged = (
			1 + len(PLUGINS) + len(BOOTSTRAPS) + len(PAGES) + len(ANNOUNCERS) + 1
		) - len(changing)

		already = "already says" if unchanged == 1 else "already say"

		print(f"  commit {len(changing)}, then tag v{version}"
		      + (f" — {unchanged} {already} what this release wants" if unchanged else ""))
		print(_when_measured())

		return 0

	failed = _rehearse()

	if failed is not None:
		return _refuse(failed)

	CHANGELOG.write_text(changelog, encoding="utf-8")
	_write_plugin_version(version)
	_write_uvx_pin(version)
	_write_plugin_header(version)
	_record_release(version, head, on)

	# **This used to say `check_release_notes.py` is deliberately not run here**, on the grounds
	# that CI makes the same comparison on every push to main. That reasoning was wrong in the
	# way `#894` is about: CI has checked every commit *except this one*, because this one does
	# not exist yet. The gate below runs it along with everything else.
	_git(
		"add", str(CHANGELOG), str(RELEASES),
		*(str(path) for path in PLUGINS), *(str(path) for path in BOOTSTRAPS),
		*(str(path) for path in PAGES), *(str(path) for path in ANNOUNCERS),
	)
	_git("commit", "-m", f"Release {version}", "-m", f"See CHANGELOG.md for what {version} contains.")

	failed = _gate()

	if failed is not None:
		return _refuse(failed)

	_git("tag", "-a", f"v{version}", "-m", f"Subroutine {version}")

	print(f"Committed and tagged v{version}. Nothing has been pushed. To publish:")
	print("  git push")
	print(f"  git push origin v{version}")

	return 0


def _gate () -> str | None:
	"""Run the whole gate against the release commit, and say what to do if it fails.

	**Two of the four releases before this existed published nothing, for the same reason**:
	the commit this script makes is the one commit in the repository that nothing has ever run.
	`#749` was a plugin manifest re-serialised without a version move; `#893` was the changelog
	guard reading the state this script itself creates. In both, the gate run *beforehand* was
	green — on the previous tree, which looks identical in a terminal and is a different thing.

	**The whole gate, not the checks that seem relevant.** The tempting version is to run the
	tests that read the changelog, the manifests and the tags — and that is a list, which falls
	behind exactly as every hand-maintained list here has. The three instances so far live in
	`test_plugin.py`, `test_documentation.py` and `test_response_compatibility.py`, which no
	list would have anticipated.

	**Strictly, so a missing backend cannot make it green.** A release is the one act where a
	half-run is worse than a refusal. Nothing is added to the environment here, because
	`check.py` gives each test step its own `SUBROUTINE_TEST_REQUIRE_*` variables and a test
	holds those to the workflow's. A copy of them lived here until `#2649`: two of CI's three,
	under a sentence calling them CI's two, which read as though a release skipped a missing
	Node when every step was being given all three.

	**After the commit and before the tag**, deliberately. A failure then leaves an ordinary
	commit, which `git revert` undoes safely; the alternative — gating the working tree — leaves
	changes that have to be restored, and on this filesystem restoring is what eats work.

	**Ten minutes on a release is the trade**, and it is obviously the right way round: a
	release is rare, and a dead tag costs a version number, an evening and a published mistake.
	"""

	print("Gating the release commit. This runs the whole gate and takes about ten minutes.")

	ran = subprocess.run(
		[sys.executable, str(ROOT / "scripts" / "check.py")],
		cwd=ROOT,
		check=False,
	)

	if ran.returncode == 0:
		return None

	return (
		"the gate failed on the release commit, so nothing has been tagged.\n\n"
		"  The commit is made. Fix what failed, then undo it and cut again:\n"
		"    git revert --no-edit HEAD\n"
		f"    python scripts/release.py {_git('log', '-1', '--format=%s').removeprefix('Release ')}\n\n"
		"  A skipped version number is cheap; a tag with nothing behind it is not."
	)


#: How long an interrupted rehearsal is given to put away what it made (`SR#5327`).
REHEARSAL_STOPS_SECONDS = 60


def _rehearse () -> str | None:
	"""Rehearse the upgrade from the last release to this tree, and say what to do if it fails.

	**The suite cannot see an upgrade** (`#5063`). Its schema is built from the models and its
	rows from the current code, so no test holds a row only an older release wrote, and none
	runs this tree over an older release's schema - and the two defects an operator met before
	1.0 lived exactly there. ``scripts/rehearse_upgrade.py`` installs the last release, fills an
	installation through its commands, and meets it with this tree before and after ``db
	upgrade``, on both backends; it says what it found, and exits non-zero on a server error or
	a crash.

	**Before anything is written**, where the gate runs after the commit. The release commit
	changes a heading, the manifests and the record, none of which the rehearsal exercises, so
	the tree it meets is the program that ships - and a failure here leaves nothing to undo.

	**No flag skips it**, for the gate's reason: a release is the one act where a half-run is
	worse than a refusal. Half an hour is the trade, beside a published upgrade that fails.
	"""

	print("Rehearsing the upgrade from the last release. It installs that release from the "
	      "package index and takes about half an hour.")

	with _ended_as_by_an_interrupt():
		code = _rehearsed()

	if code == 0:
		return None

	return (
		"the upgrade from the last release failed its rehearsal, so nothing has been written.\n\n"
		"  What it found is listed above. Fix it, then cut again; "
		"'python scripts/rehearse_upgrade.py' runs it on its own."
	)


@contextlib.contextmanager
def _ended_as_by_an_interrupt () -> typing.Iterator[None]:
	"""Take a hangup or a terminate as Ctrl-C is taken, for as long as this is entered.

	**The rehearsal is in a session of its own**, so nothing that ends the release reaches it but
	by being passed on, and only Ctrl-C was (`SR#5965`, L-7 of the cold review of 2026-12-23): a
	closed terminal ended the release and left the rehearsal running for half an hour.

	**Once**, because a closed terminal can be told of twice, by the shell that was in it and by
	the kernel, and the second would end the wait for the clean-up the first began. **And not
	where it is ignored already**, which is how ``nohup`` says a hangup is no reason to stop.
	"""

	told = False

	def ending (_number: int, _frame: typing.Any) -> None:
		"""Raise what Ctrl-C raises, the first time."""

		nonlocal told

		if not told:
			told = True

			raise KeyboardInterrupt

	before = {
		number: signal.signal(number, ending)
		for number in (signal.SIGHUP, signal.SIGTERM)
		if signal.getsignal(number) is signal.SIG_DFL
	}

	try:
		yield

	finally:
		for number, was in before.items():
			signal.signal(number, was)


def _rehearsed () -> int:
	"""Run the rehearsal and return its exit code, stopping it if the release is interrupted."""

	rehearsal = subprocess.Popen(
		[sys.executable, str(ROOT / "scripts" / "rehearse_upgrade.py")],
		cwd=ROOT,
		start_new_session=True,
	)

	# **Given time to put away what it made** (`SR#5327`, L-3 of the cold review of 2026-11-11):
	# ``subprocess.run`` kills its child a quarter of a second after an interrupt, so the
	# rehearsal's own clean-up never ran, and its database and work directory were left behind.
	# **Told to stop through its whole group** (`SR#5533`, L-4 of the cold review of 2026-11-30):
	# told alone, the command it was running went on - for up to an hour, for a sweep - and the
	# time given ran out before the clean-up began. In a session of its own, so this forwarding is
	# the one way an interrupt reaches it, and the same whether it began at a terminal or not.
	try:
		return rehearsal.wait()

	except KeyboardInterrupt:
		_to_its_group(rehearsal, signal.SIGINT)

		try:
			rehearsal.wait(timeout=REHEARSAL_STOPS_SECONDS)

		except subprocess.TimeoutExpired:
			_to_its_group(rehearsal, signal.SIGKILL)
			rehearsal.wait()

			# Nobody is there to read it where the terminal was closed, and writing to it raises.
			with contextlib.suppress(OSError):
				print(
					f"The rehearsal did not stop within {REHEARSAL_STOPS_SECONDS} seconds and was"
					" ended, so a directory named subroutine-rehearsal-... in the temporary"
					" directory, and a PostgreSQL database named rehearsal_..., may be left behind."
				)

		raise


def _to_its_group (process: subprocess.Popen[bytes], number: int) -> None:
	"""Send a signal to a process started in a session of its own, and to everything it started,
	as a terminal's Ctrl-C reaches every process of the job in front of it - `SR#5533`."""

	# Gone already, between the interrupt and this, is the outcome the signal was for.
	with contextlib.suppress(ProcessLookupError):
		os.killpg(process.pid, number)


def _when_measured () -> str:
	"""Say when the README's figures were measured, for whoever is about to tag (`#3607`).

	**Before every tag** (Simon, 2026-09-25): *It runs on itself* is dated, and a release is when
	somebody reads it fresh. Said in the dry run because every release starts with one, and said
	rather than refused, because a stale count is prose and no reason to stop a release. **A
	README that dates nothing is said too**, since silence would read exactly like no reminder.
	"""

	found = MEASURED.search(README.read_text(encoding="utf-8")) if README.is_file() else None

	if found is None:
		return (
			"Before you tag: README.md does not say when its figures were measured. "
			"scripts/readme_counts.py measures them."
		)

	return (
		f"Before you tag: README.md's figures were measured on {' '.join(found.group(1).split())}. "
		"scripts/readme_counts.py measures them again."
	)


def _arguments (argv: list[str] | None) -> argparse.Namespace:
	"""Read the version to cut, and the two options that exist for testing it."""

	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("version", help="the release, as 1.2.3, with no leading 'v'")
	parser.add_argument(
		"--dry-run", action="store_true", help="say what would change and touch nothing"
	)

	# Passed in rather than always read off the clock, so a test can assert the heading it
	# expects instead of building today's date twice and comparing a program to itself.
	parser.add_argument("--date", help="the date to stamp, as YYYY-MM-DD. Defaults to today.")

	return parser.parse_args(argv)


def _reasons_to_stop (version: str) -> str | None:
	"""Return why this release must not be cut, or ``None`` if there is no reason."""

	if _git("status", "--porcelain").strip():
		return "the working tree has changes. Commit or stash them, so the tag names a state."

	if _git("tag", "--list", f"v{version}").strip():
		return f"v{version} already exists. A released version is never re-cut — choose the next one."

	waiting = _unreleased(CHANGELOG.read_text(encoding="utf-8"))

	if waiting is None:
		return (
			f"{CHANGELOG.name} has no '## Unreleased' section, so this release would say "
			f"nothing about itself. Write what changed under one, then cut it."
		)

	# **Empty is caught here rather than at the announcement** (`#243`). `release_notes.py`
	# refuses an empty section too, but that runs in the job *after* the upload — so a heading
	# with nothing under it used to pass this, publish to PyPI, and then fail on the way to the
	# GitHub release, having already spent a version number that cannot be reused.
	if not waiting.strip():
		return (
			f"{CHANGELOG.name}'s '## Unreleased' section is empty. Write what changed under "
			f"it — a release nobody can read about is worse than one nobody cut."
		)

	latest = _latest_version()
	proposed = subroutine.installations.ordered(version)
	previous = subroutine.installations.ordered(latest) if latest is not None else None

	# **Only when both parse as plain numbers.** A pre-release suffix makes ordering a question
	# with more than one defensible answer, and guessing it here would refuse a release
	# somebody meant. Refusing what is unambiguously backwards is the whole value.
	if proposed is not None and previous is not None and proposed <= previous:
		return f"{version} is not ahead of {latest}, the most recent tag."

	# **The plugin's version leads, and a release may not walk it backwards** (`#396`).
	#
	# The two numbers do different jobs at different frequencies. The plugin's is a *cache
	# key*: Claude Code stores an installed copy under it, so it must move on any change to
	# `plugins/` or the artefact cannot be delivered at all — met twice, as `#380` and `#393`.
	# The package's is a *release*, which is an act with a changelog behind it. Tagging every
	# plugin bump would make a release mean nothing.
	#
	# So the manifest runs ahead between releases and the next release takes the number it has
	# reached. A skipped package version is cheap; **cutting below the manifest would publish a
	# plugin version somebody already has cached**, which is `#380` with the numbers reversed
	# and no way for anybody to notice.
	#
	# Equal is the ordinary case and is fine: the manifest reaching the number first is exactly
	# how this is meant to work.
	# **The highest of them, because a cache key is per plugin.** One manifest ahead of the
	# others is the ordinary state — a change under one plugin bumps only that one — so the
	# floor is whichever has travelled furthest, or the release could never reach its users.
	for manifest in PLUGINS:
		declared = json.loads(manifest.read_text(encoding="utf-8"))["version"]
		carried = subroutine.installations.ordered(declared)

		if proposed is not None and carried is not None and proposed < carried:
			return (
				f"{version} is behind {declared}, which {manifest.parent.parent.name} already "
				f"carries. Anybody who installed {declared} has it cached under that number, "
				f"so a release below it could never reach them. Cut {declared} or higher."
			)

	return None


def _unreleased (text: str) -> str | None:
	"""Return what is written under ``## Unreleased``, or ``None`` if there is no such heading.

	The empty string is a real answer and a different one from ``None`` — a heading with
	nothing under it and no heading at all fail for different reasons and deserve to be told
	apart, because the first looks like somebody started and the second like nobody did.
	"""

	found = UNRELEASED.search(text)

	if found is None:
		return None

	rest = text[found.end() :]
	following = re.search(r"^##\s", rest, re.MULTILINE)

	return rest[: following.start()] if following else rest


def _latest_version () -> str | None:
	"""Return the newest release tag with its ``v`` removed, or ``None`` on a repository with none."""

	found = subprocess.run(
		["git", "describe", "--tags", "--abbrev=0", "--match", "v*"],
		cwd=ROOT, capture_output=True, text=True, check=False,
	)

	if found.returncode != 0 or not found.stdout.strip():
		return None

	return found.stdout.strip().removeprefix("v")


def _record_release (version: str, head: str, on: str) -> None:
	"""Put this release at the top of the published record.

	**At the top rather than sorted in**, because the file is read as an ordering and a
	release is always the newest thing in it — `_reasons_to_stop` has already refused anything
	that is not ahead of the most recent tag. Sorting would mean parsing versions, which is
	the arithmetic `subroutine.releases` exists without.
	"""

	record = json.loads(RELEASES.read_text(encoding="utf-8")) if RELEASES.is_file() else {}
	rows = record.get("releases", [])

	if any(row.get("version") == version for row in rows):
		raise SystemExit(f"{RELEASES.name} already records {version}.")

	record["releases"] = [{"version": version, "schema": head, "date": on}, *rows]

	# **What is current, beside what has been released** (`#2221`). The two are different kinds
	# of fact and neither derives the other: a release sets every manifest to its own version,
	# so a per-release plugin number would be a second copy of `version` — while *between*
	# releases a manifest runs ahead, because it is a cache key and a release is an act.
	#
	# **Written here as well as guarded**, because at this moment the numbers are about to
	# become equal and the map has to say so before the commit that tags them. Between releases
	# `tests/test_plugin.py` is what keeps it right, and it names the value to write.
	record["plugins"] = _current_plugins()

	# The directory may not be there on a fork cutting its first release, and refusing for
	# that would be a release tool stopping on something it can fix.
	RELEASES.parent.mkdir(parents=True, exist_ok=True)
	RELEASES.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def _current_plugins () -> dict[str, str]:
	"""Return each plugin's version now, by the name of its directory under ``plugins/``.

	**Discovered rather than listed**, like :data:`PLUGINS` itself and for `#540`'s reason: two
	plugins ship from this repository and a third would otherwise be published without one.

	**Sorted, so the file does not churn.** A dict written in filesystem order would produce a
	different diff on a different machine, and a record whose only change is key order is the
	shape `#749` shipped once already.
	"""

	return {
		manifest.parent.parent.name: json.loads(manifest.read_text(encoding="utf-8"))["version"]
		for manifest in sorted(PLUGINS)
	}


def _write_plugin_version (version: str) -> None:
	"""Set every plugin manifest's version, leaving all other keys and the formatting alone.

	**All of them, to the same number.** They may sit at different versions between releases —
	each is a cache key for its own plugin — but a release is one act and one tag, so a manifest
	left behind is a plugin whose users are told a version exists that they cannot install.

	**And this docstring used to be false, which is how `#749` shipped.** It said the formatting
	was left alone while the body parsed the document and wrote it back through ``json.dumps`` —
	so every em dash in a description became ``\\u2014`` on every release, and a manifest already
	at the release number was rewritten anyway. That churn was invisible for as long as the
	version also moved, and `v0.6.2` was the release where it did not: the only change under
	``plugins/`` was the escaping, the version could not move to announce it, and
	``test_a_changed_plugin_carries_a_version_nobody_has_installed`` failed the tag. Both
	workflows went red and nothing published.
	"""

	for path in PLUGINS:
		_set_json_string(path, "version", version)


def _set_json_string (path: pathlib.Path, key: str, value: str) -> None:
	"""Set one top-level string in a JSON file, writing nothing if it is already that.

	**Edited textually rather than round-tripped, and that is the whole of `#749`.** Parsing a
	document and writing it back re-formats everything it did not come for: ``json.dumps``
	escapes non-ASCII by default, so a description written with an em dash comes back as
	``\\u2014``, and no serialiser preserves a human's line layout. Those diffs mean nothing to a
	reader and everything to a guard — ``test_a_changed_plugin_carries_a_version_nobody_has_installed``
	reads a change under ``plugins/`` as a plugin somebody's cache will never receive, correctly.

	**Parsed first anyway, for the reason the old body gave**: a manifest that stops being valid
	JSON is one nobody can install, and the failure arrives at a stranger. So this parses to
	decide, edits the text, and parses again to prove the result still says what was intended.

	**Nothing is written when the value is already right.** A release is entitled to be a no-op
	on a file it is not changing, and making that structural is what stops the next unrelated
	formatting habit reintroducing this.
	"""

	text = path.read_text(encoding="utf-8")
	current = json.loads(text)[key]

	if current == value:
		return

	_replace_json_value(path, current, value, key=key)


def _replace_json_value (
	path: pathlib.Path, current: str, value: str, key: str | None = None
) -> None:
	"""Replace one JSON string value in place, leaving every other byte as it was.

	Matched with its quotes, and with its key too when there is one, so the pattern cannot land
	on a substring of something else. **A count other than one is refused** rather than guessed
	at: this edits a published artefact, and a second occurrence means the assumption that
	makes a textual edit safe has stopped holding.
	"""

	text = path.read_text(encoding="utf-8")
	target = f'"{key}": "{current}"' if key else f'"{current}"'
	found = text.count(target)

	if found != 1:
		raise SystemExit(
			f"{path} holds {found} occurrences of {target}, and this edits it by text — so "
			f"one is the only count it can act on. Change it by hand, or give the writer a "
			f"narrower pattern."
		)

	written = text.replace(target, f'"{key}": "{value}"' if key else f'"{value}"')

	# Proof rather than trust: the result must still parse, and must now say what was asked.
	reread = json.loads(written)

	if key is not None and reread[key] != value:
		raise SystemExit(f"{path}: setting {key!r} to {value!r} did not take.")

	path.write_text(written, encoding="utf-8")


#: How a plugin asks ``uvx`` for the program: the package, pinned to the release series it was
#: published beside. ``~=`` is a compatible release — ``~=0.6.0`` is ``>=0.6.0, ==0.6.*`` — so a
#: user picks up fixes without being moved to the next minor on a day they did not choose.
PIN = "subroutine~={major}.{minor}.0"


def _write_uvx_pin (version: str) -> None:
	"""Point every ``uvx`` bootstrap, and every page that runs one, at the series being released.

	**This exists because ``uvx`` floats and a local instance cannot afford that** (`#585`).
	``uvx subroutine`` resolves to whatever is newest whenever the cache next looks, so an
	unpinned bootstrap changes the code running against somebody's SQLite database on a day
	they did not choose. Pinned to ``~=X.Y.0`` they stay in one series and meet the next minor
	when they ask for it.

	**It is not a promise that the schema will not move, and `#585` used to say it was.**
	Simon decided on 2026-09-20 (`#2235`) that a patch may carry a migration, which is what
	``v0.8.15`` and ``v0.8.18`` had already done. What protects the database is not this pin
	but ``api/schema.py``: against a database a migration behind, reads are answered and writes
	are refused by name, saying ``subroutine db upgrade``. The pin buys the *size* of the jump,
	so nobody crosses a minor - where the larger changes land - without choosing to.

	**Not pinned to the manifest's own version**, which is the tempting mistake: a manifest is a
	cache key and leads the package between releases (`#396`), so a plugin at 0.6.1 beside a
	published 0.6.0 would ask PyPI for something that does not exist.

	Discovered from the filesystem like :data:`PLUGINS`, so a plugin added later is pinned
	without being named here — and one that bootstraps some other way is left alone, because
	only an argument that already looks like this pin is rewritten.
	"""

	major, minor, *_ = version.split(".")
	wanted = PIN.format(major=major, minor=minor)

	for path in BOOTSTRAPS:
		# **A bootstrap with no pin is left alone entirely** — the remote plugin needs no
		# package, and rewriting its file to change nothing is what `#749` was.
		for pin in _pins_in(path) - {wanted}:
			_replace_json_value(path, pin, wanted)

	# **And every published page that runs it** (`SR#5527`): the command a reader is told to start
	# with, at the plugin's own series, its quotes kept. Left alone where it already says so.
	for page in PAGES:
		text = page.read_text(encoding="utf-8")
		written = PAGE_PIN.sub(f"uvx '{wanted}'", text)

		if written != text:
			page.write_text(written, encoding="utf-8")


def _write_plugin_header (version: str) -> None:
	"""Tell every announcing manifest which version of itself it now is.

	**The plugin's own version, unlike the ``uvx`` pin above.** The pin answers *which package
	series may this bootstrap fetch*, so a series is right; this answers *which cached copy of
	the plugin is talking*, and a series cannot say. On a release the two coincide because every
	manifest is set to ``version`` in the same run — between releases they do not, and a plugin
	bumped as a cache key (`#396`) must move this with it.

	``tests/test_plugin.py`` holds the header against that plugin's own ``plugin.json``, so a
	bump that changes one and not the other fails rather than shipping a manifest that
	misidentifies itself.
	"""

	for path in ANNOUNCERS:
		for said in _announced_in(path) - {version}:
			_replace_json_value(path, said, version)


def _announced_in (path: pathlib.Path) -> set[str]:
	"""Return every version a manifest's headers claim to be.

	Shared by the writer and the dry run, for the reason :func:`_pins_in` is: the two must not
	disagree about whether a file needs touching.
	"""

	servers = json.loads(path.read_text(encoding="utf-8"))

	return {
		headers[PLUGIN_HEADER]
		for server in servers.get("mcpServers", {}).values()
		for headers in [server.get("headers") or {}]
		if PLUGIN_HEADER in headers
	}


def _pins_in (path: pathlib.Path) -> set[str]:
	"""Return every ``subroutine~=`` pin a bootstrap file names.

	Shared by the writer and the dry run so the two cannot disagree about whether a file needs
	touching — which is the shape `#749` was, one layer up.
	"""

	servers = json.loads(path.read_text(encoding="utf-8"))

	return {
		argument
		for server in servers.get("mcpServers", {}).values()
		for argument in (server.get("args") or [])
		if argument.startswith("subroutine~=")
	}


def _git (*arguments: str) -> str:
	"""Run one git command in the repository and return its output, raising if it fails."""

	return subprocess.run(
		["git", *arguments], cwd=ROOT, capture_output=True, text=True, check=True
	).stdout


def _refuse (message: str) -> int:
	"""Say why the release is not being cut, and exit non-zero."""

	print(f"Not releasing: {message}", file=sys.stderr)

	return 1


if __name__ == "__main__":
	raise SystemExit(main())
