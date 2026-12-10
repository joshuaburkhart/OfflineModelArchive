"""Fetch and join model catalogs from authoritative public sources.

Sources (each optional; failures are reported, never fatal):

* Artificial Analysis Data API (free key)   - Intelligence Index, release date
* OpenRouter model catalog (no key)         - open-weight flag, Hugging Face repo id, and the
                                              Artificial Analysis Intelligence Index it relays
* Epoch AI "AI models" CSV (no key, CC BY)  - open-weight flag, parameters, Hugging Face developer
* Epoch Capabilities Index (no key, CC BY)  - an independent capability score
* LMArena leaderboard dataset (no key)      - text-arena Elo rating and license
"""

from __future__ import annotations

import csv
import io
import re
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from offline_model_archive.scan.http import Fetcher, SourceStatus

AA_URL = "https://artificialanalysis.ai/api/v2/language/models/free"
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
EPOCH_MODELS_URL = "https://epoch.ai/data/all_ai_models.csv"
EPOCH_BENCH_URL = "https://epoch.ai/data/benchmark_data.zip"
LMARENA_ROWS_URL = "https://datasets-server.huggingface.co/rows?dataset=lmarena-ai/leaderboard-dataset&config=text&split=latest"

# Metric ids (scores on different scales are never mixed when computing the frontier)
AA_INDEX = "aa_intelligence_index"
EPOCH_ECI = "epoch_eci"
ARENA_ELO = "lmarena_text_elo"
METRIC_LABELS = {
    AA_INDEX: "Artificial Analysis Intelligence Index",
    EPOCH_ECI: "Epoch Capabilities Index",
    ARENA_ELO: "LMArena text Elo",
}

_EFFORT = re.compile(
    r"\b(max|xhigh|high|medium|low|minimal|default|fallback|thinking|non[- ]?thinking|reasoning|"
    r"instruct|chat|it|preview|latest|free|tee)\b"
)


def normalize(name: str) -> str:
    """Join key for one model across sources: 'Qwen: Qwen4 35B A3B (Xhigh)' -> 'qwen435ba3b'."""
    s = name.lower().strip()
    if ": " in s:  # "Vendor: Model"
        s = s.split(": ", 1)[1]
    s = s.split("/")[-1]  # "org/repo"
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = s.replace("-gguf", " ").replace("_", " ")
    s = _EFFORT.sub(" ", s)
    return re.sub(r"[^a-z0-9.]+", "", s).strip(".")


@dataclass
class Score:
    metric: str
    value: float
    source: str
    url: str
    name: str  # the model name as the source spells it

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "value": self.value,
            "source": self.source,
            "url": self.url,
            "name": self.name,
        }


@dataclass
class Entry:
    key: str
    name: str
    creator: str = ""
    hf_repo: str | None = None
    hf_developer: str | None = None
    released: str | None = None
    params: float | None = None
    open_weights: dict[str, bool] = field(default_factory=dict)  # source -> verdict
    scores: list[Score] = field(default_factory=list)
    seen_in: list[str] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        """Open if any source says so and none says it isn't."""
        return any(self.open_weights.values()) and not any(
            v is False for v in self.open_weights.values()
        )

    def best(self, metric: str) -> Score | None:
        """Highest-priority score for a metric (the direct API beats a relay)."""
        ranked = sorted(
            (s for s in self.scores if s.metric == metric),
            key=lambda s: SOURCE_PRIORITY.get(s.source, 9),
        )
        return ranked[0] if ranked else None


SOURCE_PRIORITY = {"Artificial Analysis API": 0, "OpenRouter (relays Artificial Analysis)": 1}


