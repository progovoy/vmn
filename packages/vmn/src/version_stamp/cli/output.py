#!/usr/bin/env python3
"""Display, generation, and repository navigation functions."""
import copy
import os
from multiprocessing import Pool

import yaml

from version_stamp.backends.factory import get_client
from version_stamp.backends.git import GitBackend
from version_stamp.cli.constants import LOG_FILENAME
from version_stamp.compat.goto_changesets import extract_changesets_or_warn
from version_stamp.core.constants import (
    POOL_SIZE_CLONES,
    POOL_SIZE_UPDATES,
    RELATIVE_TO_CURRENT_VCS_BRANCH_TYPE,
    RELATIVE_TO_CURRENT_VCS_POSITION_TYPE,
    VMN_BE_TYPE_GIT,
)
from version_stamp.core.logging import (
    VMN_LOGGER,
    init_stamp_logger,
    measure_runtime_decorator,
)
from version_stamp.core.utils import (
    borrow_credentials,
    one_line_reason,
    resolve_root_path,
)
from version_stamp.core.version_math import (
    deserialize_vmn_tag_name,
    gen_unique_id,
    get_base_vmn_version,
    get_utemplate_formatted_version,
)
from version_stamp.stamping.publisher import VersionControlStamper
from version_stamp.stamping.repo_status import (
    READ_ONLY_EXPECTED,
    READ_ONLY_OPTIONAL,
    _status_or_fail,
    get_dirty_states,
)
from version_stamp.stamping.template_data import (
    create_data_dict_for_jinja2,
    gen_jinja2_template_from_data,
)


@measure_runtime_decorator
def show(vcs, params, verstr=None):
    from version_stamp.cli.commands import _extract_ver_info

    dirty_states = None
    # TODO:: fix recusrion crash when doing copy.deepcopy(vcs.ver_infos_from_repo)
    tag_name, ver_infos, ver_info = _extract_ver_info(vcs, verstr or None)

    if not params["from_file"]:
        status = _read_only_status_or_raise(vcs)

        if tag_name in ver_infos:
            dirty_states = list(get_dirty_states(READ_ONLY_OPTIONAL, status))

            if params["ignore_dirty"]:
                dirty_states = None

            vers = []
            for i in ver_infos.keys():
                vers.append(i.split("_")[-1])

            ver_infos[tag_name]["ver_info"]["stamping"]["app"]["versions"] = []
            ver_infos[tag_name]["ver_info"]["stamping"]["app"]["versions"].extend(vers)

    if ver_info is None:
        VMN_LOGGER.error(
            "Version information was not found " f"for {vcs.name}."
        )

        raise RuntimeError()

    # Done resolving ver_info. Move it to separate function

    data = {}
    if params["conf"]:
        if not vcs.root_context:
            data["conf"] = {
                "raw_deps": copy.deepcopy(vcs.raw_configured_deps),
                "deps": copy.deepcopy(vcs.configured_deps),
                "template": vcs.template,
                "hide_zero_hotfix": vcs.hide_zero_hotfix,
                "version_backends": copy.deepcopy(vcs.version_backends),
            }
        else:
            data["conf"] = {
                "external_services": vcs.external_services,
            }

    if params.get("display_type"):
        data["type"] = ver_info["stamping"]["app"]["prerelease"]

    if params.get("dev") and not params.get("from_file") and dirty_states:
        try:
            from version_stamp.devversion.capture import (
                _compute_verstr,
                _generate_dep_patches,
                _generate_patches,
            )

            commit_hash = vcs.backend.changeset()
            patches = _generate_patches(vcs.backend, lightweight=True)
            dep_patches = _generate_dep_patches(vcs, lightweight=True)
            if dep_patches:
                patches["deps"] = dep_patches

            base_version = ver_info["stamping"]["app"]["_version"]
            if patches:
                dev_ver = _compute_verstr(base_version, commit_hash, patches)
            else:
                dev_ver = f"{base_version}-dev.{commit_hash[:7]}.0000000"

            parts = dev_ver.rsplit("-dev.", 1)
            if len(parts) == 2:
                dev_parts = parts[1].split(".")
                params["_dev_commit"] = dev_parts[0]
                params["_dev_diff_hash"] = dev_parts[1]
        except Exception:
            VMN_LOGGER.debug("Failed to compute dev hashes", exc_info=True)

    if vcs.root_context:
        out = _handle_root_output_to_user(data, dirty_states, params, vcs, ver_info)
    else:
        out = _handle_output_to_user(
            data, dirty_states, params, tag_name, vcs, ver_info
        )

    print(out)

    return out


