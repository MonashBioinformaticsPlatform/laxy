import tarfile
from pathlib import Path

import pytest

from laxy_downloader.core import untar_from_url_fragment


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
