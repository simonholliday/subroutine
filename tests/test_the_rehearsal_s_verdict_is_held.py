"""The lines that turn the release rehearsal's judgements into its verdict - `SR#5521`.

M-4 (b) of the cold review of 2026-11-30: with the line that counts a read lost in the upgrade
replaced by ``pass``, every test of the rehearsal and of ``release.py`` passed, and so did seven
more mutants of the lines below.

``lost()``, ``sweep_problems()`` and ``paged()`` are each tested as functions. What no test ran is
the lines that carry their answers into a failed rehearsal - ``rehearse()``'s three ``problems +=``
and ``main()``'s exit code - and the sweep's loop that pages the listings. These drive both with
everything slow stood in for: no release is installed, no command is run and no database is made.
"""

import asyncio
import importlib.util
import pathlib
import threading
import types
import typing
import urllib.parse

import httpx
import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"

#: The revoked feed the fill keeps, and the address the sweep asks it at.
FEED = "sr_cal_ab12cd34_s3cr3t_x"
FEED_ADDRESS = "/v1/calendars/ab12cd34/s3cr3t_x.ics"

#: What a sweep met, before and after ``db upgrade``, for a build that breaks three things: hugo's
#: credential is refused after the upgrade, the revoked feed is answered after it, and the sweep
#: before it never asked one route. No answer is a server error, so none of the three is one either.
BROKEN: dict[str, dict[str, typing.Any]] = {
	"before the upgrade": {
		"answers": [
			{"who": "hugo", "path": "/v1/tasks/12", "status": 200},
			{"who": "keanu", "path": FEED_ADDRESS, "status": 404},
		],
		"never_asked": ["/v1/views/{key}"],
	},
	"after the upgrade": {
		"answers": [
			{"who": "hugo", "path": "/v1/tasks/12", "status": 401},
			{"who": "keanu", "path": FEED_ADDRESS, "status": 200},
		],
		"never_asked": [],
	},
}

#: The same sweep from a build that breaks nothing: the control.
SOUND: dict[str, dict[str, typing.Any]] = {
	label: {"answers": BROKEN["before the upgrade"]["answers"], "never_asked": []}
	for label in BROKEN
}

#: Each problem the broken build must be refused for, as one backend reports it.
PROBLEMS = [
	"before the upgrade, the sweep never asked /v1/views/{key}",
	"after the upgrade, 1 x the revoked calendar feed answered 200, as keanu",
	"after the upgrade, 1 x 401 on /v1/tasks/N where it was answered before, as hugo",
]


def _load (name: str) -> types.ModuleType:
	"""Load one script by path, the way the other scripts' tests do."""

	spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")

	assert spec is not None and spec.loader is not None

	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)

	return module


@pytest.fixture
def rehearsal () -> types.ModuleType:
	"""Return ``scripts/rehearse_upgrade.py`` as a module, fresh for each test."""

	return _load("rehearse_upgrade")


def _stand_in (
	rehearsal: types.ModuleType,
	monkeypatch: pytest.MonkeyPatch,
	swept: dict[str, dict[str, typing.Any]],
	work: pathlib.Path | None = None,
) -> list[str]:
	"""Stand in for the fill, the sweeps, every command and the databases; return those dropped.

	``rehearse()`` and ``main()`` are the real ones: what they make of what they were given is
	the subject.
	"""

	dropped: list[str] = []

	def filled (here: typing.Any, _release: typing.Any) -> list[str]:
		"""Keep the revoked feed, as the real fill does, and report every step done."""

		here.kept[rehearsal.REVOKED_FEED] = FEED

		return []

	monkeypatch.setattr(rehearsal, "STOPPING", threading.Event())
	monkeypatch.setattr(rehearsal, "fill", filled)
	monkeypatch.setattr(rehearsal, "sweep", lambda _here, _build, label: swept[label])
	monkeypatch.setattr(
		rehearsal.Installation, "run", lambda _self, _program, *_arguments, **_options: (
			rehearsal.Ran(0, "")
		)
	)
	monkeypatch.setattr(rehearsal, "drive", lambda _here, _build: (3, [], 0))
	monkeypatch.setattr(rehearsal, "make_database", lambda _address: None)
	monkeypatch.setattr(rehearsal, "drop_database", dropped.append)

	if work is not None:
		monkeypatch.setattr(rehearsal.shutil, "which", lambda _name: "/usr/bin/uv")
		monkeypatch.setattr(rehearsal.tempfile, "mkdtemp", lambda **_options: str(work))
		monkeypatch.setattr(
			rehearsal, "install", lambda version, _where, _uv: rehearsal.Program(version, ("true",))
		)

	return dropped


