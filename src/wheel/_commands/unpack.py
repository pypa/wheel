from __future__ import annotations

import ntpath
import os
import shutil
import stat
import time
from pathlib import Path
from zipfile import ZipInfo

from ..wheelfile import WheelError, WheelFile


def _member_parts(zinfo: ZipInfo) -> tuple[str, ...]:
    """Return the normalized path components of an archive member.

    A wheel is a ZIP archive, and the ZIP format specifies ``/`` as the only
    path separator, so a backslash is never a legitimate separator in a member
    name and must not be allowed to act as one on Windows. Names that are
    absolute, drive-qualified, UNC, or that contain a ``..`` component would
    be extracted outside the unpack directory; ``ZipFile.extract()`` silently
    remaps such names into the destination instead, which lets distinct
    members collide on the same extracted file and makes the unpacked tree
    differ from what the archive (and its ``RECORD``) describes. Reject them
    outright, as pip's installer and setuptools' archive extraction do.
    """
    name = zinfo.filename
    if (
        not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or ntpath.splitdrive(name)[0]
    ):
        raise WheelError(f"Unsafe path in wheel archive: {name!r}")

    parts = tuple(part for part in name.split("/") if part not in ("", "."))
    if not parts or ".." in parts:
        raise WheelError(f"Unsafe path in wheel archive: {name!r}")

    return parts


def _validate_members(
    filelist: list[ZipInfo],
) -> list[tuple[ZipInfo, tuple[str, ...], bool]]:
    """Validate every member before anything is written to disk.

    Checking the whole archive up front means a malicious wheel is rejected
    as a whole, rather than leaving a partially extracted tree behind.
    """
    members: list[tuple[ZipInfo, tuple[str, ...], bool]] = []
    seen: dict[tuple[str, ...], bool] = {}
    ancestors: set[tuple[str, ...]] = set()
    for zinfo in filelist:
        parts = _member_parts(zinfo)
        is_dir = zinfo.filename.endswith("/")

        # Only regular files and directories may be extracted. A member
        # recorded as a symlink, FIFO, device or socket has no legitimate
        # place in a wheel; materializing it as a regular file (which is
        # what ZipFile.extract() does) silently changes its meaning.
        # Entries with no Unix file type at all (typically created on
        # Windows) are still accepted.
        mode = zinfo.external_attr >> 16
        file_type = stat.S_IFMT(mode)
        if file_type and file_type not in (stat.S_IFREG, stat.S_IFDIR):
            raise WheelError(
                f"Unsupported file type in wheel archive: {zinfo.filename!r}"
            )
        if is_dir and file_type == stat.S_IFREG:
            raise WheelError(f"Directory member recorded as a file: {zinfo.filename!r}")

        if parts in seen:
            raise WheelError(f"Duplicate path in wheel archive: {zinfo.filename!r}")
        # A file may not also be a directory prefix of another member, and
        # vice versa; otherwise extraction order decides what ends up on
        # disk.
        for depth in range(1, len(parts)):
            if seen.get(parts[:depth]) is False:
                raise WheelError(
                    f"Conflicting paths in wheel archive: {zinfo.filename!r}"
                )
        if not is_dir and parts in ancestors:
            raise WheelError(f"Conflicting paths in wheel archive: {zinfo.filename!r}")

        seen[parts] = is_dir
        ancestors.update(parts[:depth] for depth in range(1, len(parts)))
        members.append((zinfo, parts, is_dir))

    return members


def _check_no_symlinks(root: Path, parts: tuple[str, ...]) -> Path:
    """Return ``root`` joined with ``parts``, refusing to follow symlinks.

    The destination directory itself is chosen by the user and may be
    reached through a symlink, but nothing below it may be one: a symlink
    planted in a shared or previously used destination directory would
    otherwise let a wheel write to, and chmod, files outside the unpack
    tree (the extraction counterpart of CVE-2026-24049).
    """
    target = root
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise WheelError(f"Refusing to extract through symlink: {target}")
    return target


