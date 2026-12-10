"""Poll cycle and kill switch on real git repos: a bare remote, the "mac" and the "phone"."""

import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

from claudechestra.models import EventKind, Plan, Step, Task, TaskStatus
from claudechestra.orchestrator import Orchestrator
from claudechestra.poller import (
    STOP_FILE,
    AgentCommitter,
    CycleReport,
    Poller,
    RecordedPaths,
    Seeder,
    TaskHandler,
    TouchedPaths,
)
from claudechestra.vault.git import VaultSync, run_git
from claudechestra.vault.note import set_fields
from claudechestra.vault.store import MarkdownTaskStore
from tests.fakes import FakeNamer, FakeNotifier, FakePlanner, FakeRunner
from tests.gitrepo import Vaults, git, owner_commit, write

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

NOTE = (
    "---\nstatus: new\ncreated: 2026-12-05T21:10\nrun_id:\nplan_sha:\n---\n"
    "# A task\n\nDo something.\n"
)
DONE_NOTE = NOTE.replace("status: new", "status: done")


def one_step(task: Task, run_id: str) -> Plan:
    return Plan(
        steps=[
            Step(
                skill="fake.write",
                inputs={"name": "out.txt"},
                outputs=[f"/out/{run_id}/out.txt"],
                commands=[],
                risk="write",
            )
        ],
        summary="Write a file.",
        run_id=run_id,
    )


def now() -> datetime:
    return datetime.now().astimezone()


def picked(n: int = 1) -> str:
    """Id of the n-th inbox note picked up today (``NOTE``'s created time, ``FakeNamer`` slug)."""
    return f"Agent/Tasks/{now():%Y-%m-%d}/{n:04d}-20261205-2110-slug.md"


def archived(name: str, mtime: float) -> str:
    """Where a legacy ``Agent/Tasks/<name>`` with file time ``mtime`` is archived."""
    return f"Agent/Archive/{datetime.fromtimestamp(mtime):%Y-%m-%d}/{name}"


class Handler:
    """Wraps the orchestrator: raises for some task ids, runs a hook before each task."""

    def __init__(
        self,
        inner: TaskHandler,
        raise_for: set[str] | None = None,
        before: Callable[[], None] | None = None,
    ) -> None:
        self.inner = inner
        self.raise_for = raise_for or set()
        self.before = before

    def handle(self, polled: Task) -> None:
        if self.before is not None:
            self.before()
        if polled.id in self.raise_for:
            raise RuntimeError(f"boom {polled.id}")
        self.inner.handle(polled)


@dataclass
class World:
    vaults: Vaults
    sync: VaultSync
    store: MarkdownTaskStore
    planner: FakePlanner
    runner: FakeRunner
    notifier: FakeNotifier
    run_logs: RecordedPaths
    kb_writes: RecordedPaths
    sync_notes: RecordedPaths
    committer: AgentCommitter
    orchestrator: Orchestrator
    handler: Handler
    poller: Poller

    @property
    def mac(self) -> Path:
        return self.vaults.mac

    @property
    def phone(self) -> Path:
        return self.vaults.phone

    def cycle(self) -> CycleReport:
        return self.poller.run_cycle()


