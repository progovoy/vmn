"""What the release targets run, with stand-ins for vmn and uv on PATH."""

import os
import shutil
import subprocess

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# `vmn show` reports a clean version only on that app's own stamp commit.
FAKE_VMN = """#!/bin/sh
echo "vmn $*" >> "$CALLS"
[ "$1" = show ] || exit ${VMN_EXIT:-0}
case "$(git log -1 --format=%s)" in
    "$2: Stamped version "*) git log -1 --format=%s | sed 's/.* //' ;;
    *) printf 'dirty:\\n- version_not_matched\\nout: 0.0.1\\n' ;;
esac
"""
FAKE_UV = """#!/bin/sh
for last; do :; done
echo "uv $last $(sed -n 's/^version = //p' "$last/pyproject.toml")" >> "$CALLS"
"""


@pytest.fixture
def tools(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in {"vmn": FAKE_VMN, "uv": FAKE_UV}.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return calls, {**env, "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}", "CALLS": str(calls)}


def make(tools, *args, **env):
    calls, base = tools
    done = subprocess.run(["make", *args], cwd=REPO, env={**base, **env}, capture_output=True, text=True)
    return done.returncode, calls.read_text().splitlines()


@pytest.mark.parametrize("name,apps", [("vmn", ["vmn"]), ("vmn_exp", ["vmn_exp"]), ("both", ["vmn", "vmn_exp"])])
@pytest.mark.parametrize("target,flags", [
    ("_rc", "--orm patch --pr rc"),  # a plain `vmn stamp` makes a final version, 1.0.0 even
    ("_patch", "-r patch"),
    ("_minor", "-r minor"),
    ("_major", "-r major"),
])
def test_a_stamp_target_stamps_each_app_vmn_first(tools, target, flags, name, apps):
    assert make(tools, target, f"NAME={name}") == (0, [f"vmn stamp {flags} {app}" for app in apps])


def test_a_failed_stamp_of_vmn_stops_before_vmn_exp(tools):
    code, calls = make(tools, "_rc", "NAME=both", VMN_EXIT="1")
    assert code != 0
    assert calls == ["vmn stamp --orm patch --pr rc vmn"]


def test_building_both_cleans_once_and_builds_the_ui():
    shown = subprocess.run(["make", "-n", "_build", "NAME=both"], cwd=REPO, check=True, capture_output=True, text=True)
    assert shown.stdout.count("rm -rf") == 2  # dist and build, before either app
    assert "npm run build" in shown.stdout


@pytest.fixture
def stamped_repo(tmp_path, tools):
    repo = tmp_path / "repo"
    for package in ("vmn", "vmn-exp", "vmn-exp-sdk"):
        (repo / "packages" / package).mkdir(parents=True)
        (repo / "packages" / package / "pyproject.toml").write_text('version = "0"\n')
    version_py = repo / "packages/vmn/src/version_stamp/version.py"
    version_py.parent.mkdir(parents=True)
    version_py.write_text('version = "0"\n')
    shutil.copy(os.path.join(REPO, "build_dist.sh"), repo)

    def commit(*subjects):
        for subject in subjects:
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
                            "--allow-empty", "-m", subject], cwd=repo, env=tools[1], check=True)

    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=repo, env=tools[1], check=True)
    commit("code")

    def build(app):
        done = subprocess.run(["./build_dist.sh", app, "dist"], cwd=repo, env=tools[1], capture_output=True, text=True)
        built = [line for line in tools[0].read_text().splitlines() if line.startswith("uv")]
        return done.returncode, built

    return commit, build


def test_vmn_builds_at_its_own_version_under_the_vmn_exp_stamp(stamped_repo):
    commit, build = stamped_repo
    commit("vmn: Stamped version 0.11.3-rc.1", "vmn_exp: Stamped version 0.1.38-rc.1")
    assert build("vmn") == (0, ['uv packages/vmn "0.11.3-rc.1"'])


def test_vmn_does_not_build_when_code_came_after_its_stamp(stamped_repo):
    commit, build = stamped_repo
    commit("vmn: Stamped version 0.11.3-rc.1", "feat: more", "vmn_exp: Stamped version 0.1.38-rc.1")
    assert build("vmn") == (1, [])
