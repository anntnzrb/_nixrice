"""Behavior of gatekeeper-approval through its command line, with faked macOS tools."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from conftest import shell_script

SCRIPT = Path(__file__).parents[1] / "gatekeeper-approval.py"

XCRUN = """\
printf 'xcrun %s\\n' "$*" >>"${CALLS}"
target=${4}
if [ "${2}" = validate ]; then
    case " ${VALID:-} " in
        *" ${target} "*) exit 0 ;;
    esac
    exit 65
fi
case " ${FAIL_STAPLE:-} " in
    *" ${target} "*) exit 1 ;;
esac
"""

SPCTL = """\
printf 'spctl %s\\n' "$*" >>"${CALLS}"
target=${4}
case " ${REJECT_ASSESSMENT:-} " in
    *" ${target} "*) exit 3 ;;
esac
"""

XATTR = """\
printf 'xattr %s\\n' "$*" >>"${CALLS}"
case ${1} in
    -p)
        if [ -z "${QUARANTINE_VALUE:-}" ]; then
            exit 1
        fi
        printf '%s\\n' "${QUARANTINE_VALUE}"
        ;;
    -rsw)
        case " ${FAIL_WRITE:-} " in
            *" ${4} "*) exit 1 ;;
        esac
        ;;
esac
"""


def harness(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """Install faked xcrun/spctl/xattr logging to CALLS.

    Returns:
        The calls log path and the environment to run the script under.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _ = shell_script(bin_dir / "xcrun", XCRUN)
    _ = shell_script(bin_dir / "spctl", SPCTL)
    _ = shell_script(bin_dir / "xattr", XATTR)
    calls = tmp_path / "calls"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
    }
    return calls, env


def run(
    tmp_path: Path,
    *args: str,
    env_extra: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the script with the harness.

    Returns:
        The completed process and the calls log path.
    """
    calls, env = harness(tmp_path)
    env.update(env_extra or {})
    result = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, calls


def calls_text(calls: Path) -> str:
    """Read the calls log, empty when absent.

    Returns:
        The logged calls.
    """
    return calls.read_text(encoding="utf-8") if calls.exists() else ""


def make_apps(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create the app, its nested helper app and an unrelated app.

    Returns:
        The app path, the helper path and the other app path.
    """
    app = tmp_path / "Tinycast.app"
    helper = app / "Contents" / "Helpers" / "Tinycast Dictation.app"
    other = tmp_path / "Other.app"
    helper.mkdir(parents=True)
    other.mkdir()
    return app, helper, other


def test_missing_app_makes_no_gatekeeper_calls(tmp_path: Path) -> None:
    result, calls = run(tmp_path, str(tmp_path / "Missing.app"))
    assert result.returncode == 0
    assert not calls.exists()


def test_unquarantined_app_left_alone(tmp_path: Path) -> None:
    app, _helper, _other = make_apps(tmp_path)
    result, calls = run(tmp_path, str(app))
    assert result.returncode == 0
    assert calls_text(calls) == f"xattr -p com.apple.quarantine {app}\n"


def test_unapproved_app_is_stapled_assessed_and_approved_recursively(
    tmp_path: Path,
) -> None:
    app, helper, _other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        env_extra={"QUARANTINE_VALUE": "0181;6b06eef8;;event-id"},
    )
    assert result.returncode == 0
    assert calls_text(calls) == (
        f"xattr -p com.apple.quarantine {app}\n"
        f"xcrun stapler validate -q {helper}\n"
        f"xcrun stapler staple -q {helper}\n"
        f"xcrun stapler validate -q {app}\n"
        f"xcrun stapler staple -q {app}\n"
        f"spctl --assess --type execute {app}\n"
        f"xattr -rsw com.apple.quarantine 01c1;6b06eef8;;event-id {app}\n"
    )


def test_already_valid_targets_are_not_restapled(tmp_path: Path) -> None:
    app, helper, _other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        env_extra={
            "QUARANTINE_VALUE": "0181;6b06eef8;;event-id",
            "VALID": f"{app} {helper}",
        },
    )
    assert result.returncode == 0
    assert calls_text(calls) == (
        f"xattr -p com.apple.quarantine {app}\n"
        f"xcrun stapler validate -q {helper}\n"
        f"xcrun stapler validate -q {app}\n"
        f"spctl --assess --type execute {app}\n"
        f"xattr -rsw com.apple.quarantine 01c1;6b06eef8;;event-id {app}\n"
    )


def test_approved_app_sees_no_network_or_writes(tmp_path: Path) -> None:
    app, _helper, _other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        env_extra={"QUARANTINE_VALUE": "01c1;6b06eef8;;event-id"},
    )
    assert result.returncode == 0
    assert calls_text(calls) == f"xattr -p com.apple.quarantine {app}\n"


def test_malformed_quarantine_warns_and_stays_unchanged(tmp_path: Path) -> None:
    app, _helper, _other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        env_extra={"QUARANTINE_VALUE": "bogus;6b06eef8;;event-id"},
    )
    assert result.returncode == 0
    assert f"gatekeeper-approval: {app} has malformed quarantine flags" in result.stderr
    assert calls_text(calls) == f"xattr -p com.apple.quarantine {app}\n"


def test_rejected_assessment_writes_no_approval(tmp_path: Path) -> None:
    app, _helper, _other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        env_extra={
            "QUARANTINE_VALUE": "0181;6b06eef8;;event-id",
            "REJECT_ASSESSMENT": str(app),
        },
    )
    assert result.returncode == 0
    assert f"gatekeeper-approval: {app} failed Gatekeeper assessment" in result.stderr
    assert "xattr -rsw" not in calls_text(calls)


def test_rejected_app_does_not_block_later_apps(tmp_path: Path) -> None:
    app, _helper, other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        str(other),
        env_extra={
            "QUARANTINE_VALUE": "0181;6b06eef8;;event-id",
            "REJECT_ASSESSMENT": str(app),
        },
    )
    assert result.returncode == 0
    assert (
        f"xattr -rsw com.apple.quarantine 01c1;6b06eef8;;event-id {other}\n"
        in calls_text(calls)
    )


def test_approval_write_failure_warns_without_aborting(tmp_path: Path) -> None:
    app, _helper, _other = make_apps(tmp_path)
    result, _calls = run(
        tmp_path,
        str(app),
        env_extra={
            "QUARANTINE_VALUE": "0181;6b06eef8;;event-id",
            "FAIL_WRITE": str(app),
        },
    )
    assert result.returncode == 0
    assert f"gatekeeper-approval: could not record approval for {app}" in result.stderr


def test_staple_failure_is_warning_only(tmp_path: Path) -> None:
    app, helper, _other = make_apps(tmp_path)
    result, calls = run(
        tmp_path,
        str(app),
        env_extra={
            "QUARANTINE_VALUE": "0181;6b06eef8;;event-id",
            "FAIL_STAPLE": f"{app} {helper}",
        },
    )
    assert result.returncode == 0
    log = calls_text(calls)
    assert f"xattr -rsw com.apple.quarantine 01c1;6b06eef8;;event-id {app}\n" in log
    assert f"gatekeeper-approval: could not staple {app}" in result.stderr
    assert f"gatekeeper-approval: could not staple {helper}" in result.stderr
