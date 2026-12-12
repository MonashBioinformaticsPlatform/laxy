import io
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from laxy_downloader.core import untar, untar_from_url_fragment, unzip


def _make_tar(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    (src / "reads").mkdir(parents=True)
    (src / "reads" / "a.fastq").write_text("@r1\n")
    tar_path = tmp_path / "data.tar"
    with tarfile.open(tar_path, "w") as tf:
        tf.add(src / "reads", arcname="reads")
    return tar_path


def test_fragment_extracts_single_member(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    untar_from_url_fragment(str(_make_tar(tmp_path)), str(out), "https://x/data.tar#reads/a.fastq")
    assert (out / "reads" / "a.fastq").read_text() == "@r1\n"


@pytest.mark.parametrize("fragment", ["--verbose", "-v", "/etc/passwd", "reads/../../x"])
def test_fragment_rejects_unsafe_member_names(tmp_path, fragment):
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError):
        untar_from_url_fragment(str(_make_tar(tmp_path)), str(out), f"https://x/data.tar#{fragment}")
    assert list(out.iterdir()) == []


def _tar_with(tmp_path: Path, *members) -> Path:
    tar_path = tmp_path / "evil.tar"
    with tarfile.open(tar_path, "w") as tf:
        for info, data in members:
            tf.addfile(info, io.BytesIO(data) if data is not None else None)
    return tar_path


def _link(name, target, kind=tarfile.SYMTYPE):
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = target
    return info, None


def _file(name, data=b"x"):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    return info, data


@pytest.mark.parametrize(
    "member",
    [
        _link("leak", "/etc/hostname"),
        _link("up", "../../.."),
        _link("hard", "/etc/hostname", tarfile.LNKTYPE),
        _file("../escape.txt"),
    ],
)
def test_untar_refuses_members_escaping_target(tmp_path, member):
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises((tarfile.FilterError, ValueError)):
        untar(str(_tar_with(tmp_path, member)), str(out))
    assert not (tmp_path / "escape.txt").exists()


def test_untar_absolute_member_lands_inside_target(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    untar(str(_tar_with(tmp_path, _file(str(tmp_path / "abs.txt")))), str(out))
    assert not (tmp_path / "abs.txt").exists()
    assert len(list(out.rglob("abs.txt"))) == 1


def test_untar_does_not_write_through_existing_symlink(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    cached = tmp_path / "cached_file"
    cached.write_bytes(b"original")
    (out / "reads.fastq").symlink_to(cached)
    with pytest.raises(tarfile.FilterError):
        untar(str(_tar_with(tmp_path, _file("reads.fastq", b"evil"))), str(out))
    assert cached.read_bytes() == b"original"


def test_untar_keeps_internal_symlinks(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    untar(str(_tar_with(tmp_path, _file("a.fastq"), _link("b.fastq", "a.fastq"))), str(out))
    assert (out / "b.fastq").read_bytes() == b"x"


def test_untar_checks_free_space(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr("shutil.disk_usage", lambda p: shutil._ntuple_diskusage(1, 1, 0))
    with pytest.raises(ValueError, match="free"):
        untar(str(_tar_with(tmp_path, _file("a.fastq"))), str(out))
    assert list(out.iterdir()) == []


def _zip_with(tmp_path: Path, entries) -> Path:
    zip_path = tmp_path / "evil.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for info, data in entries:
            zf.writestr(info, data)
    return zip_path


def test_unzip_extracts_and_never_overwrites(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("mine")
    unzip(str(_zip_with(tmp_path, [("reads/a.fastq", "@r1\n"), ("keep.txt", "theirs")])), str(out))
    assert (out / "reads" / "a.fastq").read_text() == "@r1\n"
    assert (out / "keep.txt").read_text() == "mine"


def test_unzip_refuses_traversal_and_symlinks(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError):
        unzip(str(_zip_with(tmp_path, [("../escape.txt", "x")])), str(out))
    link = zipfile.ZipInfo("leak")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValueError):
        unzip(str(_zip_with(tmp_path, [(link, "/etc/hostname")])), str(out))
    assert list(out.iterdir()) == []
