"""Everything that is printed for a person."""

from __future__ import annotations

import os
import shutil
import sys
from typing import List, Optional, Sequence, TextIO, Tuple, Union

from marooned.git import Git, GitError
from marooned.model import (
    LOCAL_REMOTE,
    NEVER_PUSHED,
    NO_REMOTE,
    REMOTE_GONE,
    UNKNOWN,
    Branch,
    Project,
    Repo,
    Scan,
)
from marooned.rescue import SECRET, Rescue
from marooned.restore import Restored
from marooned.safe import Clone, deletable
from marooned.text import (
    address,
    age,
    plural,
    printable,
    quoted,
    short_path,
    shorten,
    shorten_path,
    size,
    words,
)

FEW = 10  # rows per section, unless --all is used
AGE = 14  # width of the column with "11 months ago"
WHY_ALONE = {
    NO_REMOTE: "no remote",
    LOCAL_REMOTE: "its remote is a folder on this machine",
    NEVER_PUSHED: "never pushed",
    REMOTE_GONE: "its remote was not found",
}

Item = Union[Repo, Project]


class Paper:
    """Where the report goes: knows about colors, width and character set."""

    def __init__(self, stream: TextIO, color: Optional[bool] = None):
        self.stream = stream
        if color is None:
            wanted = bool(os.environ.get("FORCE_COLOR"))
            refused = "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb"
            color = wanted or (stream.isatty() and not refused)
        self.color = color
        self._blank = False
        self.width = max(60, min(120, shutil.get_terminal_size((100, 24)).columns))
        try:
            "…·✓".encode(stream.encoding or "ascii")
            self.dots, self.dot, self.check = "…", " · ", "✓"
        except (UnicodeEncodeError, LookupError):
            self.dots, self.dot, self.check = "...", ", ", "OK"

    def line(self, text: str) -> None:
        print(("  " + text).rstrip(), file=self.stream)
        self._blank = False

    def gap(self) -> None:
        """An empty line, unless there is one already."""
        if not self._blank:
            print(file=self.stream)
        self._blank = True

    def paint(self, text: str, *codes: int) -> str:
        if not self.color or not text:
            return text
        return f"\033[{';'.join(str(code) for code in codes)}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self.paint(text, 1)

    def dim(self, text: str) -> str:
        return self.paint(text, 2)

    def red(self, text: str) -> str:
        return self.paint(text, 1, 31)

    def yellow(self, text: str) -> str:
        return self.paint(text, 33)

    def green(self, text: str) -> str:
        return self.paint(text, 32)

    def cyan(self, text: str) -> str:
        return self.paint(text, 36)


def _place(path: str) -> str:
    return printable(short_path(path))


# -- the report -------------------------------------------------------------------


def report(
    scan: Scan, paper: Paper, *, everything: bool = False, details: bool = False, again: str = ""
) -> None:
    """The answer to "what would I lose?". *again* is what to add to the next command."""
    paper.gap()
    if scan.at_risk:
        _losses(scan, paper)
        if details:
            for item in _sorted([*scan.risky, *scan.projects]):
                describe(item, paper)
        else:
            _sections(scan, paper, everything)
        _advice(scan, paper, again)
    else:
        _all_clear(scan, paper)
        if details:
            for repo in scan.repos:
                if _uncounted(repo):
                    describe(repo, paper)
    _footer(scan, paper, again)


def one_line(scan: Scan) -> str:
    """The whole report in one line, for --quiet."""
    parts = [f"{count:,} {text}" for count, text in _loss_rows(scan)]
    return "Only on this machine: " + "; ".join(parts) if parts else ""


def _sorted(items: Sequence[Item]) -> List[Item]:
    """Most recently touched first. Repositories with nothing but a .env file go last."""

    def key(item: Item) -> Tuple[bool, int, str]:
        minor = isinstance(item, Repo) and not (item.commits or item.changes or item.stashes)
        return minor, -item.when, item.path

    return sorted(items, key=key)


