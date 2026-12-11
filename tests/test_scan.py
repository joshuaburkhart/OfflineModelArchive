import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import make_config, write_manifest

from offline_model_archive.config import ConfigError, ModelSpec, ScanSettings, parse_config
from offline_model_archive.manager import provenance_markdown
from offline_model_archive.manifest import FileEntry, load_manifest
from offline_model_archive.scan import catalog as C
from offline_model_archive.scan.catalog import AA_INDEX, Catalog, Score, normalize
from offline_model_archive.scan.frontier import Point, dominated_by, frontier
from offline_model_archive.scan.http import Fetcher
from offline_model_archive.scan.scanner import run_scan
from offline_model_archive.scan.sizes import find_build, gguf_groups, pick_quant, projector
from offline_model_archive.scan.store import effective_models, load_discovered

GB = 1_000_000_000


# ---------------- names and frontier ----------------
@pytest.mark.parametrize(
    "a,b",
    [
        ("Qwen: Qwen4 35B A3B (Xhigh)", "Qwen/Qwen4-35B-A3B"),
        ("Qwen4 35B A3B Xhigh", "unsloth/Qwen4-35B-A3B-GGUF"),
        ("DeepSeek V4.1 Flash 1017 Max", "deepseek-ai/DeepSeek-V4.1-Flash-1017"),
        ("GLM-5.3 (Max)", "zai-org/GLM-5.3"),
    ],
)
def test_normalize_joins_names(a: str, b: str) -> None:
    assert normalize(a) == normalize(b)


def test_frontier_and_domination() -> None:
    pts = [
        Point("small", 10, 5),
        Point("mid", 20, 20),
        Point("waste", 15, 50),
        Point("big", 30, 300),
    ]
    assert [p.name for p in frontier(pts)] == ["small", "mid", "big"]
    assert dominated_by(Point("x", 18, 25), pts).name == "mid"  # type: ignore[union-attr]
    assert (
        dominated_by(Point("cheaper", 20, 10), pts) is None
    )  # same score, smaller: extends frontier
    assert dominated_by(Point("better", 25, 40), pts) is None
    assert dominated_by(Point("tiny", 3, 1), pts) is None


# ---------------- source parsers ----------------
class FakeFetcher(Fetcher):
    def __init__(self, routes: dict[str, Any]) -> None:
        super().__init__(cache_dir=None, sleep=lambda _s: None)
        self.routes = routes

    def get(self, url: str, headers: dict[str, str] | None = None) -> tuple[bytes, bool, float]:
        for prefix, body in self.routes.items():
            if url.startswith(prefix):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                return data, False, 1.0
        import httpx

        raise httpx.HTTPError(f"no route for {url}")


def eci_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "epoch_capabilities_index/eci_scores.csv",
            "Model,Display name,eci,Accessibility group\nx,GLM 5.3,156.9,Open weights\n",
        )
    return buf.getvalue()


ROUTES = {
    C.OPENROUTER_URL: {"data": [
        {"id": "z-ai/glm-5.3", "canonical_slug": "z-ai/glm-5.3", "name": "Z.ai: GLM 5.3", "hugging_face_id": "zai-org/GLM-5.3",
         "is_open_weight": True, "created": 1790000000, "benchmarks": {"artificial_analysis": {"intelligence_index": 32}}},
        {"id": "z-ai/glm-5.3:tee", "canonical_slug": "z-ai/glm-5.3", "name": "Z.ai: GLM 5.3", "hugging_face_id": "zai-org/GLM-5.3"},
        {"id": "acme/closed", "name": "Acme: Closed", "hugging_face_id": None, "is_open_weight": False,
         "benchmarks": {"artificial_analysis": {"intelligence_index": 60}}},
    ]},
    C.AA_URL: {"intelligence_index_version": 5, "pagination": {"total_pages": 1},
                "data": [{"name": "GLM-5.3 (Max)", "slug": "glm-5-3", "release_date": "2026-08-18",
                          "model_creator": {"name": "Z AI"}, "evaluations": {"artificial_analysis_intelligence_index": 33}}]},
    C.EPOCH_MODELS_URL: b"Model,Domain,Organization,Publication date,Parameters,Open model weights?,Hugging Face developer id\n"
                        b"GLM-5.3,Language,Z.ai,2026-08-18,753000000000,Yes,zai-org\nAcme Closed,Language,Acme,2026-01-01,,No,\n",
    C.EPOCH_BENCH_URL: eci_zip(),
    C.LMARENA_ROWS_URL: {"num_rows_total": 1, "rows": [{"row": {"model_name": "glm-5.3", "license": "MIT", "rating": 1474.6, "category": "overall"}}]},
}  # fmt: skip


