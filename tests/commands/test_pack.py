from __future__ import annotations

import email.policy
import os
import pathlib
import sys
from email.generator import BytesGenerator
from email.message import Message
from email.parser import BytesParser
from io import StringIO
from subprocess import CalledProcessError
from zipfile import Path, ZipFile

import pytest
from pytest import TempPathFactory

from wheel._commands import main

from .util import run_command

THISDIR = os.path.dirname(__file__)
TESTWHEEL_NAME = "test-1.0-py2.py3-none-any.whl"
TESTWHEEL_PATH = os.path.join(THISDIR, "..", "testdata", TESTWHEEL_NAME)


@pytest.mark.filterwarnings("error:Duplicate name")
@pytest.mark.parametrize(
    "build_tag_arg, existing_build_tag, filename",
    [
        pytest.param(None, None, "test-1.0-py2.py3-none-any.whl", id="nobuildnum"),
        pytest.param("2b", None, "test-1.0-2b-py2.py3-none-any.whl", id="newbuildarg"),
        pytest.param(None, "3", "test-1.0-3-py2.py3-none-any.whl", id="oldbuildnum"),
        pytest.param("", "3", "test-1.0-py2.py3-none-any.whl", id="erasebuildnum"),
    ],
)
def test_pack(
    tmp_path_factory: TempPathFactory,
    tmp_path: Path,
    build_tag_arg: str | None,
    existing_build_tag: str | None,
    filename: str,
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        old_record = zf.read("test-1.0.dist-info/RECORD")
        old_record_lines = sorted(
            line.rstrip()
            for line in old_record.split(b"\n")
            if line and not line.startswith(b"test-1.0.dist-info/WHEEL,")
        )
        zf.extractall(unpack_dir)

    if existing_build_tag:
        # Add the build number to WHEEL
        wheel_file_path = unpack_dir.joinpath("test-1.0.dist-info").joinpath("WHEEL")
        wheel_file_content = wheel_file_path.read_bytes()
        assert b"Build" not in wheel_file_content
        wheel_file_content += b"Build: 3\r\n"
        wheel_file_path.write_bytes(wheel_file_content)

    args = ["--dest", tmp_path, unpack_dir]
    if build_tag_arg is not None:
        (args.insert(3, "--build"),)
        args.insert(4, build_tag_arg)

    run_command("pack", *args)
    new_wheel_path = tmp_path.joinpath(filename)
    assert new_wheel_path.is_file()

    with ZipFile(new_wheel_path) as zf:
        new_record = zf.read("test-1.0.dist-info/RECORD")
        new_record_lines = sorted(
            line.rstrip()
            for line in new_record.split(b"\n")
            if line and not line.startswith(b"test-1.0.dist-info/WHEEL,")
        )

        parser = BytesParser(policy=email.policy.compat32)
        new_wheel_file_content = parser.parsebytes(zf.read("test-1.0.dist-info/WHEEL"))

    assert new_record_lines == old_record_lines

    # Line endings and trailing blank line will depend on whether WHEEL
    # was modified.  Circumvent this by comparing parsed key/value pairs.
    expected_wheel_content = Message()
    expected_wheel_content["Wheel-Version"] = "1.0"
    expected_wheel_content["Generator"] = "bdist_wheel (0.30.0)"
    expected_wheel_content["Root-Is-Purelib"] = "false"
    expected_wheel_content["Tag"] = "py2-none-any"
    expected_wheel_content["Tag"] = "py3-none-any"
    expected_build_num = (
        build_tag_arg if build_tag_arg is not None else existing_build_tag
    )
    if expected_build_num:
        expected_wheel_content["Build"] = expected_build_num

    assert sorted(new_wheel_file_content.items()) == sorted(
        expected_wheel_content.items()
    )


@pytest.mark.parametrize(
    "local_version_arg, existing_local_version, filename, expected_version",
    [
        pytest.param(
            "l0.cal",
            None,
            "test-1.0+l0.cal-py2.py3-none-any.whl",
            "1.0+l0.cal",
            id="addlocal",
        ),
        pytest.param(
            "new",
            "old",
            "test-1.0+new-py2.py3-none-any.whl",
            "1.0+new",
            id="replacelocal",
        ),
        pytest.param(
            "",
            "old",
            "test-1.0-py2.py3-none-any.whl",
            "1.0",
            id="removelocal",
        ),
    ],
)
def test_pack_local_version(
    tmp_path_factory: TempPathFactory,
    tmp_path: Path,
    local_version_arg: str,
    existing_local_version: str | None,
    filename: str,
    expected_version: str,
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    dist_info_dir = unpack_dir.joinpath("test-1.0.dist-info")
    if existing_local_version:
        existing_version = f"1.0+{existing_local_version}"
        new_dist_info_dir = unpack_dir.joinpath(f"test-{existing_version}.dist-info")
        dist_info_dir.rename(new_dist_info_dir)
        dist_info_dir = new_dist_info_dir

        wheel_file_path = dist_info_dir.joinpath("WHEEL")
        wheel_file_content = wheel_file_path.read_bytes()
        assert b"Build" not in wheel_file_content

        metadata_path = dist_info_dir.joinpath("METADATA")
        metadata = BytesParser(policy=email.policy.compat32).parsebytes(
            metadata_path.read_bytes()
        )
        del metadata["Version"]
        metadata["Version"] = existing_version
        with open(metadata_path, "wb") as f:
            BytesGenerator(f, maxheaderlen=0).flatten(metadata)

    args = ["--dest", tmp_path, unpack_dir, "--local-version", local_version_arg]
    run_command("pack", *args)
    new_wheel_path = tmp_path.joinpath(filename)
    assert new_wheel_path.is_file()

    with ZipFile(new_wheel_path) as zf:
        dist_info_prefix = f"test-{expected_version}.dist-info"
        parser = BytesParser(policy=email.policy.compat32)
        metadata = parser.parsebytes(zf.read(f"{dist_info_prefix}/METADATA"))
        assert metadata["Version"] == expected_version

        wheel_file_content = parser.parsebytes(zf.read(f"{dist_info_prefix}/WHEEL"))
        assert wheel_file_content["Wheel-Version"] == "1.0"


def test_pack_local_version_rejects_hyphen(
    tmp_path_factory: TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    argv = [
        "wheel",
        "pack",
        "--dest",
        str(tmp_path),
        str(unpack_dir),
        "--local-version",
        "bad-local",
    ]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        returncode = main()

    assert returncode == 1
    assert "bad-local" in stderr.getvalue()


def test_pack_local_version_rejects_invalid(
    tmp_path_factory: TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    argv = [
        "wheel",
        "pack",
        "--dest",
        str(tmp_path),
        str(unpack_dir),
        "--local-version",
        "!invalid",
    ]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        returncode = main()

    assert returncode == 1
    assert "!invalid" in stderr.getvalue()


@pytest.mark.parametrize(
    "build_tag, error",
    [
        pytest.param("foo", "build tag must begin with a digit", id="digitstart"),
        pytest.param("1-f", "invalid character ('-') in build tag", id="hyphen"),
    ],
)
def test_pack_invalid_build_tag(
    tmp_path_factory: TempPathFactory, tmp_path: Path, build_tag: str, error: str
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    with pytest.raises(CalledProcessError) as exc_info:
        run_command(
            "pack",
            "--dest",
            tmp_path,
            unpack_dir,
            "--build-number",
            build_tag,
            catch_systemexit=False,
        )

    exc = exc_info.value
    assert exc.returncode == 2
    assert f"error: argument --build-number: {error}" in exc.stderr


def assert_only_original_dist_info(unpack_dir: pathlib.Path) -> None:
    dist_info_dirs = sorted(
        p.name for p in unpack_dir.iterdir() if p.name.endswith(".dist-info")
    )
    assert dist_info_dirs == ["test-1.0.dist-info"]


def test_pack_local_version_missing_metadata_leaves_directory(
    tmp_path_factory: TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    (unpack_dir / "test-1.0.dist-info" / "METADATA").unlink()

    argv = [
        "wheel",
        "pack",
        "--dest",
        str(tmp_path),
        str(unpack_dir),
        "--local-version",
        "l0.cal",
    ]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        returncode = main()

    assert returncode == 1
    assert "Missing test-1.0.dist-info/METADATA file" in stderr.getvalue()
    assert_only_original_dist_info(unpack_dir)


def test_pack_local_version_missing_wheel_leaves_directory(
    tmp_path_factory: TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    (unpack_dir / "test-1.0.dist-info" / "WHEEL").unlink()

    argv = [
        "wheel",
        "pack",
        "--dest",
        str(tmp_path),
        str(unpack_dir),
        "--local-version",
        "l0.cal",
    ]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        returncode = main()

    assert returncode == 1
    assert "Missing test-1.0.dist-info/WHEEL file" in stderr.getvalue()
    assert_only_original_dist_info(unpack_dir)


def test_pack_local_version_no_tags_leaves_directory(
    tmp_path_factory: TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    wheel_file_path = unpack_dir / "test-1.0.dist-info" / "WHEEL"
    wheel_file_path.write_bytes(
        b"".join(
            line
            for line in wheel_file_path.read_bytes().splitlines(keepends=True)
            if not line.startswith(b"Tag:")
        )
    )

    argv = [
        "wheel",
        "pack",
        "--dest",
        str(tmp_path),
        str(unpack_dir),
        "--local-version",
        "l0.cal",
    ]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        returncode = main()

    assert returncode == 1
    assert "No tags present" in stderr.getvalue()
    assert_only_original_dist_info(unpack_dir)


def test_pack_local_version_pack_failure_leaves_directory(
    tmp_path_factory: TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unpack_dir = tmp_path_factory.mktemp("wheeldir")
    with ZipFile(TESTWHEEL_PATH) as zf:
        zf.extractall(unpack_dir)

    original_metadata = (unpack_dir / "test-1.0.dist-info" / "METADATA").read_bytes()
    original_wheel = (unpack_dir / "test-1.0.dist-info" / "WHEEL").read_bytes()

    # a destination whose parent is a file fails the write after the rename; Windows reports it as
    # FileNotFoundError where POSIX raises NotADirectoryError, so match OSError
    dest_file = tmp_path / "destfile"
    dest_file.write_bytes(b"not a directory")

    argv = [
        "wheel",
        "pack",
        "--dest",
        str(dest_file / "out"),
        str(unpack_dir),
        "--local-version",
        "l0.cal",
        "--build-number",
        "7",
    ]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        with pytest.raises(OSError):
            main()

    assert_only_original_dist_info(unpack_dir)
    dist_info = unpack_dir / "test-1.0.dist-info"
    assert (dist_info / "METADATA").read_bytes() == original_metadata
    assert (dist_info / "WHEEL").read_bytes() == original_wheel

    # a plain retry (no flags) must be equivalent to a clean pack: it succeeds
    # and the wheel it produces carries the original, unmodified metadata
    retry_dest = tmp_path / "retry"
    retry_dest.mkdir()
    argv = ["wheel", "pack", "--dest", str(retry_dest), str(unpack_dir)]
    stdout = StringIO()
    stderr = StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "argv", argv)
        m.setattr(sys, "stdout", stdout)
        m.setattr(sys, "stderr", stderr)
        main()
    (retry_whl,) = retry_dest.glob("*.whl")
    assert retry_whl.name == "test-1.0-py2.py3-none-any.whl"
    with ZipFile(retry_whl) as zf:
        assert zf.read("test-1.0.dist-info/METADATA") == original_metadata
        assert zf.read("test-1.0.dist-info/WHEEL") == original_wheel
