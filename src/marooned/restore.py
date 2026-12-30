"""Bringing a rescue folder back to life."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from typing import Any, Callable, Dict, List

from marooned.git import Git, GitError, run
from marooned.rescue import (
    BUNDLE,
    FORMAT,
    MANIFEST,
    RAW_ATTRIBUTES,
    READ_BUNDLE,
    RescueError,
    Scratch,
)


class Restored:
    """What happened to one entry of the rescue folder."""

    def __init__(self, path: str):
        self.path = path
        self.notes: List[str] = []
        self.error = ""


def read_manifest(folder: str) -> List[Dict[str, Any]]:
    path = os.path.join(folder, MANIFEST)
    try:
        with open(path, encoding="utf-8") as file:
            manifest = json.load(file)
        if manifest["format"] > FORMAT:
            raise RescueError("this rescue was made by a newer marooned, please update")
        return list(manifest["entries"])
    except FileNotFoundError:
        raise RescueError(f"{folder} is not a rescue folder: it has no {MANIFEST}") from None
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RescueError(f"cannot read {path}: {error}") from None


def restore(
    folder: str, into: str, progress: Callable[[str], None] = lambda path: None
) -> List[Restored]:
    """Recreate every rescued repository and project below *into*."""
    results = []
    for entry in read_manifest(folder):
        if not (entry["has_bundle"] or entry["files"] or entry["error"]):
            continue  # everything in it was left out, so there is nothing to restore
        target = os.path.normpath(os.path.join(into, *str(entry["path"]).split("/")))
        result = Restored(target)
        results.append(result)
        progress(target)
        source = os.path.normpath(os.path.join(folder, str(entry["folder"])))
        if not _is_below(target, into) or not _is_below(source, folder):
            result.error = "its path points outside of the folder, so it was left alone"
        elif entry["error"]:
            result.error = f"it was never saved: {entry['error']}"
        elif os.path.exists(target) and os.listdir(target):
            result.error = "there is something here already, so it was left alone"
        else:
            try:
                _restore_one(entry, source, target, result)
            except (GitError, OSError, shutil.Error) as error:
                result.error = str(error)
    return results


def _is_below(path: str, folder: str) -> bool:
    return os.path.normpath(path).startswith(os.path.normpath(folder).rstrip(os.sep) + os.sep)


def _restore_one(entry: Dict[str, Any], source: str, target: str, result: Restored) -> None:
    os.makedirs(target, exist_ok=True)
    bundle = os.path.join(source, BUNDLE)
    if entry["kind"] == "project":
        _restore_project(bundle, target)
    elif entry["has_bundle"]:
        _restore_repo(entry, bundle, target, result)
    elif entry["remotes"]:  # only ignored files were saved, the rest is on the remote
        remote, url = next(iter(entry["remotes"].items()))
        _clone(remote, url, target)
    _copy_files(entry, source, target, result)


def _restore_project(bundle: str, target: str) -> None:
    """Put the files back. The project was not in git, so it does not become a repository."""
    with tempfile.TemporaryDirectory(prefix="marooned-") as temp:
        scratch = Scratch(
            os.path.join(temp, "scratch.git"),
            attributes=RAW_ATTRIBUTES,
            settings=["core.autocrlf=false"],
        )
        spec = "refs/heads/main:refs/heads/main"
        scratch.git("fetch", "--quiet", bundle, spec, env=READ_BUNDLE, timeout=None)
        env = {"GIT_WORK_TREE": target}
        scratch.git("read-tree", "refs/heads/main", env=env)
        scratch.git("checkout-index", "--all", "--force", env=env, timeout=None)


def _clone(remote: str, url: str, target: str) -> None:
    args = ["clone", "--quiet", "--origin", remote, "--", url, target]
    prompts = {"GIT_TERMINAL_PROMPT": "1"}  # someone is waiting for this, so git may ask
    run(args, env=prompts, timeout=None, network=True)


def _restore_repo(entry: Dict[str, Any], bundle: str, target: str, result: Restored) -> None:
    if entry["clone"]:
        _clone(entry["clone"], entry["remotes"][entry["clone"]], target)
    else:
        run(["init", "--quiet", "--", target], env={"GIT_DEFAULT_HASH": entry["object_format"]})
    git = Git(target)
    for name, url in entry["remotes"].items():
        if name != entry["clone"]:
            git("remote", "add", "--", name, url)

    # Not straight into refs/heads, because git refuses to replace the current branch.
    specs = ["+refs/heads/*:refs/marooned/heads/*", "+refs/marooned/*:refs/marooned/*"]
    specs += [f"+refs/{kind}/*:refs/{kind}/*" for kind in ("tags", "remotes", "notes")]
    git("fetch", "--quiet", "--no-tags", bundle, *specs, env=READ_BUNDLE, timeout=None)
    for name in entry["branches"]:
        git("update-ref", f"refs/heads/{name}", f"refs/marooned/heads/{name}")
        git("update-ref", "-d", f"refs/marooned/heads/{name}")
    if entry["has_lfs"]:  # before anything is checked out, because Git LFS looks there first
        store = os.path.join(target, ".git", "lfs", "objects")
        shutil.copytree(os.path.join(os.path.dirname(bundle), "lfs"), store, dirs_exist_ok=True)
    _check_out(git, entry["branch"], entry["head"], entry["clone"])

    for number, ref in enumerate(entry["detached"]):
        if git.lines("rev-parse", ref)[0] != entry["head"]:
            _turn_into_branch(git, ref, f"rescued/detached-{number}", result)
    for stash in reversed(entry["stashes"]):
        git("stash", "store", "-m", stash["message"], stash["ref"])
        git("update-ref", "-d", stash["ref"])
    for change in entry["changes"]:
        if change["main"]:
            _apply_changes(git, change["ref"], change["head"])
        else:
            _turn_into_branch(git, change["ref"], f"rescued/{change['name']}", result)


def _check_out(git: Git, branch: str, head: str, remote: str) -> None:
    if not head:
        if branch:  # there was no commit yet, only a name
            git("symbolic-ref", "HEAD", f"refs/heads/{branch}")
        return
    if not git("rev-parse", "--verify", "--quiet", head + "^{commit}", ok=(0, 1, 128)):
        return  # a branch that had landed already. It was not saved, and nobody needs it.
    if not branch:
        git("checkout", "--quiet", "--force", "--detach", head, timeout=None)
        return
    git("checkout", "--quiet", "--force", "--no-track", "-B", branch, head, timeout=None)
    if remote:
        upstream = f"{remote}/{branch}"
        if git("rev-parse", "--verify", "--quiet", f"refs/remotes/{upstream}", ok=(0, 1)):
            git("branch", "--quiet", f"--set-upstream-to={upstream}", branch)


def _apply_changes(git: Git, ref: str, head: str) -> None:
    """Turn the saved commit back into changes that are not committed."""
    if head:
        git("read-tree", "-m", "-u", "HEAD", ref, timeout=None)
        git("reset", "--quiet", ok=(0, 1))
    else:
        git("read-tree", "-m", "-u", ref, timeout=None)
        git("read-tree", "--empty")
    git("update-ref", "-d", ref)


def _turn_into_branch(git: Git, ref: str, name: str, result: Restored) -> None:
    """A second checkout does not come back by itself, but its work does."""
    git("branch", "--no-track", name, ref)
    git("update-ref", "-d", ref)
    result.notes.append(f"on branch {name}")


def _copy_files(entry: Dict[str, Any], source: str, target: str, result: Restored) -> None:
    for relative in entry["files"]:
        place, _, name = relative[len("files/") :].partition("/")
        origin = os.path.normpath(os.path.join(source, *relative.split("/")))
        goal = os.path.normpath(os.path.join(target, *name.split("/")))
        if not _is_below(origin, source) or not _is_below(goal, target):
            raise OSError(f"{relative} points outside of the folder")
        if place != "main":
            result.notes.append(f"{name} of worktree {place} is still in the rescue folder")
            continue
        os.makedirs(os.path.dirname(goal), exist_ok=True)
        if os.path.isdir(origin):
            shutil.copytree(origin, goal, symlinks=True, dirs_exist_ok=True)
        else:
            shutil.copy2(origin, goal, follow_symlinks=False)
