"""Copying everything that exists only here into one folder.

Each repository becomes an ordinary git bundle, so the result can be restored with
nothing but git. Uncommitted changes and stashes are in there too, as commits.

Your repositories are only read. New objects are written to a scratch repository in the
temporary folder, which borrows the existing ones from yours.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import socket
import stat
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from marooned import __version__
from marooned.audit import copy_index, locate, show_hidden
from marooned.discover import project_files
from marooned.git import Config, Git, GitError, run
from marooned.model import Checkout, Project, Repo, Scan
from marooned.names import is_precious
from marooned.remotes import without_password

FORMAT = 1
BUNDLE = "repo.bundle"
MANIFEST = "manifest.json"
WORKERS = 4

SECRET = "may hold a secret"
TOO_BIG = "is too big"
UNREADABLE = "cannot be read"
BUILT = "looks like build output"

# git treats a bundle as a remote, and git.py does not let it use any unless told to.
READ_BUNDLE = {"GIT_ALLOW_PROTOCOL": "file"}
# Store files byte for byte, whatever .gitattributes says.
RAW_ATTRIBUTES = "* -text -filter -ident -working-tree-encoding"

# How the repository wants its files to be stored. The snapshot has to do the same.
_CONVERSIONS = (
    "core.autocrlf", "core.eol", "core.filemode", "core.symlinks", "core.ignorecase",
    "core.precomposeunicode",
)  # fmt: skip
_ENCRYPTING = re.compile(r"crypt|secret|sops|vault|gpg|pgp", re.IGNORECASE)
_LFS_POINTER = re.compile(rb"^oid sha256:([0-9a-f]{64})$", re.MULTILINE)
_AUTHOR = {
    f"GIT_{role}_{what}": value
    for role in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "marooned"), ("EMAIL", "marooned@localhost"))
}


class RescueError(RuntimeError):
    """The rescue could not start. The message is one line for a person."""


@dataclass
class Options:
    secrets: bool = False
    full: bool = False
    max_size: int = 100_000_000


@dataclass
class Changes:
    """Uncommitted changes of one checkout, saved as a commit on top of its HEAD."""

    ref: str
    name: str
    branch: str
    head: str
    main: bool


@dataclass
class Entry:
    """One repository or project in the rescue folder. Written to manifest.json."""

    folder: str
    path: str
    kind: str = "repo"
    object_format: str = "sha1"
    clone: str = ""  # name of the remote that has the rest of the history
    remotes: Dict[str, str] = field(default_factory=dict)
    branch: str = ""
    head: str = ""
    commits: int = 0
    branches: Dict[str, str] = field(default_factory=dict)
    detached: List[str] = field(default_factory=list)
    stashes: List[Dict[str, str]] = field(default_factory=list)
    changes: List[Changes] = field(default_factory=list)
    changed_files: int = 0
    files: List[str] = field(default_factory=list)
    has_bundle: bool = False
    has_lfs: bool = False
    left_out: List[Tuple[str, str]] = field(default_factory=list)
    error: str = ""

    @property
    def empty(self) -> bool:
        """True when everything in it was left out."""
        return not self.has_bundle and not self.files


@dataclass
class Rescue:
    folder: str
    entries: List[Entry]
    size: int = 0

    @property
    def saved(self) -> List[Entry]:
        return [entry for entry in self.entries if not entry.error and not entry.empty]

    @property
    def failed(self) -> List[Entry]:
        return [entry for entry in self.entries if entry.error]


class Scratch:
    """A temporary repository that can use the objects of another one."""

    def __init__(
        self,
        folder: str,
        *,
        attributes: str,
        objects: str = "",
        form: str = "sha1",
        settings: Sequence[str] = (),
    ):
        # Variables rather than options, because an old git does not mind what it does not know.
        env = {"GIT_DEFAULT_HASH": form, "GIT_DEFAULT_REF_FORMAT": "files"}
        run(["init", "--quiet", "--bare", "--template=", "--", folder], env=env)
        self.folder = folder
        self.git = Git(folder, bare=True, settings=settings)
        info = os.path.join(folder, "info")
        os.makedirs(info, exist_ok=True)
        with open(os.path.join(info, "attributes"), "w", encoding="utf-8") as file:
            file.write(attributes + "\n")
        if objects:
            os.makedirs(os.path.join(folder, "objects", "info"), exist_ok=True)
            with open(os.path.join(folder, "objects", "info", "alternates"), "wb") as file:
                file.write(os.fsencode(objects.replace(os.sep, "/")) + b"\n")

    def snapshot(
        self, folder: str, names: List[str], parent: str, message: str, hidden: Sequence[str] = ()
    ) -> str:
        """Commit *names* as they are in *folder* right now. Returns the new commit."""
        env = {**_AUTHOR, "GIT_WORK_TREE": folder}
        if hidden:
            show_hidden(self.git, list(hidden), env)
        stdin = b"".join(os.fsencode(name) + b"\0" for name in names)
        options = ("--add", "--remove", "--replace", "-z", "--stdin")
        self.git("update-index", *options, stdin=stdin, env=env, timeout=None)
        # A partial clone lacks files that did not change, and that is fine.
        tree = self.git.lines("write-tree", "--missing-ok", env=env)[0]
        parents = ["-p", parent] if parent else []
        return self.git.lines("commit-tree", tree, *parents, "-m", message, env=env)[0]

    def bundle(self, path: str, refs: Dict[str, str], base: str) -> None:
        """Write *refs* to a bundle and make sure that it can be read back."""
        # All in one file, because a folder of them cannot hold both "Fix" and "fix" on
        # macOS or Windows.
        lines = [os.fsencode(f"{sha} {ref}\n") for ref, sha in sorted(refs.items())]
        with open(os.path.join(self.folder, "packed-refs"), "wb") as file:
            file.writelines(lines)
        without = ["--not", base] if base else []
        self.git("bundle", "create", "--quiet", path, "--all", *without, timeout=None)
        written = {line.split(" ", 1)[1] for line in self.git.lines("bundle", "list-heads", path)}
        missing = set(refs) - written
        if missing:
            raise GitError(f"the bundle is incomplete, it lacks {sorted(missing)[0]}")
        if base:
            self.git("bundle", "unbundle", path, timeout=None)
        else:  # it has to stand on its own, so clone it
            copy = os.path.join(self.folder, "check.git")
            args = ["clone", "--quiet", "--mirror", "--", path, copy]
            run(args, env=READ_BUNDLE, timeout=None)


def rescue(
    scan: Scan,
    destination: str,
    options: Optional[Options] = None,
    progress: Callable[[str], None] = lambda path: None,
) -> Rescue:
    """Copy everything at risk in *scan* to a new folder inside *destination*."""
    options = options or Options()
    folder = _new_folder(destination)
    partial = folder + ".partial"  # so that half a rescue is never mistaken for a whole one

    def save(job: Tuple[Entry, Union[Repo, Project]]) -> Entry:
        entry, source = job
        progress(entry.path)
        target = os.path.join(partial, entry.folder)
        os.makedirs(target)
        try:
            _Saver(entry, target, options).save(source)
        except (GitError, OSError, shutil.Error) as error:
            entry.error = str(error)
        if entry.empty:
            shutil.rmtree(target)
        return entry

    try:
        os.makedirs(partial, mode=0o700)
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            entries = list(pool.map(save, _name_entries([*scan.risky, *scan.projects])))
        _write_manifest(partial, entries)
        with open(os.path.join(partial, "README.md"), "w", encoding="utf-8") as file:
            file.write(_instructions(entries))
        os.rename(partial, folder)
    except OSError as error:
        shutil.rmtree(partial, ignore_errors=True)
        raise RescueError(f"cannot write to {destination}: {error.strerror or error}") from None
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return Rescue(folder, entries, _folder_size(folder))


class _Saver:
    def __init__(self, entry: Entry, target: str, options: Options):
        self.entry = entry
        self.target = target
        self.options = options

    def save(self, source: Union[Repo, Project]) -> None:
        # Building and checking a bundle takes room. /tmp can be too small for that.
        roomy = shutil.disk_usage(tempfile.gettempdir()).free > 3 * source.size
        place = None if roomy else self.target
        with tempfile.TemporaryDirectory(prefix="marooned-", dir=place) as temp:
            scratch = os.path.join(temp, "scratch.git")
            if isinstance(source, Repo):
                self.save_repo(source, scratch)
            else:
                self.save_project(source, scratch)

    def leave_out(self, path: str, reason: str) -> None:
        self.entry.left_out.append((_tilde(path), reason))

    def save_project(self, project: Project, scratch_folder: str) -> None:
        """A folder that is not in git becomes a repository with one commit."""
        entry = self.entry
        entry.kind, entry.branch = "project", "main"
        # Without conversions, so that every file comes back byte for byte.
        scratch = Scratch(
            scratch_folder, attributes=RAW_ATTRIBUTES, settings=["core.autocrlf=false"]
        )
        built: List[str] = []
        names = [
            os.path.relpath(path, project.path).replace(os.sep, "/")
            for path in project_files(project.path, built)
        ]
        names = self.pick(project.path, names, untracked=True)
        for path in built:
            self.leave_out(path, BUILT)
        if not names:
            return
        entry.changed_files = len(names)
        message = f"Files of {entry.path}, which was not in git"
        entry.head = scratch.snapshot(project.path, names, "", message)
        entry.branches = {"main": entry.head}
        scratch.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.bundle(scratch, {"refs/heads/main": entry.head}, base="")

    def save_repo(self, repo: Repo, scratch_folder: str) -> None:
        entry = self.entry
        git = Git(repo.git_dir, bare=True)
        entry.object_format = git.lines("rev-parse", "--show-object-format")[0]
        entry.commits = repo.commits
        remotes = [remote for remote in repo.remotes if remote.off_machine and not remote.gone]
        entry.remotes = {remote.name: remote.url for remote in remotes}
        if not self.options.secrets:
            entry.remotes = {name: without_password(url) for name, url in entry.remotes.items()}
            if any(entry.remotes[remote.name] != remote.url for remote in remotes):
                self.leave_out(os.path.join(repo.git_dir, "config"), SECRET)
        config = Config.read(git)
        scratch = Scratch(
            scratch_folder,
            attributes="* -filter",  # save what is on disk, not a Git LFS pointer
            objects=os.path.join(repo.git_dir, "objects"),
            form=entry.object_format,
            settings=[f"{key}={config.own(key)}" for key in _CONVERSIONS if config.own(key)],
        )
        shallow = os.path.join(repo.git_dir, "shallow")
        if os.path.exists(shallow):
            shutil.copyfile(shallow, os.path.join(scratch_folder, "shallow"))

        refs = self.collect_refs(repo, git)
        for number, checkout in enumerate(repo.checkouts):
            if checkout.main:
                entry.branch, entry.head = checkout.branch, checkout.head
            if checkout.changes:
                self.save_changes(scratch, checkout, number, refs)
            self.copy_precious(checkout)
        if not refs:
            return
        base = "" if self.options.full or repo.alone else repo.base
        entry.clone = repo.base_remote if base else ""
        if f"refs/heads/{entry.branch}" in refs:
            scratch.git("symbolic-ref", "HEAD", f"refs/heads/{entry.branch}")
        self.bundle(scratch, refs, base)
        store = os.path.join(repo.git_dir, config.own("lfs.storage") or "lfs", "objects")
        if os.path.isdir(store):
            self.copy_lfs(scratch, store, base)

    def bundle(self, scratch: Scratch, refs: Dict[str, str], base: str) -> None:
        scratch.bundle(os.path.join(self.target, BUNDLE), refs, base)
        self.entry.has_bundle = True

    def collect_refs(self, repo: Repo, git: Git) -> Dict[str, str]:
        """Names in the bundle, and the commits they point to."""
        entry = self.entry
        refs: Dict[str, str] = {}
        if repo.alone:  # nobody else has any of it, so take everything
            for line in git.lines("for-each-ref", "--format=%(objectname) %(refname) %(symref)"):
                sha, name, symref = line.split(" ", 2)
                if name != "refs/stash" and not symref:
                    refs[name] = sha
        for branch in repo.branches:
            if branch.name and not branch.tag:
                refs[f"refs/heads/{branch.name}"] = branch.tip
            refs.update(_tags_on(git, branch.tip, repo.base))
        entry.branches = {
            name[len("refs/heads/") :]: sha
            for name, sha in refs.items()
            if name.startswith("refs/heads/")
        }
        loose = [branch.tip for branch in repo.branches if not branch.name]
        if repo.alone:
            loose += [c.head for c in repo.checkouts if c.head and not c.branch]
        for number, sha in enumerate(dict.fromkeys(loose)):
            entry.detached.append(f"refs/marooned/detached/{number}")
            refs[entry.detached[-1]] = sha
        for number, stash in enumerate(repo.stashes):
            ref = f"refs/marooned/stash/{number}"
            entry.stashes.append({"ref": ref, "message": stash.message})
            refs[ref] = stash.sha
        return refs

    def save_changes(
        self, scratch: Scratch, checkout: Checkout, number: int, refs: Dict[str, str]
    ) -> None:
        copy_index(locate(checkout.path)[0], scratch.folder)
        git = Git(checkout.path)
        names = self.pick(checkout.path, checkout.changed + checkout.hidden, untracked=False)
        names += self.pick(checkout.path, checkout.untracked, untracked=True)
        names = self.without_encrypted(git, names)
        index = os.path.join(scratch.folder, "index")
        if names:
            message = f"Uncommitted changes in {_tilde(checkout.path)}"
            sha = scratch.snapshot(checkout.path, names, checkout.head, message, checkout.hidden)
            ref = f"refs/marooned/changes/{number}"
            refs[ref] = sha
            self.entry.changed_files += len(names)
            name = f"changes-{number}-{_plain(os.path.basename(checkout.path))}"
            self.entry.changes.append(
                Changes(ref, name, checkout.branch, checkout.head, checkout.main)
            )
        if os.path.exists(index):
            os.remove(index)

    def pick(self, folder: str, names: Iterable[str], *, untracked: bool) -> List[str]:
        """The files to save. The others are recorded together with the reason."""
        chosen = []
        for name in names:
            path = os.path.join(folder, name)
            reason = ""
            try:
                info = os.lstat(path)
            except OSError:
                chosen.append(name)  # deleted, and that is a change too
                continue
            if stat.S_ISREG(info.st_mode):
                if untracked and is_precious(name) and not self.options.secrets:
                    reason = SECRET
                elif info.st_size > self.options.max_size:
                    reason = TOO_BIG
                elif not os.access(path, os.R_OK):
                    reason = UNREADABLE
            elif not (stat.S_ISLNK(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                reason = "is not a regular file"
            if reason:
                self.leave_out(path, reason)
            else:
                chosen.append(name)
        return chosen

    def without_encrypted(self, git: Git, names: List[str]) -> List[str]:
        """git-crypt and the like keep files readable on disk and encrypted in git.

        We save files as they are on disk, so these are secrets.
        """
        filters = [name for name, _ in Config.read(git).sections("filter.", ".clean")]
        if self.options.secrets or not any(_ENCRYPTING.search(name) for name in filters):
            return names
        stdin = b"".join(os.fsencode(name) + b"\0" for name in names)
        out = os.fsdecode(git("check-attr", "-z", "--stdin", "filter", stdin=stdin)).split("\0")
        encrypted = {name for name, value in zip(out[0::3], out[2::3]) if _ENCRYPTING.search(value)}
        for name in sorted(encrypted):
            self.leave_out(os.path.join(git.path, name), SECRET)
        return [name for name in names if name not in encrypted]

    def copy_precious(self, checkout: Checkout) -> None:
        """Files that git ignores do not fit in a bundle, so they are copied next to it."""
        for name in checkout.precious:
            source = os.path.join(checkout.path, *name.rstrip("/").split("/"))
            if not self.options.secrets:
                self.leave_out(source, SECRET)
                continue
            size = _folder_size(source) if os.path.isdir(source) else os.path.getsize(source)
            if size > self.options.max_size:
                self.leave_out(source, TOO_BIG)
                continue
            # Worktrees can have a file of the same name, so each checkout gets a folder.
            place = "main" if checkout.main else _plain(os.path.basename(checkout.path))
            relative = "/".join(["files", place, name.rstrip("/")])
            target = os.path.join(self.target, *relative.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.isdir(source):
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target)
            self.entry.files.append(relative)

    def copy_lfs(self, scratch: Scratch, store: str, base: str) -> None:
        """A bundle has only pointers to Git LFS files. Their content goes next to it."""
        git = scratch.git
        without = ["--not", base] if base else []
        objects = git.lines("rev-list", "--objects", "--all", *without, timeout=None)
        stdin = "".join(line.split(" ", 1)[0] + "\n" for line in objects).encode()
        form = "--batch-check=%(objecttype) %(objectsize) %(objectname)"
        rows = [line.split(" ") for line in git.lines("cat-file", form, stdin=stdin)]
        small = [row[2] + "\n" for row in rows if row[0] == "blob" and int(row[1]) < 1024]
        content = git("cat-file", "--batch", stdin="".join(small).encode())
        for oid in sorted(set(_LFS_POINTER.findall(content))):
            name = oid.decode()
            source = os.path.join(store, name[:2], name[2:4], name)
            if not os.path.isfile(source):
                continue  # not on this machine either
            if os.path.getsize(source) > self.options.max_size:
                self.leave_out(source, TOO_BIG)
                continue
            target = os.path.join(self.target, "lfs", name[:2], name[2:4], name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(source, target)
            self.entry.has_lfs = True


def _tags_on(git: Git, tip: str, base: str) -> Dict[str, str]:
    """Tags on commits that are being rescued, such as a release you did not push yet."""
    form = "--format=%(objectname) %(refname)"
    tags = git.lines("for-each-ref", form, f"--merged={tip}", "refs/tags")
    old = set(git.lines("for-each-ref", form, f"--merged={base}", "refs/tags")) if base else ()
    return {line.split(" ", 1)[1]: line.split(" ", 1)[0] for line in tags if line not in old}


def _plain(name: str) -> str:
    """*name* with only the characters that are fine in a folder and in a branch name."""
    return re.sub(r"\.{2,}", ".", re.sub(r"[^\w.-]+", "-", name)).strip("-.") or "folder"


def _tilde(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home) :] if path.startswith(home + os.sep) else path


def _new_folder(destination: str) -> str:
    if os.path.exists(destination) and not os.path.isdir(destination):
        raise RescueError(f"{destination} is a file, not a folder")
    if not os.path.isdir(os.path.dirname(destination)):
        raise RescueError(f"no such folder: {os.path.dirname(destination)}")
    host = re.sub(r"[^A-Za-z0-9-]+", "-", socket.gethostname().split(".")[0]).strip("-")
    name = f"marooned-{host or 'machine'}-{time.strftime('%Y-%m-%d-%H%M')}"
    folder, number = os.path.join(destination, name), 2
    while os.path.exists(folder) or os.path.exists(folder + ".partial"):
        folder, number = os.path.join(destination, f"{name}-{number}"), number + 1
    return folder


def _name_entries(
    sources: Iterable[Union[Repo, Project]],
) -> List[Tuple[Entry, Union[Repo, Project]]]:
    """Give every source a folder name that is short, readable and used only once."""
    home = os.path.expanduser("~")
    taken = set()
    jobs = []
    # Restoring goes in this order, and an outer folder has to be there before an inner one.
    for source in sorted(sources, key=lambda source: source.path):
        path = source.path
        if path.startswith(home + os.sep):
            path = os.path.relpath(path, home)
        else:  # D:\code becomes D/code
            path = "".join(os.path.splitdrive(path)).replace(":", "" if os.name == "nt" else ":")
        parts = [part for part in path.replace(os.sep, "/").split("/") if part]
        clean = [_plain(part) for part in parts]
        names = ["-".join(clean[-count:]) for count in range(1, len(clean) + 1)] or ["root"]
        names += [f"{names[-1]}-{number}" for number in range(2, 1000)]
        name = next(name for name in names if name.lower() not in taken)
        taken.add(name.lower())
        jobs.append((Entry(folder=name, path="/".join(parts)), source))
    return jobs


def _write_manifest(folder: str, entries: List[Entry]) -> None:
    manifest = {
        "format": FORMAT,
        "marooned": __version__,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": socket.gethostname(),
        "entries": [asdict(entry) for entry in entries],
    }
    with open(os.path.join(folder, MANIFEST), "w", encoding="utf-8") as file:
        json.dump(manifest, file, indent=2, ensure_ascii=True)


def _folder_size(folder: str) -> int:
    return sum(
        os.lstat(os.path.join(path, name)).st_size
        for path, _, names in os.walk(folder)
        for name in names
    )


def _instructions(entries: List[Entry]) -> str:
    """README.md of the rescue folder: how to get everything back with only git."""
    lines = [
        f"# Rescued from {socket.gethostname()} on {time.strftime('%Y-%m-%d')}",
        "",
        "Everything in this folder existed only on that machine. To get it back:",
        "",
        "    marooned restore FOLDER ~/restored",
        "",
        "You do not need marooned for that. Each `repo.bundle` is an ordinary git bundle,",
        "and these commands, started in this folder, do the same by hand.",
        "",
    ]
    for entry in entries:
        lines += [f"## {entry.folder}", "", f"It was in `{entry.path}`.", ""]
        if entry.error:
            lines += [f"**This one could not be saved:** {entry.error}", ""]
        lines += [f"    {command}" for command in _commands(entry)]
        for name in entry.files:
            lines.append(f"    # copy {entry.folder}/{name}")
        lines.append("")
        if entry.left_out:
            lines.append("Not saved:")
            lines += [f"- `{path}` {reason}" for path, reason in entry.left_out]
            lines.append("")
    return "\n".join(lines).encode("utf-8", "replace").decode("utf-8")


def _commands(entry: Entry) -> List[str]:
    """The same steps that restore.py takes, for a person with a terminal."""
    if not entry.has_bundle:
        return []
    bundle = f"{entry.folder}/{BUNDLE}"
    target = shlex.quote(f"restored/{entry.folder}")
    if entry.clone:
        commands = [f"git clone {shlex.quote(entry.remotes[entry.clone])} {target}"]
    elif entry.branches:
        commands = [f"git clone {shlex.quote(bundle)} {target}"]
    else:
        commands = [f"git init {target}"]
    commands.append(f"cd {target}")
    if entry.has_lfs:
        commands.append("mkdir -p .git/lfs/objects")
        commands.append(f"cp -R ../../{shlex.quote(entry.folder)}/lfs/. .git/lfs/objects/")
    if entry.kind == "repo":
        specs = "'+refs/heads/*:refs/remotes/rescued/*' '+refs/marooned/*:refs/marooned/*'"
        commands.append(f"git fetch {shlex.quote('../../' + bundle)} {specs}")
        for name in entry.branches:
            new = f"{shlex.quote(name)} {shlex.quote('rescued/' + name)}"
            commands.append(f"git checkout --no-track -B {new}")
    for ref in entry.detached:
        commands.append(f"git branch rescued/detached-{ref.rsplit('/', 1)[1]} {ref}")
    for stash in reversed(entry.stashes):
        commands.append(f"git stash store -m {shlex.quote(stash['message'])} {stash['ref']}")
    for change in entry.changes:
        if change.main:
            if change.head:
                commands.append(f"git checkout --detach {change.ref}~1")
                if change.branch:
                    commands.append(f"git checkout -B {shlex.quote(change.branch)}")
                commands.append(f"git cherry-pick --no-commit {change.ref}")
            else:
                commands.append(f"git checkout {change.ref} -- .")
        else:
            commands.append(f"git branch rescued/{change.name} {change.ref}")
    commands.append("cd ../..")
    return commands
