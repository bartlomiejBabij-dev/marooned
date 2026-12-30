"""Every list of file and folder names, in one place.

Adding a name here is the easiest way to contribute: one word, one test.
"""

from __future__ import annotations

import fnmatch
import os
import re
from typing import Iterable, Sequence

# Folders that a tool can always create again. Never searched, never counted.
JUNK = frozenset(
    """
    node_modules bower_components jspm_packages .npm .pnpm-store .bun .deno .nx .turbo .next
    .nuxt .output .svelte-kit .astro .parcel-cache .angular .expo .vite .vercel .netlify
    __pycache__ site-packages .venv venv .virtualenv virtualenv .virtualenvs .tox .nox .eggs
    .mypy_cache .pytest_cache .ruff_cache .hypothesis .ipynb_checkpoints .rustup .gradle .m2
    .ivy2 .sbt .gem .bundle .cocoapods .pub-cache .dart_tool .terraform .terragrunt-cache
    .serverless .aws-sam .cache .ccache .sass-cache Pods DerivedData .build _build .stack-work
    .elixir_ls .zig-cache zig-cache anaconda3 miniconda3 miniforge3 mambaforge micromamba
    win-library .Trash .Trashes $RECYCLE.BIN lost+found .git .hg .svn .jj
    """.split()
)

# Junk only inside of a certain folder, as (parent, name).
INSTALLED = frozenset(
    {
        ("go", "pkg"),
        (".cargo", "registry"),
        (".cargo", "git"),
        (".yarn", "cache"),
        (".yarn", "unplugged"),
        (".nuget", "packages"),
        ("Arduino", "libraries"),
        ("Arduino", "hardware"),
        ("Unity", "Hub"),
        ("renv", "library"),
        ("vendor", "bundle"),
    }
)

# Build output. Only skipped inside a repository or a project, because outside of one
# "build" or "vendor" can be the name of a folder you keep your own work in.
BUILD_OUTPUT = frozenset("target build dist out obj coverage htmlcov _deps".split())

# Copies of other people's code. Some developers do work in there, so repositories in these
# folders are checked.
VENDORED = frozenset({"vendor", "deps"})

# Skipped right under your home folder: large, and not where code lives.
NOT_CODE = frozenset(
    """
    Library Applications AppData Music Movies Pictures Videos Public Templates Games Android Qt
    snap Parallels Zotero
    """.split()
) | {"VirtualBox VMs", "Calibre Library"}

# Hidden folders are skipped, except the ones people keep their own repositories in.
HIDDEN_HOMES = frozenset(
    """
    .config .dotfiles .dotfiles.git .cfg .password-store .vim .emacs.d .doom.d .nvim
    .hammerspoon .homesick .worktrees
    """.split()
)
HIDDEN_PATHS = (".local/share/chezmoi", ".local/share/yadm/repo.git")

# Folders right under your home folder that a sync client copies to another machine.
SYNCED = re.compile(
    r"(Dropbox|OneDrive|Google ?Drive|My Drive|iCloud ?Drive|Nextcloud|ownCloud|pCloud ?Drive"
    r"|MEGA(sync)?|Box|Box Sync|Syncthing|Sync|Proton ?Drive)( .*|-.*)?",
    re.IGNORECASE,
)
SYNCED_ON_MACOS = ("Library/CloudStorage/", "Library/Mobile Documents/")

# A folder with one of these is a project, whether or not it is in git.
PROJECT_FILES = frozenset(
    """
    package.json deno.json pyproject.toml setup.py requirements.txt Pipfile environment.yml
    Cargo.toml go.mod pom.xml build.gradle build.gradle.kts build.sbt Gemfile composer.json
    mix.exs pubspec.yaml Package.swift CMakeLists.txt Makefile makefile meson.build Dockerfile
    docker-compose.yml compose.yaml stack.yaml dune-project rebar.config project.clj deps.edn
    Project.toml DESCRIPTION platformio.ini project.godot main.tf
    """.split()
)
PROJECT_SUFFIXES = (".sln", ".csproj", ".xcodeproj", ".cabal", ".gemspec", ".uproject", ".ino")

# Files that somebody programmed. One of them is enough for a folder next to your
# repositories to count as a project.
CODE_SUFFIXES = tuple(
    """
    .py .ipynb .js .jsx .mjs .cjs .ts .tsx .vue .svelte .go .rs .c .cc .cpp .cxx .m .mm .swift
    .java .kt .kts .scala .clj .cljs .groovy .rb .php .pl .lua .r .rmd .jl .ex .exs .erl .hs .ml
    .fs .fsx .cs .vb .dart .sh .bash .zsh .fish .ps1 .sql .tf .nix .zig .nim .sol .gd .ino
    """.split()
)
# Other files that people write by hand. A project needs at least one file of either kind.
TEXT_SUFFIXES = tuple(
    """
    .html .css .scss .less .astro .erb .h .hpp .pyi .pm .hrl .mli .tex .typ .md .rst .asm .s
    """.split()
)

