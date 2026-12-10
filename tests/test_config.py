from importlib import resources
from pathlib import Path

import pytest

from offline_model_archive.config import ConfigError, find_config, load_config, parse_config

BASE = {
    "archive": {"root": "/tmp/archive"},
    "tiers": {"t0": "Edge"},
    "models": [{"id": "m1", "name": "M1", "tier": "t0", "repo": "org/m1", "include": ["*.gguf"]}],
}


def test_example_template_is_valid(tmp_path: Path) -> None:
    text = (
        resources.files("offline_model_archive").joinpath("templates/oma.example.toml").read_text()
    )
    cfg_file = tmp_path / "oma.toml"
    cfg_file.write_text(text.replace("/path/to/archive", str(tmp_path / "archive")))
    cfg = load_config(cfg_file)
    assert len(cfg.models) == 20
    assert [m.kind for m in cfg.models[:2]] == ["runtime", "runtime"]
    assert cfg.archive.mirrors == ("huggingface", "modelscope")
    assert cfg.reference and cfg.score_label.startswith("AA")
    assert all(m.tier in cfg.tiers for m in cfg.models)


def test_minimal_config_defaults() -> None:
    cfg = parse_config(BASE)
    assert cfg.archive.file_workers == 4
    assert cfg.dashboard.host == "127.0.0.1"
    assert cfg.models[0].include == ("*.gguf",)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.pop("archive"), "archive"),
        (lambda d: d["models"][0].update(tier="nope"), "not defined"),
        (lambda d: d["models"].append(dict(d["models"][0])), "duplicate"),
        (lambda d: d["models"][0].update(id="Bad Id"), "id must"),
        (lambda d: d["models"][0].pop("include"), "include"),
        (lambda d: d["models"][0].update(repo="not-a-repo"), "owner/name"),
        (lambda d: d["archive"].update(mirrors=["modelscope"]), "huggingface"),
        (lambda d: d["archive"].update(mirrors=["huggingface", "ftp"]), "unknown mirror"),
        (lambda d: d.update(models=[]), "at least one"),
    ],
)
def test_invalid_configs(mutate, message: str) -> None:  # type: ignore[no-untyped-def]
    import copy

    d = copy.deepcopy(BASE)
    mutate(d)
    with pytest.raises(ConfigError, match=message):
        parse_config(d)


def test_relative_root_is_relative_to_config(tmp_path: Path) -> None:
    d = dict(BASE, archive={"root": "store"})
    cfg = parse_config(d, source=tmp_path / "oma.toml")
    assert cfg.archive.root == (tmp_path / "store").resolve()


def test_find_config_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("OMA_CONFIG", raising=False)
    with pytest.raises(ConfigError, match="no config found"):
        find_config()
    (tmp_path / "oma.toml").write_text("")
    assert find_config() == tmp_path / "oma.toml"
    env_cfg = tmp_path / "env.toml"
    env_cfg.write_text("")
    monkeypatch.setenv("OMA_CONFIG", str(env_cfg))
    assert find_config() == env_cfg
    assert find_config(tmp_path / "explicit.toml") == tmp_path / "explicit.toml"


def test_invalid_toml(tmp_path: Path) -> None:
    f = tmp_path / "oma.toml"
    f.write_text("[archive\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(f)