def test_catalog_joins_all_sources() -> None:
    cat = C.build_catalog(FakeFetcher(ROUTES), "key")
    assert all(s.ok for s in cat.statuses), [vars(s) for s in cat.statuses]
    e = cat.find("zai-org/GLM-5.3")
    assert e is not None and e.is_open and e.hf_repo == "zai-org/GLM-5.3"
    assert set(e.open_weights) == {"OpenRouter", "Epoch AI", "LMArena"}
    assert e.best(AA_INDEX).value == 33 and e.best(AA_INDEX).source == "Artificial Analysis API"  # type: ignore[union-attr]
    assert {s.metric for s in e.scores} == {AA_INDEX, C.EPOCH_ECI, C.ARENA_ELO}
    assert e.params == 753e9
    closed = cat.find("Acme: Closed")
    assert closed is not None and not closed.is_open


def test_catalog_survives_failing_source_and_missing_key() -> None:
    routes = {k: v for k, v in ROUTES.items() if k != C.EPOCH_BENCH_URL}
    cat = C.build_catalog(FakeFetcher(routes), None)
    by = {s.name: s for s in cat.statuses}
    assert by["Epoch Capabilities Index"].error and not by["Epoch Capabilities Index"].ok
    assert "no API key" in by["Artificial Analysis API"].note
    assert cat.find("GLM 5.3").best(AA_INDEX).value == 32  # type: ignore[union-attr]  # relayed


# ---------------- build selection ----------------
def f(path: str, size: int) -> SimpleNamespace:
    return SimpleNamespace(path=path, size=size)


