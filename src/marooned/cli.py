"""The command line: arguments in, exit code out."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

from marooned import __version__, render
from marooned.git import GitError, check_version, run
from marooned.model import Scan
from marooned.names import is_synced
from marooned.rescue import Options, RescueError, rescue
from marooned.restore import restore
from marooned.safe import Clone, deletable, disk_usage
from marooned.scan import scan
from marooned.text import address, plural, quoted, short_path

NOTHING_AT_RISK, AT_RISK, ERROR, INTERRUPTED = 0, 1, 2, 130

DESCRIPTION = "Find the work that exists only on this machine, and rescue it."
USAGE = """marooned [PATH ...]                what would you lose if this machine died?
       marooned safe [PATH ...]           which clones can you delete and lose nothing?
       marooned rescue DEST [PATH ...]    copy everything at risk into one folder
       marooned restore FOLDER INTO       bring a rescued folder back to life"""
EPILOG = """PATH is your home folder unless you say otherwise. Nothing is ever changed or
deleted, and nothing goes over the network unless you use --online.

exit codes: 0 nothing to lose, 1 something to lose, 2 error or not everything checked

settings, all optional, live in your git configuration:
  git config --global --add marooned.root ~/code         look here instead of in ~
  git config --global --add marooned.exclude '~/tmp/*'   never look here
  git config marooned.ignore true                        skip this repository"""


class UsageError(Exception):
    """The arguments make no sense. The message says why."""


def _parser(command: str) -> argparse.ArgumentParser:
    usages = {
        "scan": USAGE,
        "safe": "marooned safe [PATH ...] [--online]",
        "rescue": "marooned rescue DEST [PATH ...] [--secrets] [--full]",
        "restore": "marooned restore FOLDER INTO",
    }
    parser = argparse.ArgumentParser(
        prog="marooned",
        usage=usages[command],
        description=DESCRIPTION,
        epilog=EPILOG if command == "scan" else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    add = parser.add_argument
    if command == "rescue":
        add("destination", metavar="DEST", help="folder to save to")
    if command == "restore":
        add("folder", metavar="FOLDER", help="what marooned rescue made")
        add("into", metavar="INTO", help="where to put everything, such as ~/restored")
    else:
        add("paths", metavar="PATH", nargs="*", help="where to look")
        add("--online", action="store_true", help="ask the remotes what they really have")
        add("--hidden", action="store_true", help="look into hidden folders too")
        skip = "skip folders with this name or path (can be repeated)"
        add("--exclude", metavar="GLOB", action="append", default=[], help=skip)
    if command == "rescue":
        add("--secrets", action="store_true", help="also save .env files, keys and the like")
        add("--full", action="store_true", help="save the whole history, not just what is missing")
        size = "leave out bigger files (default: 100)"
        add("--max-size", metavar="MB", type=_megabytes, default=100, help=size)
    if command == "scan":
        add("-a", "--all", action="store_true", help="show every repository")
        add("-v", "--details", action="store_true", help="show every branch, file and stash")
        add("-q", "--quiet", action="store_true", help="one line, or nothing if all is well")
    if command in ("scan", "safe"):
        add("--json", action="store_true", help="print the result for a program")
    add("--no-color", action="store_true", help="plain text")
    add("--version", action="version", version=f"marooned {__version__}")
    return parser


def _megabytes(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError("must be a whole number of megabytes, at least 1")
    return value


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32" and sys.stderr.isatty():
        os.system("")  # makes an older console understand color codes
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a strange file name must not stop us
    commands = {"scan": _scan, "safe": _safe, "rescue": _rescue, "restore": _restore}
    command = args.pop(0) if args and args[0] in commands else "scan"
    options = _parser(command).parse_args(args)
    try:
        check_version()
        code = commands[command](options)
        sys.stdout.flush()
        return code
    except BrokenPipeError:  # the reader, such as `head`, has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return ERROR
    except (UsageError, RescueError, GitError, OSError) as error:
        print(f"marooned: {error}", file=sys.stderr)
        return ERROR
    except KeyboardInterrupt:
        print("\nmarooned: stopped", file=sys.stderr)
        return INTERRUPTED


def _paper(options: argparse.Namespace) -> render.Paper:
    return render.Paper(sys.stdout, color=False if options.no_color else None)


def _settings(key: str) -> List[str]:
    """Values of a setting in the global git configuration."""
    out = run(["config", "--global", "--get-all", "-z", key], ok=(0, 1, 128))
    return [value for value in os.fsdecode(out).split("\0") if value]


def _folder(path: str) -> str:
    full = os.path.abspath(os.path.expanduser(path))
    if not os.path.exists(full):
        raise UsageError(f"no such folder: {path}")
    if not os.path.isdir(full):
        raise UsageError(f"not a folder: {path}")
    return full


def _look(options: argparse.Namespace) -> Scan:
    """Run the scan that all commands but restore start with."""
    roots = [_folder(path) for path in options.paths or _settings("marooned.root") or ["~"]]
    progress = render.Progress()

    def show(count: int, path: str) -> None:
        text = f"{count} repositories so far, looking in {short_path(path)}"
        progress.show(text, time.monotonic())

    try:
        return scan(
            list(dict.fromkeys(roots)),
            online=options.online,
            hidden=options.hidden,
            exclude=[*_settings("marooned.exclude"), *options.exclude],
            progress=show,
        )
    finally:
        progress.clear()


def _same_again(options: argparse.Namespace) -> str:
    """What to add to the next command, so that it looks at the same things as this one."""
    words = [*options.paths]
    words += [f"--{name}" for name in ("online", "hidden") if getattr(options, name)]
    for pattern in options.exclude:
        words += ["--exclude", pattern]
    return "".join(" " + quoted(word) for word in words)


def _scan(options: argparse.Namespace) -> int:
    result = _look(options)
    unchecked = sum(repo.unchecked for repo in result.repos)
    if options.json:
        print(json.dumps(_as_json(result), indent=2))
    elif options.quiet:
        line = render.one_line(result)
        if line:
            print(line)
        if unchecked:  # a script must not take silence for an answer
            where = plural(unchecked, "repository")
            print(f"marooned: could not check {where}, see marooned without -q", file=sys.stderr)
    else:
        single = bool(options.paths) and len(result.repos) + len(result.projects) == 1
        render.report(
            result,
            _paper(options),
            everything=options.all,
            details=options.details or single,
            again=_same_again(options),
        )
    if result.at_risk:
        return AT_RISK
    return ERROR if unchecked else NOTHING_AT_RISK


def _safe(options: argparse.Namespace) -> int:
    result = _look(options)
    progress = render.Progress()
    rows: List[Tuple[Clone, int]] = []
    for clone in deletable(result):
        progress.show(f"measuring {short_path(clone.repo.path)}", time.monotonic())
        rows.append((clone, disk_usage(clone.repo.path)))
    progress.clear()
    rows.sort(key=lambda row: -row[1])
    if options.json:
        items = [
            {"path": repo.path, "bytes": count, "last_used": repo.when, "doubts": doubts}
            for (repo, doubts), count in rows
        ]
        print(json.dumps({"online": result.online, "clones": items}, indent=2))
    else:
        render.safe_report(rows, result, _paper(options))
    return 0


def _rescue(options: argparse.Namespace) -> int:
    destination = os.path.abspath(os.path.expanduser(options.destination))
    parent = os.path.dirname(destination)
    if not os.path.isdir(parent):
        raise UsageError(f"no such folder: {parent}")
    # Without the client that syncs it, a folder called Dropbox is just a folder.
    synced = is_synced(destination) and (os.path.isdir(destination) or is_synced(parent))
    found = _look(options)
    paper = _paper(options)
    if not found.at_risk:
        render.report(found, paper)
        return ERROR if any(repo.unchecked for repo in found.repos) else 0
    progress = render.Progress()
    chosen = Options(options.secrets, options.full, options.max_size * 1_000_000)

    def show(path: str) -> None:
        progress.show(f"saving {path}", time.monotonic())

    try:
        result = rescue(found, destination, chosen, show)
    finally:
        progress.clear()
    same_disk = not synced and _same_disk(result.folder, found.roots)
    render.rescue_report(result, found, paper, same_disk=same_disk)
    return 1 if result.failed or any(repo.unchecked for repo in found.repos) else 0


def _same_disk(folder: str, roots: List[str]) -> bool:
    disk = os.stat(folder).st_dev
    return any(os.stat(root).st_dev == disk for root in roots)


def _restore(options: argparse.Namespace) -> int:
    folder = _folder(options.folder)
    into = os.path.abspath(os.path.expanduser(options.into))
    progress = render.Progress()

    def show(path: str) -> None:
        progress.show(f"restoring {path}", time.monotonic())

    try:
        results = restore(folder, into, show)
    finally:
        progress.clear()
    render.restore_report(results, _paper(options))
    return 1 if any(result.error for result in results) else 0


def _as_json(result: Scan) -> Dict[str, Any]:
    """The --json format. Fields may be added, but not renamed or removed."""
    clones = {clone.repo.path: clone.doubts for clone in deletable(result)}
    repos = []
    for repo in result.repos:
        item = asdict(repo)
        item["remotes"] = [{**asdict(r), "url": address(r.url)} for r in repo.remotes]
        for internal in ("base", "base_remote", "borrows"):
            del item[internal]
        item["at_risk"] = repo.at_risk
        item["safe_to_delete"] = clones.get(repo.path) == []
        repos.append(item)
    return {
        "marooned": __version__,
        "online": result.online,
        "roots": result.roots,
        "at_risk": result.at_risk,
        "bytes": result.size,
        "repos": repos,
        "projects": [asdict(project) for project in result.projects],
        "skipped_synced": result.synced,
        "unreadable": result.unreadable,
        "seconds": round(result.seconds, 3),
    }