@dataclass
class Catalog:
    entries: dict[str, Entry] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)  # alternate key -> primary key
    statuses: list[SourceStatus] = field(default_factory=list)
    index_version: str | None = None

    def find(self, *names: str) -> Entry | None:
        for n in names:
            k = normalize(n)
            k = self.aliases.get(k, k)
            if k in self.entries:
                return self.entries[k]
        return None

    def upsert(self, name: str, source: str, hf_repo: str | None = None) -> Entry:
        e = self.find(name, hf_repo or "") if hf_repo else self.find(name)
        if e is None:
            key = normalize(name)
            e = self.entries.setdefault(key, Entry(key=key, name=name))
        if hf_repo and not e.hf_repo:
            e.hf_repo = hf_repo
        if hf_repo:
            self.aliases.setdefault(normalize(hf_repo), e.key)
        self.aliases.setdefault(normalize(name), e.key)
        if source not in e.seen_in:
            e.seen_in.append(source)
        return e


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ---------------- individual sources ----------------
def load_openrouter(cat: Catalog, f: Fetcher) -> SourceStatus:
    st = SourceStatus("OpenRouter catalog", OPENROUTER_URL)
    data, st.from_cache, st.fetched = f.get_json(OPENROUTER_URL)
    seen: set[str] = set()
    for m in data.get("data", []):
        hf = m.get("hugging_face_id") or None
        ident = m.get("canonical_slug") or m.get("id", "")
        if ident in seen:
            continue
        seen.add(ident)
        e = cat.upsert(m.get("name") or ident, "OpenRouter", hf)
        if m.get("is_open_weight") is not None:
            e.open_weights["OpenRouter"] = bool(m["is_open_weight"])
        if m.get("created") and not e.released:
            e.released = time.strftime("%Y-%m-%d", time.gmtime(int(m["created"])))
        aa = ((m.get("benchmarks") or {}).get("artificial_analysis") or {}).get(
            "intelligence_index"
        )
        if aa is not None:
            url = f"https://openrouter.ai/{m.get('id', '')}"
            e.scores.append(
                Score(
                    AA_INDEX,
                    float(aa),
                    "OpenRouter (relays Artificial Analysis)",
                    url,
                    m.get("name", ""),
                )
            )
        st.items += 1
    st.ok = True
    return st


def load_artificial_analysis(cat: Catalog, f: Fetcher, api_key: str) -> SourceStatus:
    st = SourceStatus("Artificial Analysis API", AA_URL)
    page, pages = 1, 1
    while page <= pages and page <= 20:
        data, st.from_cache, st.fetched = f.get_json(
            f"{AA_URL}?page={page}", {"x-api-key": api_key}
        )
        pages = int((data.get("pagination") or {}).get("total_pages") or 1)
        cat.index_version = f"v{data.get('intelligence_index_version')}"
        for m in data.get("data", []):
            score = (m.get("evaluations") or {}).get("artificial_analysis_intelligence_index")
            e = cat.upsert(m["name"], "Artificial Analysis")
            e.creator = e.creator or (m.get("model_creator") or {}).get("name", "")
            e.released = m.get("release_date") or e.released
            if score is not None:
                url = f"https://artificialanalysis.ai/models/{m.get('slug', '')}"
                e.scores.append(
                    Score(AA_INDEX, float(score), "Artificial Analysis API", url, m["name"])
                )
            st.items += 1
        page += 1
    st.ok, st.note = True, f"index {cat.index_version}"
    return st


def load_epoch_models(cat: Catalog, f: Fetcher) -> SourceStatus:
    st = SourceStatus("Epoch AI models", EPOCH_MODELS_URL)
    body, st.from_cache, st.fetched = f.get(EPOCH_MODELS_URL)
    for row in csv.DictReader(io.StringIO(body.decode("utf-8", "replace"))):
        if "Language" not in (row.get("Domain") or ""):
            continue
        name = row.get("Model") or ""
        flag = (row.get("Open model weights?") or "").strip().lower()
        if not name or flag not in ("yes", "no"):
            continue
        e = cat.upsert(name, "Epoch AI")
        e.open_weights["Epoch AI"] = flag == "yes"
        e.hf_developer = e.hf_developer or (row.get("Hugging Face developer id") or None)
        e.params = e.params or _num(row.get("Parameters"))
        e.creator = e.creator or row.get("Organization", "")
        e.released = e.released or (row.get("Publication date") or None)
        st.items += 1
    st.ok = True
    return st