def _build_dev_version(base_version, dev_commit, dev_diff_hash):
    return f"{base_version}-dev.{dev_commit}.{dev_diff_hash}"


def _handle_output_to_user(data, dirty_states, params, tag_name, vcs, ver_info):
    data.update(ver_info["stamping"]["app"])
    props = deserialize_vmn_tag_name(tag_name)
    verstr = props.verstr
    data["version"] = get_utemplate_formatted_version(
        verstr, vcs.template, vcs.hide_zero_hotfix
    )
    data["unique_id"] = gen_unique_id(
        verstr, data["changesets"]["."]["hash"]
    )
    is_dev = params.get("dev") and params.get("_dev_commit") and dirty_states

    if params.get("verbose"):
        if dirty_states:
            data["dirty"] = dirty_states
        if is_dev:
            data["dev_version"] = _build_dev_version(
                data["version"], params["_dev_commit"], params["_dev_diff_hash"]
            )
        out = yaml.dump(data)
    else:
        out = data["version"]

        if params.get("raw"):
            out = data["_version"]
        elif params.get("base"):
            out = get_base_vmn_version(data["_version"], vcs.hide_zero_hotfix)

        if params.get("display_unique_id"):
            out = gen_unique_id(out, data["changesets"]["."]["hash"])

        if is_dev:
            out = _build_dev_version(
                out, params["_dev_commit"], params["_dev_diff_hash"]
            )

        d_out = {}
        if dirty_states and not is_dev:
            d_out.update(
                {
                    "out": out,
                    "dirty": dirty_states,
                }
            )
        if params.get("display_type"):
            d_out.update(
                {
                    "out": out,
                    "type": data["prerelease"],
                }
            )

        if params.get("conf"):
            d_out.update(
                {
                    "out": out,
                    "conf": data["conf"],
                }
            )

        if d_out:
            out = yaml.safe_dump(d_out)

    return out


def _handle_root_output_to_user(data, dirty_states, params, vcs, ver_info):
    if "root_app" not in ver_info["stamping"]:
        err_str = f"App {vcs.name} does not have a root app"
        VMN_LOGGER.error(err_str)

        raise RuntimeError()

    data.update(ver_info["stamping"]["root_app"])
    is_dev = params.get("dev") and params.get("_dev_commit") and dirty_states

    out = None
    if params.get("verbose"):
        if dirty_states:
            data["dirty"] = dirty_states
        if is_dev:
            data["dev_version"] = _build_dev_version(
                str(data["version"]), params["_dev_commit"], params["_dev_diff_hash"]
            )

        out = yaml.dump(data)
    else:
        out = data["version"]

        if is_dev:
            out = _build_dev_version(
                str(out), params["_dev_commit"], params["_dev_diff_hash"]
            )

        d_out = {}
        if dirty_states and not is_dev:
            d_out.update(
                {
                    "out": out,
                    "dirty": dirty_states,
                }
            )
        if params.get("display_type"):
            d_out.update(
                {
                    "out": out,
                    "type": data["type"],
                }
            )

        if params.get("conf"):
            d_out.update(
                {
                    "out": out,
                    "conf": data["conf"],
                }
            )

        if d_out:
            out = yaml.safe_dump(d_out)

    return out


