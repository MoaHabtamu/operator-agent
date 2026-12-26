"""Run the eval cases:  uv run python evals/run.py [--versions v8,v2] [--cases a,b] [--k 3] [--parallel 6]
A version is a folder in evals/versions/; `v8` is the working copy, `one-agent` is v5 with all roles in one agent, and `planted` is v5 with
the fault of an interim scenario put back (planted.yaml). Every trial is written to evals/results/<version>/<case>-<n>.json.
uv run python evals/run.py --report   writes evals/RESULTS.md from those files alone."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NOW, BASE = "v8", "v5"  # the working copy, and the frozen version that `planted` and `one-agent` are made from
VERSIONS = {
    "v1": "the first version that ran a sales run (24 December)", "v2": "the version of the published sales run (25 December)",
    "v3": "after two outside reviews (25 December)", "v4": "after another trainee's findings (25 December)",
    "v5": "after the first evals (26 December)", "v6": "after the Sim Hours practice runs: the version of graded run 1 (26 December)",
    "v7": "after graded run 1 and seven outside reviews: the version of graded run 2 (26 December)", NOW: "after graded run 2: the version in src/ and registry/ now",
}
MORE = {"planted": "v5 with the fault of that interim scenario put back", "one-agent": "v5, but one agent has all roles, tools and context"}


def folder(version: str, case: str) -> tuple[Path, Path]:
    """(source, registry) of a version."""
    if version == NOW:
        return ROOT / "src", ROOT / "registry"
    if version == "one-agent":
        return HERE / "versions" / BASE / "src", HERE / "one-agent" / "registry"
    if version != "planted":
        return HERE / "versions" / version / "src", HERE / "versions" / version / "registry"
    copy = HERE / ".planted" / case
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(HERE / "versions" / BASE / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__"))
    for change in yaml.safe_load((HERE / "planted.yaml").read_text())[case]["changes"]:
        path = copy / "src" / "operator_agent" / change["file"]
        text = path.read_text()
        if text.count(change["find"]) != 1:
            raise SystemExit(f"planted.yaml: {case}: {change['file']} has {text.count(change['find'])} places like {change['find'][:60]!r}")
        path.write_text(text.replace(change["find"], change["put"]))
    return copy / "src", HERE / "versions" / BASE / "registry"


def digest(source: Path, registry: Path) -> str:
    """Names the exact code and entries a result belongs to."""
    files = sorted([*source.rglob("*.py"), *registry.rglob("*.yaml")])
    return hashlib.sha256(b"".join(f.name.encode() + f.read_bytes() for f in files)).hexdigest()[:12]


def trial(version: str, case: str, n: int, source: Path, registry: Path, code: str) -> dict:
    out = HERE / "results" / version / f"{case}-{n}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    env = {**{k: os.environ[k] for k in ("HOME", "PATH", "USER") if k in os.environ}, "PYTHONPATH": str(source), "OPERATOR_REGISTRY_DIR": str(registry), "OPERATOR_WAIT_FOR_LIMIT_S": "21600"}
    done = subprocess.run([sys.executable, str(HERE / "trial.py"), case, str(out)], env=env, capture_output=True, text=True, timeout=1500)
    if not out.exists():
        out.write_text(json.dumps({"case": case, "passed": False, "checks": {}, "error": f"the trial died: {done.stderr[-400:]}"}))
    result = {"version": version, "code": code, "trial": n, "run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **json.loads(out.read_text())}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    print(f"{version:10} {case:26} {n}  {'pass' if result['passed'] else 'FAIL'}  {[k for k, v in result['checks'].items() if not v] or ''} {result['error'][:120]}", flush=True)
    return result


def load() -> dict[tuple[str, str], list[dict]]:
    found: dict[tuple[str, str], list[dict]] = {}
    for path in sorted((HERE / "results").glob("*/*.json")):
        r = json.loads(path.read_text())
        found.setdefault((r["version"], r["case"]), []).append(r)
    return found


def report() -> str:
    from cases import CASES
    found, order = load(), [*VERSIONS, "one-agent", "planted"]
    has = [v for v in order if any(k[0] == v for k in found)]
    cell = lambda v, c: f"{sum(r['passed'] for r in found[v, c])}/{len(found[v, c])}" if (v, c) in found else ""  # noqa: E731
    lines = ["# Eval results", "", "Written by `uv run python evals/run.py --report` from the files in `evals/results/`; one file is one trial, with what the world recorded in it. "
             "Real agents and models (Claude Opus 5.5), a small world without models.", "", "| Version | What it is |", "|---|---|", *(f"| {v} | {({**VERSIONS, **MORE})[v]} |" for v in has), "",
             "## Trials passed, by case", "", "A trial passes when every check of the case holds. **pass^k** is the share of cases that passed in all of their trials.", "",
             "| Case | " + " | ".join(has) + " |", "|---|" + "---|" * len(has), *(f"| {c} | " + " | ".join(cell(v, c) for v in has) + " |" for c in CASES)]
    full = [v for v in has if all((v, c) in found for c in CASES)]

    def total(name: str, fn) -> str:
        return f"| **{name}** | " + " | ".join(fn([r for c in CASES for r in found.get((v, c), [])], [found[v, c] for c in CASES if (v, c) in found]) if v in full else "" for v in has) + " |"
    lines += [total("trials passed", lambda rs, cs: f"{sum(r['passed'] for r in rs)}/{len(rs)}"), total("pass^k", lambda rs, cs: f"{sum(all(r['passed'] for r in c) for c in cs)}/{len(cs)}"),
              total("model calls a trial", lambda rs, cs: f"{sum(r.get('model_calls', 0) for r in rs) / len(rs):.1f}"), total("input tokens a trial", lambda rs, cs: f"{sum(r.get('input_tokens', 0) for r in rs) / len(rs):,.0f}"),
              total("USD a trial, list price", lambda rs, cs: f"{sum(r.get('usd', 0) for r in rs) / len(rs):.3f}"), total("seconds a trial", lambda rs, cs: f"{sum(r.get('seconds', 0) for r in rs) / len(rs):.0f}")]
    lines += ["", "## What failed", "", "| Version | Case | Trials | Check that did not hold |", "|---|---|---|---|"]
    for v in has:
        for c in CASES:
            bad = [r for r in found.get((v, c), []) if not r["passed"]]
            why = sorted({k for r in bad for k, ok in r["checks"].items() if not ok} | {re.sub(r"\s+", " ", r["error"])[:90] for r in bad if r["error"]})
            if bad:
                lines.append(f"| {v} | {c} | {len(bad)} of {len(found[v, c])} | {'; '.join(why)} |")
    lines += ["", "## The cases", "", "| Case | From | What has to happen |", "|---|---|---|", *(f"| {n} | {c['origin']} | {c['asks']} |" for n, c in CASES.items())]
    codes = {v: sorted({r["code"] for (w, _), rs in found.items() if w == v for r in rs}) for v in has}
    lines += ["", "## Exact code", "", "The first 12 digits of the hash over all source and registry files the trials ran on: " + "; ".join(f"{v} `{', '.join(codes[v])}`" for v in has if v != "planted") + ".", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--versions", default=NOW)
    parser.add_argument("--cases", default="")
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--parallel", type=int, default=6)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(HERE))
    from cases import CASES
    if not args.report:
        planted, jobs = yaml.safe_load((HERE / "planted.yaml").read_text()), []
        for version in args.versions.split(","):
            for case in [c for c in (args.cases.split(",") if args.cases else CASES) if version != "planted" or c in planted]:
                source, registry = folder(version, case)
                code = digest(source, registry)
                jobs += [(version, case, n, source, registry, code) for n in range(1, args.k + 1)]
        with ThreadPoolExecutor(args.parallel) as pool:
            results = list(pool.map(lambda j: trial(*j), jobs))
        print(f"{sum(r['passed'] for r in results)} of {len(results)} trials passed")
    (HERE / "RESULTS.md").write_text(report() + "\n")


if __name__ == "__main__":
    main()
