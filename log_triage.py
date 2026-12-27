#!/usr/bin/env python3
"""Rank likely project-level causes in a traceback or error log.

Usage: python log_triage.py sample_error.log [--task "..." ] [--files src/a.py src/b.py]
Only Python's standard library is used. Scores are heuristic, not probabilities.
"""

from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path

FRAME_RE = re.compile(
    r'(?:File\s+["\'](?P<py>[^"\']+)["\'],\s+line\s+(?P<pyline>\d+))'
    r'|(?P<js>(?:[A-Za-z]:)?[\w./\\-]+\.(?:js|jsx|ts|tsx|mjs|cjs|py)):(?P<jsline>\d+)(?::\d+)?',
    re.IGNORECASE,
)
NOISE_PARTS = (
    "site-packages", "dist-packages", "node_modules", "/vendor/", "\\vendor\\",
    "/.venv/", "\\.venv\\", "/venv/", "\\venv\\", "python\\lib\\",
    "python/lib/", "<frozen ", "internal/", "bootstrap", "webpack:",
)
STOP = set("the a an and or to of in on for from with this that is are was were "
           "be by as at it error failed failure file line project fix broken "
           "task please issue when while during".split())


def tokens(text: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", text)
            if word.lower() not in STOP}


def clean_path(raw: str) -> str:
    raw = raw.strip().strip("`\"'").replace("\\", "/")
    # Remove URL schemes while keeping paths from source maps readable.
    raw = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", raw)
    return raw


def is_noise(path: str) -> bool:
    lower = path.lower()
    return any(part in lower for part in NOISE_PARTS) or lower.startswith(("<", "node:"))


def parse_frames(log: str) -> list[tuple[str, int, str]]:
    frames = []
    for line in log.splitlines():
        match = FRAME_RE.search(line)
        if not match:
            continue
        path = clean_path(match.group("py") or match.group("js"))
        line_no = int(match.group("pyline") or match.group("jsline"))
        if not path or is_noise(path):
            continue
        # Ignore bare host:port and common non-source pseudo frames.
        if re.fullmatch(r"[^/]+:\d+", path):
            continue
        frames.append((path, line_no, line.strip()))
    return frames


def rank(frames: list[tuple[str, int, str]], context: str, file_hints: list[str]):
    context_words = tokens(context)
    hint_names = {Path(name.replace("\\", "/")).name.lower(): name for name in file_hints}
    hint_paths = {name.replace("\\", "/").lower() for name in file_hints}
    rows = defaultdict(lambda: {
        "base": 0.0, "overlap": 0, "hits": 0, "lines": set(), "path": "",
        "matched": set(), "trace_lines": set(), "trace_paths": set(), "hinted": False,
    })
    for depth, (path, line_no, source_line) in enumerate(frames):
        normalized = path.lower()
        key = hint_names.get(Path(path).name.lower())
        if not key:
            # Prefer project-relative tail when a traceback uses an absolute path.
            parts = path.split("/")
            key = "/".join(parts[-3:]) if len(parts) > 2 else path
            exact = next((hint for hint in file_hints
                          if normalized.endswith(hint.replace("\\", "/").lower())), None)
            if exact:
                key = exact
        rec = rows[key]
        rec["path"] = key
        rec["hits"] += 1
        rec["lines"].add(line_no)
        rec["trace_lines"].add(line_no)
        rec["trace_paths"].add(path)
        # Deeper frames are closer to the throw site and usually more useful.
        rec["base"] += 2.0 + depth * 0.7
        path_words = tokens(path.replace("/", " ").replace("_", " "))
        line_words = tokens(source_line)
        overlap = len(context_words & (path_words | line_words))
        rec["overlap"] += overlap
        rec["matched"].update(context_words & (path_words | line_words))
        if normalized in hint_paths or key in file_hints:
            rec["base"] += 0.5
            rec["hinted"] = True
    ranked = []
    for rec in rows.values():
        raw = rec["base"] + rec["overlap"] * 1.5 + min(rec["hits"] - 1, 3) * 0.75
        ranked.append((raw, rec))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        return []
    max_score = ranked[0][0]
    # Scale relative ranking to an intuitive 0–99 heuristic confidence.
    return [(round(min(99, 35 + 64 * score / max_score)), rec)
            for score, rec in ranked]


