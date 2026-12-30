from __future__ import annotations

import stat
import sys
import zipfile
from io import FileIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import pytest
from pytest import MonkeyPatch, TempPathFactory

from wheel.wheelfile import WheelError, WheelFile


@pytest.fixture
def wheel_path(tmp_path: Path) -> Path:
    return tmp_path.joinpath("test-1.0-py2.py3-none-any.whl")


@pytest.mark.parametrize(
    "filename",
    [
        "foo-2-py3-none-any.whl",
        "foo-2-py2.py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
    ],
)
def test_wheelfile_re(filename: str, tmp_path: Path) -> None:
    # Regression test for #208 and #485
    path = tmp_path / filename
    with WheelFile(path, "w") as wf:
        assert wf.parsed_filename.group("namever") == "foo-2"


@pytest.mark.parametrize(
    "filename",
    [
        "test.whl",
        "test-1.0.whl",
        "test-1.0-py2.whl",
        "test-1.0-py2-none.whl",
        "test-1.0-py2-none-any",
        "test-1.0-py 2-none-any.whl",
    ],
)
def test_bad_wheel_filename(filename: str) -> None:
    exc = pytest.raises(WheelError, WheelFile, filename)
    exc.match(f"^Bad wheel filename {filename!r}$")


def test_missing_record(wheel_path: Path) -> None:
    with ZipFile(wheel_path, "w") as zf:
        zf.writestr("hello/héllö.py", 'print("Héllö, w0rld!")\n')

    exc = pytest.raises(WheelError, WheelFile, wheel_path)
    exc.match("^Missing test-1.0.dist-info/RECORD file$")


def test_mixed_case_dist_info(tmp_path: Path) -> None:
    """Regression test: wheel filename has uppercase but .dist-info dir is lowercase.

    A wheel named ``Django-3.2.5.whl`` may contain ``django-3.2.5.dist-info/``
    inside (normalized). WheelFile should find RECORD case-insensitively.
    See `#411 <https://github.com/pypa/wheel/issues/411>`_.
    """
    wheel_path = tmp_path / "MixedCase-1.0-py3-none-any.whl"
    with ZipFile(wheel_path, "w", ZIP_DEFLATED) as zf:
        zf.writestr("mixedcase/__init__.py", "")
        # Use lowercase dist-info (as pip/build tools produce)
        zf.writestr("mixedcase-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\n")
        zf.writestr(
            "mixedcase-1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: MixedCase\nVersion: 1.0\n",
        )
        zf.writestr(
            "mixedcase-1.0.dist-info/RECORD",
            "mixedcase/__init__.py,,\n",
        )

    # Should not raise — this is the fix
    with WheelFile(wheel_path) as wf:
        assert wf.dist_info_path == "mixedcase-1.0.dist-info"
        assert wf.record_path == "mixedcase-1.0.dist-info/RECORD"


def test_unsupported_hash_algorithm(wheel_path: Path) -> None:
    with ZipFile(wheel_path, "w") as zf:
        zf.writestr("hello/héllö.py", 'print("Héllö, w0rld!")\n')
        zf.writestr(
            "test-1.0.dist-info/RECORD",
            "hello/héllö.py,sha000=bv-QV3RciQC2v3zL8Uvhd_arp40J5A9xmyubN34OVwo,25",
        )

    exc = pytest.raises(WheelError, WheelFile, wheel_path)
    exc.match("^Unsupported hash algorithm: sha000$")


@pytest.mark.parametrize(
    "algorithm, digest",
    [
        pytest.param("md5", "4J-scNa2qvSgy07rS4at-Q", id="md5"),
        pytest.param("sha1", "QjCnGu5Qucb6-vir1a6BVptvOA4", id="sha1"),
    ],
)
def test_weak_hash_algorithm(wheel_path: Path, algorithm: str, digest: str) -> None:
    hash_string = f"{algorithm}={digest}"
    with ZipFile(wheel_path, "w") as zf:
        zf.writestr("hello/héllö.py", 'print("Héllö, w0rld!")\n')
        zf.writestr("test-1.0.dist-info/RECORD", f"hello/héllö.py,{hash_string},25")

    exc = pytest.raises(WheelError, WheelFile, wheel_path)
    exc.match(rf"^Weak hash algorithm \({algorithm}\) is not permitted by PEP 427$")


