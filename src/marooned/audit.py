"""What in this repository exists only on this machine?

One call to :func:`audit` answers that for one repository, including all its branches,
stashes and worktrees. It only reads.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from marooned import landed
from marooned.git import Config, Git, GitError
from marooned.model import (
    BACKED_UP,
    LOCAL_REMOTE,
    NEVER_PUSHED,
    NO_REMOTE,
    REMOTE_GONE,
    UNKNOWN,
    Branch,
    Checkout,
    Remote,
    Repo,
    Stash,
)
from marooned.names import is_harmless, is_litter, is_precious
from marooned.remotes import Refspec, ask, is_off_machine, read_refspecs, read_remotes

_NO_COMMIT = re.compile(r"0*")
_FETCHED = re.compile(r"([0-9a-f]+)\t(?:not-for-merge)?\t(?:(?:(branch|tag) )?'([^']+)' of )?(.+)")
# The reflog of a branch made by "gh pr checkout" or "git fetch origin pull/7/head:name".
_PULL_REQUEST = re.compile(
    r"fetch (?:-\S+ )*(\S+) (?:-\S+ )*"
    r"\+?(?:refs/)?(?:pull|merge-requests|pull-requests|changes)/\S+:.*"
)
_BUSY = {
    "rebase-merge": "rebase",
    "rebase-apply": "rebase",
    "MERGE_HEAD": "merge",
    "CHERRY_PICK_HEAD": "cherry-pick",
    "REVERT_HEAD": "revert",
    "BISECT_LOG": "bisect",
}


class Ref(NamedTuple):
    name: str
    sha: str
    commit: str  # differs from sha for an annotated tag
    upstream: str
    when: int
    symref: str


def _read(path: str) -> str:
    try:
        with open(path, "rb") as file:
            return os.fsdecode(file.read())
    except OSError:
        return ""


def is_repo(folder: str) -> bool:
    """Is there a ``.git`` in *folder* that git would accept?"""
    git_dir = os.path.join(folder, ".git")
    return os.path.isfile(git_dir) or os.path.isfile(os.path.join(git_dir, "HEAD"))


def locate(folder: str) -> Tuple[str, str]:
    """The git folder of the checkout in *folder*, and the one it shares with its worktrees."""
    git_dir = os.path.join(folder, ".git")
    if os.path.isfile(git_dir):  # a linked worktree or a submodule
        target = _read(git_dir).partition("gitdir:")[2].strip()
        git_dir = os.path.join(folder, target)
    elif not os.path.isdir(git_dir):  # a bare repository
        git_dir = folder
    shared = _read(os.path.join(git_dir, "commondir")).strip()
    common = os.path.join(git_dir, shared) if shared else git_dir
    return os.path.realpath(git_dir), os.path.realpath(common)


def audit(folder: str, *, online: bool = False) -> Repo:
    """Inspect the repository that *folder* is a checkout of. Never raises GitError."""
    git_dir, common = locate(folder)
    if git_dir == common:
        path = folder
    elif os.path.basename(common) in (".git", ".bare"):  # *folder* is a linked worktree
        path = os.path.dirname(common)
    else:
        path = common
    repo = Repo(path=path, git_dir=common)
    try:
        _Audit(repo, folder, online).run()
    except GitError as error:
        repo.errors.append(str(error))
    except Exception as error:  # one strange repository must not stop the whole scan
        repo.errors.append(f"unexpected problem, please report it: {error!r}")
    return repo


class _Audit:
    def __init__(self, repo: Repo, folder: str, online: bool):
        self.repo = repo
        self.folder = folder
        self.online = online
        self.common = repo.git_dir
        self.objects = os.path.join(self.common, "objects")
        self.bare = os.path.realpath(folder) == self.common
        self.git = Git(self.common if self.bare else folder, bare=self.bare)
        self.config = Config([])
        self.refs: List[Ref] = []
        self.specs: Dict[str, List[Refspec]] = {}
        self.answers: List[Dict[str, str]] = []  # what the remotes said, with --online

    def run(self) -> None:
        self.config = Config.read(self.git)
        if self.config.own("marooned.ignore").lower() in ("true", "yes", "on", "1"):
            self.repo.skip = True
            return
        settings = self.config.disarm()
        self.git = Git(self.git.path, bare=self.bare, settings=settings)
        self.repo.remotes = read_remotes(self.config)
        self.repo.borrows = self.alternates()
        self.refs = self.read_refs()
        self.repo.checkouts = self.read_checkouts()
        known = self.known_elsewhere()
        self.find_commits(known)
        self.find_other_refs(known)
        self.find_stashes()
        for checkout in self.repo.checkouts:
            if os.path.isdir(checkout.path):
                self.find_files(checkout, Git(checkout.path, settings=settings))
        self.measure(known)

    # -- reading the repository ------------------------------------------------

    def alternates(self) -> List[str]:
        """Repositories that this one needs, because it was cloned with --shared."""
        lines = _read(os.path.join(self.objects, "info", "alternates")).split("\n")
        folders = [line for line in lines if line and not line.startswith("#")]
        return [os.path.realpath(os.path.join(self.objects, folder)) for folder in folders]

    def read_refs(self) -> List[Ref]:
        fields = ("refname", "objectname", "*objectname", "upstream", "creatordate:unix", "symref")
        form = "%00".join(f"%({field})" for field in fields)
        refs = []
        for line in self.git.lines("for-each-ref", f"--format={form}"):
            name, sha, peeled, upstream, when, symref = line.split("\0")
            refs.append(Ref(name, sha, peeled or sha, upstream, int(when or 0), symref))
        return refs

    def branches(self) -> List[Ref]:
        return [ref for ref in self.refs if ref.name.startswith("refs/heads/") and not ref.symref]

    def tags(self) -> List[Ref]:
        return [ref for ref in self.refs if ref.name.startswith("refs/tags/")]

    def read_checkouts(self) -> List[Checkout]:
        """The main working folder and every folder added with ``git worktree add``."""
        checkouts = []
        blocks = os.fsdecode(self.git("worktree", "list", "--porcelain")).split("\n\n")
        for number, block in enumerate(blocks):
            fields = dict(line.partition(" ")[::2] for line in block.split("\n"))
            if "worktree" not in fields or "bare" in fields:
                continue
            main = number == 0
            path = self.main_folder() if main else os.path.normpath(fields["worktree"])
            head = fields.get("HEAD", "")
            branch = fields.get("branch", "")
            checkouts.append(
                Checkout(
                    path=path,
                    head="" if _NO_COMMIT.fullmatch(head) else head,
                    branch=branch[len("refs/heads/") :] if branch else "",
                    main=main,
                )
            )
        return checkouts

    def main_folder(self) -> str:
        """git reports the wrong path for the main checkout of a submodule, so work it out."""
        if locate(self.folder)[0] == self.common:
            return self.folder
        if os.path.basename(self.common) == ".git":
            return os.path.dirname(self.common)
        elsewhere = self.config.own("core.worktree")
        if elsewhere:
            return os.path.normpath(os.path.join(self.common, elsewhere))
        return self.folder

    # -- what do other machines have? -------------------------------------------

    def known_elsewhere(self) -> List[str]:
        """Commits that a remote on another machine has, as far as git knows.

        Everything reachable from these is safe. With --online, each remote is asked
        whether it still has the branch.
        """
        known: Set[str] = set()  # commits that our own refs point to, so we have them
        hearsay: Set[str] = set()  # commits that we may or may not have
        for remote in self.repo.remotes:
            self.specs[remote.name] = read_refspecs(self.config, remote.name)
            if not remote.off_machine:
                hearsay |= self.known_through(remote)
                continue
            answer = ask(self.git, self.config, remote) if self.online else None
            if remote.gone:
                continue
            for ref in self.refs:
                source = self.name_on_remote(remote, ref)
                if source and (answer is None or self.still_there(source, answer)):
                    known.add(ref.sha)
            if answer is not None:
                hearsay.update(answer.values())
                self.answers.append(answer)
        elsewhere = [remote for remote in self.repo.remotes if remote.off_machine]
        if elsewhere and not any(remote.gone for remote in elsewhere):
            hearsay.update(self.fetched())
            if any(ref.sha not in known for ref in self.branches()):
                hearsay.update(self.pull_requests({remote.name for remote in elsewhere}))
            hearsay.update(_read(os.path.join(self.common, "shallow")).split())
            # "git maintenance" fetches ahead of time, to a place of its own.
            known |= {ref.sha for ref in self.refs if ref.name.startswith("refs/prefetch/")}
            if not self.branches():  # a clone of a single tag: nobody ever committed here
                hearsay.update(ref.sha for ref in self.tags())
        known |= self.present(hearsay - known)
        self.repo.standing = self.judge(elsewhere, known)
        return sorted(known)

    def present(self, commits: Set[str]) -> Set[str]:
        """Those of *commits* that are in this repository."""
        if not commits:
            return set()
        lines = self.git.lines("cat-file", "--batch-check", stdin=_revisions(commits))
        return {line.split(" ")[0] for line in lines if line.split(" ")[1] in ("commit", "tag")}

    def judge(self, elsewhere: List[Remote], known: Set[str]) -> str:
        if known:
            return BACKED_UP
        if not self.repo.remotes:
            return NO_REMOTE
        if not elsewhere:
            return LOCAL_REMOTE
        if all(remote.gone for remote in elsewhere):
            return REMOTE_GONE
        return UNKNOWN if self.bare else NEVER_PUSHED

    def name_on_remote(self, remote: Remote, ref: Ref) -> Optional[str]:
        if ref.symref or ref.name.startswith("refs/tags/"):  # yours and theirs look the same
            return None
        for spec in self.specs[remote.name]:
            name = spec.name_on_remote(ref.name)
            if name:
                return name
        return None

    @staticmethod
    def still_there(name: str, answer: Dict[str, str]) -> bool:
        # Only branches and tags were asked for. Other refs keep the benefit of the doubt.
        return name in answer or not name.startswith(("refs/heads/", "refs/tags/"))

    def fetched(self) -> Iterable[str]:
        """Commits that came from another machine in the most recent fetch, such as a tag."""
        for line in _read(os.path.join(self.common, "FETCH_HEAD")).splitlines():
            match = _FETCHED.fullmatch(line)
            if not match or not is_off_machine(match.group(4)):
                continue
            kind, name = match.group(2), match.group(3)
            ref = {"branch": f"refs/heads/{name}", "tag": f"refs/tags/{name}"}.get(kind or "", "")
            if not self.answers or not ref or any(ref in answer for answer in self.answers):
                yield match.group(1)

    def pull_requests(self, elsewhere: Set[str]) -> Iterable[str]:
        """Commits of pull requests that you checked out to have a look at."""
        try:
            lines = self.git.lines("log", "--walk-reflogs", "--branches", "--format=%H %gs")
        except GitError:  # then your branches get no benefit of the doubt
            return
        for line in lines:
            sha, _, message = line.partition(" ")
            match = _PULL_REQUEST.fullmatch(message)
            if match and (match.group(1) in elsewhere or is_off_machine(match.group(1))):
                yield sha

    def known_through(self, remote: Remote, depth: int = 3) -> Set[str]:
        """The remote is a clone on this machine. What does *its* remote have?"""
        url = remote.url[len("file://") :] if remote.url.startswith("file://") else remote.url
        folder = os.path.join(self.repo.path, url)
        if depth == 0 or not os.path.isdir(folder):
            return set()
        try:
            _, common = locate(folder)
            if common == self.common or not os.path.isfile(os.path.join(common, "HEAD")):
                return set()
            other = _Audit(Repo(folder, common), folder, online=False)
            other.config = Config.read(other.git)
            other.refs = other.read_refs()
            known: Set[str] = set()
            for upstream in read_remotes(other.config):
                other.specs[upstream.name] = read_refspecs(other.config, upstream.name)
                if not upstream.off_machine:
                    known |= other.known_through(upstream, depth - 1)
                    continue
                known |= {ref.sha for ref in other.refs if other.name_on_remote(upstream, ref)}
            return known
        except GitError:
            return set()

    # -- commits and stashes -----------------------------------------------------

    def find_commits(self, known: List[str]) -> None:
        repo = self.repo
        tips = {ref.sha for ref in self.branches()}
        tips.update(checkout.head for checkout in repo.checkouts if checkout.head)
        if not tips or repo.standing == UNKNOWN:
            return
        mains = self.mains()
        if mains:
            repo.base, repo.base_remote = mains[0].sha, mains[0].remote
        worktrees = {c.branch: c.path for c in repo.checkouts if c.branch and not c.main}

        if not known:
            everything = ("--exclude=refs/stash", "--all", "--stdin")
            count = self.git.lines("rev-list", "--count", *everything, stdin=_revisions(tips))
            repo.commits = int(count[0])
            repo.branches = [
                Branch(ref.name[len("refs/heads/") :], ref.sha, 0, ref.when)
                for ref in self.branches()
            ]
            for branch in repo.branches:
                branch.worktree = worktrees.get(branch.name, "")
            return

        graph = self.graph(tips, known)
        if not graph:
            return
        tracking = {ref.name for ref in self.refs}
        found = []
        for ref in self.branches():
            if ref.sha in graph:
                branch = Branch(ref.name[len("refs/heads/") :], ref.sha, 0, ref.when)
                branch.worktree = worktrees.get(branch.name, "")
                branch.upstream_gone = bool(ref.upstream) and ref.upstream not in tracking
                found.append(branch)
        covered = _reachable(graph, [branch.tip for branch in found])
        for checkout in repo.checkouts:
            if checkout.branch or checkout.head not in graph or checkout.head in covered:
                continue
            covered |= _reachable(graph, [checkout.head])
            if not self.is_tagged(checkout.head, known):
                when = int(self.git.lines("log", "-1", "--format=%ct", checkout.head)[0])
                branch = Branch("", checkout.head, 0, when)
                branch.worktree = "" if checkout.main else checkout.path
                found.append(branch)
        for branch in found:
            branch.commits = len(_reachable(graph, [branch.tip]))
            branch.landed_on = landed.where(self.git, self.objects, branch.tip, mains)
        repo.landed = [branch for branch in found if branch.landed_on]
        repo.branches = [branch for branch in found if not branch.landed_on]
        repo.commits = len(_reachable(graph, [branch.tip for branch in repo.branches]))

    def graph(self, tips: Iterable[str], known: Iterable[str]) -> Dict[str, List[str]]:
        """Every commit that no remote has, with its parents."""
        tips = set(tips).difference(known)
        if not tips:  # true for most clones, and starting git takes time
            return {}
        out = self.git.lines("rev-list", "--parents", "--stdin", stdin=_revisions(tips, known))
        return {line.split(" ", 1)[0]: line.split(" ")[1:] for line in out}

    def is_tagged(self, sha: str, known: List[str]) -> bool:
        """A detached HEAD on a tag is somebody's release, not work you forgot to push."""
        tags = [ref.sha for ref in self.tags()]
        return bool(tags) and not self.graph([sha], [*known, *tags])

    def find_other_refs(self, known: List[str]) -> None:
        """Tags, notes and the like. They can be the last thing that keeps a commit alive.

        git does not record where a tag came from. Only with --online can we tell your
        own from those of other people, so without it they are just listed as unclear.
        """
        repo = self.repo
        if not known:  # then find_commits has counted everything there is
            return
        others = [
            ref for ref in self.refs
            if not ref.symref and not ref.name.startswith(("refs/heads/", "refs/stash"))
        ]  # fmt: skip
        tips = [branch.tip for branch in repo.branches + repo.landed]
        graph = self.graph({ref.commit for ref in others}, [*known, *tips])
        on_remote = {name for answer in self.answers for name in answer}
        asked = bool(self.answers) and repo.verified
        lost = []
        for ref in others:
            is_tag = ref.name.startswith("refs/tags/")
            if ref.commit in graph and asked and is_tag:
                commits = len(_reachable(graph, [ref.commit]))
                name = ref.name[len("refs/tags/") :]
                lost.append(Branch(name, ref.commit, commits, ref.when, tag=True))
            elif ref.commit in graph or (asked and is_tag and ref.name not in on_remote):
                repo.unclear.append(ref.name)
        repo.branches += lost
        repo.commits += len(_reachable(graph, [branch.tip for branch in lost]))

    def mains(self) -> List[landed.Main]:
        tracking: Dict[str, Dict[str, str]] = {}
        defaults: Dict[str, Optional[str]] = {}
        for remote in self.repo.remotes:
            if not remote.off_machine or remote.gone:
                continue
            branches = tracking.setdefault(remote.name, {})
            for ref in self.refs:
                source = self.name_on_remote(remote, ref)
                if source and source.startswith("refs/heads/"):
                    branches[source[len("refs/heads/") :]] = ref.sha
                elif ref.symref and ref.name == f"refs/remotes/{remote.name}/HEAD":
                    defaults[remote.name] = ref.symref[len(f"refs/remotes/{remote.name}/") :]
        return landed.pick_mains(tracking, defaults)

    def find_stashes(self) -> None:
        if not any(ref.name == "refs/stash" for ref in self.refs):
            return
        out = os.fsdecode(self.git("stash", "list", "-z", "--format=%H%x00%ct%x00%gs"))
        fields = out.split("\0")
        for sha, when, message in zip(fields[0::3], fields[1::3], fields[2::3]):
            self.repo.stashes.append(Stash(sha, message, int(when)))

    # -- files ---------------------------------------------------------------------

    def find_files(self, checkout: Checkout, git: Git) -> None:
        git_dir = locate(checkout.path)[0]
        for marker, name in _BUSY.items():
            if os.path.exists(os.path.join(git_dir, marker)):
                checkout.busy = name
        options = ["--porcelain=v2", "-z", "--no-renames", "--ignore-submodules=dirty"]
        if self.config.own("status.showuntrackedfiles") == "no":  # usual for dotfiles in ~
            options.append("--untracked-files=no")
        else:
            options += ["--untracked-files=all", "--ignored=matching"]
        try:
            out = git("status", *options)
            checkout.hidden = _hidden_changes(git, git_dir)
        except GitError as error:
            self.repo.errors.append(f"could not check its files: {error}")
            return
        for entry in filter(None, os.fsdecode(out).split("\0")):
            kind, _, rest = entry.partition(" ")
            if kind == "1":
                checkout.changed.append(rest.split(" ", 7)[-1])
            elif kind == "u":
                checkout.changed.append(rest.split(" ", 9)[-1])
            elif rest.endswith("/") and is_repo(os.path.join(checkout.path, rest)):
                checkout.nested.append(rest)  # it gets a report of its own
            elif kind == "?" and not is_litter(rest):
                checkout.untracked.append(rest)
            elif kind == "!" and _has_content(os.path.join(checkout.path, rest)):
                if is_precious(rest):
                    checkout.precious.append(rest)
                elif not is_harmless(rest):
                    checkout.ignored.append(rest)

    # -- how much, and when ----------------------------------------------------------

    def measure(self, known: List[str]) -> None:
        repo = self.repo
        times = [branch.when for branch in repo.branches] + [stash.when for stash in repo.stashes]
        if repo.commits or repo.stashes:
            repo.size = self.size_of_commits(known)
        for checkout in repo.checkouts:
            for entry in (
                *checkout.changed, *checkout.hidden, *checkout.untracked, *checkout.precious
            ):  # fmt: skip
                size, when = _size_and_time(os.path.join(checkout.path, entry))
                repo.size += size
                times.append(when)
        repo.when = max(times, default=0) or self.last_visit()

    def size_of_commits(self, known: List[str]) -> int:
        repo = self.repo
        if repo.alone:
            counts = dict(line.split(": ") for line in self.git.lines("count-objects", "-v"))
            return (int(counts["size"]) + int(counts["size-pack"])) * 1024
        tips = [branch.tip for branch in repo.branches] + [stash.sha for stash in repo.stashes]
        try:
            options = ("--objects", "--disk-usage", "--stdin")
            return int(self.git.lines("rev-list", *options, stdin=_revisions(tips, known))[0])
        except (GitError, ValueError, IndexError):  # needs git 2.31, and is only an estimate
            return 0

    def last_visit(self) -> int:
        """When the repository was last cloned, pulled, committed to or switched."""
        for name in ("logs/HEAD", "HEAD"):
            try:
                return int(os.stat(os.path.join(self.common, name)).st_mtime)
            except OSError:
                continue
        return 0


