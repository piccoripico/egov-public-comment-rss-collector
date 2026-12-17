# e-Gov Public Comment RSS Collector

[日本語](README.md) | English

A Python CLI that collects case information from the RSS feeds published by [e-Gov Public Comment](https://public-comment.e-gov.go.jp/) and stores it in a local SQLite database.

e-Gov Public Comment: [RSS feeds](https://public-comment.e-gov.go.jp/contents/help/guide/rss.html) / [About RSS feeds](https://public-comment.e-gov.go.jp/contents/service-policy/rssfeed.html) / [Terms of use](https://public-comment.e-gov.go.jp/contents/terms)

## Setup

Requires Python 3.11+. Run the following commands from the repository root.

Windows (PowerShell):

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS / Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Usage

Windows (PowerShell):

```powershell
.\.venv\Scripts\python.exe src sync
.\.venv\Scripts\python.exe src list
```

macOS / Linux:

```sh
.venv/bin/python src sync
.venv/bin/python src list
```

`sync` retrieves the RSS feeds for public comment notices and published results. It collects the information provided in those feeds.

> This repository does not include software for collecting data from e-Gov Public Comment web pages (case listings and detail pages).

### Scheduled execution

The following examples run the collector daily at 9:00 AM. Replace the example repository paths (`C:\egov-public-comment-rss-collector` on Windows and `/path/to/egov-public-comment-rss-collector` on macOS / Linux) with the actual location.

Windows (Task Scheduler):

Use **Create Basic Task** to set a daily trigger at 9:00 AM and the action to **Start a program**.

| Field | Value |
|---|---|
| Program/script | `C:\egov-public-comment-rss-collector\.venv\Scripts\python.exe` |
| Add arguments | `src sync` |
| Start in | `C:\egov-public-comment-rss-collector` |

macOS / Linux (cron):

Add the following line using `crontab -e`.

```cron
0 9 * * * cd "/path/to/egov-public-comment-rss-collector" && .venv/bin/python src sync
```

### Commands

Run `src` with the virtual environment's Python interpreter, followed by a command. `ID` is a case ID; `SOURCE_ID` identifies a stored source document.

| Command | Description |
|---|---|
| `sync` | Collect and update case information |
| `list` | List cases (100 by default; use `--limit N` to change the limit) |
| `show ID` | Display case information as JSON |
| `export ID export` | Export case information |
| `csv export/csv` | Export the latest case information and links as CSV |
| `sources --id ID` | List stored source documents for a case |
| `source SOURCE_ID export` | Export a stored source document |
| `status` | Collection status |
| `pending --errors` | Errors in detail and document collection queues (where detail or document information is available) |
| `logs` | Execution history |
| `verify` | Verify database integrity |
| `backup data/backup.sqlite3` | Back up the database |
| `--help` | List commands |
| `--version` | Display the version |

The default database path is `data/pcm.sqlite3`. Use `--db PATH` after a subcommand to specify another database.

### CSV export

Windows (PowerShell):

```powershell
.\.venv\Scripts\python.exe src csv export/csv
```

macOS / Linux:

```sh
.venv/bin/python src csv export/csv
```

The following CSV files are written in UTF-8 with a BOM.

| File | Contents |
|---|---|
| `cases.csv` | Integrated case information |
| `rss.csv` | Information collected from RSS |
| `pages.csv` | Information collected from detail pages |
| `documents.csv` | Document links |
| `references.csv` | Reference links |

CSV files preserve the collected values. In Excel, import them via **Data → From Text/CSV** rather than opening them directly. Disable data type detection and set all columns to Text before loading to avoid formula interpretation.

### Reparse stored RSS

To regenerate the parsed data from stored RSS, stop synchronization and run the following command. The original database is not modified.

Windows (PowerShell):

```powershell
.\.venv\Scripts\python.exe scripts/reparse_rss.py data/pcm.sqlite3 data/reparsed.sqlite3
```

macOS / Linux:

```sh
.venv/bin/python scripts/reparse_rss.py data/pcm.sqlite3 data/reparsed.sqlite3
```

Use `--db data/reparsed.sqlite3` to select the new database.

## Development

Windows (PowerShell):

```powershell
$env:PYTHONPATH = 'src;tests'
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

macOS / Linux:

```sh
PYTHONPATH=src:tests .venv/bin/python -m unittest discover -s tests
```

[Specification](docs/spec.en.md)

## License

[MIT](LICENSE)
