"""Bounded live collectors for the three source systems.

Collectors use credentials only from environment variables and return normalized
metrics with a provider reference and reader scope. Cloudflare collection accepts an
export because its analytics schema and account scope are deployment-specific.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from .models import Metric

MAX_PAGES = 100


def _inventory(url: httpx.URL, token: str | None, org: str, *, github: bool) -> dict:
    """Count each provider identity once within this namespace and resource kind."""
    headers = {"Accept": "application/vnd.github+json" if github else "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    seen: set[httpx.URL] = set()
    members: dict[int | str, bool] = {}
    page = url
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        for _ in range(MAX_PAGES):
            # Follow only a provider continuation for the original collection.
            if (page.copy_with(query=None) != url.copy_with(query=None)
                    or page in seen or page.fragment or page.userinfo):
                raise ValueError("invalid or repeated inventory continuation")
            fixed = ("type",) if github else ("author",)
            if any(page.params.get_list(k) != url.params.get_list(k) for k in fixed):
                raise ValueError("inventory scope changed during pagination")
            seen.add(page)
            response = client.get(page, headers=headers)
            response.raise_for_status()
            rows = response.json()
            if not isinstance(rows, list):
                raise ValueError("invalid provider inventory")
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("invalid inventory member")
                key = row.get("id")
                if github:
                    archived = row.get("archived")
                    owner = row.get("owner")
                    if (type(key) is not int or key <= 0 or type(archived) is not bool
                            or not isinstance(owner, dict)
                            or str(owner.get("login", "")).casefold() != org.casefold()):
                        raise ValueError("invalid GitHub repository identity or state")
                else:
                    archived = False
                    if (not isinstance(key, str) or key.count("/") != 1
                            or key.split("/")[0].casefold() != org.casefold()
                            or not key.split("/")[1].strip()):
                        raise ValueError("invalid Hub namespace or asset identity")
                if key in members and members[key] != archived:
                    raise ValueError("conflicting inventory states")
                members[key] = archived
            link = response.links.get("next")
            if link is None:
                return members
            if not link.get("url"):
                raise ValueError("inventory continuation missing URL")
            page = page.join(link["url"])
    raise ValueError("inventory pagination budget exceeded")


def collect_github_org(org: str = "szl-holdings", token: str | None = None) -> list[Metric]:
    token = token or os.getenv("GITHUB_TOKEN")
    url = httpx.URL(f"https://api.github.com/orgs/{quote(org, safe='')}/repos",
                    params={"per_page": 100, "page": 1, "type": "all"})
    members = _inventory(url, token, org, github=True)
    archived = sum(members.values())
    scope = "authenticated" if token else "anonymous"
    base = {"source": "github", "observed_at": datetime.now(timezone.utc), "status": "observed",
            "evidence_url": f"https://github.com/orgs/{org}/repositories",
            "note": f"Distinct repository IDs visible to the {scope} reader."}
    return [
        Metric(name="repositories", value=len(members), unit="count", **base),
        Metric(name="active_repositories", value=len(members) - archived, unit="count", **base),
        Metric(name="archived_repositories", value=archived, unit="count", **base),
    ]


def collect_huggingface_org(org: str = "SZLHOLDINGS", token: str | None = None) -> list[Metric]:
    token = token or os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_TOKEN")
    scope = "authenticated" if token else "anonymous"
    results: list[Metric] = []
    for kind in ("models", "datasets", "spaces"):
        url = httpx.URL(f"https://huggingface.co/api/{kind}",
                        params={"author": org, "limit": 100, "full": "false"})
        members = _inventory(url, token, org, github=False)
        results.append(Metric(
            name=kind, value=len(members), unit="count", source="huggingface",
            observed_at=datetime.now(timezone.utc), status="observed",
            evidence_url=f"https://huggingface.co/{org}",
            note=f"Distinct {kind} visible to the {scope} reader across all returned pages.",
        ))
    return results


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate Cloudflare export field")
    return result


def load_cloudflare_export(path: Path) -> list[Metric]:
    """Read a flat JSON map of counts and nulls plus an optional evidence URL."""
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(data, dict):
        raise ValueError("Cloudflare export must be a JSON object")
    evidence = data.pop("evidence_url", "https://dash.cloudflare.com/")
    if not data or not isinstance(evidence, str):
        raise ValueError("Cloudflare export requires measurements and a valid source")
    observed = datetime.now(timezone.utc)
    result = []
    for name, value in data.items():
        if not name.strip() or name.strip() != name:
            raise ValueError("invalid Cloudflare metric name")
        if value is not None and (type(value) not in (int, float) or value < 0):
            raise ValueError("Cloudflare counts must be nonnegative numbers or null")
        result.append(Metric(
            name=name, value=value, unit="count", source="cloudflare", observed_at=observed,
            status="unavailable" if value is None else "observed", evidence_url=evidence,
        ))
    return result
