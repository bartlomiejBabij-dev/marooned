"""Build a made-up home folder and run marooned in it.

    python3 scripts/demo.py                      look at the report
    python3 scripts/demo.py rescue '~/Dropbox'   run any other command there
    python3 scripts/demo.py --svg docs/demo.svg  draw the picture in the README

The picture is made from real output, so it cannot promise what the program does not do.
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import tempfile
import time

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOUR, DAY = 3600, 86400
NOW = int(time.time())


class Home:
    def __init__(self, base: str):
        self.path = os.path.join(base, "home")
        self.server = os.path.join(base, "server")
        os.makedirs(self.path)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_"))}
        self.env.update(HOME=self.path, USERPROFILE=self.path, GIT_CONFIG_NOSYSTEM="1")
        self.write(
            ".gitconfig",
            "[user]\n\tname = Ada\n\temail = ada@example.com\n"
            f'[url "{self.server.replace(os.sep, "/")}/"]\n\tinsteadOf = https://github.com/\n',
        )

    def write(self, name: str, text: str = "x\n", when: int = 0) -> None:
        path = os.path.join(self.path, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        if when:
            os.utime(path, (when, when))

    def git(self, folder: str, *args: str, when: int = NOW, stdin: str = "") -> str:
        stamp = f"@{when} +0000"
        env = {**self.env, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
        done = subprocess.run(  # with bytes, because on Windows a text would get \r\n for every \n
            ["git", "-C", os.path.join(self.path, folder), *args],
            env=env, input=stdin.encode(), stdout=subprocess.PIPE, check=True,
        )  # fmt: skip
        return done.stdout.decode().strip()

    def commits(self, folder: str, count: int, when: int, branch: str = "main") -> None:
        """*count* commits, the last of them at *when*. Fast, because it is one git call."""
        have = self.git(folder, "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")
        stream = []
        for number in range(count):
            text = f"{branch} {number}\n"
            message = f"Step {number + 1} of {branch}"
            stream += [
                f"commit refs/heads/{branch}",
                f"committer Ada <ada@example.com> {when - (count - number - 1) * 7 * HOUR} +0000",
                f"data {len(message)}",
                message,
            ]
            if number == 0 and have:
                stream.append(f"from {have}")
            name = f"src/{branch.replace('/', '_')}_{number % 9}.py"
            stream += [f"M 100644 inline {name}", f"data {len(text)}", text]
        self.git(folder, "fast-import", "--quiet", stdin="\n".join(stream) + "\n")

    def init(self, folder: str) -> None:
        os.makedirs(os.path.join(self.path, folder))
        self.git(folder, "init", "--quiet")
        self.git(folder, "symbolic-ref", "HEAD", "refs/heads/main")

    def clone(self, folder: str, address: str, when: int, megabytes: int = 0) -> None:
        """A clone that was last used at *when*, with some node_modules in it."""
        bare = os.path.join(self.server, address + ".git")
        os.makedirs(bare)
        self.git(".", "init", "--quiet", "--bare", bare)
        self.init(folder)
        self.git(folder, "remote", "add", "origin", f"https://github.com/{address}.git")
        self.write(f"{folder}/.gitignore", ".env*\n*.tfvars\nnode_modules/\ndata/\nnotes.md\n")
        self.git(folder, "add", ".")
        self.git(folder, "commit", "--quiet", "-m", "Start", when=when)
        self.git(folder, "push", "--quiet", "--set-upstream", "origin", "main")
        if megabytes:
            self.write(f"{folder}/node_modules/bundle.js", "x" * megabytes * 1_000_000)
        os.utime(os.path.join(self.path, folder, ".git", "logs", "HEAD"), (when, when))

    def landed(self, folder: str, name: str, when: int) -> None:
        """A branch that was merged with the "Squash and merge" button."""
        self.git(folder, "switch", "--quiet", "--create", name)
        for step in ("one", "two"):
            self.write(f"{folder}/{name}.py", f"{step}\n")
            self.git(folder, "add", ".")
            self.git(folder, "commit", "--quiet", "-m", f"{name} {step}", when=when)
        self.git(folder, "switch", "--quiet", "main")
        self.git(folder, "merge", "--quiet", "--squash", name)
        self.git(folder, "commit", "--quiet", "-m", f"{name} (#1)", when=when)
        self.git(folder, "push", "--quiet")


def furnish(home: Home) -> None:
    home.init("code/invoice-bot")
    home.commits("code/invoice-bot", 48, NOW - 3 * DAY)
    home.git("code/invoice-bot", "reset", "--quiet", "--hard")
    home.write("code/invoice-bot/.gitignore", ".env\n", NOW - 3 * DAY)
    home.write("code/invoice-bot/.env", "KEY=1\n", NOW - 3 * DAY)
    home.write("code/invoice-bot/src/main_1.py", "edited\n", NOW - 3 * DAY)

    home.init("code/thesis")
    home.commits("code/thesis", 212, NOW - 740 * DAY)
    home.git("code/thesis", "reset", "--quiet", "--hard")

    for number in range(14):
        home.write(f"code/price-scraper/scrape_{number}.py", "print()\n", NOW - 240 * DAY)
    home.write("code/price-scraper/requirements.txt", "httpx\n", NOW - 240 * DAY)

    home.clone("work/api", "acme/api", NOW - 90 * DAY)
    for name in ("oauth", "rate-limits", "retries", "webhooks", "audit-log"):
        home.landed("work/api", name, NOW - 30 * DAY)
    home.git("work/api", "branch", "fix/login")
    home.commits("work/api", 4, NOW - 26 * HOUR, "fix/login")
    home.git("work/api", "branch", "agent/queue")
    home.commits("work/api", 7, NOW - 5 * DAY, "agent/queue")
    worktree = os.path.join(home.path, "worktrees", "queue")
    home.git("work/api", "worktree", "add", "--quiet", worktree, "agent/queue")
    for text, days in (("Try a connection pool", 800), ("half of the new parser", 40)):
        home.write("work/api/.gitignore", f"{text}\n.env*\n")
        home.git("work/api", "stash", "push", "--quiet", "-m", text, when=NOW - days * DAY)
    home.write("work/api/.env.local", "TOKEN=1\n", NOW - 26 * HOUR)

    home.clone("work/web", "acme/web", NOW - 60 * DAY)
    for name in ("dark-mode", "checkout", "search"):
        home.landed("work/web", name, NOW - 20 * DAY)
    home.commits("work/web", 1, NOW - 15 * DAY)
    home.git("work/web", "reset", "--quiet", "--hard")
    for number in range(6):
        home.write(f"work/web/pages/new_{number}.tsx", "x\n", NOW - 15 * DAY)
        home.git("work/web", "add", "--intent-to-add", ".")

    home.clone("work/infra", "acme/infra", NOW - 200 * DAY)
    home.write("work/infra/prod.tfvars", "password = 1\n", NOW - 100 * DAY)

    # Clones that nobody would miss, and one that deserves a second look.
    for folder, address, days, megabytes in (
        ("src/vite", "vitejs/vite", 310, 46),
        ("work/storybook", "acme/storybook", 190, 38),
        ("work/landing-page", "acme/landing-page", 420, 27),
        ("work/sdk-js", "acme/sdk-js", 75, 14),
        ("src/flask", "pallets/flask", 540, 9),
        ("src/fzf", "junegunn/fzf", 800, 6),
        ("work/docs", "acme/docs", 20, 3),
        ("work/cli", "acme/cli", 6, 2),
    ):
        home.clone(folder, address, NOW - days * DAY, megabytes)
    home.clone("work/churn-model", "acme/churn-model", NOW - 260 * DAY, 1)
    home.write("work/churn-model/data/survey.csv", "1,2\n" * 1_300_000)
    home.write("work/churn-model/notes.md", "What we learned\n")
    os.makedirs(os.path.join(home.path, "Dropbox"))


# -- drawing -----------------------------------------------------------------------------

STYLES = {
    "1": "font-weight:700", "2": "fill:#8b949e", "31": "fill:#ff7b72", "32": "fill:#7ee787",
    "33": "fill:#e3b341", "36": "fill:#79c0ff",
}  # fmt: skip
CHAR, LINE, PAD = 8.43, 20, 24


def to_svg(command: str, output: str) -> str:
    """Terminal output as an SVG picture, with a window around it."""
    lines = [f"\033[32m$\033[0m \033[1m{command}\033[0m", *output.rstrip("\n").split("\n")]
    plain = [re.sub(r"\033\[[\d;]*m", "", line) for line in lines]
    width = round(max(len(line) for line in plain) * CHAR + 2 * PAD)
    height = len(lines) * LINE + 2 * PAD + 28
    body = []
    for number, line in enumerate(lines):
        y = 28 + PAD + number * LINE + 14
        column = 0
        style = ""
        for part in re.split(r"(\033\[[\d;]*m)", line):
            code = re.fullmatch(r"\033\[([\d;]*)m", part)
            if code:
                style = ";".join(STYLES[c] for c in code.group(1).split(";") if c in STYLES)
                continue
            for piece in re.finditer(r"\S+(?: \S+)*", part):
                x = PAD + (column + piece.start()) * CHAR
                length = len(piece.group()) * CHAR
                body.append(
                    f'<text x="{x:.1f}" y="{y}" textLength="{length:.1f}" style="{style}">'
                    f"{html.escape(piece.group())}</text>"
                )
            column += len(part)
    dots = "".join(
        f'<circle cx="{PAD + index * 20}" cy="22" r="6" fill="{color}"/>'
        for index, color in enumerate(("#ff5f56", "#ffbd2e", "#27c93f"))
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}">'
        f"<title>{html.escape(command)}</title>"
        f'<rect width="{width}" height="{height}" rx="10" fill="#0d1117"/>{dots}'
        "<g font-family=\"ui-monospace,SFMono-Regular,Menlo,Consolas,'DejaVu Sans Mono',monospace\""
        ' font-size="14" fill="#e6edf3" xml:space="preserve">' + "".join(body) + "</g></svg>\n"
    )


def main() -> int:
    args = sys.argv[1:]
    picture = args.pop(1) if args[:1] == ["--svg"] and len(args) > 1 else ""
    args = [arg for arg in args if arg != "--svg"]
    with tempfile.TemporaryDirectory(prefix="marooned-demo-") as base:
        home = Home(os.path.realpath(base))
        furnish(home)
        env = {**home.env, "PYTHONPATH": os.path.join(TOP, "src")}
        if picture:
            env.update(FORCE_COLOR="1", COLUMNS="104", PYTHONIOENCODING="utf-8")
        done = subprocess.run(
            [sys.executable, "-m", "marooned", *args], env=env, cwd=home.path,
            encoding="utf-8", stdout=subprocess.PIPE if picture else None,
        )  # fmt: skip
        if picture:
            with open(picture, "w", encoding="utf-8", newline="") as file:
                file.write(to_svg(" ".join(["marooned", *args]), done.stdout))
            print(f"wrote {picture}")
            return 0
        return done.returncode


if __name__ == "__main__":
    sys.exit(main())
