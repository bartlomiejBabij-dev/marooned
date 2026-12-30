"""Remotes: which of them are really somewhere else, and what they have."""

from __future__ import annotations

import os
import re
import shlex
import threading
from typing import Dict, List, NamedTuple, Optional
from urllib.parse import urlsplit

from marooned.git import Config, Git, GitError
from marooned.model import Remote
from marooned.names import is_synced

ONLINE_TIMEOUT = 25
_SLOTS = threading.BoundedSemaphore(8)  # servers turn down too many connections at once

_THIS_MACHINE = frozenset({"", "localhost", "127.0.0.1", "::1"})
_SCP_STYLE = re.compile(r"(?:[^/\\@]+@)?(\[[^\]]+\]|[^/\\:@]+):")
# Where the system mounts USB drives and network shares.
_EXTERNAL = ("/Volumes/", "/media/", "/run/media/")
_SHARE = re.compile(r"nfs\d?|cifs|smb\w*|davfs|afs|ceph|glusterfs|fuse\.(sshfs|rclone|s3fs)")
# "ssh -i ~/.ssh/work_key" in a repository is common and harmless. Options such as
# -F or -o ProxyCommand are not: they can start any program.
_PLAIN_SSH = re.compile(
    r"ssh(\s+-[1246AaCTqv]+|\s+-[ipl]\s+[\w./~@%:\\-]+|\s+-o\s*IdentitiesOnly=yes)*\s*"
)
_GONE = re.compile(
    r"repository not found"
    r"|repository .* not found"
    r"|repository does not exist"
    r"|project you were looking for could not be found"
    r"|does not appear to be a git repository",
    re.IGNORECASE,
)


def is_off_machine(url: str) -> bool:
    """False when *url* is a folder on this computer: pushing there saves nothing."""
    if "://" in url and "::" not in url.split("://", 1)[0]:
        try:
            parts = urlsplit(url)
            host = (parts.netloc if parts.scheme == "file" else parts.hostname) or ""
        except ValueError:
            return False
        if parts.scheme == "file" and host in _THIS_MACHINE:
            return _is_copied_elsewhere(parts.path)
        return host not in _THIS_MACHINE
    slashed = url.replace("\\", "/")
    if slashed.startswith("//"):  # a network share, unless it is WSL on this machine
        return not slashed.lower().startswith(("//wsl$", "//wsl.localhost"))
    if re.match(r"\w+::", url):  # a remote helper, such as codecommit::eu-west-1://repo
        return True
    match = _SCP_STYLE.match(url)
    if match and len(match.group(1)) > 1:  # one letter is a Windows drive: C:\code
        return match.group(1).strip("[]") not in _THIS_MACHINE
    return _is_copied_elsewhere(url)


def _is_copied_elsewhere(path: str) -> bool:
    """Is this local folder on another disk, on a server, or in the folder of a sync client?"""
    path = os.path.expanduser(path)
    return path.startswith(_EXTERNAL) or is_synced(path) or on_network_share(path)


def on_network_share(path: str, mounts: str = "/proc/self/mounts") -> bool:
    """Is *path* on a mounted NFS, SMB or sshfs share? Only Linux can tell."""
    try:
        with open(mounts, encoding="utf-8", errors="replace") as file:
            table = [line.split(" ")[1:3] for line in file]
    except OSError:
        return False
    around = [("", "")]
    for place, kind in table:
        place = place.replace("\\040", " ").rstrip("/") + "/"
        if (path + "/").startswith(place):
            around.append((place, kind))
    return bool(_SHARE.fullmatch(max(around, key=lambda mount: len(mount[0]))[1]))


def without_password(url: str) -> str:
    """https://user:token@host/x becomes https://host/x. An ssh address has no password."""
    return re.sub(r"^(https?://)[^/]*@", r"\1", url, flags=re.IGNORECASE)


def read_remotes(config: Config) -> List[Remote]:
    remotes: Dict[str, Remote] = {}
    for name, url in config.sections("remote.", ".url"):
        remote = remotes.setdefault(name, Remote(name, url, is_off_machine(url)))
        if is_off_machine(url) and not remote.off_machine:
            remote.url, remote.off_machine = url, True
    return list(remotes.values())


class Refspec(NamedTuple):
    source: str
    target: str
    glob: bool

    def name_on_remote(self, ref: str) -> Optional[str]:
        """Where on the remote our local *ref* came from, or None if it did not."""
        if not self.glob:
            return self.source if ref == self.target else None
        if ref.startswith(self.target):
            return self.source + ref[len(self.target) :]
        return None


def read_refspecs(config: Config, remote: str) -> List[Refspec]:
    specs = []
    for text in config.get_all(f"remote.{remote}.fetch"):
        source, _, target = text.lstrip("+").partition(":")
        if text.startswith("^") or not target:
            continue
        if source.endswith("*") and target.endswith("*"):
            specs.append(Refspec(source[:-1], target[:-1], True))
        else:
            specs.append(Refspec(source, target, False))
    return specs


def _quiet_ssh(config: Config) -> str:
    """An ssh command that fails instead of asking for a passphrase or a host key."""
    command = os.environ.get("GIT_SSH_COMMAND") or config.get("core.sshcommand") or "ssh"
    try:
        words = shlex.split(command)
    except ValueError:
        words = []
    if not words or os.path.basename(words[0]).lower() not in ("ssh", "ssh.exe"):
        return command
    return command + " -o BatchMode=yes -o ConnectTimeout=10"


def ask(git: Git, config: Config, remote: Remote) -> Optional[Dict[str, str]]:
    """What *remote* has right now, as {ref: commit}, or None if it did not answer.

    Marks the remote as gone or unreachable. Never asks for a password.
    """
    own_ssh = config.own("core.sshcommand")
    if config.runs_programs_online() or (own_ssh and not _PLAIN_SSH.fullmatch(own_ssh)):
        remote.unreachable = "not asked, because this repository runs a program to connect"
        return None
    env = {"GIT_ASKPASS": "", "GCM_INTERACTIVE": "never"}
    if "GIT_SSH" not in os.environ:
        env["GIT_SSH_COMMAND"] = _quiet_ssh(config)
    args = ("ls-remote", "--heads", "--tags", "--", remote.name)
    try:
        with _SLOTS:
            lines = git.lines(*args, env=env, timeout=ONLINE_TIMEOUT, network=True)
    except GitError as error:
        if _GONE.search(error.details):
            remote.gone = True
        else:
            remote.unreachable = str(error)
        return None
    answer = {}
    for line in lines:
        sha, _, ref = line.partition("\t")
        if ref:
            answer[ref] = sha
    return answer