def load_epoch_eci(cat: Catalog, f: Fetcher) -> SourceStatus:
    st = SourceStatus("Epoch Capabilities Index", EPOCH_BENCH_URL)
    body, st.from_cache, st.fetched = f.get(EPOCH_BENCH_URL)
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        name = next(n for n in z.namelist() if n.endswith("eci_scores.csv"))
        rows = list(csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8")))
    for row in rows:
        value = _num(row.get("eci"))
        display = row.get("Display name") or row.get("Model") or ""
        if value is None or not display:
            continue
        e = cat.upsert(display, "Epoch AI")
        group = (row.get("Accessibility group") or "").lower()
        if "open" in group:
            e.open_weights.setdefault("Epoch AI", True)
        e.scores.append(Score(EPOCH_ECI, value, "Epoch AI", "https://epoch.ai/eci", display))
        st.items += 1
    st.ok = True
    return st


OPEN_LICENSE = re.compile(
    r"apache|mit|bsd|llama|gemma|qwen|deepseek|open|cc-by|mpl|glm|modified|community", re.I
)


def load_lmarena(cat: Catalog, f: Fetcher) -> SourceStatus:
    st = SourceStatus("LMArena leaderboard", LMARENA_ROWS_URL)
    offset, total = 0, None
    while total is None or offset < total:
        data, st.from_cache, st.fetched = f.get_json(
            f"{LMARENA_ROWS_URL}&offset={offset}&length=100"
        )
        total = int(data.get("num_rows_total") or 0)
        rows = [r["row"] for r in data.get("rows", [])]
        if not rows:
            break
        for row in rows:
            if (row.get("category") or "overall").lower() not in ("overall", "text"):
                continue
            name = row.get("model_name") or ""
            e = cat.upsert(name, "LMArena")
            lic = row.get("license") or ""
            if lic:
                e.open_weights.setdefault(
                    "LMArena", lic.lower() != "proprietary" and bool(OPEN_LICENSE.search(lic))
                )
            if row.get("rating") is not None:
                url = "https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset"
                e.scores.append(
                    Score(ARENA_ELO, round(float(row["rating"]), 1), "LMArena", url, name)
                )
            st.items += 1
        offset += len(rows)
        if not st.from_cache:
            f.sleep(1.0)  # pace page requests; the dataset service rate-limits bursts
    st.ok = True
    return st


Loader = Callable[[Catalog, Fetcher], SourceStatus]


def build_catalog(
    fetcher: Fetcher, aa_key: str | None, loaders: Iterable[tuple[str, Loader]] | None = None
) -> Catalog:
    """Load every available source. A failing source is recorded and skipped."""
    cat = Catalog()
    plan: list[tuple[str, Loader]] = (
        list(loaders)
        if loaders is not None
        else [
            ("OpenRouter catalog", load_openrouter),
            ("Artificial Analysis API", lambda c, f: load_artificial_analysis(c, f, aa_key or "")),
            ("Epoch AI models", load_epoch_models),
            ("Epoch Capabilities Index", load_epoch_eci),
            ("LMArena leaderboard", load_lmarena),
        ]
    )
    for name, loader in plan:
        if name == "Artificial Analysis API" and not aa_key:
            cat.statuses.append(
                SourceStatus(
                    name, AA_URL, note="skipped: no API key (free key at artificialanalysis.ai)"
                )
            )
            continue
        try:
            cat.statuses.append(loader(cat, fetcher))
        except Exception as e:  # one bad source must not stop the scan
            cat.statuses.append(SourceStatus(name, "", error=f"{type(e).__name__}: {str(e)[:160]}"))
    return cat