@pytest.mark.parametrize(
    "algorithm, digest",
    [
        pytest.param(
            "sha256", "bv-QV3RciQC2v3zL8Uvhd_arp40J5A9xmyubN34OVwo", id="sha256"
        ),
        pytest.param(
            "sha384",
            "cDXriAy_7i02kBeDkN0m2RIDz85w6pwuHkt2PZ4VmT2PQc1TZs8Ebvf6eKDFcD_S",
            id="sha384",
        ),
        pytest.param(
            "sha512",
            "kdX9CQlwNt4FfOpOKO_X0pn_v1opQuksE40SrWtMyP1NqooWVWpzCE3myZTfpy8g2azZON_"
            "iLNpWVxTwuDWqBQ",
            id="sha512",
        ),
    ],
)
def test_testzip(wheel_path: Path, algorithm: str, digest: str) -> None:
    hash_string = f"{algorithm}={digest}"
    with ZipFile(wheel_path, "w") as zf:
        zf.writestr("hello/héllö.py", 'print("Héllö, world!")\n')
        zf.writestr("test-1.0.dist-info/RECORD", f"hello/héllö.py,{hash_string},25")

    with WheelFile(wheel_path) as wf:
        wf.testzip()


def test_testzip_missing_hash(wheel_path: Path) -> None:
    with ZipFile(wheel_path, "w") as zf:
        zf.writestr("hello/héllö.py", 'print("Héllö, world!")\n')
        zf.writestr("test-1.0.dist-info/RECORD", "")

    with WheelFile(wheel_path) as wf:
        exc = pytest.raises(WheelError, wf.testzip)
        exc.match("^No hash found for file 'hello/héllö.py'$")


def test_testzip_bad_hash(wheel_path: Path) -> None:
    with ZipFile(wheel_path, "w") as zf:
        zf.writestr("hello/héllö.py", 'print("Héllö, w0rld!")\n')
        zf.writestr(
            "test-1.0.dist-info/RECORD",
            "hello/héllö.py,sha256=bv-QV3RciQC2v3zL8Uvhd_arp40J5A9xmyubN34OVwo,25",
        )

    with WheelFile(wheel_path) as wf:
        exc = pytest.raises(WheelError, wf.testzip)
        exc.match("^Hash mismatch for file 'hello/héllö.py'$")


def test_write_str(wheel_path: Path) -> None:
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr("hello/héllö.py", 'print("Héllö, world!")\n')
        wf.writestr("hello/h,ll,.py", 'print("Héllö, world!")\n')

    with ZipFile(wheel_path, "r") as zf:
        infolist = zf.infolist()
        assert len(infolist) == 3
        assert infolist[0].filename == "hello/héllö.py"
        assert infolist[0].file_size == 25
        assert infolist[1].filename == "hello/h,ll,.py"
        assert infolist[1].file_size == 25
        assert infolist[2].filename == "test-1.0.dist-info/RECORD"

        record = zf.read("test-1.0.dist-info/RECORD")
        assert record.decode("utf-8") == (
            "hello/héllö.py,sha256=bv-QV3RciQC2v3zL8Uvhd_arp40J5A9xmyubN34OVwo,25\n"
            '"hello/h,ll,.py",sha256=bv-QV3RciQC2v3zL8Uvhd_arp40J5A9xmyubN34OVwo,25\n'
            "test-1.0.dist-info/RECORD,,\n"
        )


@pytest.mark.parametrize("compress_type", [None, ZIP_STORED])
def test_write_in_chunks(
    wheel_path: Path, monkeypatch: MonkeyPatch, compress_type: int | None
) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "315532800")
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 1024)
    source = wheel_path.with_name("data.bin")
    data = bytes(range(256)) * 8193
    source.write_bytes(data)

    class BoundedReader(FileIO):
        def read(self, size: int = -1) -> bytes:
            assert 0 < size < len(data)
            return super().read(size)

    monkeypatch.setattr("wheel.wheelfile.open", BoundedReader, raising=False)
    with WheelFile(wheel_path, "w") as wf:
        wf.write(str(source), "pkg/data.bin", compress_type)

    with WheelFile(wheel_path) as wf:
        assert wf.read("pkg/data.bin") == data

    with ZipFile(wheel_path) as zf:
        info = zf.getinfo("pkg/data.bin")
        assert info.date_time == (1980, 1, 1, 0, 0, 0)
        assert info.external_attr == source.stat().st_mode << 16
        assert info.compress_type == (
            ZIP_DEFLATED if compress_type is None else compress_type
        )
        assert info.file_size == len(data)

    if compress_type == ZIP_STORED:
        archive = wheel_path.read_bytes()
        info = ZipInfo("pkg/data.bin", date_time=(1980, 1, 1, 0, 0, 0))
        info.external_attr = source.stat().st_mode << 16
        info.compress_type = ZIP_STORED
        with WheelFile(wheel_path, "w") as wf:
            wf.writestr(info, data)

        assert wheel_path.read_bytes() == archive