def _ensure_dirs(root: Path, parts: tuple[str, ...]) -> None:
    """Create directories below ``root``, one component at a time.

    Creating them component by component (instead of ``mkdir(parents=True)``)
    lets each existing component be checked for being a symlink immediately
    before it is relied on.
    """
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise WheelError(f"Refusing to extract through symlink: {current}")
        try:
            current.mkdir()
        except FileExistsError:
            if not current.is_dir():
                raise WheelError(
                    f"Cannot extract over non-directory: {current}"
                ) from None


def _extract_member(
    wf: WheelFile, zinfo: ZipInfo, root: Path, parts: tuple[str, ...]
) -> Path:
    _ensure_dirs(root, parts[:-1])
    target = _check_no_symlinks(root, parts)

    # O_NOFOLLOW closes the gap between the symlink check above and opening
    # the file, on platforms that support it.
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o666)
    except OSError as e:
        raise WheelError(f"Cannot extract {zinfo.filename!r}: {e}") from e

    try:
        with os.fdopen(fd, "wb") as outfile, wf.open(zinfo) as infile:
            shutil.copyfileobj(infile, outfile)
            # Set permissions to the same values as they were set in the
            # archive, on the open file so a swapped path cannot redirect
            # the chmod. Masking to 0o777 drops any setuid/setgid/sticky
            # bits recorded in the archive. We have to do this manually due
            # to https://github.com/python/cpython/issues/59999
            permissions = zinfo.external_attr >> 16 & 0o777
            if hasattr(os, "fchmod"):
                os.fchmod(outfile.fileno(), permissions)
            else:  # pragma: no cover - Windows has no fchmod()
                outfile.flush()
                target.chmod(permissions)
    except BaseException:
        # Do not leave a partially written file behind, for example when
        # the RECORD hash check fails at the end of the member.
        target.unlink(missing_ok=True)
        raise

    _set_mtime(zinfo, target)
    return target


def _set_mtime(zinfo: ZipInfo, target: Path) -> None:
    # ZipFile.extract() sets the modification time from the archive; keep
    # doing so now that extraction is done manually.
    date_time = time.mktime(zinfo.date_time + (0, 0, -1))
    os.utime(target, (date_time, date_time))


def unpack(path: str, dest: str = ".") -> None:
    """Unpack a wheel.

    Wheel content will be unpacked to {dest}/{name}-{ver}, where {name}
    is the package name and {ver} its version.

    :param path: The path to the wheel.
    :param dest: Destination directory (default to current directory).
    """
    with WheelFile(path) as wf:
        namever = wf.parsed_filename.group("namever")
        if namever in (".", "..") or "/" in namever or "\\" in namever:
            raise WheelError(f"Unsafe wheel file name: {path!r}")

        # The destination is user-chosen, so resolve it once; everything
        # below it must then stay inside it without following symlinks.
        destination = Path(dest).resolve() / namever
        if destination.is_symlink():
            raise WheelError(f"Refusing to unpack through symlink: {destination}")

        members = _validate_members(wf.filelist)
        for _zinfo, parts, _is_dir in members:
            _check_no_symlinks(destination, parts)

        print(f"Unpacking to: {Path(dest) / namever}...", end="", flush=True)
        destination.mkdir(parents=True, exist_ok=True)
        if destination.is_symlink() or not destination.is_dir():
            raise WheelError(f"Refusing to unpack through symlink: {destination}")

        directories: list[tuple[ZipInfo, Path]] = []
        for zinfo, parts, is_dir in members:
            if is_dir:
                _ensure_dirs(destination, parts)
                target = _check_no_symlinks(destination, parts)
                directories.append((zinfo, target))
            else:
                _extract_member(wf, zinfo, destination, parts)

        # Apply directory permissions and timestamps last, deepest first,
        # so a read-only directory in the archive cannot block extraction
        # of its own contents.
        for zinfo, target in sorted(
            directories, key=lambda item: len(item[1].parts), reverse=True
        ):
            if target.is_symlink():
                raise WheelError(f"Refusing to extract through symlink: {target}")
            permissions = zinfo.external_attr >> 16 & 0o777
            target.chmod(permissions)
            _set_mtime(zinfo, target)

    print("OK")
