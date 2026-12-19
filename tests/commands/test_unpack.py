from __future__ import annotations

import platform
import stat
from pathlib import Path
from zipfile import ZipInfo

import pytest
from pytest import TempPathFactory

from wheel.wheelfile import WheelFile

from .util import run_command


def test_unpack(tmp_path_factory: TempPathFactory) -> None:
    wheel_path = tmp_path_factory.mktemp("build") / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        wf.writestr("test-1.0/package/__init__.py", "")
        wf.writestr("test-1.0/package/module.py", "print('hello world')\n")

    extract_path = tmp_path_factory.mktemp("extract")
    run_command("unpack", "--dest", extract_path, wheel_path)

    extract_path /= "test-1.0"
    assert extract_path.joinpath("test-1.0.dist-info", "METADATA").read_text(
        "utf-8"
    ) == ("Metadata-Version: 2.4\nName: test\nVersion: 1.0\n")
    assert (
        extract_path.joinpath("test-1.0", "package", "__init__.py").read_text("utf-8")
        == ""
    )
    assert extract_path.joinpath("test-1.0", "package", "module.py").read_text(
        "utf-8"
    ) == ("print('hello world')\n")


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support the executable bit"
)
def test_unpack_executable_bit(tmp_path: Path) -> None:
    wheel_path = tmp_path / "test-1.0-py3-none-any.whl"
    script_path = tmp_path / "script"
    script_path.write_bytes(b"test script")
    script_path.chmod(0o755)
    with WheelFile(wheel_path, "w") as wf:
        wf.write(str(script_path), "nested/script")

    script_path.unlink()
    script_path = tmp_path / "test-1.0" / "nested" / "script"
    run_command("unpack", "--dest", tmp_path, wheel_path)
    assert not script_path.is_dir()
    assert stat.S_IMODE(script_path.stat().st_mode) == 0o755


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support chmod()"
)
def test_chmod_outside_unpack_tree(tmp_path_factory: TempPathFactory) -> None:
    wheel_path = tmp_path_factory.mktemp("build") / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        wf.writestr("../../system-file", b"malicious data")

    extract_root_path = tmp_path_factory.mktemp("extract")
    system_file = extract_root_path / "system-file"
    extract_path = extract_root_path / "subdir"
    system_file.write_bytes(b"important data")
    system_file.chmod(0o755)
    run_command("unpack", "--dest", extract_path, wheel_path)

    assert system_file.read_bytes() == b"important data"
    assert stat.S_IMODE(system_file.stat().st_mode) == 0o755


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support chmod()"
)
def test_chmod_unpack_tree_root(tmp_path_factory: TempPathFactory) -> None:
    wheel_path = tmp_path_factory.mktemp("build") / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        # Every component of this member name is dropped by ZipFile.extract(),
        # leaving the unpack directory itself as the extraction target
        zinfo = ZipInfo("../")
        zinfo.external_attr = (0o777 | stat.S_IFDIR) << 16
        wf.writestr(zinfo, b"")

    extract_root_path = tmp_path_factory.mktemp("extract")
    unpack_path = extract_root_path / "test-1.0"
    unpack_path.mkdir()
    unpack_path.chmod(0o755)
    run_command("unpack", "--dest", extract_root_path, wheel_path)

    assert stat.S_IMODE(unpack_path.stat().st_mode) == 0o755


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support chmod()"
)
def test_unpack_no_unix_mode_bits(tmp_path_factory: TempPathFactory) -> None:
    wheel_path = tmp_path_factory.mktemp("build") / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        # DOS-only external_attr values, as written by zip tools on Windows:
        # no Unix mode bits at all
        zinfo = ZipInfo("payload.txt", date_time=(2020, 1, 1, 0, 0, 0))
        zinfo.external_attr = 0x20
        wf.writestr(zinfo, b"payload")
        zinfo = ZipInfo("subdir/", date_time=(2020, 1, 1, 0, 0, 0))
        zinfo.external_attr = 0x10
        wf.writestr(zinfo, b"")

    extract_path = tmp_path_factory.mktemp("extract")
    run_command("unpack", "--dest", extract_path, wheel_path)

    payload_path = extract_path / "test-1.0" / "payload.txt"
    assert payload_path.read_bytes() == b"payload"
    assert stat.S_IMODE(payload_path.stat().st_mode) & 0o400
    subdir_path = extract_path / "test-1.0" / "subdir"
    assert stat.S_IMODE(subdir_path.stat().st_mode) & 0o700 == 0o700


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support chmod()"
)
def test_unpack_stated_zero_unix_mode(tmp_path_factory: TempPathFactory) -> None:
    wheel_path = tmp_path_factory.mktemp("build") / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        # The file-type bits are present but the stated mode is 000: unlike
        # a DOS-only entry, this entry does state a Unix mode, so it is
        # still chmod-ed
        zinfo = ZipInfo("stated-zero.txt", date_time=(2020, 1, 1, 0, 0, 0))
        zinfo.external_attr = stat.S_IFREG << 16
        wf.writestr(zinfo, b"payload")
        # Setuid is masked out; only the rwx bits are applied
        zinfo = ZipInfo("setuid.txt", date_time=(2020, 1, 1, 0, 0, 0))
        zinfo.external_attr = (stat.S_IFREG | stat.S_ISUID | 0o755) << 16
        wf.writestr(zinfo, b"payload")

    extract_path = tmp_path_factory.mktemp("extract")
    run_command("unpack", "--dest", extract_path, wheel_path)

    stated_zero_path = extract_path / "test-1.0" / "stated-zero.txt"
    assert stat.S_IMODE(stated_zero_path.stat().st_mode) == 0o000
    setuid_path = extract_path / "test-1.0" / "setuid.txt"
    assert stat.S_IMODE(setuid_path.stat().st_mode) == 0o755
