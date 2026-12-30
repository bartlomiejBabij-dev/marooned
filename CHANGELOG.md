# Changelog

Versions follow [semantic versioning](https://semver.org).

## 0.1.0 (2026-12-30)

The first release.

- `marooned` finds everything that exists only on this machine: commits that no remote has, stashes, worktrees, uncommitted files, ignored files such as `.env`, and projects that are not in git.
- `marooned rescue` packs all of it into one folder of ordinary git bundles, and `marooned restore` brings it back.
- `marooned safe` lists the clones that you can delete without losing anything.
- Branches that landed as a squash or rebase merge are recognised and left out.
- `--online` asks the remotes what they have right now.
- `--json`, `--quiet` and exit codes are there for scripts.