class Ticker:
    """A timer that moves 0.5 s on every read, so each logged duration is exactly 0.5s."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 0.5
        return self.t


def make_world(
    vaults: Vaults,
    tmp_path: Path,
    extra_agent: TouchedPaths | None = None,
    sync: VaultSync | None = None,
    seeder: Seeder | None = None,
) -> World:
    sync = sync or VaultSync(vaults.mac)
    store = MarkdownTaskStore(vaults.mac, now, is_committed=sync.is_committed, namer=FakeNamer())
    notifier = FakeNotifier()
    run_logs, kb_writes, sync_notes = RecordedPaths(), RecordedPaths(), RecordedPaths()
    agent: list[TouchedPaths] = [store, run_logs, sync_notes]
    if extra_agent is not None:
        agent.append(extra_agent)
    committer = AgentCommitter(sync, agent=agent, kb=[kb_writes], notifier=notifier, clock=now)
    run_ids = ["20261206-1000-aaaa", "20261206-1001-bbbb"]
    planner, runner = FakePlanner(one_step), FakeRunner()
    orchestrator = Orchestrator(
        store=store,
        planner=planner,
        runner=runner,
        notifier=notifier,
        skills_provider=lambda: [],
        clock=now,
        new_run_id=lambda: run_ids.pop(0),
        checkpoint=committer.checkpoint,
        output_root=tmp_path / "out",
    )
    handler = Handler(orchestrator)
    poller = Poller(
        sync=sync,
        store=store,
        handler=handler,
        committer=committer,
        sync_notes=sync_notes,
        notifier=notifier,
        vault=vaults.mac,
        clock=now,
        timer=Ticker(),
        seeder=seeder,
    )
    return World(
        vaults=vaults,
        sync=sync,
        store=store,
        planner=planner,
        runner=runner,
        notifier=notifier,
        run_logs=run_logs,
        kb_writes=kb_writes,
        sync_notes=sync_notes,
        committer=committer,
        orchestrator=orchestrator,
        handler=handler,
        poller=poller,
    )


@pytest.fixture
def w(vaults: Vaults, tmp_path: Path) -> World:
    return make_world(vaults, tmp_path)


# --- phone helpers ------------------------------------------------------------------------


def phone_push(w: World, rel: str, text: str, message: str = "phone edit") -> None:
    git(w.phone, "pull", "-q", "--rebase")
    owner_commit(w.phone, rel, text, message)
    git(w.phone, "push", "-q")


def phone_delete(w: World, rel: str) -> None:
    git(w.phone, "pull", "-q", "--rebase")
    git(w.phone, "rm", "-q", "--", rel)
    git(w.phone, "commit", "-q", "-m", f"delete {rel}")
    git(w.phone, "push", "-q")


def phone_read(w: World, rel: str) -> str:
    git(w.phone, "pull", "-q", "--rebase")
    return (w.phone / rel).read_text()


def phone_approve(w: World, rel: str) -> None:
    text = phone_read(w, rel)
    phone_push(w, rel, set_fields(text, status=TaskStatus.APPROVED), "approve")


def status_of(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("status:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError("no status")


def remote_head(w: World) -> str:
    return git(w.vaults.remote, "rev-parse", "main")


def agent_commits(repo: Path) -> list[list[str]]:
    """Files of every commit not authored by the owner (newest first), checking the author."""
    out = git(repo, "log", "--format=@%an <%ae>", "--name-only")
    commits: list[list[str]] = []
    author = ""
    for line in out.splitlines():
        if line.startswith("@"):
            author = line[1:]
            if author != "owner <owner@example.com>":
                assert author == "agent <agent@claudechestra.local>", author
                commits.append([])
        elif line and author != "owner <owner@example.com>":
            commits[-1].append(line)
    return commits


# --- RecordedPaths --------------------------------------------------------------------------


def test_recorded_paths_dedupes_keeps_order_and_resets() -> None:
    paths = RecordedPaths()
    paths.add("Agent/Logs/b.md")
    paths.add("Agent/Logs/a.md")
    paths.add("Agent/Logs/b.md")

    assert paths.touched_paths() == ["Agent/Logs/b.md", "Agent/Logs/a.md"]
    paths.reset_touched()
    assert paths.touched_paths() == []


def test_store_is_a_touched_paths_source(w: World) -> None:
    source: TouchedPaths = w.store  # mypy proves the store fits the seam
    assert source.touched_paths() == []


# --- the cycle ------------------------------------------------------------------------------


def test_new_note_from_phone_is_planned_and_pushed(w: World) -> None:
    phone_push(w, "Agent/Inbox/x.md", NOTE)

    report = w.cycle()

    assert report.pull.ok
    assert not report.paused
    assert report.handled == (picked(),)
    assert report.committed
    assert report.push is not None
    assert report.push.ok
    text = phone_read(w, picked())
    assert status_of(text) == "planned"
    assert "## Plan" in text
    assert "fake.write" in text
    assert not (w.phone / "Agent/Inbox/x.md").exists()
    assert git(w.mac, "log", "-1", "--format=%s") == f"agent: planned {Path(picked()).stem}"


def test_kill_switch_stop_md_pauses_cycle(w: World) -> None:
    write(w.mac, "Agent/Leftover.md", "left\n")
    w.sync.commit(["Agent/Leftover.md"], "agent: leftover")  # unpushed, as after a failed push
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    phone_push(w, STOP_FILE, "stop\n")

    report = w.cycle()

    assert report.paused
    assert report.push is None
    assert not report.committed
    assert report.handled == ()
    assert w.planner.calls == []
    assert (w.mac / "Agent/Inbox/x.md").exists()
    assert git(w.mac, "status", "--porcelain") == ""
    assert "Agent/Leftover.md" not in git(w.vaults.remote, "ls-tree", "-r", "--name-only", "main")
    assert w.notifier.kinds() == [EventKind.PAUSED]

    assert w.cycle().paused
    assert w.notifier.kinds() == [EventKind.PAUSED]  # once per pause

    phone_delete(w, STOP_FILE)
    report = w.cycle()

    assert not report.paused
    assert report.handled == (picked(),)
    assert EventKind.RESUMED in w.notifier.kinds()
    assert status_of(phone_read(w, picked())) == "planned"
    assert (w.phone / "Agent/Leftover.md").exists()


def test_pull_conflict_does_not_crash_and_next_cycle_recovers(w: World) -> None:
    phone_push(w, "Agent/Tasks/t.md", DONE_NOTE)
    assert w.sync.pull().ok
    write(w.mac, "Agent/Tasks/t.md", DONE_NOTE.replace("Do something.", "Mac version."))
    w.sync.commit(["Agent/Tasks/t.md"], "agent: edit t")  # unpushed
    phone_push(w, "Agent/Tasks/t.md", DONE_NOTE.replace("Do something.", "Phone version."))

    report = w.cycle()

    assert report.pull.conflict
    assert not report.pull.ok
    assert report.push is not None
    assert not report.push.ok
    assert not w.sync.rebase_in_progress()
    assert w.notifier.kinds() == [EventKind.SYNC_CONFLICT]
    sync_note = f"Agent/Logs/sync-{now():%Y-%m-%d}.md"
    assert "pull failed (conflict)" in (w.mac / sync_note).read_text()
    assert w.sync_notes.touched_paths() == [sync_note]

    # The owner resolves it on the Mac by taking the remote's version.
    git(w.mac, "fetch", "-q")
    git(w.mac, "reset", "-q", "--hard", "origin/main")
    phone_push(w, "Agent/Inbox/y.md", NOTE)

    report = w.cycle()

    assert report.pull.ok
    assert report.handled == (picked(),)
    assert status_of(phone_read(w, picked())) == "planned"
    assert (w.phone / sync_note).exists()
    assert w.sync_notes.touched_paths() == []


def test_pull_error_is_reported_as_sync_error(w: World) -> None:
    git(w.mac, "remote", "set-url", "origin", str(w.vaults.remote.parent / "missing.git"))

    report = w.cycle()

    assert not report.pull.ok
    assert not report.pull.conflict
    assert w.notifier.kinds() == [EventKind.SYNC_ERROR]
    assert "pull failed (error)" in (w.mac / f"Agent/Logs/sync-{now():%Y-%m-%d}.md").read_text()


def test_one_task_raising_does_not_block_another(w: World) -> None:
    phone_push(w, "Agent/Inbox/a.md", NOTE)
    phone_push(w, "Agent/Inbox/b.md", NOTE)
    w.handler.raise_for = {picked()}

    report = w.cycle()

    assert report.failed == ((picked(), f"RuntimeError: boom {picked()}"),)
    assert report.handled == (picked(2),)
    assert status_of(phone_read(w, picked(2))) == "planned"
    assert status_of(phone_read(w, picked())) == "new"


def test_agent_commits_touch_only_agent_and_declared_kb_paths(w: World) -> None:
    write(w.mac, "KB/notes.md", "owner edit, not committed\n")

    def run() -> None:
        run_id = w.runner.calls[-1][1].run_id
        write(w.mac, "KB/fake/n.md", "# Note\n")
        w.kb_writes.add("KB/fake/n.md")
        write(w.mac, f"Agent/Logs/{run_id}.md", "# Run log\n")
        w.run_logs.add(f"Agent/Logs/{run_id}.md")

    w.runner.on_run = run
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    w.cycle()
    phone_approve(w, picked())

    report = w.cycle()

    assert report.push is not None
    assert report.push.ok
    assert status_of(phone_read(w, picked())) == "done"
    assert (w.phone / "KB/fake/n.md").read_text() == "# Note\n"
    assert (w.phone / "Agent/Logs/20261206-1000-aaaa.md").exists()
    files = [f for commit in agent_commits(w.mac) for f in commit]
    assert "KB/fake/n.md" in files
    assert all(f.startswith("Agent/") or f == "KB/fake/n.md" for f in files), files
    assert git(w.mac, "status", "--porcelain", "--", "KB/notes.md") == " M KB/notes.md"
    assert git(w.mac, "log", "-1", "--format=%s") == f"agent: done {Path(picked()).stem}"


def test_running_is_pushed_before_run_starts(w: World) -> None:
    seen: list[str] = []
    w.runner.on_run = lambda: seen.append(status_of(phone_read(w, picked())))
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    w.cycle()
    phone_approve(w, picked())

    w.cycle()

    assert seen == ["running"]
    assert "agent: checkpoint before run" in git(w.mac, "log", "--format=%s")


def test_finished_task_is_archived_and_committed(w: World) -> None:
    phone_push(w, "Agent/Tasks/old.md", DONE_NOTE)
    assert w.sync.pull().ok
    eight_days_ago = time.time() - 8 * 86400
    os.utime(w.mac / "Agent/Tasks/old.md", (eight_days_ago, eight_days_ago))

    report = w.cycle()

    assert report.archived == (archived("old.md", eight_days_ago),)
    git(w.phone, "pull", "-q", "--rebase")
    assert (w.phone / archived("old.md", eight_days_ago)).exists()
    assert not (w.phone / "Agent/Tasks/old.md").exists()
    assert git(w.mac, "log", "-1", "--format=%s") == "agent: sync"


def test_nothing_touched_makes_no_commit(w: World) -> None:
    before = git(w.mac, "rev-parse", "HEAD")

    report = w.cycle()

    assert not report.committed
    assert git(w.mac, "rev-parse", "HEAD") == before


def test_push_rejected_is_retried_next_cycle(w: World) -> None:
    phone_push(w, "Agent/Inbox/x.md", NOTE)

    def owner_pushes_meanwhile() -> None:
        w.handler.before = None
        phone_push(w, "README.md", "changed on phone\n")

    w.handler.before = owner_pushes_meanwhile

    report = w.cycle()

    assert report.committed
    assert report.push is not None
    assert not report.push.ok
    report = w.cycle()

    assert report.push is not None
    assert report.push.ok
    assert status_of(phone_read(w, picked())) == "planned"
    assert (w.phone / "README.md").read_text() == "changed on phone\n"


def test_commit_git_error_keeps_paths_for_next_cycle(w: World) -> None:
    hook = w.mac / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    assert w.sync.pull().ok
    before = git(w.mac, "rev-parse", "HEAD")

    report = w.cycle()

    assert not report.committed
    assert report.push is not None
    assert git(w.mac, "rev-parse", "HEAD") == before
    assert EventKind.SYNC_ERROR in w.notifier.kinds()
    assert picked() in w.store.touched_paths()

    hook.unlink()
    report = w.cycle()

    assert report.committed
    assert report.push is not None
    assert report.push.ok
    assert status_of(phone_read(w, picked())) == "planned"
    assert w.store.touched_paths() == []


def test_disallowed_path_fails_commit_loudly_and_keeps_paths(
    vaults: Vaults, tmp_path: Path
) -> None:
    rogue = RecordedPaths()
    w = make_world(vaults, tmp_path, extra_agent=rogue)
    write(w.mac, "README.md", "changed on the mac\n")
    rogue.add("README.md")
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    assert w.sync.pull().ok
    before = git(w.mac, "rev-parse", "HEAD")

    report = w.cycle()

    assert not report.committed
    assert report.push is not None  # the cycle still finishes
    assert git(w.mac, "rev-parse", "HEAD") == before
    errors = [e for e in w.notifier.events if e.kind is EventKind.SYNC_ERROR]
    assert len(errors) == 1
    assert "README.md" in errors[0].message
    assert rogue.touched_paths() == ["README.md"]
    assert picked() in w.store.touched_paths()

    assert not w.cycle().committed  # still refused next cycle, never silently dropped


# --- held task notes ------------------------------------------------------------------------


def test_task_held_is_emitted_once_per_hold(w: World) -> None:
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    w.cycle()  # planned, committed
    rel = picked()
    approved = set_fields((w.mac / rel).read_text(), status=TaskStatus.APPROVED)
    (w.mac / rel).write_text(approved)  # owner approves on the mac, no commit

    for _ in range(3):
        w.cycle()

    held = [e for e in w.notifier.events if e.kind is EventKind.TASK_HELD]
    assert [(e.task_id, e.message) for e in held] == [
        (rel, "uncommitted changes; waiting for the owner to commit")
    ]

    owner_commit(w.mac, rel, approved, "approve on the mac")
    w.cycle()  # released: runs
    text = set_fields((w.mac / rel).read_text(), status=TaskStatus.APPROVED)
    (w.mac / rel).write_text(text)  # held again
    w.cycle()

    assert len([e for e in w.notifier.events if e.kind is EventKind.TASK_HELD]) == 2


# --- logging --------------------------------------------------------------------------------

POLLER = "claudechestra.poller"


def messages(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == POLLER and r.levelno == level]


def short(repo: Path) -> str:
    return git(repo, "rev-parse", "--short=7", "HEAD")


def test_idle_cycle_logs_nothing_at_info(w: World, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger=POLLER):
        w.cycle()

    assert messages(caplog, logging.INFO) == []
    assert messages(caplog, logging.DEBUG) == [
        "pull ok, nothing new (0.5s)",
        "poll: 0 tasks",
        "nothing to commit",
        "push ok",
    ]


def test_pull_that_moves_head_logs_shas_and_paths(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    old = short(w.mac)
    phone_push(w, "Notes/n.md", "note\n")

    with caplog.at_level(logging.INFO, logger=POLLER):
        w.cycle()

    assert messages(caplog, logging.INFO) == [f"pulled {old}..{short(w.mac)} (0.5s): Notes/n.md"]


def test_pull_with_many_paths_lists_ten_and_the_rest(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    git(w.phone, "pull", "-q", "--rebase")
    for i in range(12):
        write(w.phone, f"Notes/n{i:02}.md", "note\n")
    git(w.phone, "add", "-A")
    git(w.phone, "commit", "-q", "-m", "many")
    git(w.phone, "push", "-q")

    with caplog.at_level(logging.INFO, logger=POLLER):
        w.cycle()

    listed = ", ".join(f"Notes/n{i:02}.md" for i in range(10))
    assert messages(caplog, logging.INFO)[0].endswith(f"(0.5s): {listed}, and 2 more")


def test_cycle_with_a_new_task_logs_poll_and_commit(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    phone_push(w, "Agent/Inbox/x.md", NOTE)

    with caplog.at_level(logging.DEBUG, logger=POLLER):
        w.cycle()

    info = messages(caplog, logging.INFO)
    assert f"poll: 1 tasks ({Path(picked()).stem}=new)" in info
    assert any(m.startswith(f'committed "agent: planned {Path(picked()).stem}" (') for m in info)
    debug = messages(caplog, logging.DEBUG)
    assert f"handling {picked()} (new)" in debug
    assert f"{picked()}: new -> planned (0.5s)" in debug


def test_held_note_shows_in_the_poll_line(w: World, caplog: pytest.LogCaptureFixture) -> None:
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    w.cycle()
    rel = picked()
    (w.mac / rel).write_text(set_fields((w.mac / rel).read_text(), status=TaskStatus.APPROVED))

    with caplog.at_level(logging.INFO, logger=POLLER):
        w.cycle()

    assert "poll: 0 tasks, 1 held" in messages(caplog, logging.INFO)


def test_archive_is_logged(w: World, caplog: pytest.LogCaptureFixture) -> None:
    phone_push(w, "Agent/Tasks/old.md", DONE_NOTE)
    assert w.sync.pull().ok
    eight_days_ago = time.time() - 8 * 86400
    os.utime(w.mac / "Agent/Tasks/old.md", (eight_days_ago, eight_days_ago))

    with caplog.at_level(logging.INFO, logger=POLLER):
        w.cycle()

    assert f"archived {archived('old.md', eight_days_ago)}" in messages(caplog, logging.INFO)


def test_failing_handler_logs_handling_once(w: World, caplog: pytest.LogCaptureFixture) -> None:
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    w.handler.raise_for = {picked()}

    with caplog.at_level(logging.DEBUG, logger=POLLER):
        w.cycle()

    assert messages(caplog, logging.DEBUG).count(f"handling {picked()} (new)") == 1
    assert messages(caplog, logging.ERROR) == [f"handling {picked()} failed"]


def test_logs_never_contain_note_text(w: World, caplog: pytest.LogCaptureFixture) -> None:
    marker = "SECRET-MARKER-31"
    phone_push(w, "Agent/Inbox/x.md", NOTE.replace("Do something.", f"Do {marker}."))

    with caplog.at_level(logging.DEBUG, logger="claudechestra"):
        w.cycle()

    assert picked() in caplog.text
    assert marker not in caplog.text
    assert "Write a file." not in caplog.text  # the plan summary


def test_changed_paths_failure_is_a_warning_not_a_crash(
    vaults: Vaults, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def no_diff(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if args[:1] == ["diff"]:
            return subprocess.CompletedProcess(list(args), 128, "", "fatal: bad object")
        return run_git(vaults.mac, args)

    w = make_world(vaults, tmp_path, sync=VaultSync(vaults.mac, run=no_diff))
    phone_push(w, "Notes/n.md", "note\n")

    with caplog.at_level(logging.INFO, logger=POLLER):
        report = w.cycle()

    assert report.pull.ok
    assert any("bad object" in m for m in messages(caplog, logging.WARNING))


def test_touched_but_unchanged_paths_log_nothing_to_commit(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    write(w.mac, "Agent/Logs/x.md", "log\n")
    w.sync_notes.add("Agent/Logs/x.md")
    assert w.committer.commit("agent: first")
    w.sync_notes.add("Agent/Logs/x.md")  # touched again, but unchanged

    with caplog.at_level(logging.DEBUG, logger=POLLER):
        assert not w.committer.commit("agent: second")

    assert messages(caplog, logging.DEBUG) == ["nothing to commit"]
    assert messages(caplog, logging.INFO) == []


# --- seeding starter notes ------------------------------------------------------------------


class FakeSeeder:
    """`Seeder` writing one KB note through the world's KB writes, like `KbSeeder`."""

    def __init__(self, vault: Path, kb_writes: RecordedPaths) -> None:
        self.vault = vault
        self.kb_writes = kb_writes
        self.calls = 0

    def seed(self) -> list[str]:
        self.calls += 1
        write(self.vault, "KB/seed/Targets.md", "# Targets\n")
        self.kb_writes.add("KB/seed/Targets.md")
        return ["seeded KB/seed/ (1 note)"]


