# TEC Campaign Finance Analyzer

A Django-based data pipeline and analysis tool for Texas Ethics Commission (TEC) campaign finance data. Imports bulk CSV exports from the TEC public database, normalizes and deduplicates contributors, and generates structured PDF reports for individual filers and PACs.

---

## What It Does

The Texas Ethics Commission publishes campaign finance records — contributions, expenditures, and filer registrations — as bulk CSV downloads. This tool ingests those files into a PostgreSQL database and provides a suite of management commands to clean, analyze, and report on the data.

**Core capabilities:**

- **Bulk import** of TEC contributions, pledges, expenditures, and filer records from CSV
- **FEC data import** to cross-reference federal filings
- **Contributor deduplication** using canonical name normalization and clique-based alias linking
- **PDF report generation** per filer and per PAC, including contribution timelines, top-donor breakdowns, and expenditure summaries (via ReportLab + Matplotlib)
- **PDF scanning** to extract structured contribution data from scanned paper reports using pdfplumber
- **Party classification** via Wikipedia API matching and manual overrides
- **Flagging** of PACs, billionaire contributors, incumbents, and inactive committees

---

## Tech Stack

- **Python 3.13** / **Django 5.2**
- **PostgreSQL** (primary) or SQLite (development)
- **Pandas** — data wrangling during PDF extraction
- **Matplotlib** — contribution timeline charts embedded in reports
- **ReportLab** — PDF report generation
- **pdfplumber** — PDF scanning and text extraction

---

## Setup

### 1. Clone and install dependencies

```bash
git clone https://github.com/yourusername/TEC.git
cd TEC
pip install -r requirements.txt
```

### 2. Configure the database

Copy the template and fill in your credentials:

```bash
cp TEC/config.ini.template TEC/config.ini
```

Edit `TEC/config.ini`:

```ini
[app]
allowed_hosts = localhost
debug = False
use_sqlite_db = False   # set True to use SQLite for local dev

[database]
password = your_password
user = your_user
host = localhost
port = 5432
db_name = tec
sslmode = disable
```

> **Note:** `config.ini` is listed in `.gitignore` and should never be committed.

### 3. Run migrations

```bash
cd TEC
python manage.py migrate
```

---

## Data Sources

Download bulk exports from the [TEC Ethics Data](https://www.ethics.state.tx.us/data/search/cf/TEC_CF_CSV.zip) page. The relevant files are:

| File pattern | Contents |
|---|---|
| `filers.csv` | Registered filers (candidates, PACs, committees) |
| `cont_*.txt` | Contribution records |
| `pldg_*.txt` | Pledge records |
| `expn_*.txt` | Expenditure records |

---

## Management Commands

All commands are run via Django's `manage.py` from the `TEC/` directory.

### Import

```bash
# Import filer registry
python manage.py import_filers path/to/filers.csv

# Import contributions and pledges (handles both file types)
python manage.py import_contributions path/to/cont_20240101.txt

# Import expenditures
python manage.py import_expenditures path/to/expn_20240101.txt

# Import filers from FEC data
python manage.py import_filers_fec path/to/fec_file.csv

# Import a scanned paper PDF report
python manage.py import_local_pdf_report path/to/report.pdf --filer-id 12345
```

The import commands use batched `bulk_create` with an in-memory contributor cache to handle large files efficiently. Progress is logged every 15 seconds.

### Data Cleaning

```bash
# Normalize contributor aliases into canonical name cliques
# (links "JOHN SMITH", "SMITH JOHN", "J. SMITH" as the same contributor)
python manage.py clique_contributor_other_names

# Limit clique linking to a single filer
python manage.py clique_contributor_other_names --filer-id 12345

# Link known PAC contributors to their filer records
python manage.py link_pac_contributors

# Link contributors sharing a filer to each other
python manage.py link_other_names_by_filer

# Find and list duplicate contributions
python manage.py list_duplicate_contributions

# Fix/merge duplicate contribution records
python manage.py fix_duplicate_contributions

# Update filer party affiliation from Wikipedia
python manage.py update_filer_party_from_wikipedia
```

### Reporting

```bash
# Generate a PDF contribution report for a specific filer
python manage.py create_contributions_report --filer-id 12345 --output report.pdf

# Generate a PAC activity report
python manage.py create_pac_report --filer-id 12345 --output pac_report.pdf

# Generate an expenditure report
python manage.py create_expenditures_report --filer-id 12345 --output expenditures.pdf

# Regenerate reports for multiple filers from a file list
python manage.py refresh_reports --filer-list filers.txt --output-dir ./reports/
```

### Utilities

```bash
# Export all contributions for a filer to CSV
python manage.py export_filer_contributions --filer-id 12345 --output out.csv

# List all contributions for a filer as CSV to stdout
python manage.py list_filer_contributions_csv --filer-id 12345

# Scan a PDF report and extract contributions to CSV
python manage.py scan_pdf_to_contrib_csv path/to/report.pdf --output contributions.csv

# Find a specific contribution by ID
python manage.py find_contribution --contribution-id ABC123

# Run any management command over a directory of files
python manage.py run_command_on_files import_contributions path/to/csv_dir/
```

---

## Data Model

### Filer
Represents a registered campaign finance filer: a candidate, PAC, or committee. Annotated with flags for party affiliation (`republican`, `democrat`), `is_pac`, `is_inactive_pac`, `billionaire`, and `incumbent`. Filers map directly to TEC's `filerIdent`.

### Contributor
A deduplicated donor entity. Raw TEC records often contain the same individual under multiple name spellings or addresses. Contributors are canonicalized on import and linked through a self-referential M2M `other_names` relationship, allowing queries that aggregate contributions across all known aliases.

### Contribution
A single contribution or pledge record. Foreign-keyed to both `Filer` (recipient) and `Contributor` (donor). Stores amount, date, form type, and TEC's original `contributionInfoId` for idempotent re-imports.

### Expenditure
An expenditure record filed by a filer, with payee, amount, date, and purpose.

---

## Notes on Large Imports

The import pipeline is built for the full TEC dataset, which runs into the tens of millions of records across all years. Key design decisions:

- **Batched bulk inserts** (10,000 rows per `bulk_create`) with duplicate detection via pre-query
- **In-memory contributor cache** keyed on canonical name + address to avoid per-row `get_or_create` queries
- **In-file duplicate tracking** via a `seen_ids` set to skip duplicates within the same CSV before hitting the database
- **Idempotent re-import**: re-running an import on the same file is safe; existing records are skipped

---

## License

MIT
