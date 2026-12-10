"""Download sources.

Hugging Face is the source of truth: the manifest pins each repository to a commit and records
every file's size and sha256 (or git blob id). Mirrors are only ever used as alternative byte
sources; a file from a mirror is accepted only if its hash matches the pinned manifest.
"""

from __future__ import annotations

from typing import Protocol
from urllib.parse import quote


class Source(Protocol):
    name: str
    #: HTTP statuses that mean "this source does not have the file" (try another source)
    missing_statuses: tuple[int, ...]

    def url(self, repo: str, revision: str, path: str) -> str: ...

    def headers(self) -> dict[str, str]: ...


class HuggingFaceSource:
    name = "huggingface"
    missing_statuses: tuple[int, ...] = ()

    def __init__(self, endpoint: str = "https://huggingface.co") -> None:
        self.endpoint = endpoint.rstrip("/")

    def url(self, repo: str, revision: str, path: str) -> str:
        return f"{self.endpoint}/{repo}/resolve/{revision}/{quote(path, safe='/')}"

    def headers(self) -> dict[str, str]:
        from huggingface_hub import get_token  # imported lazily: reads the user's saved login

        token = get_token()
        return {"Authorization": f"Bearer {token}"} if token else {}


class ModelScopeSource:
    """ModelScope hosts official copies of many vendors' releases under the same repo ids."""

    name = "modelscope"
    missing_statuses: tuple[int, ...] = (401, 403, 404)

    def __init__(self, endpoint: str = "https://www.modelscope.cn") -> None:
        self.endpoint = endpoint.rstrip("/")

    def url(self, repo: str, revision: str, path: str) -> str:
        # ModelScope revisions differ from Hugging Face commits; integrity comes from the hash.
        return f"{self.endpoint}/models/{repo}/resolve/master/{quote(path, safe='/')}"

    def headers(self) -> dict[str, str]:
        return {}  # never forward a Hugging Face token to another service


class DirectSource:
    """Files that carry their own URL (GitHub release assets, wheels). No credentials sent."""

    missing_statuses: tuple[int, ...] = ()

    def __init__(self, name: str) -> None:
        self.name = name

    def url(self, repo: str, revision: str, path: str) -> str:
        raise LookupError("direct files use their recorded URL")

    def headers(self) -> dict[str, str]:
        return {}


def build_sources(names: tuple[str, ...]) -> dict[str, Source]:
    registry: dict[str, type[HuggingFaceSource] | type[ModelScopeSource]] = {
        "huggingface": HuggingFaceSource,
        "modelscope": ModelScopeSource,
    }
    return {n: registry[n]() for n in names}