def seeded_world(vaults: Vaults, tmp_path: Path) -> tuple[World, FakeSeeder]:
    kb_writes = RecordedPaths()
    seeder = FakeSeeder(vaults.mac, kb_writes)
    w = make_world(vaults, tmp_path, seeder=seeder)
    seeder.kb_writes = w.kb_writes
    return w, seeder


def test_seeds_once_after_the_first_good_pull_and_commits_first(
    vaults: Vaults, tmp_path: Path
) -> None:
    w, seeder = seeded_world(vaults, tmp_path)
    phone_push(w, "Agent/Inbox/x.md", NOTE)

    report = w.cycle()

    assert seeder.calls == 1
    assert report.committed
    subject = git(w.mac, "log", "-1", "--format=%s").strip()
    assert subject.startswith("agent: seeded KB/seed/ (1 note); planned ")
    git(w.phone, "pull", "-q", "--rebase")
    assert (w.phone / "KB/seed/Targets.md").read_text() == "# Targets\n"

    w.cycle()
    assert seeder.calls == 1


def test_no_seeding_while_paused_or_after_a_failed_pull(vaults: Vaults, tmp_path: Path) -> None:
    w, seeder = seeded_world(vaults, tmp_path)
    phone_push(w, STOP_FILE, "stop\n")
    assert w.cycle().paused
    assert seeder.calls == 0

    phone_delete(w, STOP_FILE)
    url = git(w.mac, "remote", "get-url", "origin").strip()
    git(w.mac, "remote", "set-url", "origin", str(w.vaults.remote.parent / "missing.git"))
    assert not w.cycle().pull.ok
    assert seeder.calls == 0

    git(w.mac, "remote", "set-url", "origin", url)
    w.cycle()
    assert seeder.calls == 1


class RaisingSeeder:
    def seed(self) -> list[str]:
        raise RuntimeError("boom")


def test_a_failing_seeder_never_stops_the_cycle(
    vaults: Vaults, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    w = make_world(vaults, tmp_path, seeder=RaisingSeeder())
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    report = w.cycle()
    assert report.handled == (picked(),)
    assert "seeding starter notes failed" in caplog.text
