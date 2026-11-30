"""Cutting a release — ``scripts/release.py``, item ``#239``.

The script exists because a version has to be written in three places at once and twice in the
first three releases it was not: 0.1.0's changelog still said *Unreleased*, and 0.1.2 was tagged
with the plugin manifest reading 0.1.1. **So what is worth testing is the refusals**, not the
happy path — a release tool that repairs what it should stop at is worse than none, because it
produces a tag nobody meant and the mistake is only visible afterwards.

Each test builds a whole miniature repository in ``tmp_path`` — local disk, and nothing to do
with this one. The script is *copied in*, because it resolves the files it edits relative to its
own location: that is what makes it safe to run from anywhere, and it is why a test cannot
simply import it and point it somewhere else.
"""

import json
import pathlib
import shutil
import subprocess
import sys
import typing

import pytest

import subroutine.db.migrate

REPOSITORY = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPOSITORY / "scripts" / "release.py"

#: A changelog with something waiting to go out, which is the state the script requires.
CHANGELOG = """# Changelog

Notable changes, newest first.

## Unreleased

### Fixed

- Something that was wrong is now right.

## 0.1.0 — 2026-08-01

The first release.
"""

#: A plugin's server definition, bootstrapping through ``uvx`` at the previous release's series.
#: **The fixture carries one because without it the pin writer runs over nothing** — `BOOTSTRAPS`
#: is discovered from the filesystem, so an empty `plugins/` made every assertion about it
#: vacuous while the suite stayed green.
SERVERS = {
	"mcpServers": {
		"tools": {
			"command": "uvx",
			"args": ["subroutine~=0.1.0", "mcp", "--connection", "${user_config.connection}"],
		}
	}
}

#: A manifest with more in it than a version, so that rewriting one key can be shown to leave
#: the rest alone — the failure mode of editing JSON by pattern instead of by parser.
MANIFEST = {
	"name": "subroutine",
	"version": "0.1.0",
	"description": "Project management for people and agents, in equal measure.",
	"userConfig": {"command": {"type": "string", "default": "subroutine"}},
}


def _git (repository: pathlib.Path, *arguments: str) -> str:
	"""Run one git command in ``repository`` and return its output."""

	return subprocess.run(
		["git", *arguments], cwd=repository, capture_output=True, text=True, check=True
	).stdout


def _passing_gate (root: pathlib.Path, *, exit_code: int = 0) -> None:
	"""Write the gate the script runs before it tags, so these tests drive the real path.

	**`#894`: the script runs `scripts/check.py` on the commit it has just made**, because that
	commit is the one thing in the repository nothing has ever run — twice a release published
	nothing for exactly that reason. A stub rather than the real gate, because the real one is
	the whole suite and these tests are about the script's *behaviour* around it: that it runs
	before the tag, and that a failure leaves the commit untagged.
	"""

	(root / "scripts" / "check.py").write_text(
		f"import sys\n\nsys.exit({exit_code})\n", encoding="utf-8"
	)


def _passing_rehearsal (root: pathlib.Path, *, exit_code: int = 0) -> None:
	"""Write the upgrade rehearsal the script runs before it writes anything.

	**`#5063`: the script rehearses the upgrade from the last release** - it installs that
	release, fills an installation with it and meets it with this tree. A stub for the gate's
	reason: the real one installs from the package index and takes half an hour, and these
	tests are about where the script runs it and what it does when it fails.
	"""

	(root / "scripts" / "rehearse_upgrade.py").write_text(
		f"import sys\n\nsys.exit({exit_code})\n", encoding="utf-8"
	)


