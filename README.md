<h1 align="center">marooned</h1>

<p align="center">
  <b>What would you lose if your laptop died right now?</b><br>
  One command tells you. One more saves it.
</p>

<p align="center">
  <a href="https://github.com/bartlomiejBabij-dev/marooned/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/bartlomiejBabij-dev/marooned/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/bartlomiejBabij-dev/marooned/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/bartlomiejBabij-dev/marooned"></a>
  <img alt="Python 3.9 or newer" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-brightgreen">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

<p align="center">
  <img src="docs/demo.svg" width="857" alt="The report: two repositories without a remote, a project that is not in git, twelve commits that no remote has, eight uncommitted files, two stashes and three ignored files such as .env. Below that, the folders they are in.">
</p>

Git protects what you push. **marooned** finds what is stranded on your machine: forgotten branches,
stashes, worktrees, uncommitted files, `.env` files, and projects that never got a remote. Then it
packs all of it into one small folder for your USB drive or cloud storage.

## Quick start

```bash
pipx install git+https://github.com/bartlomiejBabij-dev/marooned
marooned
marooned rescue ~/Dropbox
```

The second line tells you what you would lose. After the third, you would not. If you use
[uv](https://docs.astral.sh/uv/), install it with
`uv tool install git+https://github.com/bartlomiejBabij-dev/marooned`.

Rather not install anything? It is also a single file:

```bash
curl -LO https://github.com/bartlomiejBabij-dev/marooned/releases/latest/download/marooned.pyz
python3 marooned.pyz
```

It needs Python 3.9 and git 2.26 or newer. No packages, no account, no configuration.

## The problem

A disk fails, a bag gets stolen, somebody cleans up the wrong folder. "It is all on GitHub anyway",
you think. And then you remember:

- the branch that you did not push, because it was not ready yet
- two stashes, one of them from last year
- the worktree that a coding agent left behind, with seven commits in it
- `.env.local`, which took an afternoon to get right
- the script that the whole team uses, in a folder that was never a git repository

`git status` looks at one branch of one repository, and it does not mention stashes, other worktrees
or ignored files unless you ask. `marooned` walks through your whole home folder and has one
question about everything it finds: **does any other machine have this?**

The first thing it found outside of its own tests was itself: 50 files that were not in git yet.

## Why this tool?

- **It looks at everything.** Every branch, stash, worktree and detached HEAD of every repository,
  files that git ignores, and projects that are not in git at all.
- **It does not cry wolf.** To git, a squash-merged branch looks unpushed forever. `marooned`
  compares the content and leaves it out. Dependencies, caches and build output do not count either.
- **It ends with a rescue, not with homework.** Everything goes into ordinary git bundles. Each one
  is read back and checked, and a README next to them explains how to restore them with nothing
  but git.
- **It also tells you what you can delete.** `marooned safe` lists the clones that are only a copy
  of their remote, and how much space you get back.
- **It is careful with your code.** It only reads your repositories. It stays offline unless you add
  `--online`, never runs hooks or filters that a repository brings along, and leaves secrets out of
  a rescue unless you add `--secrets`.
- **It is small and fast.** One file, written with nothing but the Python standard library. 300
  clones take about 6 seconds.

Run it before you wipe, sell or return a machine, before you reinstall your system, when the disk is
full, or just before you go on holiday.

## Usage

### What would I lose?

`marooned` looks in your home folder, `marooned ~/work` looks somewhere else. Point it at a single
repository, or add `--details`, to see every branch, file and stash:

```console
$ marooned ~/work/api

  If this machine died right now, you would lose:

       11  commits on 2 branches that no remote has
        2  stashes, the oldest from 2 years ago
        1  ignored file that only you have: .env.local

  ~/work/api  github.com/acme/api
    11 commits that no remote has
      agent/queue  7 commits, 5 days ago, in ~/worktrees/queue
        2b4125f Step 7 of agent/queue
        ae9ce84 Step 6 of agent/queue
        26a5854 Step 5 of agent/queue
        6c8cb80 Step 4 of agent/queue
        b99ac06 Step 3 of agent/queue
        …and 2 more
      fix/login  4 commits, yesterday
        d86fc8a Step 4 of fix/login
        151d535 Step 3 of fix/login
        f78b1e5 Step 2 of fix/login
        bd4f75a Step 1 of fix/login
    1 ignored file that only you have
      .env.local
    2 stashes
      5 weeks ago: On main: half of the new parser
      2 years ago: On main: Try a connection pool
    Not counted, because it has landed already
      audit-log is on origin/main
      oauth is on origin/main
      …
```

Without `--online` the answer is based on what git last fetched. With it, `marooned` asks every
remote whether it still has your branches.

### Save it

```console
$ marooned rescue ~/Dropbox

  ✓ Saved to ~/Dropbox/marooned-laptop-2026-12-26-1055

  272 commits, 8 uncommitted files, 2 stashes, 1 project from 5 folders, in 79.0 kB
  Every bundle was read back and checked.

  Left out 3 files that may hold secrets:
      ~/code/invoice-bot/.env
      ~/work/api/.env.local
      ~/work/infra/prod.tfvars
  Add --secrets to save them too. Then keep the folder private.

  To get it back: marooned restore ~/Dropbox/marooned-laptop-2026-12-26-1055 ~/restored
```

Only what the remotes lack is saved, so it stays small. Add `--full` to save the whole history, for
example when you are about to lose access to the remote.

### Get it back

```console
$ marooned restore ~/Dropbox/marooned-laptop-2026-12-26-1055 ~/restored

  ✓ ~/restored/code/invoice-bot
  ✓ ~/restored/code/price-scraper
  ✓ ~/restored/code/thesis
  ✓ ~/restored/work/api
  ✓ ~/restored/work/web
```

Branches are branches again, stashes are stashes, and uncommitted changes are uncommitted. Files
that are there already are never overwritten.

### Which clones can I delete?

```console
$ marooned safe

  You could delete these 8 clones and lose nothing. That frees 147 MB.

     46.2 MB  ~/src/vite           10 months ago   github.com/vitejs/vite
     38.2 MB  ~/work/storybook     6 months ago    github.com/acme/storybook
     27.2 MB  ~/work/landing-page  14 months ago   github.com/acme/landing-page
     14.2 MB  ~/work/sdk-js        2 months ago    github.com/acme/sdk-js
      9.2 MB  ~/src/flask          18 months ago   github.com/pallets/flask
      6.2 MB  ~/src/fzf            2 years ago     github.com/junegunn/fzf
      3.2 MB  ~/work/docs          2 weeks ago     github.com/acme/docs
      2.2 MB  ~/work/cli           6 days ago      github.com/acme/cli

  Have a look at the files on the right before you delete these. No remote has them.

      6.4 MB  ~/work/churn-model   8 months ago    data/ · notes.md

  Before you delete anything, run this again with --online.
  A remote can be gone, or have lost a branch, since git last looked.
```

`marooned` never deletes anything itself.

### In a script

The exit code is 0 when there is nothing to lose, 1 when there is something, and 2 when something
went wrong or could not be checked.

```bash
# Before you wipe a machine
marooned --quiet --online && echo "Nothing in here is the last copy."

# Folders with unsaved work
marooned --json | jq -r '.repos[] | select(.at_risk) | .path'
```

## How it decides

| You would lose it | You would not |
| --- | --- |
| Commits that no remote has, on any branch, worktree or detached HEAD | Branches that landed as a squash or rebase merge |
| Repositories without a remote, or with one that is a folder on the same disk | Remotes on a USB drive or a network share, and folders that Dropbox and the like copy |
| Changed and new files, even if `--skip-worktree` hides them from `git status` | `.DS_Store`, `*.swp` and other leftovers |
| Ignored files that nobody can create again: `.env`, `*.pem`, `*.tfvars`, `*.sqlite` and more | `node_modules`, `.venv`, `target`, caches, logs |
| Folders with source code that are not in git | Programs and other people's code that you unpacked in `Downloads` |

Whatever is not counted for a less obvious reason is mentioned below the report, so nothing is
skipped in silence. [How it works](docs/how-it-works.md) has the details, including how it treats
repositories that you do not trust.

## Limits

- It looks for code. Your photos, your documents and `~/.ssh` need a backup of their own.
- It does not know about backups that you have already, such as Time Machine.
- Commits that only the reflog remembers are not counted. git deletes those itself after a while.
- `--online` checks that a remote still has your branches, not that nobody rewrote them. Run
  `git fetch` first if you want to be sure.
- A rescue brings back your files, but not which of the changes were staged, and not your hooks or
  other settings in `.git`.
- It was written and tested on Linux. The tests also run on macOS and Windows for every change, but
  Windows support is new. Please [report](https://github.com/bartlomiejBabij-dev/marooned/issues)
  what does not work.

## Settings

There are none that you need. If you want some, they live in your git configuration:

| Command | What it does |
| --- | --- |
| `git config --global --add marooned.root ~/code` | looks here instead of in your home folder |
| `git config --global --add marooned.exclude '~/tmp/*'` | never looks here |
| `git config marooned.ignore true` | skips the repository you are in |

`marooned --help` lists all the options.

## Contributing

The best thing you can send is a wrong answer: something that `marooned` missed, or counted although
it was safe. [Open an issue](https://github.com/bartlomiejBabij-dev/marooned/issues/new/choose) and
describe it in a sentence or two.

Want to change the code? Every file and folder name that `marooned` knows is a word in
[`names.py`](src/marooned/names.py), which makes adding one a five-minute contribution. There is
nothing to install, and the tests take half a minute:

```bash
git clone https://github.com/bartlomiejBabij-dev/marooned && cd marooned
python3 -m unittest
```

[CONTRIBUTING.md](CONTRIBUTING.md) explains the rest.

If `marooned` found something that you would have missed, a star helps other people find it too.

## License

[MIT](LICENSE)
