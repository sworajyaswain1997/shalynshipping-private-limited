from shipdocs.config import AppPaths, default_data_root


def test_env_override_controls_data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIPDOCS_HOME", str(tmp_path / "x"))
    assert default_data_root() == (tmp_path / "x").resolve()


def test_ensure_creates_all_directories(tmp_path):
    p = AppPaths(tmp_path / "root")
    p.ensure()
    for d in (p.root, p.backups, p.template_store, p.working, p.logs):
        assert d.is_dir()
    assert p.database.parent == p.root


def test_default_output_under_data_root_when_overridden(paths):
    assert paths.default_output == paths.root / "Generated"
