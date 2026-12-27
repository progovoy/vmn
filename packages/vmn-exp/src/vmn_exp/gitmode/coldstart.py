#!/usr/bin/env python3
"""Auto-initialize vmn for ``start_run`` in a fresh repo — locally only.

``vmn-exp create``/``run`` init the repo and stamp a ``0.0.0`` baseline on first
use; the SDK does the same through the very same helper (``init_tracking``).
Unlike the CLI, which pushes when there is a remote, it never pushes: a
training script must not publish commits and tags as a side effect (and must
not crash in a checkout that has no remote at all). The
baseline commit and tag stay local until the user pushes them
(``git push --follow-tags``) or the next ``vmn stamp`` does.
"""
import contextlib

from version_stamp.api import (
    VMN_BE_TYPE_GIT,
    app_name_to_tag_name,
    get_repo_lock,
    resolve_root_path,
)

# The states `vmn-exp create` (and so the SDK's cold start) lets an init run in.
DIRTY_OK = frozenset({"pending", "outgoing"})
_PUSHING_METHODS = ("push",)


def build_vcs(app_name):
    from version_stamp.api import VersionControlStamper, ensure_logger

    # The SDK logs through vmn_exp._base; the stamping code needs vmn's own.
    ensure_logger()
    return VersionControlStamper(
        {
            "root": False,
            "name": app_name,
            "root_path": resolve_root_path(),
            "be_type": VMN_BE_TYPE_GIT,
        }
    )


def tracked_vcs(app_name, root_path):
    """``(vcs, status)`` for *app_name*, cold-starting the repo/app if needed.

    *status* is the repo status the check computed, for the caller to reuse, or
    None after a cold start (the repo changed since).

    The check runs without the repo lock; only an actual init takes it. The vcs
    is then rebuilt under the lock — one built before it would miss an init
    another worker finished while this one waited — and re-checked there.
    """
    vcs = build_vcs(app_name)
    status = repo_status(vcs)
    if not status.error:
        return vcs, status
    with get_repo_lock(root_path):
        vcs = build_vcs(app_name)
        cold_start(vcs, repo_status(vcs))
    return vcs, None


def repo_status(vcs):
    """The repo status `vmn-exp create` checks, untracked repo/app included."""
    from version_stamp.api import (
        READ_ONLY_EXPECTED,
        READ_ONLY_OPTIONAL,
        _get_repo_status,
    )

    # An untracked repo or app is the cold-start case this module exists to
    # handle, so it must not be announced as an error first — that made a
    # successful first run look like a crash.
    return _get_repo_status(
        vcs,
        READ_ONLY_EXPECTED,
        READ_ONLY_OPTIONAL,
        suppress_errors={"repo_tracked", "app_tracked"},
    )


def cold_start(vcs, status):
    """Init vmn tracking and a 0.0.0 baseline for *vcs*, as ``vmn-exp`` does."""
    from version_stamp.api import auto_init_if_needed

    if not status.error:
        return

    err, _ = init_tracking(vcs, auto_init_if_needed, push=False)
    if err:
        raise RuntimeError(_failure(vcs.name))


def init_tracking(vcs, init, push):
    """Run *init* (``auto_init_if_needed``) on *vcs*; ``(err, initialized)``.

    The init commits: a CI checkout detached at a remote tip commits on that
    branch, as `vmn stamp` does. Without *push* nothing reaches a remote.
    """
    vcs.ensure_on_branch()
    pushing = contextlib.nullcontext() if push else local_only(vcs.backend)
    with pushing:
        return init(vcs, extra_optional=DIRTY_OK)


def cold_start_notice(app, repo_missing, app_missing, pushed, remote):
    """What a first run commits, tags and pushes, for the user to read."""
    commits = int(repo_missing) + int(app_missing)
    plural = "" if commits == 1 else "s"
    tag = f" and the tag {app_name_to_tag_name(app)}_0.0.0" if app_missing else ""
    head = f"First run of '{app}': vmn records it in git with {commits} commit{plural}{tag}."
    if pushed:
        return f"{head} They are pushed to {remote}."
    return f"{head} Nothing is pushed; share them with 'git push --follow-tags'."


@contextlib.contextmanager
def local_only(backend):
    """Make *backend* commit and tag without ever touching a remote.

    Shadows the pushing methods on this one instance (the class, and every other
    backend, are untouched). With nothing pushed, the post-publish "outgoing
    changes" check would fire by design, so it is silenced too.
    """
    overrides = {name: _skip_push for name in _PUSHING_METHODS}
    overrides["check_for_outgoing_changes"] = lambda: None
    for name, override in overrides.items():
        setattr(backend, name, override)
    try:
        yield backend
    finally:
        for name in overrides:
            backend.__dict__.pop(name, None)


def _skip_push(*args, **kwargs):
    return None


def _failure(app_name):
    return (
        f"Could not initialize vmn tracking for '{app_name}' automatically. "
        f"Run 'vmn stamp -r patch {app_name}' once, then start the run again."
    )