def _loss_rows(scan: Scan) -> List[Tuple[int, str]]:
    """Every kind of loss: how many, and the words that go after the number."""
    repos = scan.risky
    alone = [repo for repo in repos if repo.alone]
    rest = [repo for repo in repos if not repo.alone]
    branches = [branch for repo in rest for branch in repo.branches]
    tags = sum(branch.tag for branch in branches)
    changed = [repo for repo in repos if repo.changes]
    stashes = [stash.when for repo in repos for stash in repo.stashes]
    precious = [os.path.basename(name.rstrip("/")) for repo in repos for name in repo.precious]
    rows: List[Tuple[int, str]] = []

    def row(count: int, noun: str, text: str) -> None:
        if count:
            rows.append((count, words(count, noun) + text))

    history = plural(sum(repo.commits for repo in alone), "commit")
    row(len(alone), "repository", f" no other machine has ({history})")
    are = "is" if len(scan.projects) == 1 else "are"
    row(len(scan.projects), "project", f" that {are} not in git")
    places = [(len(branches) - tags, "branch"), (tags, "tag")]
    where = " and ".join(plural(count, noun) for count, noun in places if count)
    row(sum(repo.commits for repo in rest), "commit", f" on {where} that no remote has")
    where = plural(len(changed), "repository")
    row(sum(repo.changes for repo in changed), "uncommitted file", f" in {where}")
    if stashes:
        oldest = ", the oldest from" if len(stashes) > 1 else " from"
        row(len(stashes), "stash", f"{oldest} {age(min(stashes))}")
    if precious:
        example = printable(".env" if ".env" in precious else min(precious, key=len))
        such_as = ", such as " if len(precious) > 1 else ": "
        row(len(precious), "ignored file", f" that only you have{such_as}{example}")
    return rows


def _losses(scan: Scan, paper: Paper) -> None:
    paper.line(paper.bold("If this machine died right now, you would lose:"))
    paper.gap()
    for count, text in _loss_rows(scan):
        paper.line(f"{paper.red(f'{count:>7,}')}  {text}")
    paper.gap()