def _revisions(tips: Iterable[str], without: Iterable[str] = ()) -> bytes:
    lines = [*tips, *("^" + sha for sha in without)]
    return "".join(line + "\n" for line in lines).encode()


def _reachable(graph: Dict[str, List[str]], tips: Iterable[str]) -> Set[str]:
    seen: Set[str] = set()
    todo = [tip for tip in tips if tip in graph]
    while todo:
        sha = todo.pop()
        if sha not in seen:
            seen.add(sha)
            todo += [parent for parent in graph[sha] if parent in graph]
    return seen


def copy_index(git_dir: str, target: str) -> None:
    """Copy the index of a checkout, including the parts it can be split into."""
    for name in os.listdir(git_dir):
        if name == "index" or name.startswith("sharedindex."):
            shutil.copyfile(os.path.join(git_dir, name), os.path.join(target, name))


def show_hidden(git: Git, names: List[str], env: Dict[str, str]) -> None:
    """Remove the marks that make git overlook changes to *names*, in the index in *env*."""
    stdin = b"".join(os.fsencode(name) + b"\0" for name in names)
    for flag in ("--no-skip-worktree", "--no-assume-unchanged"):
        git("update-index", flag, "-z", "--stdin", stdin=stdin, env=env)


def _hidden_changes(git: Git, git_dir: str) -> List[str]:
    """Changed files that ``git status`` does not mention, because it was told not to.

    ``git update-index --skip-worktree`` and ``--assume-unchanged`` are popular ways to
    keep a local edit out of sight. Nobody else has that edit either.
    """
    entries = os.fsdecode(git("ls-files", "-v", "-z")).split("\0")
    names = [entry[2:] for entry in entries if entry[:1] == "S" or entry[:1].islower()]
    names = [name for name in names if os.path.lexists(os.path.join(git.path, name))]
    if not names:
        return []
    with tempfile.TemporaryDirectory(prefix="marooned-") as temp:
        copy_index(git_dir, temp)
        env = {"GIT_INDEX_FILE": os.path.join(temp, "index")}
        show_hidden(git, names, env)
        out = git("diff-files", "--name-only", "-z", "--ignore-submodules=dirty", env=env)
    changed = set(os.fsdecode(out).split("\0"))
    return [name for name in names if name in changed]


def _has_content(path: str) -> bool:
    """False for an empty file, and for a folder without any file in it."""
    if os.path.isdir(path):
        return any(names for _, _, names in os.walk(path))
    try:
        return os.path.getsize(path) > 0
    except OSError:  # a link that points nowhere
        return False


def _size_and_time(path: str) -> Tuple[int, int]:
    """Size and last change of a file, or of everything in a folder."""
    try:
        info = os.lstat(path)
    except OSError:
        return 0, 0
    if not os.path.isdir(path) or os.path.islink(path):
        return info.st_size, int(info.st_mtime)
    size = when = 0
    for folder, _, names in os.walk(path):
        for name in names:
            try:
                info = os.lstat(os.path.join(folder, name))
            except OSError:
                continue
            size += info.st_size
            when = max(when, int(info.st_mtime))
    return size, when
