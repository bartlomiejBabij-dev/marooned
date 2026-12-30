# How it works

`marooned` walks through your folders, opens every git repository that it comes across, and asks git
what is in there. It has no database and keeps no state: every run starts from scratch.

## What counts as "somewhere else"?

For each repository, `marooned` collects the commits that a remote on another machine is known to
have:

- **Remote-tracking branches.** The fetch settings of each remote say which local names mirror its
  branches: `refs/remotes/origin/*` in an ordinary clone, `refs/heads/*` in a mirror.
- **What the last fetch brought**, including pull requests that you checked out with
  `gh pr checkout` or `git fetch origin pull/7/head:name`, and what `git maintenance` fetched ahead
  of time.
- **With `--online`, what `git ls-remote` answers right now.** A branch that is gone from the remote
  no longer counts.

Everything that can be reached from those commits is safe. Everything else that a branch, a worktree
or a detached HEAD points to exists only here.

Two things look like evidence, but are not:

- **Tags.** git does not record whether a tag came from the remote or from you. Without `--online`
  such tags are mentioned below the report, but not counted.
- **Remotes on the same disk.** Pushing to `../api-copy` saves nothing. `marooned` follows such a
  remote and asks what *its* remotes have. Folders on USB drives (`/Volumes`, `/media`,
  `/run/media`), on network shares, and in the folder of a sync client do count as somewhere else.

## Squash and rebase merges

"Squash and merge" puts your changes on the main branch as a new commit, so the commits of your
branch are on no remote at all. After a hundred pull requests, a report that lists all of those
would be useless. A branch has landed if one of these is true for a main branch of a remote:

1. Merging the branch would change nothing (`git merge-tree`, needs git 2.38).
2. Each of its commits has a twin on main that makes the same change (`git rev-list --cherry-pick`).
3. One commit on main makes the same change as the whole branch (`git patch-id`).

If none of them is certain, the branch counts as lost. A false alarm costs you a minute, the other
mistake costs you your work.

## Files

- **Changed and new files** come from `git status`. Files that were hidden from it with
  `git update-index --skip-worktree` or `--assume-unchanged` are checked separately.
- **Ignored files** fall into three groups. Those that nobody can create again, such as `.env` or
  `*.pem`, are counted. Dependencies, caches and build output are not mentioned. Everything else
  "may be yours": the report mentions it in one line, and `marooned safe` shows it next to the
  clone.
- **Folders that are not in git** count as a project if they have a file such as `package.json`,
  `pyproject.toml` or `Makefile`, and at least one source file. Next to one of your repositories, a
  source file is enough.

All of these names are in [`names.py`](../src/marooned/names.py).

## Where it looks

In your home folder, unless you name another one. It skips

- `node_modules`, `.venv` and other folders that a tool can create again,
- hidden folders, apart from a few that people keep repositories in, such as `.config` and
  `.dotfiles`,
- `Library`, `AppData`, `Applications`, and the folders for music, pictures and videos,
- the folders of sync clients, such as `~/Dropbox` or `~/OneDrive`.

In `Downloads` it only looks for git repositories. Worktrees are found wherever they are, because
git knows about them. To look into a folder that is normally skipped, name it: `marooned ~/.agents`.
`--hidden` includes all hidden folders.

## What is in a rescue?

```
marooned-laptop-2026-12-26-1055/
├── README.md         how to get everything back with nothing but git
├── manifest.json     the same, for marooned restore
├── api/
│   ├── repo.bundle   commits, stashes and uncommitted changes
│   ├── files/        ignored files such as .env, with --secrets
│   └── lfs/          the content of Git LFS files
└── price-scraper/
    └── repo.bundle   a project that was not in git, as one commit
```

- A bundle has only the commits that the remote lacks. It needs that remote to be restored. With
  `--full` it stands on its own. A repository without a remote is always saved completely.
- Uncommitted changes are saved as a commit on top of your branch, made in a temporary repository.
  `marooned restore` turns it back into changes. What was staged comes back as not staged.
- Changes and detached commits from additional worktrees come back as branches called `rescued/...`.
- Files over 100 MB are left out unless you raise `--max-size`. The report lists everything that was
  left out, and so does the README in the folder.
- Every bundle is read back before the rescue is called a success. The folder has the suffix
  `.partial` until everything is in it.

## Repositories that you do not trust

A git repository can carry settings that make git run a program. `marooned` opens every repository
on your disk, including the ones that you downloaded once and never looked at, so it is careful:

- Hooks, file system monitors, pagers, and filters and merge drivers that a repository defines for
  itself are switched off. Filters from your own configuration, such as Git LFS, keep working.
- git may not use the network at all, unless you add `--online`. A repository that brings its own
  program to connect with is not asked even then.
- New objects are written to a temporary folder, never to your repository. The one trace that can
  stay behind is a newer date on object files that were there already.
- File names, branch names and commit messages lose their control characters before they are
  printed.

The tests in [`test_security.py`](../tests/test_security.py) set traps for each of these.

## What it cannot know

- **History that only the reflog remembers.** After `git reset --hard` the old commits still exist
  for a while, but nothing points to them any more. They are not counted.
- **Rewritten branches.** If somebody force-pushed a branch and dropped your commits, `--online`
  sees that the branch exists, not that your commits are gone. After `git fetch`, `marooned` sees it
  too.
- **Other backups.** Time Machine, a server that copies your home folder at night, or iCloud syncing
  your Desktop and Documents: `marooned` does not notice them, and reports more than you would lose.
- **Clones that borrow objects.** `git clone --shared` makes a repository that breaks when you
  delete the original. `marooned safe` never lists the original, provided that it looked at both of
  them.