@measure_runtime_decorator
def gen(vcs, params, verstr_range=None):
    from version_stamp.cli.commands import _extract_ver_info

    status = _read_only_status_or_raise(vcs)

    verstr, end_verstr = None, "HEAD"
    end_tag_name = end_verstr
    # Check if the version string contains a range (two dots)
    if verstr_range is not None and ".." in verstr_range:
        verstr, end_verstr = verstr_range.split("..")
    else:
        verstr = verstr_range

    if end_verstr != "HEAD":
        end_tag_name, _ = vcs.get_version_info_from_verstr(end_verstr)

    tag_name, ver_infos, ver_info = _extract_ver_info(vcs, verstr)
    if ver_info is None:
        VMN_LOGGER.error(
            "Version information was not found " f"for {vcs.name}."
        )

        raise RuntimeError()

    dirty_states = get_dirty_states(READ_ONLY_OPTIONAL, status)
    if params["verify_version"]:
        # TODO: check here what will happen when using "hotfix" octa
        if dirty_states:
            VMN_LOGGER.error(
                f"The repository and maybe some of its dependencies are in dirty state."
                f"Dirty states found: {dirty_states}.\nError messages collected for dependencies:\n"
                f"{status.err_msgs['dirty_deps']}\n"
                f"Refusing to gen."
            )
            raise RuntimeError()

        if (
            status.matched_version_info is not None
            and verstr is not None
            # TODO:: check this statement
            and status.matched_version_info["stamping"]["app"]["_version"] != verstr
        ):
            VMN_LOGGER.error(
                f"The repository is not exactly at version: {verstr}. "
                f"You can use `vmn goto` in order to jump to that version.\n"
                f"Refusing to gen."
            )
            raise RuntimeError()

    data = ver_info["stamping"]["app"]

    # With verstr given, we know the supposed to be deps states.
    # If no verstr given, learn the actual deps state
    if verstr is None:
        data["changesets"] = {}

        for k, v in vcs.configured_deps.items():
            if k not in vcs.actual_deps_state:
                VMN_LOGGER.error(f"{k} doesn't exist locally. Use vmn goto and rerun")
                raise RuntimeError()

            data["changesets"][k] = copy.deepcopy(vcs.actual_deps_state[k])
            data["changesets"][k]["state"] = {"clean"}

            if status.repos and vcs.repo_name != k:
                data["changesets"][k]["state"] = status.repos[k]["state"]
            elif vcs.repo_name == k:
                data["changesets"][k]["state"] = dirty_states

    data["version"] = get_utemplate_formatted_version(
        data["_version"], vcs.template, vcs.hide_zero_hotfix
    )

    data["base_version"] = get_base_vmn_version(
        data["_version"],
        vcs.hide_zero_hotfix,
    )

    tmplt_value = create_data_dict_for_jinja2(
        tag_name,
        end_tag_name,
        vcs.backend.repo_path,
        ver_info,
        params["custom_values"],
        params["jinja_template"],
    )

    gen_jinja2_template_from_data(
        tmplt_value,
        params["jinja_template"],
        params["output"],
    )

    return 0


def _read_only_status_or_raise(vcs):
    status = _status_or_fail(vcs, READ_ONLY_EXPECTED, READ_ONLY_OPTIONAL)
    if status is None:
        VMN_LOGGER.error("Error occured when getting the repo status")
        raise RuntimeError()
    return status


def _goto_dev_version(vcs, params, version):
    """Handle goto for dev versions: delegate to the registered snapshot loader."""
    from version_stamp.cli.plugin_api import load_dev_version

    return load_dev_version(vcs, params, version)


def _head_version_branch(vcs):
    """The remote branch HEAD's own version of the app was stamped on, else None."""
    if vcs.root_context or not vcs.backend.in_detached_head():
        return None
    tag_name, ver_infos = vcs.get_first_reachable_version_info(
        vcs.name, type=RELATIVE_TO_CURRENT_VCS_POSITION_TYPE
    )
    if tag_name is None or vcs.backend.changeset(tag=tag_name) != vcs.backend.changeset():
        return None
    ver_info = ver_infos[tag_name]["ver_info"] or {}
    return ver_info.get("stamping", {}).get("app", {}).get("stamped_on_remote_branch")


def _check_out_goto_branch(vcs):
    """Put HEAD on the branch `vmn goto` without a version returns to."""
    backend = vcs.backend
    if backend.ensure_on_branch(
        require_tip=False, version_branch=lambda: _head_version_branch(vcs)
    ):
        return True

    if backend.in_detached_head() and backend.active_branch is None:
        VMN_LOGGER.error(
            "HEAD is not on any branch. Check out the branch to go to first: "
            "git checkout <branch>"
        )
    else:
        VMN_LOGGER.error(
            "Failed to checkout branch. Commit or stash your changes first."
        )
    return False


