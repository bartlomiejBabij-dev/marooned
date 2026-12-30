# Contributing

Thank you for having a look! There are three good ways to help, from quick to slow.

## Send a wrong answer

`marooned` lives and dies by its judgement. If it missed something, or counted something that was
safe, [open an issue](https://github.com/bartlomiejBabij-dev/marooned/issues/new/choose). One
sentence about what it was and where git keeps it is often enough.

## Add a name

Every file and folder name that `marooned` knows is a word in
[`src/marooned/names.py`](src/marooned/names.py). Does your favourite tool fill a folder that nobody
needs to save? Add it to `JUNK`. Does it keep a secret in a file that git ignores? Add that to
`PRECIOUS`. Then add the same word to a list in [`tests/test_names.py`](tests/test_names.py), and
you are done.

## Change the code

There is nothing to install. You need Python 3.9 or newer, and git.

| Command | What it does |
| --- | --- |
| `python3 -m unittest` | runs all tests, in half a minute |
| `python3 -m unittest tests.test_audit` | runs one file of them |
| `make demo` | shows the report for a made-up home folder |
| `make lint` | checks style and types, needs [uv](https://docs.astral.sh/uv/) |

| File | What it does |
| --- | --- |
| `discover.py` | walks the disk and finds repositories and projects |
| `audit.py` | works out what exists only here, for one repository |
| `remotes.py` | knows which remotes are somewhere else, and asks them |
| `landed.py` | recognises squash and rebase merges |
| `safe.py` | picks the clones that can be deleted |
| `rescue.py`, `restore.py` | save everything, and bring it back |
| `render.py`, `cli.py` | what you see, and what you type |
| `git.py` | starts git, and keeps repositories from starting anything else |

A few rules keep it trustworthy:

1. **When in doubt, it counts as lost.** A false alarm costs a minute. Calling lost work safe costs
   the work. `marooned safe` is stricter still: there, doubt means that a clone is not listed.
2. **It only reads.** Nothing outside of a rescue or restore folder is ever written.
3. **Only `git.py` starts git.** That is where hooks, filters and the network are switched off.
4. **Nothing is skipped in silence.** What was not checked or not counted is mentioned in the
   report.
5. **No dependencies.** The standard library of Python 3.9 is all there is.
6. **A test for every change in behavior.** Tests use real repositories, and
   [`tests/world.py`](tests/world.py) makes them short: a fake home folder and a server that needs
   no network. Look at `tests/test_audit.py` for examples.

## Make a release

1. Change `__version__` in `src/marooned/__init__.py`, and describe the release in `CHANGELOG.md`.
2. Commit, push, and wait for the tests.
3. Build the file and publish it:

   ```bash
   python3 scripts/build_pyz.py
   gh release create v0.2.0 dist/marooned.pyz --title "marooned 0.2.0" --generate-notes
   ```

GitHub then builds `marooned.pyz` again and compares it with yours, byte for byte.

Releases can go to PyPI as well. To set that up once, add a trusted publisher on
<https://pypi.org/manage/account/publishing/> with the project name `marooned`, the workflow
`release.yml` and the environment `pypi`. Then switch it on:

```bash
gh variable set PUBLISH_TO_PYPI --body true
```
