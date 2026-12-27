# Log triage

`log_triage.py` scans a traceback or error log and ranks project files and line numbers that may have caused the failure. It filters common dependency paths and gives a short reason for each score. The confidence scores are rough hints, not probabilities.

This is useful for project contributors who want a quick starting point when a long or noisy log is hard to read. It uses only Python's standard library.

## Run it

From this folder, run the included sample log:

```sh
python log_triage.py sample_error.log
```

You can add a task note and a list of likely project files to help rank candidates:

```sh
python log_triage.py sample_error.log --task "regional tax mapping invoice export" --files src/worker.py src/billing/exporter.py src/billing/tax.py
```

Available options:

- `--task "..."` adds a short task or failure description for keyword matching.
- `--files PATH ...` provides optional project file hints.
- `--top N` changes how many candidates are shown (default: 5).
- `--show-context` prints two lines before and after each candidate when its file exists locally. It still runs if those files are unavailable.
- `--markdown` formats the results as Markdown.

For example, to include local source context and Markdown output:

```sh
python log_triage.py sample_error.log --files src/billing/tax.py --show-context --markdown
```

## Example output

Scores and rankings depend on the log and optional hints. A typical result looks like:

```text
Log triage (heuristic confidence; not a probability)
Candidates:
  99%  src/billing/exporter.py:147 — keywords: invoice, export; 2 trace frames at lines 147.
  90%  src/billing/tax.py:91 — keywords: tax, region; 1 trace frame at line 91.
Guess: src/billing/exporter.py:147 is the likeliest project-side failure point (99% heuristic confidence).
```

The included `sample_error.log` contains a traceback with framework noise, an unknown tax region, and a short hint about the failure.