@pytest.fixture
def repository (tmp_path: pathlib.Path) -> pathlib.Path:
	"""Build a repository with a changelog, a manifest, the script, and one release behind it."""

	root = tmp_path / "project"
	manifest = root / "plugins" / "subroutine" / ".claude-plugin"
	manifest.mkdir(parents=True)
	(root / "scripts").mkdir()

	(root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
	(manifest / "plugin.json").write_text(json.dumps(MANIFEST, indent=2) + "\n", encoding="utf-8")
	(manifest.parent / ".mcp.json").write_text(
		json.dumps(SERVERS, indent=2) + "\n", encoding="utf-8"
	)
	shutil.copy(SCRIPT, root / "scripts" / "release.py")
	_passing_gate(root)
	_passing_rehearsal(root)

	_git(root, "init", "-q")
	_git(root, "config", "user.email", "test@example.com")
	_git(root, "config", "user.name", "Test")
	_git(root, "add", ".")
	_git(root, "commit", "-q", "-m", "the state before a release")
	_git(root, "tag", "-a", "v0.1.0", "-m", "0.1.0")

	return root


@pytest.fixture
def cut (repository: pathlib.Path) -> typing.Callable[..., subprocess.CompletedProcess[str]]:
	"""Return a runner for the script, in the repository the other fixture built."""

	def run (*arguments: str) -> subprocess.CompletedProcess[str]:
		"""Cut a release and hand back whatever happened.

		**``sys.executable``, never ``"python"``** (`#254`). A bare ``python`` is a PATH lookup,
		and the interpreter running this suite is only on PATH under that name when the
		virtualenv happens to be *activated* — so ``/home/…/venvs/subroutine/bin/python -m
		pytest``, a perfectly ordinary way to run it, failed all eleven tests here with
		``FileNotFoundError``. It is also the more correct thing to ask for: a test spawning a
		subprocess wants the interpreter running the test, not whichever one a shell would find.

		The direction is worth noting because it is the opposite of `#227`, `#228` and `#230`
		— this one passed in CI, which activates the venv, and failed locally.
		"""

		return subprocess.run(
			[sys.executable, str(repository / "scripts" / "release.py"), *arguments],
			cwd=repository, capture_output=True, text=True, check=False,
		)

	return run


def test_one_version_reaches_the_changelog_the_manifest_and_the_tag (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""The whole point, asserted in all three places rather than in the one that is easiest."""

	done = cut("0.1.1", "--date", "2026-08-02")

	assert done.returncode == 0, done.stderr

	assert "## 0.1.1 — 2026-08-02" in (repository / "CHANGELOG.md").read_text(encoding="utf-8")

	manifest = json.loads(
		(repository / "plugins/subroutine/.claude-plugin/plugin.json").read_text(encoding="utf-8")
	)

	assert manifest["version"] == "0.1.1"
	assert "v0.1.1" in _git(repository, "tag", "--list")

	# And the tag names the commit that carries the change, rather than the one before it —
	# which is the ordering mistake the script exists to remove.
	assert _git(repository, "tag", "--points-at", "HEAD").strip() == "v0.1.1"
	assert not _git(repository, "status", "--porcelain").strip(), "it left the tree dirty"


def test_the_manifest_keeps_everything_that_is_not_the_version (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""A manifest that stops being valid JSON is one nobody can install.

	The failure this rules out is editing it by pattern: a regex that catches the version also
	catches a default of the same shape, and the damage arrives at a stranger rather than here.
	"""

	assert cut("0.1.1", "--date", "2026-08-02").returncode == 0

	manifest = json.loads(
		(repository / "plugins/subroutine/.claude-plugin/plugin.json").read_text(encoding="utf-8")
	)

	assert manifest["name"] == "subroutine"
	assert manifest["description"] == MANIFEST["description"]
	assert manifest["userConfig"] == MANIFEST["userConfig"]


def test_nothing_is_pushed (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""Publishing is outward-facing and belongs to a person, so this stops at a tag.

	Asserted by the repository having no remote at all: a script that pushed would fail here,
	and one that succeeds has demonstrably not tried.
	"""

	done = cut("0.1.1", "--date", "2026-08-02")

	assert done.returncode == 0, done.stderr
	assert not _git(repository, "remote").strip(), "the fixture is only meaningful with no remote"
	assert "git push" in done.stdout, "it must say what is left to do"


def test_a_dry_run_changes_nothing (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""Saying what would happen has to be free, or nobody uses it before the real thing."""

	before = (repository / "CHANGELOG.md").read_text(encoding="utf-8")

	done = cut("0.1.1", "--date", "2026-08-02", "--dry-run")

	assert done.returncode == 0
	assert "0.1.1" in done.stdout
	assert (repository / "CHANGELOG.md").read_text(encoding="utf-8") == before
	assert not _git(repository, "tag", "--list", "v0.1.1").strip()


@pytest.mark.parametrize(
	("version", "expected"),
	[
		("v0.1.1", "is not a version"),
		("0.1", "is not a version"),
		("1.0.0-rc1", "is not a version"),
		("0.1.0", "already exists"),
		("0.0.9", "not ahead of"),
	],
	ids=["a leading v", "two numbers", "a pre-release", "a tag that exists", "going backwards"],
)
def test_a_release_that_is_not_the_next_one_is_refused (
	cut: typing.Callable[..., subprocess.CompletedProcess[str]], version: str, expected: str
) -> None:
	"""Five ways of naming the wrong release, each refused by name rather than by exception.

	`v0.1.1` is the interesting one: it would have produced a `vv0.1.1` tag, which is not a
	thing hatch-vcs matches — so the release would have built a development version and PyPI
	would have refused the upload, three steps and one CI run later than here.
	"""

	done = cut(version)

	assert done.returncode == 1
	assert expected in done.stderr


def test_a_dirty_tree_is_refused (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""A tag has to name a state somebody can go back to, and uncommitted work is not one."""

	(repository / "CHANGELOG.md").write_text("edited but not committed\n", encoding="utf-8")

	done = cut("0.1.1")

	assert done.returncode == 1
	assert "working tree has changes" in done.stderr
	assert not _git(repository, "tag", "--list", "v0.1.1").strip()


def test_a_changelog_with_nothing_unreleased_is_refused (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""**The requirement, not a limitation.**

	Promoting an existing section means the changelog was written while the work was fresh, by
	whoever did it. Inserting an empty heading instead would let a release ship saying nothing,
	which is the failure 0.1.0 nearly had — its section still read *Unreleased* on the day.
	"""

	changelog = repository / "CHANGELOG.md"
	changelog.write_text(
		CHANGELOG.replace("## Unreleased", "## 0.1.0 — 2026-08-01"), encoding="utf-8"
	)

	_git(repository, "commit", "-qam", "nothing waiting to go out")

	done = cut("0.1.1")

	assert done.returncode == 1
	assert "no '## Unreleased' section" in done.stderr


def test_an_empty_unreleased_section_is_refused (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`#243`. Right guard, and it used to be on the wrong side of the irreversible step.

	`release_notes.py` refuses an empty section too — but that runs in the job *after* the
	upload, so a heading with nothing under it passed here, published to PyPI, and then failed
	on the way to the GitHub release, having already spent a version number that cannot be
	reused. Caught here it costs nothing.

	Told apart from a *missing* section on purpose: one looks like somebody started and the
	other like nobody did, and the remedy is worded differently for each.
	"""

	changelog = repository / "CHANGELOG.md"
	changelog.write_text(
		CHANGELOG.replace("### Fixed\n\n- Something that was wrong is now right.\n", ""),
		encoding="utf-8",
	)

	_git(repository, "commit", "-qam", "a heading with nothing under it")

	done = cut("0.1.1")

	assert done.returncode == 1
	assert "is empty" in done.stderr
	assert not _git(repository, "tag", "--list", "v0.1.1").strip()


def test_a_release_below_the_plugin_manifest_is_refused (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`#396`. The plugin's version leads, and a release may not walk it backwards.

	The two numbers do different jobs at different frequencies. **The plugin's is a cache
	key** — Claude Code stores an installed copy under it, so it must move on any change under
	`plugins/` or the artefact cannot be delivered at all, which was met twice as `#380` and
	`#393`. The package's is a *release*, an act with a changelog behind it, and tagging every
	plugin bump would make a release mean nothing.

	So the manifest runs ahead between releases and the next release takes the number it has
	reached. **Cutting below it would publish a plugin version somebody already has cached** —
	`#380` with the numbers reversed, and no way for anybody to notice, because the install
	would report success and change nothing.

	A skipped package version is cheap. That is the trade, stated.
	"""

	manifest = repository / "plugins" / "subroutine" / ".claude-plugin" / "plugin.json"
	carried = json.loads(manifest.read_text(encoding="utf-8"))
	carried["version"] = "0.3.0"
	manifest.write_text(json.dumps(carried, indent=2) + "\n", encoding="utf-8")
	_git(repository, "commit", "-am", "bump the plugin between releases")

	done = cut("0.2.0")

	assert done.returncode == 1
	assert "behind 0.3.0" in done.stderr
	assert "cached under that number" in done.stderr
	assert not _git(repository, "tag", "--list", "v0.2.0").strip(), "and nothing was tagged"


def test_a_release_matching_the_plugin_manifest_is_allowed (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""Equal is the ordinary case, not a near miss.

	The manifest reaching the number first is exactly how this is meant to work — it is bumped
	when the plugin changes, and the release then takes it. A guard that refused equality would
	refuse every release cut the intended way.
	"""

	manifest = repository / "plugins" / "subroutine" / ".claude-plugin" / "plugin.json"
	carried = json.loads(manifest.read_text(encoding="utf-8"))
	carried["version"] = "0.1.1"
	manifest.write_text(json.dumps(carried, indent=2) + "\n", encoding="utf-8")
	_git(repository, "commit", "-am", "bump the plugin between releases")

	done = cut("0.1.1")

	assert done.returncode == 0, done.stderr


def test_a_release_leaves_a_file_it_is_not_changing_byte_for_byte (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#749`. This shipped, went red on the tag, and stopped `v0.6.2` publishing anything.

	The script parsed each manifest and wrote it back through ``json.dumps``, so every release
	re-formatted files it had not come to change: ``ensure_ascii`` escaped every em dash in a
	description, and no serialiser preserves a human's line layout.

	**It was invisible for as long as the version also moved.** `v0.6.2` was the release where it
	did not — both manifests already carried the number, so the escaping was the *whole* diff
	under ``plugins/``, and ``test_a_changed_plugin_carries_a_version_nobody_has_installed`` read
	that correctly as a plugin change nobody's cache would ever receive. Both workflows failed and
	Build, TestPyPI, PyPI and the GitHub release were all skipped.

	**The fixtures here could not have caught it**, which is the part worth keeping: they are
	written with ``json.dumps(..., indent=2)``, so they already *are* the serialiser's own output
	and round-tripping them is a no-op. A guard whose input is generated by the thing it is
	checking can only ever confirm agreement with itself. This one writes the file the way a
	person does.
	"""

	manifest = repository / "plugins" / "subroutine" / ".claude-plugin" / "plugin.json"
	servers = repository / "plugins" / "subroutine" / ".mcp.json"

	# Written by hand, not by `json.dumps`: a real em dash, and paired arguments on one line.
	manifest.write_text(
		'{\n'
		'  "name": "subroutine",\n'
		'  "version": "0.1.1",\n'
		'  "description": "Task management — for people and agents.",\n'
		'  "userConfig": {"command": {"type": "string", "default": "subroutine"}}\n'
		'}\n',
		encoding="utf-8",
	)
	servers.write_text(
		'{\n'
		'  "mcpServers": {\n'
		'    "tools": {\n'
		'      "command": "uvx",\n'
		'      "args": [\n'
		'        "subroutine~=0.1.0",\n'
		'        "mcp",\n'
		'        "--connection", "${user_config.connection}"\n'
		'      ]\n'
		'    }\n'
		'  }\n'
		'}\n',
		encoding="utf-8",
	)
	_git(repository, "commit", "-am", "the plugin as somebody wrote it")

	before = (manifest.read_bytes(), servers.read_bytes())

	# The version the manifest already carries, and the series the pin already names — so this
	# release has nothing to say to either file.
	done = cut("0.1.1")

	assert done.returncode == 0, done.stderr

	assert manifest.read_bytes() == before[0], (
		"the manifest already carried this version and was rewritten anyway — an em dash "
		"escaped, or the layout re-flowed, is a change under plugins/ that no version moved to "
		f"announce:\n{manifest.read_text(encoding='utf-8')}"
	)

	assert servers.read_bytes() == before[1], (
		"the bootstrap already named this series and was rewritten anyway:\n"
		f"{servers.read_text(encoding='utf-8')}"
	)

	touched = _git(repository, "show", "--name-only", "--format=", "HEAD").split()

	assert not [name for name in touched if name.startswith("plugins/")], (
		f"a release that changed nothing in a plugin still committed one: {touched}"
	)


def test_a_dry_run_names_only_the_files_that_would_change (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#749`, one layer up — and this is the surface that gave false confidence.

	Before `v0.6.2` the dry run was clean and read as proof. It listed the uvx pin being written
	when the pin was already correct, so a line describing a **no-op** read exactly like a line
	describing a change — and the release it approved went red on the tag.

	A release is entitled to leave a file alone. A dry run that cannot say which files those are
	is not answering the question somebody runs it to ask.
	"""

	# **Both files already say what this release wants**, which is the state `v0.6.2` was cut
	# from: the manifest carries the number because the batch bumped it, and the pin names the
	# series because it always did.
	servers = repository / "plugins" / "subroutine" / ".mcp.json"
	manifest = repository / "plugins" / "subroutine" / ".claude-plugin" / "plugin.json"

	assert "subroutine~=0.1.0" in servers.read_text(encoding="utf-8"), (
		"this test rests on the fixture's pin already naming the series being released"
	)

	carried = json.loads(manifest.read_text(encoding="utf-8"))
	carried["version"] = "0.1.1"
	manifest.write_text(json.dumps(carried, indent=2) + "\n", encoding="utf-8")
	_git(repository, "commit", "-am", "the batch bumped the plugin to the number being released")

	done = cut("0.1.1", "--dry-run")

	assert done.returncode == 0, done.stderr

	assert "uvx is pointed at" not in done.stdout, (
		f"the dry run announced a write to a file it would leave alone:\n{done.stdout}"
	)

	assert "version becomes" not in done.stdout, (
		f"the dry run announced setting a manifest to the version it already carries — the "
		f"line that read as a change and described a no-op:\n{done.stdout}"
	)

	assert "2 already say what this release wants" in done.stdout, (
		f"the dry run dropped both files silently instead of saying they need nothing:\n"
		f"{done.stdout}"
	)


def test_a_dry_run_still_names_a_pin_that_would_move (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""The opposite direction, or "name nothing" would pass the test above."""

	done = cut("0.2.0", "--dry-run")

	assert done.returncode == 0, done.stderr

	assert "uvx is pointed at 'subroutine~=0.2.0'" in done.stdout, (
		f"a release moving the series did not say the pin would move:\n{done.stdout}"
	)


def test_a_release_still_writes_a_version_that_has_moved (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#749`'s other direction, which is what stops the fix being "never write anything".

	Writing nothing is correct only when the value is already right. A manifest left behind is a
	plugin whose users are told a version exists that they cannot install, which is the failure
	the writer exists to prevent — and a guard for the no-op case alone would pass with the
	whole step deleted.
	"""

	manifest = repository / "plugins" / "subroutine" / ".claude-plugin" / "plugin.json"

	done = cut("0.1.1")

	assert done.returncode == 0, done.stderr

	carried = json.loads(manifest.read_text(encoding="utf-8"))

	assert carried["version"] == "0.1.1", (
		f"the release did not set the manifest it was meant to: {carried['version']}"
	)

	assert carried["description"], "setting the version dropped a key it was not asked about"


def test_the_release_is_recorded_with_the_schema_it_expects (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""Item ``#321``. The fact only knowable at the moment of release.

	PyPI publishes a version and nothing about a database, so if this is not written here an
	operator can be told a release exists and not whether taking it means stopping the service.
	Derived from the migration directory rather than typed, for the reason `#100` derives the
	changelog notice the same way: at release time nobody remembers.
	"""

	done = cut("0.1.1", "--date", "2026-08-02")

	assert done.returncode == 0, done.stderr

	record = json.loads((repository / "docs" / "releases.json").read_text(encoding="utf-8"))
	newest = record["releases"][0]

	assert newest["version"] == "0.1.1"
	assert newest["date"] == "2026-08-02"
	assert newest["schema"] == subroutine.db.migrate.head_revision()


def test_the_record_is_committed_with_everything_else (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""One commit, or the tag names a state where the record and the version disagree.

	The whole point of this script is that every place a release names itself agrees on a
	single commit. A record written and left unstaged would be the newest thing in the working
	tree and absent from the tag — so a reader fetching it from the repository would be told
	about a release the tag does not contain.
	"""

	cut("0.1.1", "--date", "2026-08-02")

	changed = _git(repository, "status", "--porcelain")

	assert changed.strip() == "", f"the release left something uncommitted: {changed!r}"

	listed = _git(repository, "show", "--name-only", "--format=", "HEAD")

	assert "docs/releases.json" in listed


def test_a_release_already_in_the_record_is_refused (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""Two entries for one version would make "how far behind" count it twice.

	It cannot happen through the ordinary path — a released tag is refused before this — but
	the record is a file somebody can edit, and the check costs one line.
	"""

	(repository / "docs").mkdir(exist_ok=True)
	(repository / "docs" / "releases.json").write_text(
		json.dumps({"releases": [{"version": "0.1.1", "schema": "aaaaaaaaaaaa", "date": "x"}]}),
		encoding="utf-8",
	)
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a record naming it already")

	done = cut("0.1.1", "--date", "2026-08-02")

	assert done.returncode != 0, done.stdout

	assert "already records 0.1.1" in done.stderr + done.stdout


def test_a_dry_run_says_what_the_record_would_gain (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""And touches nothing, which is the half worth asserting."""

	done = cut("0.1.1", "--dry-run")

	assert "releases.json" in done.stdout
	assert not (repository / "docs" / "releases.json").exists()


def test_a_dry_run_says_when_the_readme_figures_were_measured (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`#3607`: they are refreshed before every tag, so the dry run a tag begins with dates them.

	Read however the paragraph happens to wrap, since a README is rewrapped whenever it is edited.
	"""

	(repository / "README.md").write_text(
		"It is not the only thing in there. At the time of writing (21st\nSeptember 2026) the "
		"workspace holds a great deal.\n",
		encoding="utf-8",
	)
	_git(repository, "add", "README.md")
	_git(repository, "commit", "-q", "-m", "A README with dated figures")

	done = cut("0.1.1", "--dry-run")

	assert done.returncode == 0, done.stderr
	assert "measured on 21st September 2026." in done.stdout, done.stdout
	assert "scripts/readme_counts.py" in done.stdout, done.stdout


def test_a_dry_run_says_so_when_the_readme_dates_nothing (
	cut: typing.Callable[..., subprocess.CompletedProcess[str]],
) -> None:
	"""`#3607`: this fixture has no README at all, and silence would read like no reminder."""

	done = cut("0.1.1", "--dry-run")

	assert done.returncode == 0, done.stderr
	assert "README.md does not say when its figures were measured" in done.stdout, done.stdout


def test_the_uvx_pin_moves_to_the_series_being_released (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""``#585``. An unpinned bootstrap moves the code under a database on a day nobody chose.

	``uvx subroutine`` resolves to whatever is newest whenever its cache next looks, and for a
	local instance the program *is* the instance — so a minor version arriving unasked is a
	migration arriving unasked. The pin is written by the same run that writes the manifests,
	which is what keeps them from drifting.

	**The series, not the version.** ``~=0.2.0`` is ``>=0.2.0, ==0.2.*``: patches reach a user
	by themselves, a minor does not. Pinning the exact version would deny them fixes; pinning
	the manifest's version would ask PyPI for something that does not exist, because a manifest
	leads the package between releases (`#396`).
	"""

	done = cut("0.2.0", "--date", "2026-08-02")

	assert done.returncode == 0, done.stderr

	servers = json.loads(
		(repository / "plugins/subroutine/.mcp.json").read_text(encoding="utf-8")
	)
	arguments = servers["mcpServers"]["tools"]["args"]

	assert arguments[0] == "subroutine~=0.2.0", f"the pin was not moved: {arguments[0]}"

	# Everything else about the invocation is untouched, which is the failure mode of editing
	# JSON by pattern rather than by parser — the same argument the manifest test makes.
	assert arguments[1:] == ["mcp", "--connection", "${user_config.connection}"]
	assert servers["mcpServers"]["tools"]["command"] == "uvx"


def test_the_pin_is_committed_with_everything_else (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""A file rewritten and left out of the commit is a tag that does not carry it.

	The same hazard `#238` produced for the manifest: the tree is right, the tag is wrong, and
	nobody finds out until somebody installs from it.
	"""

	assert cut("0.2.0", "--date", "2026-08-02").returncode == 0

	assert _git(repository, "status", "--porcelain").strip() == "", (
		"the release left something uncommitted"
	)

	named = _git(repository, "show", "--stat", "--name-only", "--format=", "HEAD")

	assert "plugins/subroutine/.mcp.json" in named, "the pin was rewritten and not committed"


def test_a_dry_run_says_the_pin_it_would_write (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""The dry run is what somebody reads before cutting, so it has to name every file it moves."""

	said = cut("0.2.0", "--date", "2026-08-02", "--dry-run")

	assert said.returncode == 0, said.stderr
	assert "subroutine~=0.2.0" in said.stdout, said.stdout

	# And it really was a dry run.
	servers = (repository / "plugins/subroutine/.mcp.json").read_text(encoding="utf-8")

	assert "subroutine~=0.1.0" in servers, "the dry run wrote the pin anyway"


#: A published page that runs the package through ``uvx``, at the previous release's series and
#: quoted as zsh needs it.
PAGE = "# Connecting\n\n```console\n$ uvx 'subroutine~=0.1.0' init\n```\n"


def _with_a_page (repository: pathlib.Path) -> pathlib.Path:
	"""Give the fixture a published page carrying :data:`PAGE`, committed, and return it."""

	page = repository / "docs" / "connecting.md"
	page.parent.mkdir()
	page.write_text(PAGE, encoding="utf-8")
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a page that runs the package through uvx")

	return page


def test_a_page_s_uvx_pin_moves_with_the_bootstrap_s (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#5527`, L-5 of the cold review of 2026-11-30: a page's ``init`` at another series than
	the plugin's makes an instance the plugin's own program may not read. Moved with the bootstrap,
	its quotes kept, and committed with it."""

	page = _with_a_page(repository)

	done = cut("0.2.0", "--date", "2026-08-02")

	assert done.returncode == 0, done.stderr
	assert page.read_text(encoding="utf-8") == PAGE.replace("~=0.1.0", "~=0.2.0")
	assert "docs/connecting.md" in _git(repository, "show", "--name-only", "--format=", "HEAD")


def test_a_dry_run_names_the_page_it_would_move_and_writes_nothing (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""The dry run is read before cutting, so it names every file the release would move."""

	page = _with_a_page(repository)

	said = cut("0.2.0", "--date", "2026-08-02", "--dry-run")

	assert said.returncode == 0, said.stderr
	assert "docs/connecting.md: uvx is pointed at 'subroutine~=0.2.0'" in said.stdout, said.stdout
	assert page.read_text(encoding="utf-8") == PAGE, "the dry run wrote the page anyway"


def test_a_release_whose_gate_fails_is_committed_and_not_tagged (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""**`SR#894`. Two of the four releases before this one published nothing.**

	`SR#749` was a plugin manifest re-serialised without a version move; `SR#893` was the
	changelog guard reading the state this script itself creates. Both were in the commit the
	script had just made — the one commit in the repository that nothing had ever run — and in
	both, the gate that ran *beforehand* was green on the previous tree, which looks identical
	in a terminal and is a different thing.

	**A tag is what publishes** (`SR#814`), so the tag is the thing to withhold. The commit
	stays, because a failure that leaves an ordinary commit is undone with `git revert`, where
	one that leaves a modified working tree needs a restore — and on this filesystem restoring
	is what eats work.
	"""

	_passing_gate(repository, exit_code=1)
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a gate that refuses")

	answer = cut("0.2.0")

	assert answer.returncode != 0, f"a failing gate must stop the release: {answer.stdout}"
	assert not _git(repository, "tag", "--list", "v0.2.0").strip(), (
		"a release whose gate failed was tagged anyway, which is what publishes it"
	)
	assert "Release 0.2.0" in _git(repository, "log", "-1", "--format=%s"), (
		"the release commit should still be there, so `git revert` is what undoes it"
	)
	# `_refuse` writes to stderr, like every other refusal this script makes.
	assert "git revert" in answer.stderr, (
		f"the refusal must say how to get back to a state that can be cut again: {answer.stderr}"
	)


def test_the_gate_runs_before_the_tag_rather_than_after_it (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#894`. Gating after tagging would check the right tree and publish anyway.

	The order is the whole of it: a tag that exists is a tag somebody can push, and pushing one
	is what uploads to PyPI. So this asserts what the gate could *see* — the release commit,
	with no tag on it yet — rather than that it ran at all.
	"""

	(repository / "scripts" / "check.py").write_text(
		"import pathlib, subprocess, sys\n"
		"\n"
		"seen = subprocess.run(\n"
		"	['git', 'tag', '--points-at', 'HEAD'], capture_output=True, text=True, check=True\n"
		").stdout.strip()\n"
		"subject = subprocess.run(\n"
		"	['git', 'log', '-1', '--format=%s'], capture_output=True, text=True, check=True\n"
		").stdout.strip()\n"
		"pathlib.Path('gate-saw.txt').write_text(f'{subject}|{seen}')\n"
		"sys.exit(0)\n",
		encoding="utf-8",
	)
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a gate that reports what it saw")

	answer = cut("0.2.0")

	assert answer.returncode == 0, answer.stdout

	subject, _, tags = (repository / "gate-saw.txt").read_text().partition("|")

	assert subject == "Release 0.2.0", f"the gate did not run on the release commit: {subject!r}"
	assert not tags, f"the tag existed before the gate ran, so it could have been pushed: {tags!r}"


def test_a_release_whose_rehearsal_fails_writes_nothing (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#5063`: an upgrade that fails its rehearsal is not cut, and nothing is left to undo.

	The suite builds its schema from the models, so it cannot see this build meet a database
	an older release filled - where the two defects an operator met before 1.0 lived. The
	rehearsal is what can, and it runs before anything is written, so a failure leaves the tree
	as it was rather than a commit to revert.
	"""

	_passing_rehearsal(repository, exit_code=1)
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a rehearsal that fails")
	before = _git(repository, "rev-parse", "HEAD")

	answer = cut("0.2.0")

	assert answer.returncode != 0, f"a failed rehearsal must stop the release: {answer.stdout}"
	assert "rehearsal" in answer.stderr, f"the refusal must say what stopped it: {answer.stderr}"
	assert (
		_git(repository, "rev-parse", "HEAD") == before
	), "a commit was made after a failed rehearsal"
	assert not _git(
		repository, "status", "--porcelain"
	).strip(), "a file was written after a failed rehearsal"
	assert not _git(repository, "tag", "--list", "v0.2.0").strip(), "a failed rehearsal was tagged"


def test_the_rehearsal_meets_the_tree_before_anything_is_written (
	repository: pathlib.Path,
	cut: typing.Callable[..., subprocess.CompletedProcess[str]],
	tmp_path: pathlib.Path,
) -> None:
	"""`SR#5063`. Rehearsed after the writes, a failure would leave a half-made release behind.

	So this asserts what the rehearsal could *see*: the changelog still unreleased and no
	release commit yet - and that it ran in the repository, from which it finds the build.
	"""

	saw = tmp_path / "rehearsal-saw.txt"
	(repository / "scripts" / "rehearse_upgrade.py").write_text(
		"import pathlib, subprocess, sys\n"
		"\n"
		"subject = subprocess.run(\n"
		"	['git', 'log', '-1', '--format=%s'], capture_output=True, text=True, check=True\n"
		").stdout.strip()\n"
		"unreleased = '## Unreleased' in pathlib.Path('CHANGELOG.md').read_text(encoding='utf-8')\n"
		f"pathlib.Path({str(saw)!r}).write_text(f'{{subject}}|{{unreleased}}')\n"
		"sys.exit(0)\n",
		encoding="utf-8",
	)
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a rehearsal that reports what it saw")

	answer = cut("0.2.0")

	assert answer.returncode == 0, answer.stdout + answer.stderr

	subject, _, unreleased = saw.read_text(encoding="utf-8").partition("|")

	assert subject != "Release 0.2.0", "the rehearsal ran after the release commit was made"
	assert unreleased == "True", "the rehearsal ran after the changelog had been rewritten"


def test_a_dry_run_names_the_rehearsal_and_runs_nothing (
	repository: pathlib.Path, cut: typing.Callable[..., subprocess.CompletedProcess[str]]
) -> None:
	"""`SR#5063`: the dry run is free, so it says the rehearsal would run rather than running it.

	A rehearsal that would fail is the proof: a dry run that ran it would answer non-zero.
	"""

	_passing_rehearsal(repository, exit_code=1)
	_git(repository, "add", ".")
	_git(repository, "commit", "-q", "-m", "a rehearsal that fails")

	done = cut("0.2.0", "--dry-run")

	assert done.returncode == 0, done.stdout + done.stderr
	assert "rehearse the upgrade from the last release" in done.stdout, done.stdout