def _sections(scan: Scan, paper: Paper, everything: bool) -> None:
    items = _sorted([*scan.risky, *scan.projects])
    alone = [i for i in items if isinstance(i, Project) or i.alone or i.standing == NO_REMOTE]
    others = [item for item in items if item not in alone]
    column = min(max(len(_place(item.path)) for item in items), paper.width * 2 // 5)
    for title, rows in (
        ("Exists nowhere else", alone),
        ("Not all of it is on a remote", others),
    ):
        if not rows:
            continue
        paper.line(paper.bold(title))
        shown = rows if everything or len(rows) <= FEW + 1 else rows[:FEW]
        for item in shown:
            name = f"{shorten_path(_place(item.path), column, paper.dots):<{column}}"
            when = f"{age(item.when):<{AGE}}"
            facts = _facts(item, paper, paper.width - column - AGE - 8)
            paper.line(f"  {paper.cyan(name)}  {paper.dim(when)}  {facts}")
        if len(shown) < len(rows):
            more = f"  {paper.dots}and {len(rows) - len(shown)} more. See them all with --all"
            paper.line(paper.dim(more))
        paper.gap()


def _facts(item: Item, paper: Paper, room: int) -> str:
    """What there is to lose in one repository, on one line that fits."""
    facts: List[Tuple[str, bool]] = []  # the text, and whether to color it
    if isinstance(item, Project):
        facts += [("not in git", True), (plural(item.files, "file"), False)]
    else:
        if item.alone:
            facts.append((f"{WHY_ALONE[item.standing]}, {plural(item.commits, 'commit')}", True))
        elif item.standing == NO_REMOTE:
            facts.append(("no commits yet", True))
        else:
            branches = sorted(item.branches, key=lambda branch: -branch.commits)
            facts += [(f"{_name(branch)} +{branch.commits}", True) for branch in branches[:2]]
            if len(branches) > 2:
                facts.append((f"{len(branches) - 2} more branches", True))
        if item.changes:
            facts.append((plural(item.changes, "uncommitted file"), False))
        if item.stashes:
            facts.append((plural(len(item.stashes), "stash"), False))
        if item.precious:
            more = f" +{len(item.precious) - 1}" if len(item.precious) > 1 else ""
            facts.append((os.path.basename(item.precious[0].rstrip("/")) + more, False))
    text = ""
    used = 0
    for number, (fact, important) in enumerate(facts):
        separator = paper.dot if number else ""
        left = room - used - len(separator)
        if left < 4:
            break
        fact = shorten(printable(fact), left, paper.dots)
        used += len(separator) + len(fact)
        text += paper.dim(separator) + (paper.yellow(fact) if important else fact)
    return text


def _name(branch: Branch) -> str:
    return f"tag {branch.name}" if branch.tag else branch.name or "detached HEAD"


def _advice(scan: Scan, paper: Paper, again: str) -> None:
    example = "E:\\" if os.name == "nt" else "/path/to/usb-drive"
    where = quoted(short_path(scan.synced[0])) if scan.synced else example
    total = paper.bold(size(scan.size))
    paper.line(f"All of it together is {total}. Copy it to a USB drive or a synced folder:")
    paper.line(f"  {paper.green(f'marooned rescue {where}{again}')}")
    paper.gap()


def _all_clear(scan: Scan, paper: Paper) -> None:
    if not scan.repos:
        roots = ", ".join(_place(root) for root in scan.roots)
        paper.line(f"No git repositories or projects found in {roots}")
    elif any(repo.unchecked or repo.skip for repo in scan.repos):
        paper.line("Nothing found that exists only on this machine, but see below.")
    else:
        one = len(scan.repos) == 1
        what = "This repository has" if one else f"All {len(scan.repos)} repositories have"
        text = f"{paper.check} {what} nothing that exists only on this machine."
        paper.line(paper.green(text))
    paper.gap()


def _footer(scan: Scan, paper: Paper, again: str) -> None:
    _problems(scan, paper)
    checked = [repo for repo in scan.repos if not repo.skip]
    if len(checked) > 1:
        text = f"Checked {plural(len(checked), 'repository')} in {scan.seconds:.1f} s."
        safe = sum(not clone.doubts for clone in deletable(scan))
        if safe:
            text += f" You could delete {safe} of them and lose nothing: marooned safe{again}"
        paper.line(paper.dim(text))
    _landed(scan, paper)
    _unclear(scan, paper)
    _not_checked(scan, paper)
    if not scan.online and any(repo.remotes for repo in checked):
        paper.line(paper.dim("Based on what git last fetched. Add --online to ask the remotes."))
    paper.gap()


def _problems(scan: Scan, paper: Paper) -> None:
    for repo in scan.repos:
        problems = [f"Not checked: {_place(repo.path)}: {printable(text)}" for text in repo.errors]
        if repo.standing == UNKNOWN:
            problems.append(f"Not checked: {_place(repo.path)}: a bare clone. Add --online")
        for remote in repo.remotes:
            if remote.unreachable:
                name = f"{_place(repo.path)}, {printable(remote.name)}"
                problems.append(f"No answer: {name}: {printable(remote.unreachable)}")
        for problem in problems:
            paper.line(paper.yellow(problem))


# Everything the numbers do not include. Nothing is ever skipped in silence.


def _landed(scan: Scan, paper: Paper) -> None:
    landed = sum(len(repo.landed) for repo in scan.repos)
    if landed:
        already = "that already landed as a squash or rebase merge"
        paper.line(paper.dim(f"Not counted: {plural(landed, 'branch')} {already}."))


def _unclear(scan: Scan, paper: Paper) -> None:
    unclear = [(repo.path, ref) for repo in scan.repos for ref in repo.unclear]
    tags = [path for path, ref in unclear if ref.startswith("refs/tags/")]
    if tags:
        text = f"{plural(len(tags), 'tag')} in {plural(len(set(tags)), 'repository')}"
        if scan.online:
            text += " that no remote has. The commits are on a remote, though."
        else:
            text += " that may exist only here. Add --online to find out."
        paper.line(paper.dim(f"Not counted: {text}"))
    others = [ref for _, ref in unclear if not ref.startswith("refs/tags/")]
    if others:
        text = f"{plural(len(others), 'ref')} of another kind, such as {printable(others[0])}"
        paper.line(paper.dim(f"Not counted: {text}"))
    ignored = [
        (repo.path, os.path.join(checkout.path, name))
        for repo in scan.repos for checkout in repo.checkouts for name in checkout.ignored
    ]  # fmt: skip
    if ignored:
        where = plural(len({path for path, _ in ignored}), "repository")
        text = f"ignored files that may be yours in {where}, such as {_place(ignored[0][1])}"
        paper.line(paper.dim(f"Not counted: {text}"))


def _not_checked(scan: Scan, paper: Paper) -> None:
    if scan.synced:
        folders = ", ".join(_place(path) for path in scan.synced)
        paper.line(paper.dim(f"Not checked: {folders}, because a sync client copies it."))
    skipped = sum(repo.skip for repo in scan.repos)
    if skipped:
        where = plural(skipped, "repository")
        paper.line(paper.dim(f"Not checked: {where} with marooned.ignore set."))
    if scan.unreadable:
        rest = f" and {len(scan.unreadable) - 1} more" if len(scan.unreadable) > 1 else ""
        where = f"{_place(scan.unreadable[0])}{rest}"
        paper.line(paper.dim(f"Not checked: {where}, because of missing permissions."))


# -- one repository in detail -------------------------------------------------------


def _uncounted(repo: Repo) -> bool:
    return bool(repo.unclear or any(checkout.ignored for checkout in repo.checkouts))


def describe(item: Item, paper: Paper) -> None:
    """Every branch, file and stash of one repository."""
    title = paper.bold(paper.cyan(_place(item.path)))
    if isinstance(item, Project):
        paper.line(title)
        files = f"{plural(item.files, 'file')}, {size(item.size)}"
        paper.line(f"  {paper.yellow('Not in git at all')}: {files}")
        paper.gap()
        return
    addresses = ", ".join(address(r.url) for r in item.remotes if r.off_machine)
    paper.line(f"{title}  {paper.dim(printable(addresses))}")
    if item.alone:
        why = WHY_ALONE[item.standing]
        paper.line(f"  {paper.yellow(plural(item.commits, 'commit'))}, {why}")
        _list([f"{branch.name}  {age(branch.when)}" for branch in item.branches], paper)
    elif item.branches:
        paper.line(f"  {paper.yellow(plural(item.commits, 'commit'))} that no remote has")
        for branch in item.branches:
            _branch(item, branch, paper)
    for checkout in item.checkouts:
        where = "" if checkout.main else f" in {_place(checkout.path)}"
        busy = f", in the middle of a {checkout.busy}" if checkout.busy else ""
        if checkout.changes:
            count = plural(checkout.changes, "uncommitted file")
            paper.line(f"  {paper.yellow(count)}{where}{busy}")
            exists = [os.path.lexists(os.path.join(checkout.path, n)) for n in checkout.changed]
            rows = [f"{'M' if ok else 'D'} {n}" for ok, n in zip(exists, checkout.changed)]
            rows += [f"? {name}" for name in checkout.untracked]
            rows += [f"M {name}, hidden from git status" for name in checkout.hidden]
            _list(rows, paper)
        if checkout.precious:
            count = plural(len(checkout.precious), "ignored file")
            paper.line(f"  {paper.yellow(count)} that only you have{where}")
            _list(checkout.precious, paper)
    if item.stashes:
        paper.line(f"  {paper.yellow(plural(len(item.stashes), 'stash'))}")
        _list([f"{age(stash.when)}: {stash.message}" for stash in item.stashes], paper)
    if item.landed:
        paper.line(paper.dim("  Not counted, because it has landed already"))
        _list([f"{_name(branch)} is on {branch.landed_on}" for branch in item.landed], paper)
    if _uncounted(item):
        paper.line(paper.dim("  Not counted, but no remote is known to have it"))
        _list([name for c in item.checkouts for name in c.ignored] + item.unclear, paper)
    paper.gap()


def _branch(repo: Repo, branch: Branch, paper: Paper) -> None:
    notes = [plural(branch.commits, "commit"), age(branch.when)]
    if branch.worktree:
        notes.append(f"in {short_path(branch.worktree)}")
    if branch.upstream_gone:
        notes.append("its remote branch is gone")
    paper.line(f"    {printable(_name(branch))}  {paper.dim(printable(', '.join(notes)))}")
    try:
        count = str(min(5, branch.commits))
        without = ["--not", repo.base] if repo.base else []
        options = ("--no-decorate", "--format=%h %s", "-n", count, branch.tip, *without)
        lines = Git(repo.git_dir, bare=True).lines("log", *options)
    except GitError:
        lines = []
    for line in lines:
        paper.line(f"      {paper.dim(shorten(printable(line), paper.width - 8, paper.dots))}")
    if branch.commits > len(lines) > 0:
        paper.line(paper.dim(f"      {paper.dots}and {branch.commits - len(lines)} more"))


def _list(rows: Sequence[str], paper: Paper) -> None:
    for row in rows[:FEW]:
        paper.line(f"    {shorten(printable(row), paper.width - 6, paper.dots)}")
    if len(rows) > FEW:
        paper.line(paper.dim(f"    {paper.dots}and {len(rows) - FEW} more"))


# -- the other commands ----------------------------------------------------------------


def safe_report(rows: List[Tuple[Clone, int]], scan: Scan, paper: Paper) -> None:
    """*rows* has the clones that can go, each with the space that it takes."""
    paper.gap()
    certain = [row for row in rows if not row[0].doubts]
    doubtful = [row for row in rows if row[0].doubts]
    paths = [_place(clone.repo.path) for clone, _ in rows]
    column = min(max(map(len, paths), default=0), paper.width // 2)
    if certain:
        total = size(sum(count for _, count in certain))
        what = "this clone" if len(certain) == 1 else f"these {len(certain)} clones"
        title = f"You could delete {what} and lose nothing. That frees {total}."
        _clones(title, certain, column, paper)
    else:
        paper.line("There is no clone that you can delete without a second thought.")
        paper.gap()
    if doubtful:
        title = "Have a look at the files on the right before you delete these. No remote has them."
        _clones(title, doubtful, column, paper)
    if rows and scan.online:
        paper.line("Each remote was asked just now. It is still there, and so are its branches.")
        paper.gap()
    elif rows:
        paper.line(paper.yellow("Before you delete anything, run this again with --online."))
        paper.line("A remote can be gone, or have lost a branch, since git last looked.")
        paper.gap()
    _problems(scan, paper)
    _landed(scan, paper)
    _not_checked(scan, paper)
    paper.gap()


def _clones(title: str, rows: List[Tuple[Clone, int]], column: int, paper: Paper) -> None:
    paper.line(paper.bold(title))
    paper.gap()
    for clone, count in rows:
        repo = clone.repo
        url = next((address(remote.url) for remote in repo.remotes if remote.off_machine), "")
        notes = paper.dot.join(clone.doubts) if clone.doubts else url
        notes = shorten(printable(notes), paper.width - column - AGE - 16, paper.dots)
        name = f"{shorten_path(_place(repo.path), column, paper.dots):<{column}}"
        rest = f"{paper.dim(f'{age(repo.when):<{AGE}}')}  {notes}"
        paper.line(f"  {size(count):>8}  {paper.cyan(name)}  {rest}")
    paper.gap()


def rescue_report(result: Rescue, scan: Scan, paper: Paper, *, same_disk: bool) -> None:
    folder = _place(result.folder)
    saved = result.saved
    paper.gap()
    if saved:
        paper.line(f"{paper.green(paper.check + ' Saved to')} {paper.bold(folder)}")
        paper.gap()
        repos = [entry for entry in saved if entry.kind == "repo"]
        counts = (
            (sum(entry.commits for entry in repos), "commit"),
            (sum(entry.changed_files for entry in repos), "uncommitted file"),
            (sum(len(entry.stashes) for entry in repos), "stash"),
            (sum(len(entry.files) for entry in repos), "ignored file"),
            (len(saved) - len(repos), "project"),
        )
        parts = [plural(count, noun) for count, noun in counts if count]
        where = plural(len(saved), "folder")
        paper.line(f"{', '.join(parts)} from {where}, in {paper.bold(size(result.size))}")
        paper.line("Every bundle was read back and checked.")
    else:
        paper.line("Nothing was saved.")
    paper.gap()
    _left_out(result, paper)
    for entry in result.failed:
        paper.line(paper.red(f"NOT SAVED: {printable(entry.path)}: {printable(entry.error)}"))
    _problems(scan, paper)
    _landed(scan, paper)
    _unclear(scan, paper)
    _not_checked(scan, paper)
    paper.gap()
    if saved:
        if same_disk:
            for text in (
                "This folder is on the same disk as your code. Copy it to another machine, a USB",
                "drive or the cloud, or it will be lost together with the rest.",
            ):
                paper.line(paper.yellow(text))
        paper.line(f"To get it back: marooned restore {quoted(folder)} ~/restored")
        paper.gap()


def _left_out(result: Rescue, paper: Paper) -> None:
    left_out = [item for entry in result.entries for item in entry.left_out]
    secrets = [path for path, reason in left_out if reason == SECRET]
    others = [f"{path} {reason}" for path, reason in left_out if reason != SECRET]
    if secrets:
        count = plural(len(secrets), "file")
        paper.line(paper.yellow(f"Left out {count} that may hold secrets:"))
        _list(secrets, paper)
        paper.line("Add --secrets to save them too. Then keep the folder private.")
        paper.gap()
    if others:
        paper.line(paper.yellow("Left out:"))
        _list(others, paper)
        paper.gap()


def restore_report(results: List[Restored], paper: Paper) -> None:
    paper.gap()
    if not results:
        paper.line("There is nothing in this folder to restore.")
    for result in results:
        if result.error:
            text = f"NOT RESTORED  {_place(result.path)}: {printable(result.error)}"
            paper.line(paper.red(text))
            continue
        paper.line(f"{paper.green(paper.check)} {_place(result.path)}")
        for note in result.notes:
            paper.line(paper.dim(f"    more of your work is {printable(note)}"))
    paper.gap()


# -- while it works -----------------------------------------------------------------------


class Progress:
    """One line that says what is going on. Silent when nobody is looking."""

    def __init__(self, stream: TextIO = sys.stderr, enabled: bool = True):
        self.stream = stream
        self.enabled = enabled and stream.isatty()
        self.last = 0.0

    def show(self, text: str, now: float) -> None:
        if self.enabled and now - self.last > 0.08:
            self.last = now
            width = shutil.get_terminal_size((80, 24)).columns
            self.stream.write("\r\033[K  " + shorten(printable(text), width - 4))
            self.stream.flush()

    def clear(self) -> None:
        if self.enabled and self.last:
            self.stream.write("\r\033[K")
            self.stream.flush()