@measure_runtime_decorator
def goto_version(vcs, params, version, pull):
    unique_id = None
    check_unique = False
    status_str = ""

    # Handle dev versions via snapshot restore
    from version_stamp.core.version_math import is_dev_version

    if version is not None and is_dev_version(version):
        return _goto_dev_version(vcs, params, version)

    if version is None:
        if not params["deps_only"]:
            if not _check_out_goto_branch(vcs):
                return 1

            if pull:
                try:
                    vcs.retrieve_remote_changes()
                except Exception:
                    VMN_LOGGER.error(
                        "Failed to pull, run with --debug for more details"
                    )
                    VMN_LOGGER.debug("Logged Exception message:", exc_info=True)

                    return 1

                if not vcs.backend.checkout_branch():
                    VMN_LOGGER.error(
                        "Failed to checkout branch after pull. "
                        "Commit or stash your changes first."
                    )
                    return 1

            del vcs
            vcs = VersionControlStamper(params)

        tag_name, ver_infos = vcs.get_first_reachable_version_info(
            vcs.name, vcs.root_context, RELATIVE_TO_CURRENT_VCS_BRANCH_TYPE
        )

        vcs.enhance_ver_info(ver_infos)

        if tag_name not in ver_infos or ver_infos[tag_name]["ver_info"] is None:
            VMN_LOGGER.error(f"No such app: {vcs.name}")
            return 1

        data = ver_infos[tag_name]["ver_info"]["stamping"]["app"]
        deps = copy.deepcopy(vcs.configured_deps)

        if not params["deps_only"]:
            if vcs.root_context:
                verstr = ver_infos[tag_name]["ver_info"]["stamping"]["root_app"][
                    "version"
                ]
                status_str = f"You are at the tip of the branch of version {verstr} for {vcs.name}"
            else:
                status_str = f"You are at the tip of the branch of version {data['_version']} for {vcs.name}"
    else:
        # check for unique id
        res = version.split("+")
        if len(res) > 1:
            version, unique_id = res
            check_unique = True

        if not params["deps_only"] and pull:
            try:
                vcs.retrieve_remote_changes()
            except Exception:
                VMN_LOGGER.error("Failed to pull, run with --debug for more details")
                VMN_LOGGER.debug("Logged Exception message:", exc_info=True)

                return 1

        tag_name, ver_infos = vcs.get_version_info_from_verstr(version)
        if tag_name not in ver_infos or ver_infos[tag_name]["ver_info"] is None:
            VMN_LOGGER.error(
                f"Version {version} of {vcs.name} was not found. "
                f"Try running with --pull to fetch from remote."
            )
            return 1

        data = ver_infos[tag_name]["ver_info"]["stamping"]["app"]
        deps = copy.deepcopy(extract_changesets_or_warn(data, version, vcs.name))

    if check_unique:
        actual_hash = deps.get(".", {}).get("hash")
        if actual_hash is None:
            actual_hash = vcs.backend.changeset(tag=tag_name)
        if not actual_hash or not actual_hash.startswith(unique_id):
            VMN_LOGGER.error(
                f"Wrong unique id: provided '{unique_id}' does not match "
                f"actual commit hash '{(actual_hash or 'unknown')[:12]}'"
            )
            return 1

    if version is not None and not params["deps_only"]:
        try:
            vcs.backend.checkout(tag=tag_name)
            status_str = f"You are at version {version} of {vcs.name}"
        except Exception as exc:
            reason = one_line_reason(exc)
            VMN_LOGGER.error(
                f"Failed to checkout version {version} of {vcs.name}: {reason}"
            )
            VMN_LOGGER.debug("Checkout exception details:", exc_info=True)
            return 1

    deps.pop(".", None)
    if deps:
        if version is None:
            for rel_path, v in deps.items():
                v["hash"] = None

                if "branch" in vcs.configured_deps[rel_path]:
                    v["branch"] = vcs.configured_deps[rel_path]["branch"]
                if "tag" in vcs.configured_deps[rel_path]:
                    v["branch"] = None
                    v["tag"] = vcs.configured_deps[rel_path]["tag"]
                if "hash" in vcs.configured_deps[rel_path]:
                    v["branch"] = None
                    v["tag"] = None
                    v["hash"] = vcs.configured_deps[rel_path]["hash"]
        try:
            _goto_version(deps, vcs.vmn_root_path, pull, vcs.backend.remote())
        except Exception as exc:
            VMN_LOGGER.error(f"goto failed: {exc}")
            VMN_LOGGER.debug("", exc_info=True)

            return 1

    if status_str:
        VMN_LOGGER.info(status_str)

    return 0


