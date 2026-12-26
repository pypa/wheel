from __future__ import annotations

import platform
import stat
from pathlib import Path
from zipfile import ZipInfo

import pytest
from pytest import TempPathFactory

from wheel._commands.unpack import unpack
from wheel.wheelfile import WheelError, WheelFile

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

    with pytest.raises(WheelError, match="Unsafe path"):
        unpack(str(wheel_path), str(extract_path))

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
        # A member name made up entirely of ".." components must not be
        # remapped onto the unpack directory itself
        zinfo = ZipInfo("../")
        zinfo.external_attr = (0o777 | stat.S_IFDIR) << 16
        wf.writestr(zinfo, b"")

    extract_root_path = tmp_path_factory.mktemp("extract")
    unpack_path = extract_root_path / "test-1.0"
    unpack_path.mkdir()
    unpack_path.chmod(0o755)

    with pytest.raises(WheelError, match="Unsafe path"):
        unpack(str(wheel_path), str(extract_root_path))

    assert stat.S_IMODE(unpack_path.stat().st_mode) == 0o755


def _make_wheel(path: Path, members: list[tuple[str, bytes]]) -> Path:
    wheel_path = path / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        for name, contents in members:
            wf.writestr(name, contents)

    return wheel_path


@pytest.mark.parametrize(
    "member",
    [
        "../evil.txt",
        "subdir/../../evil.txt",
        "/evil.txt",
        "C:/evil.txt",
        "//server/share/evil.txt",
        "..\\evil.txt",
        "subdir\\..\\evil.txt",
    ],
)
def test_unpack_rejects_unsafe_member_names(tmp_path: Path, member: str) -> None:

    wheel_path = _make_wheel(tmp_path, [(member, b"malicious data")])
    dest = tmp_path / "dest"
    dest.mkdir()

    with pytest.raises(WheelError, match="Unsafe path"):
        unpack(str(wheel_path), str(dest))

    # The whole archive is validated before anything is written.
    assert not (dest / "test-1.0").exists()
    assert not (tmp_path / "evil.txt").exists()


@pytest.mark.parametrize(
    "members",
    [
        [("a/b.txt", b"one"), ("a/./b.txt", b"two")],
        [("a", b"file"), ("a/b.txt", b"nested")],
        [("a/b.txt", b"nested"), ("a", b"file")],
    ],
)
def test_unpack_rejects_conflicting_members(
    tmp_path: Path, members: list[tuple[str, bytes]]
) -> None:

    wheel_path = _make_wheel(tmp_path, members)
    dest = tmp_path / "dest"
    dest.mkdir()

    with pytest.raises(WheelError, match="(Duplicate|Conflicting) path"):
        unpack(str(wheel_path), str(dest))

    assert not (dest / "test-1.0").exists()


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support symlinks here"
)
def test_unpack_rejects_symlink_member(tmp_path: Path) -> None:

    wheel_path = tmp_path / "test-1.0-py3-none-any.whl"
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr(
            "test-1.0.dist-info/METADATA",
            "Metadata-Version: 2.4\nName: test\nVersion: 1.0\n",
        )
        zinfo = ZipInfo("link")
        zinfo.external_attr = (0o777 | stat.S_IFLNK) << 16
        wf.writestr(zinfo, b"/etc/passwd")

    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(WheelError, match="Unsupported file type"):
        unpack(str(wheel_path), str(dest))

    assert not (dest / "test-1.0").exists()


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support symlinks here"
)
def test_unpack_refuses_symlinked_directory(tmp_path: Path) -> None:

    wheel_path = _make_wheel(tmp_path, [("link/evil.txt", b"malicious data")])
    dest = tmp_path / "dest"
    outside = tmp_path / "outside"
    (dest / "test-1.0").mkdir(parents=True)
    outside.mkdir()
    (dest / "test-1.0" / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(WheelError, match="symlink"):
        unpack(str(wheel_path), str(dest))

    assert not (outside / "evil.txt").exists()
    # Nothing at all was extracted, not even the members before the bad one.
    assert not (dest / "test-1.0" / "test-1.0.dist-info").exists()


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support symlinks here"
)
def test_unpack_refuses_symlinked_file(tmp_path: Path) -> None:

    wheel_path = _make_wheel(tmp_path, [("victim.txt", b"malicious data")])
    dest = tmp_path / "dest"
    (dest / "test-1.0").mkdir(parents=True)
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"important data")
    victim.chmod(0o644)
    (dest / "test-1.0" / "victim.txt").symlink_to(victim)

    with pytest.raises(WheelError, match="symlink"):
        unpack(str(wheel_path), str(dest))

    assert victim.read_bytes() == b"important data"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644


@pytest.mark.skipif(
    platform.system() == "Windows", reason="Windows does not support symlinks here"
)
def test_unpack_refuses_symlinked_unpack_root(tmp_path: Path) -> None:

    wheel_path = _make_wheel(tmp_path, [("evil.txt", b"malicious data")])
    dest = tmp_path / "dest"
    outside = tmp_path / "outside"
    dest.mkdir()
    outside.mkdir()
    (dest / "test-1.0").symlink_to(outside, target_is_directory=True)

    with pytest.raises(WheelError, match="symlink"):
        unpack(str(wheel_path), str(dest))

    assert list(outside.iterdir()) == []
