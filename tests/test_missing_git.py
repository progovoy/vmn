"""vmn needs git (#111): without it, the CLI reports what is missing instead of a traceback."""

import subprocess
import sys

GIT_MISSING_MSG = "Git executable not found"


def _run_without_git(*args, tmp_path):
    # An empty directory as PATH: there is no git executable to find.
    env = {
        "PATH": str(tmp_path),
        "PYTHONPATH": ":".join(sys.path),
        "HOME": str(tmp_path),
    }
    return subprocess.run(
        [sys.executable, *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_vmn_init_without_git_fails_with_a_message_not_a_traceback(tmp_path):
    result = _run_without_git("-m", "version_stamp.cli", "init", tmp_path=tmp_path)

    assert result.returncode == 1
    assert GIT_MISSING_MSG in result.stderr
    assert "Traceback" not in result.stderr


def test_the_console_script_entry_fails_the_same_way_without_git(tmp_path):
    code = "import sys; from version_stamp.cli import main; sys.exit(main())"
    result = _run_without_git("-c", code, "init", tmp_path=tmp_path)

    assert result.returncode == 1
    assert GIT_MISSING_MSG in result.stderr
    assert "Traceback" not in result.stderr
