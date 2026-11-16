from pathlib import Path

from mapi.config import load
from mapi.paths import bundle_root, is_frozen, relocate_under_data, user_data_dir
from mapi.server import WEB_DIR


def test_dev_paths_point_at_the_repo():
    root = bundle_root()
    assert (root / "config" / "mapi.toml").is_file()
    assert WEB_DIR == root / "web"
    assert WEB_DIR.is_dir()
    assert not is_frozen()
    assert user_data_dir() == root / "data"


def test_load_keeps_writable_journal_in_the_repo():
    cfg = load()
    assert cfg.root == bundle_root()
    assert cfg.journal_dir == cfg.root / "docs" / "diario"
    assert cfg.data_dir == cfg.root / "data"


def test_relocate_is_noop_when_not_frozen():
    root = bundle_root()
    path = root / "data" / "modelos" / "infinite"
    assert relocate_under_data(path, root, Path("C:/tmp/Infinite")) == path
