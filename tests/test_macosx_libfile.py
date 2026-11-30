from __future__ import annotations

import struct
from pathlib import Path

import pytest

from wheel import macosx_libfile
from wheel.macosx_libfile import calculate_macosx_platform_tag


def test_extract_macosx_min_system_version_from_fat_64(tmp_path: Path) -> None:
    cpu_type = 0x01000007
    minos = (11, 0, 0)
    encoded_version = (minos[0] << 16) | (minos[1] << 8) | minos[2]
    load_command = struct.pack(
        "<IIIIII",
        macosx_libfile.LC_BUILD_VERSION,
        24,
        1,
        encoded_version,
        encoded_version,
        0,
    )
    thin = (
        struct.pack(
            "<IiiIIIII",
            macosx_libfile.MH_MAGIC_64,
            cpu_type,
            0,
            2,
            1,
            len(load_command),
            0,
            0,
        )
        + load_command
    )
    fat_header = struct.pack(">II", macosx_libfile.FAT_MAGIC_64, 1)
    fat_arch = struct.pack(
        ">iiQQII",
        cpu_type,
        0,
        len(fat_header) + struct.calcsize(">iiQQII"),
        len(thin),
        14,
        0,
    )
    lib = tmp_path / "libfat.dylib"
    lib.write_bytes(fat_header + fat_arch + thin)

    assert macosx_libfile.extract_macosx_min_system_version(str(lib)) == minos


@pytest.mark.parametrize(
    ("dylib_count", "expected_form"),
    [
        pytest.param(1, "this file", id="single"),
        pytest.param(2, "these files", id="multiple"),
    ],
)
def test_calculate_macosx_platform_tag_files_form(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    dylib_count: int,
    expected_form: str,
) -> None:
    for index in range(dylib_count):
        tmp_path.joinpath(f"lib{index}.dylib").touch()

    monkeypatch.setattr(
        macosx_libfile,
        "extract_macosx_min_system_version",
        lambda path: (11, 0, 0),
    )

    tag = calculate_macosx_platform_tag(str(tmp_path), "macosx-10.9-x86_64")

    assert tag == "macosx_11_0_x86_64"
    warning = capsys.readouterr().err
    assert expected_form in warning