def _checkout_update_target(client, branch_name, tag, changeset):
    """Check out what goto wants in this repo; return how to describe it."""
    if changeset is not None:
        client.checkout(rev=changeset)
        return f"changeset {changeset[:8]}"

    if tag is not None:
        client.checkout(tag=tag)
        return f"tag {tag}"

    if branch_name is None:
        if not client.ensure_on_branch(require_tip=False):
            raise RuntimeError("No branch to check out")
        return f"branch {client.local_branch}"

    if not client.checkout_branch(branch_name=branch_name):
        raise RuntimeError(f"Failed to checkout to branch {branch_name}")

    return f"branch {branch_name}"


def _log_update(rel_path, target, before, after):
    if before == after:
        VMN_LOGGER.info(f"{rel_path} is already at {target} ({after[:8]})")
    else:
        VMN_LOGGER.info(
            f"Updated {rel_path} to {target} ({before[:8]} -> {after[:8]})"
        )


@measure_runtime_decorator
def _update_repo(args):
    root_path = resolve_root_path()
    vmn_path = os.path.join(root_path, ".vmn")

    init_stamp_logger(os.path.join(vmn_path, LOG_FILENAME))

    path, rel_path, branch_name, tag, changeset, pull = args

    client = None
    try:
        # Only the main repo takes its detached-HEAD branch from the CI's env.
        is_root = path == root_path
        client, err = get_client(
            path, VMN_BE_TYPE_GIT, inherit_env=is_root, use_ci_hint=is_root
        )

        # TODO:: why this is not an error?
        if client is None:
            return {"repo": rel_path, "status": 0, "description": err}
    except Exception:
        VMN_LOGGER.exception(
            "Unexpected behaviour:\nAborting update " f"operation in {path} Reason:\n"
        )

        return {"repo": rel_path, "status": 1, "description": None}

    try:
        err = client.check_for_pending_changes()
        if err:
            VMN_LOGGER.info(f"{err}. Aborting update operation ")
            return {"repo": rel_path, "status": 1, "description": err}

    except Exception:
        VMN_LOGGER.debug(f'Skipping "{path}"')
        VMN_LOGGER.debug("Exception info: ", exc_info=True)

        return {"repo": rel_path, "status": 0, "description": None}

    cur_changeset = client.changeset()
    try:
        if not client.in_detached_head():
            err = client.check_for_outgoing_changes()
            if err:
                VMN_LOGGER.info(f"{err}. Aborting update operation")
                return {"repo": rel_path, "status": 1, "description": err}

        VMN_LOGGER.debug(f"Updating {rel_path}")

        if pull:
            try:
                if not client.in_detached_head():
                    client.checkout_branch()
                client.pull()
            except Exception:
                VMN_LOGGER.exception("Failed to pull:")
                return {"repo": rel_path, "status": 1, "description": "Failed to pull"}

        target = _checkout_update_target(client, branch_name, tag, changeset)
        _log_update(rel_path, target, cur_changeset, client.changeset())
    except Exception as e:
        reason = one_line_reason(e)
        VMN_LOGGER.exception(
            f"Unexpected behaviour:\n"
            f"Trying to abort update operation in {path}\nReason: {reason}\n"
        )

        try:
            client.checkout(rev=cur_changeset)
        except Exception:
            VMN_LOGGER.exception("Unexpected behaviour when tried to revert:")

        return {"repo": rel_path, "status": 1, "description": reason}

    return {"repo": rel_path, "status": 0, "description": None}