def reason_for(rec: dict) -> str:
    parts = []
    if rec["matched"]:
        parts.append("keywords: " + ", ".join(sorted(rec["matched"])[:5]))
    else:
        parts.append("stack location and frame frequency")
    line_list = ", ".join(str(number) for number in sorted(rec["trace_lines"]))
    parts.append(f"{rec['hits']} trace frame{'s' if rec['hits'] != 1 else ''} at line{'s' if len(rec['trace_lines']) != 1 else ''} {line_list}")
    if rec["hinted"]:
        parts.append("listed in --files")
    return "; ".join(parts)


def find_local_file(rec: dict, file_hints: list[str]) -> Path | None:
    """Resolve a trace path against this checkout and optional file hints."""
    candidates = [Path(rec["path"]), *(Path(path) for path in rec["trace_paths"])]
    candidates.extend(Path(path) for path in file_hints)
    trace_paths = [path.replace("\\", "/").lower() for path in rec["trace_paths"]]
    for hint in file_hints:
        normalized = hint.replace("\\", "/").lower()
        if any(trace.endswith(normalized) or trace.endswith("/" + normalized)
               or Path(trace).name == Path(normalized).name for trace in trace_paths):
            candidates.insert(0, Path(hint))
    seen = set()
    for candidate in candidates:
        # Also try the trace path tail, which often maps to a local project path.
        options = [candidate]
        parts = candidate.parts
        if len(parts) > 1:
            options.append(Path(*parts[-3:]))
        for option in options:
            try:
                resolved = option.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            if resolved.is_file():
                return resolved
    return None


def source_context(path: Path, line_numbers: set[int], radius: int = 2) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    selected = set()
    for number in line_numbers:
        selected.update(range(max(1, number - radius), min(len(lines), number + radius) + 1))
    return [f"{number:>5} | {lines[number - 1]}" for number in sorted(selected)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="path to an error log")
    parser.add_argument("--task", default="", help="one-line task or failure description")
    parser.add_argument("--files", nargs="*", default=[], metavar="PATH",
                        help="optional project file list (space-separated paths)")
    parser.add_argument("--top", type=int, default=5, help="number of candidates to print (default: 5)")
    parser.add_argument("--show-context", action="store_true",
                        help="print two source lines on either side when a candidate exists locally")
    parser.add_argument("--markdown", action="store_true", help="format results as Markdown")
    args = parser.parse_args()
    try:
        log = args.log.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        parser.error(f"cannot read {args.log}: {exc}")
    frames = parse_frames(log)
    error_context = " ".join(line for line in log.splitlines()
                              if re.search(r"\b(?:Error|Exception|failed|failure|KeyError|TypeError|ValueError)\b", line, re.I))
    ranked = rank(frames, args.task + " " + error_context, args.files)
    markdown = args.markdown
    heading = "# Log triage" if markdown else "Log triage (heuristic confidence; not a probability)"
    print(heading)
    if not ranked:
        if markdown:
            print("\nNo project-like `file:line` frames found. Try including a full traceback or stack trace.\n")
            print("**Root-cause guess:** The log does not expose a likely project source location.")
        else:
            print("No project-like file:line frames found. Try including a full traceback or stack trace.")
            print("Guess: the log does not expose a likely project source location.")
        return 1
    print("\n## Candidates" if markdown else "Candidates:")
    for confidence, rec in ranked[:max(1, args.top)]:
        locations = ", ".join(f"{rec['path']}:{n}" for n in sorted(rec["lines"]))
        reason = reason_for(rec)
        if markdown:
            print(f"- **{locations}** — **{confidence}%** heuristic confidence. {reason}.")
        else:
            print(f"  {confidence:2d}%  {locations} — {reason}.")
        if args.show_context:
            local_file = find_local_file(rec, args.files)
            context_lines = source_context(local_file, rec["lines"]) if local_file else []
            if context_lines:
                label = f"`{local_file}`" if markdown else str(local_file)
                print(f"  Source context: {label}")
                for context_line in context_lines:
                    print(f"  {context_line}")
            elif not markdown:
                print("  Source context: unavailable locally")
    best_conf, best = ranked[0]
    location = f"{best['path']}:{min(best['lines'])}"
    if markdown:
        print(f"\n**Root-cause guess:** `{location}` is the likeliest project-side failure point ({best_conf}% heuristic confidence).")
    else:
        print(f"Guess: {location} is the likeliest project-side failure point ({best_conf}% heuristic confidence).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