# Ignored by git, so no remote has them, and nobody can create them again for you.
PRECIOUS = """
    .env .env.* *.env .envrc .dev.vars .flaskenv .secrets .netrc .pgpass .htpasswd .pypirc
    .npmrc *.local *.local.* local_settings.py local.settings.json wp-config.php master.key
    secrets.* secret.* *.secret *.secrets credentials credentials.* *-credentials.json
    service-account*.json serviceAccount*.json *firebase-adminsdk*.json google-services.json
    GoogleService-Info.plist appsettings.*.json *.pem *.key *.p8 *.p12 *.pfx *.ppk *.jks
    *.keystore *.kdbx *.mobileprovision id_rsa id_ed25519 *.tfvars *.tfvars.json *.tfstate
    docker-compose.override.yml docker-compose.override.yaml compose.override.yml
    compose.override.yaml *.sqlite *.sqlite3 *.db
""".split()
PRECIOUS_FOLDERS = frozenset("secrets .secrets certs .certs credentials instance".split())

# Templates that are in git anyway, and files that only look precious.
NOT_PRECIOUS = """
    *.example *.sample *.template *.dist *.defaults *.schema *.example.* *.sample.* *.template.*
    settings.local.json Thumbs.db ehthumbs.db *.pyc.*
""".split()

# Files that an operating system or an editor left behind.
LITTER = """
    .DS_Store ._* Thumbs.db ehthumbs.db desktop.ini .directory *.pyc *.pyo *.swp *.swo *~ .#*
    #*# npm-debug.log* yarn-debug.log* yarn-error.log*
""".split()

# Ignored by git, and no one will miss them. Everything else that git ignores is mentioned
# before you delete a clone: a folder called "data" can be a cache, or a year of work.
HARMLESS = """
    bin tmp temp .tmp .temp log logs cache .yarn .cargo .nuget .idea .vscode .vs .fleet
    .settings xcuserdata CMakeFiles cmake-build-* storybook-static __generated__ *.egg-info
    *.dSYM *.log *.log.* *.pid *.sock *.lock *-lock.json *-lock.yaml *.tmp *.temp *.map
    *.tsbuildinfo *.pyd *.so *.so.* *.o *.a *.obj *.lib *.dll *.dylib *.exe *.pdb *.class *.jar
    *.war *.egg *.whl *.hi *.beam *.rlib *.rmeta *.gcda *.gcno *.prof *.out *.aux *.bbl *.blg
    *.fls *.fdb_latexmk *.synctex.gz *.toc .eslintcache .stylelintcache .coverage .coverage.*
    coverage.* lcov.info junit*.xml .phpunit.result.cache next-env.d.ts settings.local.json
    *.iml *.suo *.user *.xcuserstate .classpath .project tags .tags compile_commands.json
    CMakeCache.txt cmake_install.cmake
""".split()


def _any_of(patterns: Iterable[str]) -> re.Pattern[str]:
    return re.compile("|".join(fnmatch.translate(pattern.lower()) for pattern in patterns))


_precious = _any_of(PRECIOUS)
_not_precious = _any_of(NOT_PRECIOUS)
_litter = _any_of(LITTER)
_harmless = _any_of([*HARMLESS, *LITTER])


def _basename(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def is_junk(name: str, parent: str = "") -> bool:
    """Is the folder *name*, inside of a folder called *parent*, made by a tool?"""
    return name in JUNK or (parent, name) in INSTALLED or name.endswith("-gnu-library")


def is_build_output(name: str, siblings: Sequence[str]) -> bool:
    """Can this folder in a project probably be created again? "bin" can hold your own
    scripts, unless "obj" is next to it: then a compiler made both."""
    return name in BUILD_OUTPUT | VENDORED or (name == "bin" and "obj" in siblings)


def is_precious(path: str) -> bool:
    """Is this ignored file or folder one that only you have? Folders end with '/'."""
    name = _basename(path).lower()
    if path.endswith("/"):
        return name in PRECIOUS_FOLDERS
    return bool(_precious.match(name)) and not _not_precious.match(name)


def is_harmless(path: str) -> bool:
    """Is this ignored file or folder one that no one would miss? Folders end with '/'."""
    folders = path.split("/")[:-1]
    if is_litter(path) or not (BUILD_OUTPUT | VENDORED).isdisjoint(folders):
        return True
    return bool(_harmless.match(_basename(path).lower()))


def is_litter(path: str) -> bool:
    """Was this untracked file left behind by a program?"""
    parts = path.split("/")
    if any(is_junk(part, parent) for parent, part in zip(["", *parts], parts[:-1])):
        return True
    return bool(_litter.match(parts[-1].lower()))


def is_project_file(name: str) -> bool:
    return name in PROJECT_FILES or name.endswith(PROJECT_SUFFIXES)


def is_code_file(name: str) -> bool:
    return name.lower().endswith(CODE_SUFFIXES)


def is_source_file(name: str) -> bool:
    return name.lower().endswith(CODE_SUFFIXES + TEXT_SUFFIXES)


def is_synced(path: str) -> bool:
    """Is *path* in the folder of a sync client, such as ~/Dropbox?"""
    home = os.path.expanduser("~").rstrip(os.sep) + os.sep
    path = os.path.normpath(path)
    if not path.startswith(home):
        return False
    inner = path[len(home) :].replace(os.sep, "/")
    return inner.startswith(SYNCED_ON_MACOS) or bool(SYNCED.fullmatch(inner.split("/")[0]))