TREE = [
    f("UD-Q4_K_XL/m-UD-Q4_K_XL-00001-of-00002.gguf", 10 * GB), f("UD-Q4_K_XL/m-UD-Q4_K_XL-00002-of-00002.gguf", 5 * GB),
    f("m-Q4_K_M.gguf", 14 * GB), f("m-Q8_0.gguf", 28 * GB), f("mmproj-F16.gguf", GB // 2), f("mmproj-BF16.gguf", GB // 2),
    f("MTP/mtp-Q8_0.gguf", GB), f("README.md", 100),
]  # fmt: skip


def test_gguf_grouping_and_preferences() -> None:
    groups = gguf_groups(TREE)
    assert set(groups) == {"UD-Q4_K_XL", "Q4_K_M", "Q8_0"}
    assert pick_quant(groups, ["IQ4_XS", "UD-Q4_K_XL", "Q4_K_M"]) == "UD-Q4_K_XL"
    assert pick_quant(groups, ["Q2_K"]) is None
    assert projector(TREE) == ("mmproj-F16.gguf", GB // 2)


class FakeHub:
    def __init__(
        self, repos: dict[str, list[Any]], quantized: dict[tuple[str, str], list[str]] | None = None
    ) -> None:
        self.repos, self.quantized = repos, quantized or {}

    def list_models(self, author: str = "", filter: str = "", **_: Any) -> list[Any]:
        base = filter.removeprefix("base_model:quantized:")
        return [SimpleNamespace(id=r) for r in self.quantized.get((author, base), [])]

    def model_info(self, repo_id: str, revision: str | None = None, **_: Any) -> Any:
        if repo_id not in self.repos:
            raise KeyError(repo_id)
        return SimpleNamespace(sha="rev-" + repo_id.split("/")[-1], gated=False,
                               card_data={"license": "mit", "base_model": "org/base"})  # fmt: skip

    def list_repo_tree(self, repo_id: str, **_: Any) -> list[Any]:
        return [SimpleNamespace(path=x.path, size=x.size, lfs=SimpleNamespace(sha256="a" * 64), blob_id="b" * 40)
                for x in self.repos[repo_id]]  # fmt: skip


def test_find_build_prefers_publisher_quant() -> None:
    hub = FakeHub({"org/base": [f("model.safetensors", 60 * GB)], "unsloth/base-GGUF": TREE},
                  {("unsloth", "org/base"): ["unsloth/base-GGUF"]})  # fmt: skip
    build, trail = find_build(hub, "org/base", ["unsloth"], ["UD-Q4_K_XL"], allow_original=True)
    assert build is not None and build.repo == "unsloth/base-GGUF" and build.quant == "UD-Q4_K_XL"
    assert build.size_bytes == 15 * GB + GB // 2 and build.extra == ["mmproj-F16.gguf"]
    assert any("chose UD-Q4_K_XL" in t for t in trail)


def test_find_build_falls_back_to_original_only_if_allowed() -> None:
    hub = FakeHub({"org/base": [f("model-00001.safetensors", 60 * GB), f("config.json", 10)]})
    assert find_build(hub, "org/base", ["unsloth"], ["Q4_K_M"], allow_original=False)[0] is None
    b, _ = find_build(hub, "org/base", ["unsloth"], ["Q4_K_M"], allow_original=True)
    assert b is not None and b.quant.startswith("original")


# ---------------- end-to-end scan ----------------
def scan_catalog() -> Catalog:
    cat = Catalog()

    def add(name: str, repo: str, score: float, open_: bool) -> None:
        e = cat.upsert(name, "OpenRouter", repo)
        e.open_weights["OpenRouter"] = open_
        e.scores.append(
            Score(AA_INDEX, score, "OpenRouter (relays Artificial Analysis)", "https://x", name)
        )

    add("Archived Model", "org/archived", 20, True)  # already in the archive
    add("Better Model", "org/better", 25, True)  # extends frontier
    add("Worse Model", "org/worse", 15, True)  # dominated
    add("Closed Model", "org/closed", 50, False)  # not open
    return cat


def scan_hub() -> FakeHub:
    def q4(gb: int) -> list[Any]:
        return [f(f"m-Q4_K_M-0000{i}-of-00002.gguf", gb * GB // 2) for i in (1, 2)] + [
            f("README.md", 10)
        ]

    return FakeHub(
        {
            "unsloth/better-GGUF": q4(30),
            "unsloth/worse-GGUF": q4(40),
            "org/better": [],
            "org/worse": [],
        },
        {
            ("unsloth", "org/better"): ["unsloth/better-GGUF"],
            ("unsloth", "org/worse"): ["unsloth/worse-GGUF"],
        },
    )


def scan_config(tmp_path: Path, **scan: Any) -> Any:
    from dataclasses import replace

    cfg = make_config(tmp_path / "archive")
    settings = ScanSettings(
        quant_preference=("Q4_K_M",), publishers=("unsloth",), max_model_gb=100, **scan
    )
    cfg = replace(cfg, scan=settings)
    write_manifest(cfg, {"archived": [FileEntry("a.gguf", 18 * GB)]})
    models = load_manifest(cfg.paths.manifest)
    models[0].upstream, models[0].score = "org/archived", 20
    from offline_model_archive.manifest import save_manifest

    save_manifest(cfg.paths.manifest, models)
    return cfg


def test_scan_adds_only_frontier_models_with_provenance(tmp_path: Path) -> None:
    cfg = scan_config(tmp_path)
    report = run_scan(
        cfg, hub=scan_hub(), fetcher=FakeFetcher({}), catalog=scan_catalog(), free_bytes=10**15
    )
    decisions = {c["name"]: (c["decision"], c["reason"]) for c in report["candidates"]}
    assert decisions["Better Model"][0] == "added"
    assert decisions["Worse Model"] == (
        "skip",
        "dominated by archived archived (20, 18.0 GB, ~20.9 GB VRAM)",
    )
    assert "Closed Model" not in decisions and "Archived Model" not in decisions
    disc = load_discovered(cfg)["models"]
    assert [d["repo"] for d in disc] == ["unsloth/better-GGUF"]
    prov = disc[0]["provenance"]
    assert (
        prov["score"]["source"].startswith("OpenRouter")
        and prov["size"]["source"] == "Hugging Face API"
    )
    manifest = {m.id: m for m in load_manifest(cfg.paths.manifest)}
    added = manifest[disc[0]["id"]]
    assert (
        added.origin == "scan"
        and added.revision == "rev-better-GGUF"
        and added.total_bytes == 30 * GB + 10
    )
    assert [m.id for m in effective_models(cfg)][-1] == disc[0]["id"]
    assert "SCAN" in cfg.paths.events.read_text()
    md = provenance_markdown(added)
    assert "automatic scan" in md and "OpenRouter" in md and "Hugging Face API" in md


def test_scan_is_idempotent_and_respects_dry_run(tmp_path: Path) -> None:
    cfg = scan_config(tmp_path)
    dry = run_scan(
        cfg,
        hub=scan_hub(),
        fetcher=FakeFetcher({}),
        catalog=scan_catalog(),
        add=False,
        free_bytes=10**15,
    )
    assert [c["decision"] for c in dry["candidates"] if c["name"] == "Better Model"] == ["suggest"]
    assert load_discovered(cfg)["models"] == []
    run_scan(
        cfg, hub=scan_hub(), fetcher=FakeFetcher({}), catalog=scan_catalog(), free_bytes=10**15
    )
    again = run_scan(
        cfg, hub=scan_hub(), fetcher=FakeFetcher({}), catalog=scan_catalog(), free_bytes=10**15
    )
    assert again["added"] == [] and len(load_discovered(cfg)["models"]) == 1  # never re-added


def test_scan_budgets_turn_adds_into_suggestions(tmp_path: Path) -> None:
    cfg = scan_config(tmp_path, budget_gb=20)
    report = run_scan(
        cfg, hub=scan_hub(), fetcher=FakeFetcher({}), catalog=scan_catalog(), free_bytes=10**15
    )
    better = next(c for c in report["candidates"] if c["name"] == "Better Model")
    assert better["decision"] == "suggest" and "storage limit" in better["reason"]
    cfg2 = scan_config(tmp_path / "b")
    low = run_scan(
        cfg2, hub=scan_hub(), fetcher=FakeFetcher({}), catalog=scan_catalog(), free_bytes=40 * GB
    )
    assert (
        next(c for c in low["candidates"] if c["name"] == "Better Model")["decision"] == "suggest"
    )


def test_scan_config_validation() -> None:
    base = {"archive": {"root": "/tmp/x"}, "tiers": {"t0": "T0"},
            "models": [{"id": "m", "name": "M", "tier": "t0", "repo": "o/m", "include": ["*.gguf"]}]}  # fmt: skip
    cfg = parse_config(
        {**base, "scan": {"metric": "epoch_eci", "tier_max_gb": {"t0": 20}, "budget_gb": 100}}
    )
    assert cfg.scan.metric == "epoch_eci" and cfg.scan.tier_max_gb == {"t0": 20.0}
    with pytest.raises(ConfigError, match="unknown metric"):
        parse_config({**base, "scan": {"metric": "vibes"}})
    with pytest.raises(ConfigError, match="not defined"):
        parse_config({**base, "scan": {"tier_max_gb": {"t9": 1}}})
    with pytest.raises(ConfigError, match="unknown source"):
        parse_config({**base, "scan": {"sources": ["openrouter", "rumors"]}})


def test_config_models_take_precedence_over_discovered(tmp_path: Path) -> None:
    from dataclasses import replace

    from offline_model_archive.scan.store import save_discovered

    cfg = make_config(tmp_path)
    cfg = replace(
        cfg, models=(ModelSpec(id="dup", name="Mine", tier="t0", repo="o/d", include=("*.gguf",)),)
    )
    save_discovered(cfg, {"models": [{"id": "dup", "name": "Scan", "tier": "t0", "repo": "o/x"},
                                     {"id": "new", "name": "New", "tier": "nope", "repo": "o/n"}], "ignored": []})  # fmt: skip
    specs = effective_models(cfg)
    assert [(s.id, s.name) for s in specs] == [("dup", "Mine"), ("new", "New")]
    assert specs[1].tier == "t0" and specs[1].origin == "scan"


def test_scan_does_not_add_models_the_archived_runtime_cannot_run(tmp_path: Path) -> None:
    from offline_model_archive.manifest import ManifestModel, save_manifest

    cfg = scan_config(tmp_path)
    models = load_manifest(cfg.paths.manifest)
    rt = ManifestModel(id="llama.cpp-b1", name="llama.cpp", tier="runtimes", tier_label="R", repo="ggml-org/llama.cpp",
                       revision="b1", kind="runtime", source="github", provides=["qwen3"])  # fmt: skip
    save_manifest(cfg.paths.manifest, [rt, *models])
    hub = scan_hub()
    real_info = hub.model_info
    hub.model_info = lambda repo_id, **kw: SimpleNamespace(
        **{**vars(real_info(repo_id, **kw)), "gguf": {"architecture": "brandnew"}}
    )  # type: ignore[method-assign]
    report = run_scan(
        cfg, hub=hub, fetcher=FakeFetcher({}), catalog=scan_catalog(), free_bytes=10**15
    )
    better = next(c for c in report["candidates"] if c["name"] == "Better Model")
    assert better["decision"] == "suggest" and "newer llama.cpp than b1" in better["reason"]
    assert load_discovered(cfg)["models"] == []


def test_discovered_models_are_placed_by_tier_and_controllable(tmp_path: Path) -> None:
    from dataclasses import replace

    from offline_model_archive.config import Config
    from offline_model_archive.scan.store import save_discovered

    cfg = make_config(tmp_path)
    tiers = {"edge": "Edge", "server": "Server"}
    specs = (ModelSpec(id="e1", name="E1", tier="edge", repo="o/e1", include=("*",)),
             ModelSpec(id="s1", name="S1", tier="server", repo="o/s1", include=("*",)))  # fmt: skip
    cfg = replace(cfg, tiers=tiers, models=specs)
    save_discovered(cfg, {"models": [{"id": "tiny", "name": "Tiny", "tier": "edge", "repo": "o/t"},
                                     {"id": "huge", "name": "Huge", "tier": "server", "repo": "o/h"}],
                          "ignored": [], "retired": []})  # fmt: skip
    assert [m.id for m in effective_models(cfg)] == ["e1", "tiny", "s1", "huge"]
    assert isinstance(cfg, Config)
