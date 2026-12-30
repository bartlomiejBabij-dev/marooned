"""Putting it together: walk the disk and audit every repository along the way."""

from __future__ import annotations

import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, List, Optional, Sequence, Set

from marooned.audit import audit, locate
from marooned.discover import Walk, measure_project
from marooned.model import Repo, Scan

WORKERS = os.cpu_count() or 4
WAITING = 8  # extra ones for --online, because those mostly wait for an answer

Progress = Callable[[int, str], None]


def scan(
    roots: Sequence[str],
    *,
    online: bool = False,
    hidden: bool = False,
    exclude: Sequence[str] = (),
    progress: Optional[Progress] = None,
) -> Scan:
    """Find everything under *roots* that exists only on this machine."""
    started = time.monotonic()
    result = Scan(roots=list(roots), online=online)
    seen: Set[str] = set()
    jobs: List[Future[Repo]] = []
    pool = ThreadPoolExecutor(max_workers=WORKERS + (WAITING if online else 0))

    def found(folder: str) -> None:
        common = os.path.normcase(locate(folder)[1])
        if common not in seen:  # worktrees share one repository
            seen.add(common)
            jobs.append(pool.submit(audit, folder, online=online))

    def tick(path: str) -> None:
        if progress:
            progress(len(jobs), path)

    try:
        walk = Walk(found, exclude=exclude, hidden=hidden, tick=tick)
        walk.run(roots)
        projects = pool.map(measure_project, walk.projects())
        for job in jobs:  # grows while we go: git also finds repositories in hidden folders
            repo = job.result()
            result.repos.append(repo)
            for checkout in repo.checkouts:
                for name in checkout.nested:
                    path = os.path.join(checkout.path, *name.rstrip("/").split("/"))
                    if not walk.excludes.match(path):
                        found(path)
        result.projects = [project for project in projects if project]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    result.synced = walk.synced
    result.unreadable = walk.unreadable
    result.seconds = time.monotonic() - started
    return result