@pytest.mark.parametrize("error", [None, OSError, KeyboardInterrupt])
def test_write_short_read(
    wheel_path: Path, monkeypatch: MonkeyPatch, error: type[BaseException] | None
) -> None:
    source = wheel_path.with_name("short.bin")
    source.write_bytes(b"x" * 2**20)

    class ShortReader(FileIO):
        def read(self, size: int = -1) -> bytes:
            if not self.tell():
                return super().read(1)
            if error is not None:
                raise error("source read failed")
            return b""

    monkeypatch.setattr("wheel.wheelfile.open", ShortReader, raising=False)
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr("before", b"before")
        message = "source read failed" if error else "Unexpected end of file"
        with pytest.raises(error or OSError, match=message):
            wf.write(str(source), "short")
        with pytest.raises(ValueError):
            wf.writestr("after", b"after")

    with pytest.raises(WheelError, match="Missing .*RECORD"):
        WheelFile(wheel_path)


@pytest.mark.parametrize("failure", ["read", "close"])
def test_failed_input_does_not_change_existing_wheel(
    wheel_path: Path, monkeypatch: MonkeyPatch, failure: str
) -> None:
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr("before", b"before")
    archive = wheel_path.read_bytes()
    source = wheel_path.with_name("large.bin")
    source.write_bytes(b"x" * 2**20)

    class FaultyInput(FileIO):
        def read(self, size: int = -1) -> bytes:
            if failure == "read":
                raise OSError("source read failed")
            return super().read(size)

        def close(self) -> None:
            super().close()
            if failure == "close":
                raise OSError("source close failed")

    monkeypatch.setattr("wheel.wheelfile.open", FaultyInput, raising=False)
    with (
        WheelFile(wheel_path, "a") as wf,
        pytest.raises(OSError, match=f"source {failure} failed"),
    ):
        wf.write(str(source), "large")

    assert wheel_path.read_bytes() == archive


def test_write_close_error(wheel_path: Path, monkeypatch: MonkeyPatch) -> None:
    source = wheel_path.with_name("large.bin")
    data = b"x" * 2**20
    source.write_bytes(data)

    class CloseError(FileIO):
        def close(self) -> None:
            super().close()
            raise OSError("source close failed")

    monkeypatch.setattr("wheel.wheelfile.open", CloseError, raising=False)
    with WheelFile(wheel_path, "w") as wf:
        wf.writestr("before", b"before")
        with pytest.raises(OSError, match="source close failed"):
            wf.write(str(source), "large")

    with WheelFile(wheel_path) as wf:
        assert wf.read("large") == data


def test_write_own_archive(wheel_path: Path, monkeypatch: MonkeyPatch) -> None:
    class SnapshotReader(FileIO):
        def read(self, size: int = -1) -> bytes:
            chunk = super().read(size)
            assert self.tell() <= len(snapshot)
            return chunk

    with WheelFile(wheel_path, "w", compression=ZIP_STORED) as wf:
        wf.writestr("before", b"x" * (2**20 + 1))
        snapshot = wheel_path.read_bytes()
        monkeypatch.setattr("wheel.wheelfile.open", SnapshotReader, raising=False)
        wf.write(str(wheel_path), "snapshot")

    with WheelFile(wheel_path) as wf:
        assert wf.read("snapshot") == snapshot


def test_timestamp(
    tmp_path_factory: TempPathFactory, wheel_path: Path, monkeypatch: MonkeyPatch
) -> None:
    # An environment variable can be used to influence the timestamp on
    # TarInfo objects inside the zip.  See issue #143.
    build_dir = tmp_path_factory.mktemp("build")
    for filename in ("one", "two", "three"):
        build_dir.joinpath(filename).write_text(filename + "\n", encoding="utf-8")

    # The earliest date representable in TarInfos, 1980-01-01
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "315576060")

    with WheelFile(wheel_path, "w") as wf:
        wf.write_files(str(build_dir))

    with ZipFile(wheel_path, "r") as zf:
        for info in zf.infolist():
            assert info.date_time[:3] == (1980, 1, 1)
            assert info.compress_type == ZIP_DEFLATED


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows does not support UNIX-like permissions"
)
def test_attributes(tmp_path_factory: TempPathFactory, wheel_path: Path) -> None:
    # With the change from ZipFile.write() to .writestr(), we need to manually
    # set member attributes.
    build_dir = tmp_path_factory.mktemp("build")
    files = (("foo", 0o644), ("bar", 0o755))
    for filename, mode in files:
        path = build_dir.joinpath(filename)
        path.write_text(filename + "\n", encoding="utf-8")
        path.chmod(mode)

    with WheelFile(wheel_path, "w") as wf:
        wf.write_files(str(build_dir))

    with ZipFile(wheel_path, "r") as zf:
        for filename, mode in files:
            info = zf.getinfo(filename)
            assert info.external_attr == (mode | stat.S_IFREG) << 16
            assert info.compress_type == ZIP_DEFLATED

        info = zf.getinfo("test-1.0.dist-info/RECORD")
        assert info.external_attr == (0o664 | stat.S_IFREG) << 16