@measure_runtime_decorator
def _clone_repo(args):
    root_path = resolve_root_path()
    vmn_path = os.path.join(root_path, ".vmn")

    init_stamp_logger(os.path.join(vmn_path, LOG_FILENAME))

    path, rel_path, remote, vcs_type = args
    if os.path.exists(path):
        return {"repo": rel_path, "status": 0, "description": None}

    VMN_LOGGER.info(f"Cloning {rel_path}..")
    try:
        if vcs_type == VMN_BE_TYPE_GIT:
            GitBackend.clone(path, remote)
    except Exception as exc:
        try:
            s = "already exists and is not an empty directory."
            if s in str(exc):
                return {"repo": rel_path, "status": 0, "description": None}
        except Exception:
            pass

        err = f"Failed to clone {rel_path} repository. " f"Description: {exc.args}"
        return {"repo": rel_path, "status": 1, "description": err}

    return {"repo": rel_path, "status": 0, "description": None}


def _clone_args(deps, vmn_root_path, checkout_remote=None):
    """``(path, rel_path, remote, vcs_type)`` per dep to clone. A remote
    recorded without credentials (``vmn stamp`` strips them) borrows the
    checkout's own remote's when it is on the same host."""
    args = []
    for rel_path, v in deps.items():
        if "remote" not in v or not v["remote"]:
            VMN_LOGGER.error(
                f"Failed to find a remote for dependency '{rel_path}'. "
                f"Check the 'remote' field in your deps configuration."
            )
            raise RuntimeError(f"No remote configured for dependency '{rel_path}'")

        # In case the remote is a local dir
        if v["remote"].startswith("."):
            v["remote"] = os.path.join(vmn_root_path, v["remote"])

        args.append(
            (
                os.path.join(vmn_root_path, rel_path),
                rel_path,
                borrow_credentials(v["remote"], checkout_remote),
                v["vcs_type"],
            )
        )
    return args


@measure_runtime_decorator
def _goto_version(deps, vmn_root_path, pull, checkout_remote=None):
    args = _clone_args(deps, vmn_root_path, checkout_remote)
    with Pool(min(len(args), POOL_SIZE_CLONES)) as p:
        results = p.map(_clone_repo, args)

    err = False
    failed_repos = set()
    for res in results:
        if res["status"] == 1:
            err = True

            if res["repo"] is None and res["description"] is None:
                continue

            msg = "Failed to clone "
            if res["repo"] is not None:
                failed_repos.add(res["repo"])
                msg += "from {0} ".format(res["repo"])
            if res["description"] is not None:
                msg += "because {0}".format(res["description"])

            VMN_LOGGER.info(msg)

    args = []
    for rel_path, v in deps.items():
        if rel_path in failed_repos:
            continue

        branch = None
        if "branch" in v and v["branch"] is not None:
            branch = v["branch"]
        tag = None
        if "tag" in v and v["tag"] is not None:
            tag = v["tag"]

        args.append(
            (
                os.path.join(vmn_root_path, rel_path),
                rel_path,
                branch,
                tag,
                v["hash"],
                pull,
            )
        )

    if args:
        with Pool(min(len(args), POOL_SIZE_UPDATES)) as p:
            results = p.map(_update_repo, args)
    else:
        results = []

    has_missing_objects = False
    for res in results:
        if res["status"] == 1:
            err = True
            if res["repo"] is None and res["description"] is None:
                continue

            desc = res.get("description") or ""
            if any(
                p in desc
                for p in (
                    "reference is not a tree",
                    "unable to read tree",
                    "did not match any",
                )
            ):
                has_missing_objects = True

            msg = "Failed to update "
            if res["repo"] is not None:
                msg += " {0} ".format(res["repo"])
            if res["description"] is not None:
                msg += "because {0}".format(res["description"])

            VMN_LOGGER.warning(msg)

    if err:
        if not pull and has_missing_objects:
            VMN_LOGGER.error(
                "Some repositories are missing the required commits locally. "
                "Re-run with --pull to fetch them."
            )

        VMN_LOGGER.error(
            "Failed to update one or more of the required repos. See log above"
        )
        raise RuntimeError("Failed to update one or more dependency repos")

    return 0