def test_a_read_lost_in_the_upgrade_and_each_sweep_problem_are_the_rehearsal_s_problems (
	rehearsal: types.ModuleType, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	"""`SR#5304` and `SR#5328`: each judgement reaches ``outcome.problems``, and the summary says so.

	The control - a build that breaks nothing - has no problem, so the three are the build's.
	"""

	program = rehearsal.Program("a stand-in", ("true",))

	_stand_in(rehearsal, monkeypatch, BROKEN)
	broken = rehearsal.rehearse("sqlite", program, program, tmp_path / "broken", [])

	assert broken.problems == PROBLEMS, broken.problems
	assert (
		"after the upgrade: 2 reads, 0 kind(s) of server error, 1 kind(s) of read refused that "
		"was answered before"
	) in broken.lines, broken.lines

	_stand_in(rehearsal, monkeypatch, SOUND)
	sound = rehearsal.rehearse("sqlite", program, program, tmp_path / "sound", [])

	assert sound.problems == [], sound.problems


@pytest.mark.parametrize("swept", ["broken", "sound"])
def test_a_rehearsal_with_those_problems_fails_and_says_each_one (
	rehearsal: types.ModuleType,
	tmp_path: pathlib.Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
	swept: str,
) -> None:
	"""The whole way to ``release.py``: ``main()`` exits 1 and lists every problem, on both backends.

	``release.py`` reads nothing but that exit code, so a judgement that stops short of it is a
	gate whose control is not held - the shape of the previous review's M-16.
	"""

	work = tmp_path / "work"
	work.mkdir()
	dropped = _stand_in(rehearsal, monkeypatch, BROKEN if swept == "broken" else SOUND, work)
	code = rehearsal.main(["--from", "0.10.0"])
	said = capsys.readouterr().out

	assert len(dropped) == 1 and not work.exists(), "what the rehearsal made was not put away"

	if swept == "sound":
		assert code == 0, said
		assert (
			"The upgrade from 0.10.0 passed the rehearsal: no server error, no read lost, no "
			"crash, every route asked and every step done."
		) in said, said

		return

	assert code == 1, said
	assert f"The upgrade from 0.10.0 failed the rehearsal, {2 * len(PROBLEMS)} time(s):" in said
	assert [line for line in said.splitlines() if line.startswith("  - ")] == [
		f"  - {backend}: {problem}" for backend in ("sqlite", "postgresql") for problem in PROBLEMS
	], said


class _Listing:
	"""A stand-in for the application's answers: every listing pages, and holds one of each."""

	def __init__ (self) -> None:
		"""Start with nothing asked."""

		self.asked: list[tuple[str, str]] = []

	async def get (self, who: str, path: str) -> httpx.Response:
		"""Record the read, and answer it: a first page names a cursor, the second names none."""

		self.asked.append((who, path))
		query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
		rows = [{"key": "web", "ref": 12, "username": "keanu"}]

		if query.get("limit") == ["2"] and "cursor" not in query:
			return httpx.Response(200, json={"data": rows, "page": {"next_cursor": "next-page"}})

		return httpx.Response(200, json={"data": rows, "page": {"next_cursor": None}})


def test_the_sweep_pages_every_listing_taking_a_cursor_as_everybody (
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	"""`SR#5328`: every route ``paged()`` selects is read back past its first page, as each caller.

	``paged()`` is tested on its own; this holds the loop that uses it, and the orders a task
	listing is paged in. A sweep that stopped paging answers 200 everywhere and reads exactly like
	one that found nothing wrong.
	"""

	sweep_module = _load("rehearse_sweep")
	sweep = sweep_module.Sweep(
		{"hugo": "sr_ab12cd34_s3cr3t", "keanu": "sr_cd34ef56_s3cr3t", "feed": FEED}
	)
	listing = _Listing()
	monkeypatch.setattr(sweep, "_get", listing.get)

	result = asyncio.run(sweep.run())
	selected = set(sweep_module.paged(sweep.declared))

	assert result["never_asked"] == [], result["never_asked"]
	assert len(selected) > 20, sorted(selected)

	for who in ("hugo", "keanu", "nobody"):
		second_pages = {
			urllib.parse.urlsplit(path).path
			for asker, path in listing.asked
			if asker == who and "cursor=next-page" in path and "limit=2" in path
		}
		templates = {path for path in selected if "{" not in path}

		assert templates <= second_pages, (who, sorted(templates - second_pages))
		assert len(second_pages) >= len(selected), (who, len(second_pages), len(selected))

		for order in sweep_module.ORDERS:
			assert any(
				asker == who and f"order={order}" in path and "cursor=next-page" in path
				for asker, path in listing.asked
			), (who, order)
